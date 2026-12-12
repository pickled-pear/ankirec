import click
import json
from rich.tree import Tree
from rich import print

from ..alias_group import AliasedGroup

from ...base.config import Config
from ...base.firebase_sync import FirebaseStore, SyncError
from ...sources.source_manager import Sources
from ...sources.source_tree import source_tree_rich

def _friendly(err: SyncError) -> click.ClickException:
    FRIENDLY_ERRORS = {
        "INVALID_LOGIN_CREDENTIALS": "Wrong email or password",
        "INVALID_PASSWORD": "Wrong email or password",
        "EMAIL_NOT_FOUND": "Wrong email or password",
        "EMAIL_EXISTS": "An account with that email already exists. Try 'login'",
        "INVALID_EMAIL": "That doesn't look like a valid email address",
        "WEAK_PASSWORD": "Password must be at least 6 characters",
        "TOO_MANY_ATTEMPTS_TRY_LATER": "Too many attempts. Please wait a while and try again",
        "USER_DISABLED": "This account has been disabled",
        "ADMIN_ONLY_OPERATION": "New sign-ups are currently disabled",
    }

    text = str(err)
    for code, msg in FRIENDLY_ERRORS.items():
        if code in text:
            return click.ClickException(msg)
    return click.ClickException(text)

def get_store() -> FirebaseStore:
    store = FirebaseStore()
    if not store.signed_in:
        raise SystemExit("Not signed in. Sign in first")
    return store

def build_tree_dict(data: dict, branch: Tree) -> Tree:
    name = data.get("name", "n/a")
    if data.get("type", "source") == "source":
        label = f"{name}"
        branch.add(label)
    else:
        sub_branch = branch.add(f"[bold blue]{name}[/bold blue]")
        children = data.get("children", [])
        for child in children:
            build_tree_dict(child, sub_branch)

    return branch

@click.group(cls=AliasedGroup)
def sync():
    """Handles syncing the sources with firebase if desired"""


@sync.command(name="toggle")
def toggle_sync():
    """Toggles whether to sync the sources json with firebase or not. Doesn't actually affect anything"""
    cfg = Config()
    sync_value = not cfg.get_value("general.sources_sync")
    click.echo(f"Sync set to {sync_value}")
    cfg.set_value("general.sources_sync", sync_value)

@sync.command(name="login", aliases=["signin"])
@click.argument("email")
def firebase_login(email):
    """Logs in to firebase"""
    store = FirebaseStore()
    password = click.prompt("Password", hide_input=True)
    try:
        store.sign_in(email, password)
        if not store.email_verified():
            click.echo("Your email is not verified")
        else:
            click.echo("Signed in!")
    except SyncError as e:
        raise _friendly(e)

@sync.command(name="signup")
@click.argument("email")
def firebase_signup(email):
    """Signs up to firebase"""
    store = FirebaseStore()
    password = click.prompt("Password", hide_input=True)
    try:
        if password:
            store.sign_up(email, password)
            click.echo("Check your inbox to verify, then log in")

        else:
            click.echo("You didn't enter a password!")
    except SyncError as e:
        raise _friendly(e)

@sync.command(name="logout", aliases=["signout"])
def firebase_logout():
    """Logs out of firebase locally"""
    FirebaseStore().sign_out()
    click.echo("Logged out on this device")

@sync.command(name="push")
@click.option("--confirm", is_flag=True, default=False, help="Add to confirm. Will do nothing without this.")
def firebase_push(confirm):
    """Pushes the sources.json file to the db
    
    IMPORTANT: will overwrite the database. Be sure you want to do this!"""
    if confirm:
        store = get_store()
        sources_json_file = Sources().file_path
        with open(sources_json_file, encoding="utf-8") as file:
            sources_data = json.load(file)

        store.save(sources_data)
        click.echo("Saved to db!")
    else:
        click.echo("Not confirmed so no changes. Use --confirm to confirm")


@sync.command(name="pull")
@click.option("--confirm", is_flag=True, default=False, help="Add to confirm. Will do nothing without this.")
def firebase_pull(confirm):
    """Pulls the sources.json file from db and overwrites the local one"""
    if confirm:
        store = get_store()
        existing_data = store.load()
        assert isinstance(existing_data, dict)
        sources_json_file = Sources().file_path
        with open(sources_json_file, "w", encoding="utf-8") as file:
            json.dump(existing_data, file, indent=2, ensure_ascii=False)

        click.echo("Saved locally!")

    else:
        click.echo("Not confirmed so no changes. Use --confirm to confirm")

@sync.command(name="status", aliases=["whoami"])
def status_check():
    """Check if you are signed in"""
    store = FirebaseStore()
    if store.signed_in:
        click.echo(f"Signed in as {store.email}")
    else:
        click.echo(f"Not signed in. Use ankirec source sync login to sign in.")

@sync.command(name="db", aliases=["cloud", "check-cloud"])
def show_json():
    """Reads the db saved sources.json to compare to the local copy"""
    store = get_store()
    cloud_data = store.load()

    sources_json_file = Sources().file_path
    with open(sources_json_file, encoding="utf-8") as file:
        local_data = json.load(file)

    assert isinstance(cloud_data, dict)
    print(build_tree_dict(cloud_data.get("file_system", {}), Tree("Cloud Sources")))

    print("\nLocal copy matches synced copy!"
          if local_data == cloud_data
          else "Local and synced copies differ. Decide which to keep, then push or pull respectively.")