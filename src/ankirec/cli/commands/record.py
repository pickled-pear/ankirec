import click

from ...base.listeners import ListenerManager, RecordListener, AbortRecordListener
from ...base.context import verbose_mode


@click.command(name="record")
@click.option("--verbose", is_flag=True, default=True, help="Verbose flag")
def record(verbose):
    """Starts listening to record screen"""
    listener_manager = ListenerManager()
    verbose_mode.set(verbose)

    listener_manager.add_listener(RecordListener())
    listener_manager.add_listener(AbortRecordListener())

    listener_manager.keep_alive()