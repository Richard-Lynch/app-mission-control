"""Command line: `app-mission-control --help`.

Typer, with Annotated options and keyword-only flags (D18). Each registered module's commands are
mounted under its name: `<app> <module> <command>`.

Seeded by template-core: yours.
"""

import sys
from collections.abc import Sequence
from typing import Annotated

import structlog
import typer
import uvicorn

from app_mission_control import __version__
from app_mission_control.module import Module
from app_mission_control.registry import build_modules

app = typer.Typer(no_args_is_help=True)


@app.callback()
def main() -> None:
    """One screen over workstreams, agent sessions and teams, issues, milestones and PRs."""


@app.command()
def version() -> None:
    """Print the version."""
    typer.echo(__version__)


@app.command()
def serve(
    *,
    host: Annotated[str, typer.Option(help="Interface to bind.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port to listen on.")] = 8000,
    reload: Annotated[bool, typer.Option(help="Restart on source changes.")] = False,
) -> None:
    """Run the HTTP server."""
    uvicorn.run(
        "app_mission_control.main:app",
        host=host,
        port=port,
        reload=reload,
        reload_dirs=["src"] if reload else None,
    )


def logs_to_stderr() -> None:
    """Module commands log to stderr, so stdout is their result alone (``<app> <m> <cmd> | jq``).

    A logged traceback is the plain one: the default renderer, where ``rich`` is installed, prints
    every frame's local variables, and those can hold a tool's output or what a config file names.
    """
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.StackInfoRenderer(),
            structlog.dev.set_exc_info,
            structlog.processors.TimeStamper(fmt="%Y-%m-%d %H:%M:%S", utc=False),
            structlog.dev.ConsoleRenderer(
                colors=sys.stderr.isatty(),  # none in a pipe or a log file
                exception_formatter=structlog.dev.plain_traceback,
            ),
        ],
        logger_factory=structlog.PrintLoggerFactory(sys.stderr),
    )


def mount(cli: typer.Typer, modules: Sequence[Module]) -> None:
    """Add each module's commands to ``cli`` as ``<module> <command>``, logging to stderr."""
    # From the registry, not a package scan like worker.py's: a module's commands call its service
    # through the inbound port, so they need the module wired, and build_modules() wires it. A
    # worker's task blueprint needs no wiring, so a scan is enough there.
    for module in modules:
        cli.add_typer(
            module.cli, name=module.name, help=module.description, callback=logs_to_stderr
        )


mount(app, build_modules())
