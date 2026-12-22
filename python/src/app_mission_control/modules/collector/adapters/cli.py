"""CLI interface: the app's command line mounts it as ``<app> collector <command>`` (D18).

It runs on the host, where the sources' tools are signed in: ``make collect`` (``project.mk``).
"""

import time
from pathlib import Path
from typing import Annotated

import typer

from app_mission_control.module import run_command
from app_mission_control.modules.collector.ports.inbound import (
    CollectorUseCases,
)
from app_mission_control.modules.collector.ports.outbound import (
    ConfigError,
)
from app_mission_control.modules.snapshots.ports.models import (
    SourceName,
)

ConfigOption = Annotated[
    Path | None,
    typer.Option(
        "--config",
        help="The config file (default: APP_MISSION_CONTROL_COLLECTOR_CONFIG, else "
        "~/.config/app-mission-control/collector.toml).",
    ),
]


def build_cli(use_cases: CollectorUseCases) -> typer.Typer:
    """Create the commands, delegating every call to ``use_cases``."""
    cli = typer.Typer(no_args_is_help=True)

    @cli.command()
    def config(*, config: ConfigOption = None) -> None:
        """Check the config file and print it as the collector reads it (JSON)."""
        try:
            typer.echo(run_command(use_cases.config(config)).model_dump_json())
        except ConfigError as error:
            _usage(error)

    @cli.command()
    def run(
        *,
        config: ConfigOption = None,
        source: Annotated[
            list[SourceName] | None,
            typer.Option(
                metavar="github|sessions",
                help="Collect only this source (repeatable; default: every source).",
            ),
        ] = None,
        watch: Annotated[
            bool, typer.Option(help="Repeat, every interval_s seconds of the config.")
        ] = False,
    ) -> None:
        """Collect one snapshot per source and send each to the app; print what happened (JSON).

        Exits 1 when a source failed or the app refused a snapshot. With --watch it reports each
        cycle on its own line and keeps going whatever happens, until interrupted.
        """
        try:
            interval_s = run_command(use_cases.config(config)).interval_s
            while True:
                report = run_command(use_cases.run(config, source))
                typer.echo(report.model_dump_json())
                if not watch:
                    raise typer.Exit(0 if report.ok else 1)
                time.sleep(interval_s)
        except ConfigError as error:
            _usage(error)

    return cli


def _usage(error: ConfigError) -> None:
    """Say what is wrong with the config file and exit 2."""
    typer.echo(str(error), err=True)
    raise typer.Exit(2) from error
