"""CLI interface: the app's command line mounts it as ``<app> collector <command>`` (D18).

It runs on the host, where the sources' tools are signed in: ``make collect`` (``project.mk``).
"""

import asyncio
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, NoReturn, Protocol

import structlog
import typer

from app_mission_control.module import run_command
from app_mission_control.modules.collector.ports.inbound import (
    CollectorUseCases,
)
from app_mission_control.modules.collector.ports.outbound import (
    ConfigError,
)
from app_mission_control.modules.snapshots.ports.models import (
    SOURCES,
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


class Sleep(Protocol):
    """How a watch waits between two cycles: ``asyncio.sleep``, or a test's own."""

    async def __call__(self, seconds: float, /) -> None:
        """Wait ``seconds``."""


def build_cli(use_cases: CollectorUseCases, sleep: Sleep = asyncio.sleep) -> typer.Typer:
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
            bool,
            typer.Option(
                help="Repeat: each source every interval_s seconds of its own config section."
            ),
        ] = False,
    ) -> None:
        """Collect one snapshot per source and send each to the app; print what happened (JSON).

        Exits 1 when a source failed or the app refused a snapshot. With --watch each source
        repeats on its own interval (`[github] interval_s`, `[sessions] interval_s`), side by
        side: a cycle is one line naming its source, and a slow or failed one never delays the
        other. It keeps going whatever a cycle reports or raises, until interrupted. A source
        named twice is collected once. The report is all that goes to stdout: logs go to stderr.
        """
        chosen = list(dict.fromkeys(source)) if source else None
        try:
            if watch:
                run_command(_watch(use_cases, sleep, config, chosen or SOURCES))
                return
            report = run_command(use_cases.run(config, chosen))
        except ConfigError as error:
            _usage(error)
        typer.echo(report.model_dump_json())
        raise typer.Exit(0 if report.ok else 1)

    return cli


async def _watch(
    use_cases: CollectorUseCases,
    sleep: Sleep,
    config: Path | None,
    sources: Sequence[SourceName],
) -> None:
    """Every chosen source on a clock of its own, so a slow one never delays another.

    Raises:
        ConfigError: The config file is missing or invalid at the start: nothing is watched.
    """
    settings = await use_cases.config(config)
    async with asyncio.TaskGroup() as clocks:
        for source in sources:
            clocks.create_task(
                _watch_source(use_cases, sleep, config, source, settings.interval_s(source))
            )


async def _watch_source(
    use_cases: CollectorUseCases,
    sleep: Sleep,
    config: Path | None,
    source: SourceName,
    interval_s: int,
) -> None:
    """One source's clock: collect, report on a line, wait its interval, until interrupted.

    Nothing a cycle raises ends the clock, or the other source's: the task group that holds them
    would cancel every clock for one error. It is logged, and the source tries again after its
    interval. An interrupt is no ``Exception`` and still ends the watch.

    The log names the exception's type and where it was raised, and nothing else: its message
    and a traceback's local variables can hold what a tool printed or the config file names.
    """
    while True:
        try:
            report = await use_cases.run(config, [source])
        except ConfigError as error:  # the file broke under the watch: say so and keep going
            typer.echo(str(error), err=True)
        except Exception as error:  # ruff: ignore[catch-exception-or-base-exception] whatever it is, the watch goes on: logged, retried
            # A logger per call: a cached one would ignore later configuration (logs_to_stderr).
            structlog.get_logger(__name__).error(
                "watch_cycle_raised",
                source=source,
                error=type(error).__qualname__,
                where=_where(error),
                retry_in_s=interval_s,
            )
        else:
            typer.echo(report.model_dump_json())
        await sleep(interval_s)


def _where(error: BaseException) -> str:
    """Where ``error`` was raised, ``file.py:line in function``: the file's name, not its path."""
    trace = error.__traceback__
    if trace is None:
        return "unknown"
    while trace.tb_next is not None:
        trace = trace.tb_next
    code = trace.tb_frame.f_code
    return f"{Path(code.co_filename).name}:{trace.tb_lineno} in {code.co_name}"


def _usage(error: ConfigError) -> NoReturn:
    """Say what is wrong with the config file and exit 2."""
    typer.echo(str(error), err=True)
    raise typer.Exit(2) from error
