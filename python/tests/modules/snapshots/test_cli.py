"""CLI interface, through Typer's CliRunner, mounted as the app's command line mounts it."""

import json

import typer
from typer.testing import CliRunner, Result

from app_mission_control.cli import (
    logs_to_stderr,
)
from app_mission_control.modules.snapshots.adapters.cli import (
    build_cli,
)
from app_mission_control.modules.snapshots.application.service import (
    SnapshotsService,
)
from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotsUseCases,
)
from tests.modules.snapshots.fakes import RecordingUseCases


def invoke(use_cases: SnapshotsUseCases, *args: str) -> Result:
    """``<app> <module> <args>``: the module's commands, mounted as ``cli.py`` mounts them."""
    app = typer.Typer()
    app.add_typer(
        build_cli(use_cases),
        name="snapshots",
        callback=logs_to_stderr,
    )
    return CliRunner().invoke(app, ["snapshots", *args])


def test_list_prints_every_source(service: SnapshotsService) -> None:
    result = invoke(service, "list")
    assert result.exit_code == 0, result.output
    listed = json.loads(result.stdout)  # | jq works
    assert [(source["source"], source["state"]) for source in listed["sources"]] == [
        ("github", "absent"),
        ("sessions", "absent"),
        ("system", "absent"),
    ]


def test_commands_delegate_to_the_use_case_port() -> None:
    use_cases = RecordingUseCases()
    result = invoke(use_cases, "list")
    assert json.loads(result.stdout) == {"sources": []}
    assert use_cases.listed == 1


def test_no_command_shows_the_modules_commands(service: SnapshotsService) -> None:
    assert "list" in invoke(service).output
