"""CLI interface: the app's command line mounts it as ``<app> workstreams <command>`` (D18).

Each command shares its name with a route and an MCP tool, and prints the same response as JSON.
"""

from collections.abc import Coroutine
from typing import Annotated

import typer
from pydantic import TypeAdapter, ValidationError

from app_mission_control.module import run_command
from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotUnreadableError,
)
from app_mission_control.modules.snapshots.ports.models import (
    ItemRef,
)
from app_mission_control.modules.workstreams.domain.models import (
    Response,
)
from app_mission_control.modules.workstreams.ports.inbound import (
    WorkstreamNotFoundError,
    WorkstreamsUseCases,
)

_REF: TypeAdapter[str] = TypeAdapter(ItemRef)


def build_cli(use_cases: WorkstreamsUseCases) -> typer.Typer:
    """Create the commands, delegating every call to ``use_cases``."""
    cli = typer.Typer(no_args_is_help=True)

    @cli.command()
    def overview() -> None:
        """Print counts, the attention list and a card per workstream (JSON)."""
        _print(use_cases.overview())

    @cli.command()
    def get(ref: Annotated[str, typer.Argument(help="The epic's ref: owner/name#number.")]) -> None:
        """Print one workstream (JSON)."""
        try:
            _REF.validate_python(ref)
        except ValidationError as error:
            raise typer.BadParameter(error.errors()[0]["msg"], param_hint="REF") from error
        _print(use_cases.get(ref))

    @cli.command()
    def sessions() -> None:
        """Print every session, as a forest by crew lineage, and `state_unknown` (JSON)."""
        _print(use_cases.sessions())

    @cli.command()
    def milestones() -> None:
        """Print every milestone (JSON)."""
        _print(use_cases.milestones())

    @cli.command()
    def pulls() -> None:
        """Print every pull request (JSON)."""
        _print(use_cases.pulls())

    @cli.command()
    def system() -> None:
        """Print the Mac's resources, split between the live sessions and the rest (JSON)."""
        _print(use_cases.system())

    return cli


def _print[T: Response](use_case: Coroutine[object, object, T]) -> None:
    """Run a query and print its response, or say why there is none and exit 1."""
    try:
        typer.echo(run_command(use_case).model_dump_json())
    except WorkstreamNotFoundError as error:
        # With the freshness, as the 404 has it: it says how far "not a workstream" can be trusted.
        typer.echo(str(error), err=True)
        typer.echo(f"freshness: {error.freshness.model_dump_json()}", err=True)
        raise typer.Exit(1) from error
    except SnapshotUnreadableError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
