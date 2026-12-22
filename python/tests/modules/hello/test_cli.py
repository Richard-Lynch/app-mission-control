"""CLI interface, through Typer's CliRunner, mounted as the app's command line mounts it."""

import json

import pytest
import typer
from typer.testing import CliRunner, Result

from app_mission_control.cli import (
    logs_to_stderr,
)
from app_mission_control.modules.hello.adapters.cli import (
    build_cli,
)
from app_mission_control.modules.hello.application.service import (
    HelloService,
)
from app_mission_control.modules.hello.domain.models import (
    EchoRequest,
)
from app_mission_control.modules.hello.ports.inbound import (
    HelloUseCases,
)
from tests.modules.hello.fakes import RecordingUseCases

STAMPED = "2026-01-02T03:04:05Z"


def invoke(use_cases: HelloUseCases, *args: str) -> Result:
    """``<app> <module> <args>``: the module's commands, mounted as ``cli.py`` mounts them."""
    app = typer.Typer()
    app.add_typer(
        build_cli(use_cases),
        name="hello",
        callback=logs_to_stderr,
    )
    return CliRunner().invoke(app, ["hello", *args])


@pytest.mark.parametrize(("args", "text"), [((), "hello"), (("--text", "Ada"), "Ada")])
def test_echo(service: HelloService, args: tuple[str, ...], text: str) -> None:
    result = invoke(service, "echo", *args)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"text": text, "received_at": STAMPED}  # | jq works
    assert "echoed" in result.stderr


@pytest.mark.parametrize("text", ["", "x" * 101])
def test_invalid_text_is_a_usage_error(service: HelloService, text: str) -> None:
    result = invoke(service, "echo", "--text", text)
    assert result.exit_code == 2
    assert "--text" in result.output


def test_commands_delegate_to_the_use_case_port() -> None:
    use_cases = RecordingUseCases()
    result = invoke(use_cases, "echo", "--text", "Ada")
    assert json.loads(result.stdout)["text"] == "recorded"
    assert use_cases.requests == [EchoRequest(text="Ada")]


def test_no_command_shows_the_modules_commands(service: HelloService) -> None:
    assert "echo" in invoke(service).output
