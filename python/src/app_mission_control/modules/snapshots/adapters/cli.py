"""CLI interface: the app's command line mounts it as ``<app> snapshots <command>`` (D18)."""

import typer

from app_mission_control.module import run_command
from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotsUseCases,
)


def build_cli(use_cases: SnapshotsUseCases) -> typer.Typer:
    """Create the commands, delegating every call to ``use_cases``."""
    cli = typer.Typer(no_args_is_help=True)

    @cli.command(name="list")
    def sources() -> None:
        """Print each source's latest snapshot in this store, without its data (JSON)."""
        typer.echo(run_command(use_cases.sources()).model_dump_json())

    return cli
