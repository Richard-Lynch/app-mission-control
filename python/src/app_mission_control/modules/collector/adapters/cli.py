"""CLI interface: the app's command line mounts it as ``<app> collector <command>`` (D18).

It runs on the host, where the sources' tools are signed in: ``make collect`` (``project.mk``).
"""

import asyncio
import signal
from collections.abc import Coroutine, Sequence
from pathlib import Path
from typing import Annotated, NoReturn, Protocol

import structlog
import typer

from app_mission_control.module import run_command
from app_mission_control.modules.collector.adapters.egress import (
    EgressProxy,
    allowed,
)
from app_mission_control.modules.collector.application.service import (
    where_raised,
)
from app_mission_control.modules.collector.domain.models import (
    DEFAULT_SOURCES,
)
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


STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP)
"""The signals that cancel a run, beside the interrupt asyncio already turns into a cancel."""
STOPPED_EXIT = 128
"""A run a signal stopped exits with this plus the signal's number, as a shell reports it."""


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
                metavar="github|sessions|system",
                help="Collect only this source (repeatable; default: github and sessions). "
                "`system` runs in the local run's own service, which has its SSH key.",
            ),
        ] = None,
        watch: Annotated[
            bool,
            typer.Option(
                help="Repeat: each source every interval_s seconds of its own config section."
            ),
        ] = False,
        dry_run: Annotated[
            bool,
            typer.Option(
                "--dry-run",
                help="Collect and build each snapshot, send nothing, and print what each would "
                "hold in numbers: counts, queries, rate-limit cost and what is left, duration, "
                "size, and what was refused and why. For trying a wider config first.",
            ),
        ] = False,
    ) -> None:
        """Collect one snapshot per source and send each to the app; print what happened (JSON).

        Exits 1 when a source failed or the app refused a snapshot. With --watch each source
        repeats on its own interval (`interval_s` of its own config section), side by
        side: a cycle is one line naming its source, and a slow or failed one never delays the
        other. It keeps going whatever a cycle reports or raises, until interrupted. A source
        named twice is collected once. The report is all that goes to stdout: logs go to stderr.
        SIGTERM and SIGHUP cancel the run, watch or not, as an interrupt does: the host command
        under way is killed, and the exit code is 128 plus the signal's number. A second
        signal ends a stop that is still cleaning up.

        With --dry-run nothing is sent, to the app or anywhere else: the report says what each
        snapshot would hold, in numbers, what collecting it cost and what was refused, and
        names no item's text. It cannot be combined with --watch.
        """
        chosen = list(dict.fromkeys(source)) if source else None
        if dry_run and watch:
            typer.echo("--dry-run collects once: it cannot be combined with --watch", err=True)
            raise typer.Exit(2)
        try:
            if dry_run:
                trial = run_command(stoppable(use_cases.dry_run(config, chosen)))
                typer.echo(trial.model_dump_json())
                raise typer.Exit(0 if trial.ok else 1)
            if watch:
                run_command(stoppable(_watch(use_cases, sleep, config, chosen or DEFAULT_SOURCES)))
                return
            report = run_command(stoppable(use_cases.run(config, chosen)))
        except ConfigError as error:
            _usage(error)
        except StoppedError as stopped:
            typer.echo(str(stopped), err=True)
            raise typer.Exit(STOPPED_EXIT + stopped.signum) from stopped
        typer.echo(report.model_dump_json())
        raise typer.Exit(0 if report.ok else 1)

    _add_egress(cli)
    return cli


def _add_egress(cli: typer.Typer) -> None:
    """The `egress` command: no use case of the service, so it is added on its own."""

    @cli.command()
    def egress(
        *,
        allow: Annotated[
            list[str],
            typer.Option(help="A target a tunnel may be opened to, as host:port (repeatable)."),
        ],
        port: Annotated[int, typer.Option(help="The port to listen on.")] = 3128,
        host: Annotated[str, typer.Option(help="The address to listen on.")] = "0.0.0.0",  # ruff: ignore[hardcoded-bind-all-interfaces] its container's own interfaces: the Compose networks, no published port
    ) -> None:
        """Run a collector service's way out: a proxy that tunnels to --allow and nothing else.

        The local run's `egress` and `system-egress` services (design D20, D21). It answers
        CONNECT for a target on the list, by name and port exactly, and refuses everything
        else. It holds no credential.
        """
        try:
            targets = allowed(allow)
        except ValueError as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(2) from error
        try:
            run_command(stoppable(EgressProxy(targets).serve(host, port)))
        except StoppedError as stopped:
            typer.echo(str(stopped), err=True)
            raise typer.Exit(STOPPED_EXIT + stopped.signum) from stopped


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
    interval. An interrupt or a stop signal (``stoppable``) is no ``Exception`` and still ends
    the watch.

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
                where=where_raised(error),
                retry_in_s=interval_s,
            )
        else:
            typer.echo(report.model_dump_json())
        await sleep(interval_s)


class StoppedError(Exception):
    """The collector was told to stop by a signal, and its run was cancelled."""

    def __init__(self, signum: signal.Signals) -> None:
        super().__init__(f"stopped by {signum.name}")
        self.signum = signum


async def stoppable[T](use_case: Coroutine[object, object, T]) -> T:
    """Run ``use_case``, and cancel it when the collector is told to stop (``STOP_SIGNALS``).

    Left to itself either signal ends the process on the spot, and nothing is cleaned up: a host
    command, which runs in a process group of its own (``command.py``), would go on without the
    collector. Cancelled instead, the run ends as an interrupt ends it, each command killed on
    the way out (the kill is sent before anything is waited for).

    The first signal cancels this task, and the run cleans up. Any later one cancels every task
    of the loop: a watch's task group takes a second cancel of its own task and goes on waiting
    for its clocks, so it is the clocks, and what they wait for, that are cancelled. A clean-up
    that is still waiting (a command that was killed and cannot be reaped) ends there.

    Once a signal has stopped the run, both are ignored for what is left of the process: it is
    on its way out, and exits with the code of the signal that stopped it. Called on the main
    thread, as a command is: only there can a signal's handler be set.

    Raises:
        StoppedError: A stop signal cancelled the run. It names the first one received.
    """
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    received: list[signal.Signals] = []

    def stop(signum: signal.Signals) -> None:
        received.append(signum)
        for running in asyncio.all_tasks(loop) if received[1:] else (task,):
            if running is not None:
                running.cancel()

    def told(signum: int, _frame: object) -> None:
        # In the main thread, between two steps of the loop or while it waits: handed to the loop.
        loop.call_soon_threadsafe(stop, signal.Signals(signum))

    before = [signal.signal(signum, told) for signum in STOP_SIGNALS]
    try:
        return await use_case
    except asyncio.CancelledError:
        if received:
            raise StoppedError(received[0]) from None
        raise
    finally:
        for signum, handler in zip(STOP_SIGNALS, before, strict=True):
            restored = signal.SIG_DFL if handler is None else handler
            signal.signal(signum, signal.SIG_IGN if received else restored)


def _usage(error: ConfigError) -> NoReturn:
    """Say what is wrong with the config file and exit 2."""
    typer.echo(str(error), err=True)
    raise typer.Exit(2) from error
