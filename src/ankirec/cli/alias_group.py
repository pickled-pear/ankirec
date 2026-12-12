import click


class AliasedGroup(click.Group):
    """A click Group that supports command aliases.

    Aliases can be registered in three ways:

        cli.add_command(record, aliases=["start", "st"])

        @cli.command(name="list", aliases=["ls"])
        def list_cmd(): ...

        @cli.group(name="notes", aliases=["n"])
        def notes(): ...
    """

    # Subgroups created via @group.group() use this class too
    group_class = type

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._aliases: dict[str, str] = {}  # alias -> real command name

    # ------------------------------------------------------------------ #
    # Registration
    # ------------------------------------------------------------------ #

    def add_command(self, cmd, name=None, aliases=()):
        real_name = name or cmd.name

        if real_name in self._aliases:
            raise ValueError(
                f"Command name '{real_name}' clashes with an existing alias"
            )

        super().add_command(cmd, name)
        self._register_aliases(real_name, aliases)

    def _register_aliases(self, real_name, aliases):
        for alias in aliases:
            if alias in self.commands or alias in self._aliases:
                raise ValueError(
                    f"Alias '{alias}' clashes with an existing command or alias"
                )
            self._aliases[alias] = real_name

    def command(self, *args, aliases=(), **kwargs):
        """Like click.Group.command, but accepts an `aliases` argument."""
        decorator = super().command(*args, **kwargs)
        if not aliases:
            return decorator  # also keeps bare @group.command working

        def wrapper(f):
            cmd = decorator(f)  # click calls self.add_command(cmd) here
            self._register_aliases(cmd.name, aliases)
            return cmd

        return wrapper

    def group(self, *args, aliases=(), **kwargs):
        """Like click.Group.group, but accepts an `aliases` argument."""
        decorator = super().group(*args, **kwargs)
        if not aliases:
            return decorator  # also keeps bare @group.group working

        def wrapper(f):
            grp = decorator(f)
            self._register_aliases(grp.name, aliases)
            return grp

        return wrapper

    # ------------------------------------------------------------------ #
    # Lookup
    # ------------------------------------------------------------------ #

    def get_command(self, ctx, cmd_name):
        cmd_name = self._aliases.get(cmd_name, cmd_name)
        return super().get_command(ctx, cmd_name)

    def resolve_command(self, ctx, args):
        # Report the real command name (e.g. in errors and ctx.invoked_subcommand)
        _, cmd, args = super().resolve_command(ctx, args)
        return cmd.name, cmd, args

    # ------------------------------------------------------------------ #
    # Help output
    # ------------------------------------------------------------------ #

    def format_commands(self, ctx, formatter):
        """Show aliases alongside each command in --help."""
        rows = []
        for name in self.list_commands(ctx):
            cmd = self.get_command(ctx, name)
            if cmd is None or cmd.hidden:
                continue

            aliases = [a for a, target in self._aliases.items() if target == name]
            label = f"{name} ({', '.join(aliases)})" if aliases else name
            help_text = cmd.get_short_help_str(limit=formatter.width - 6 - len(label))
            rows.append((label, help_text))

        if rows:
            with formatter.section("Commands"):
                formatter.write_dl(rows)