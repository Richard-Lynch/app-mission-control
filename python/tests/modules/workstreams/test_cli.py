"""CLI interface, through Typer's CliRunner, mounted as the app's command line mounts it."""

import json

import pytest
import typer
from typer.testing import CliRunner, Result

from app_mission_control.cli import (
    logs_to_stderr,
)
from app_mission_control.modules.workstreams.adapters.cli import (
    build_cli,
)
from app_mission_control.modules.workstreams.application.service import (
    WorkstreamsService,
)
from app_mission_control.modules.workstreams.ports.inbound import (
    WorkstreamsUseCases,
)
from tests.conftest import example
from tests.modules.workstreams.fakes import ExampleUseCases, FakeSnapshots


def invoke(use_cases: WorkstreamsUseCases, *args: str) -> Result:
    """``<app> <module> <args>``: the module's commands, mounted as ``cli.py`` mounts them."""
    app = typer.Typer()
    app.add_typer(
        build_cli(use_cases),
        name="workstreams",
        callback=logs_to_stderr,
    )
    return CliRunner().invoke(app, ["workstreams", *args])


@pytest.mark.parametrize(
    ("args", "name"),
    [
        (("overview",), "read-overview"),
        (("get", "acme/rocket#1"), "read-workstream"),
        (("sessions",), "read-sessions"),
        (("milestones",), "read-milestones"),
        (("pulls",), "read-pulls"),
        (("system",), "read-system"),
    ],
)
def test_each_command_prints_its_response(
    examples: ExampleUseCases, args: tuple[str, ...], name: str
) -> None:
    result = invoke(examples, *args)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == example(name)  # | jq works


@pytest.mark.usefixtures("stocked")
@pytest.mark.parametrize(
    ("args", "name"),
    [
        (("overview",), "read-overview"),
        (("get", "acme/rocket#1"), "read-workstream"),
        (("sessions",), "read-sessions"),
        (("milestones",), "read-milestones"),
        (("pulls",), "read-pulls"),
        (("system",), "read-system"),
    ],
)
def test_each_command_prints_its_example_for_the_snapshot_examples(
    service: WorkstreamsService, args: tuple[str, ...], name: str
) -> None:
    result = invoke(service, *args)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == example(name)


def test_with_no_snapshot_a_command_prints_no_data_beside_null_freshness(
    service: WorkstreamsService,
) -> None:
    result = invoke(service, "pulls")
    assert json.loads(result.stdout) == {
        "freshness": {"github": None, "sessions": None, "system": None},
        "pulls": [],
    }


def test_what_is_not_a_workstream_exits_1_and_says_so(service: WorkstreamsService) -> None:
    result = invoke(service, "get", "acme/rocket#1")
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "acme/rocket#1 is not a workstream" in result.stderr
    # with the freshness, as the 404 has it: here no source has reported, which may be why
    assert 'freshness: {"github":null,"sessions":null,"system":null}' in result.stderr


def test_an_unreadable_snapshot_exits_1_and_says_so(
    service: WorkstreamsService, snapshots: FakeSnapshots
) -> None:
    snapshots.unreadable = {"github"}
    result = invoke(service, "overview")
    assert result.exit_code == 1
    assert "the stored github snapshot is unreadable" in result.stderr


def test_a_malformed_ref_is_a_usage_error(service: WorkstreamsService) -> None:
    result = invoke(service, "get", "rocket")
    assert result.exit_code == 2
    assert "REF" in result.output


def test_no_command_shows_the_modules_commands(service: WorkstreamsService) -> None:
    output = invoke(service).output
    for command in ("overview", "get", "sessions", "milestones", "pulls", "system"):
        assert command in output
