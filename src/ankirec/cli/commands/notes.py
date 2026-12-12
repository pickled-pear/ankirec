import click
import json

from ..alias_group import AliasedGroup
from ...base.config import Config
from ...base.context import verbose_mode
from ...base.helpers import success_message
from ...anki.anki import AnkiconnectActions, NotesJson


@click.group(cls=AliasedGroup)
def notes():
    """Manages saved notes"""


@notes.command(name="send")
@click.option("--verbose", is_flag=True, default=False, help="Verbose flag")
def sendnotes(verbose):
    """Sends the contents of notes.json to anki"""
    verbose_mode.set(verbose)
    ankiconfig = Config().load_section("anki")
    ankiactions = AnkiconnectActions(
        port=ankiconfig.get("ankiconnect_port", 8765),
        api_ver=ankiconfig.get("ankiconnect_api_ver", 6),
    )
    ankiactions.update_anki_open()
    result = ankiactions.send_notes_to_anki()
    if result.get("result", 0) == 200:
        success_message("Sent notes")


@notes.command(name="open", aliases=["o"])
def open_notes_json():
    """Opens the notes json file for inspection"""
    NotesJson().open_json_file()

@notes.command(name="ls", aliases=["list", "l"])
def list_notes():
    """Lists all notes in notes.json"""
    saved_notes = NotesJson().load()
    if not saved_notes:
        print("No notes found.")
        return
    print(json.dumps(saved_notes, indent=4, ensure_ascii=False))