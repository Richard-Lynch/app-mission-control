"""CLI interface: the app's command line mounts it as ``<app> <module name> <command>`` (D18).

Each command shares its function name with a route and an MCP tool, and calls the use-case port.
"""

from typing import Annotated

import typer
from pydantic import ValidationError

from app_mission_control.module import run_command
from app_mission_control.modules.hello.domain.models import (
    DEFAULT_TEXT,
    EchoRequest,
)
from app_mission_control.modules.hello.ports.inbound import (
    HelloUseCases,
)


def build_cli(use_cases: HelloUseCases) -> typer.Typer:
    """Create the commands, delegating every call to ``use_cases``."""
    cli = typer.Typer(no_args_is_help=True)

    @cli.command()
    def echo(
        *,
        text: Annotated[str, typer.Option(help="What to echo back.")] = DEFAULT_TEXT,
    ) -> None:
        """Echo the text back, stamped with when it was received (JSON)."""
        try:
            request = EchoRequest(text=text)
        except ValidationError as error:
            raise typer.BadParameter(error.errors()[0]["msg"], param_hint="--text") from error
        typer.echo(run_command(use_cases.echo(request)).model_dump_json())

    return cli
