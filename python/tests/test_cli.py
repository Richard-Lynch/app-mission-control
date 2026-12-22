"""Command line, through Typer's CliRunner.

Seeded by template-core: yours.
"""

import pytest
import structlog
import typer
from fastapi import APIRouter
from fastmcp import FastMCP
from typer.testing import CliRunner

from app_mission_control import __version__
from app_mission_control.cli import app, mount
from app_mission_control.module import Module
from app_mission_control.registry import build_modules

runner = CliRunner()


def test_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert result.output.strip() == __version__


def test_no_arguments_shows_help() -> None:
    result = runner.invoke(app, [])
    assert "version" in result.output


def test_serve_runs_uvicorn_with_the_options(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr("uvicorn.run", lambda target, **kwargs: calls.append((target, kwargs)))
    result = runner.invoke(app, ["serve", "--port", "9000", "--reload"])
    assert result.exit_code == 0, result.output
    assert calls == [
        (
            "app_mission_control.main:app",
            {"host": "127.0.0.1", "port": 9000, "reload": True, "reload_dirs": ["src"]},
        )
    ]


def test_every_module_is_mounted_under_its_name() -> None:
    """`<app> <module> <command>`: each registered module's commands, from ``build_modules()``."""
    commands = typer.main.get_group(app).commands
    for module in build_modules():
        assert module.name in commands
        assert commands[module.name].help == module.description


def test_module_commands_log_to_stderr_and_print_only_their_result() -> None:
    """`<app> <module> <command> | jq` works: logs go to stderr, the result alone to stdout."""
    commands = typer.Typer()

    @commands.command()
    def emit() -> None:
        structlog.get_logger().info("emitted")
        typer.echo('{"ok": true}')

    cli = typer.Typer()
    probe = Module(
        name="probe",
        description="d",
        cli=commands,
        router=APIRouter(),
        mcp=FastMCP(name="m"),
    )
    mount(cli, [probe])
    result = runner.invoke(cli, ["probe", "emit"])
    assert result.exit_code == 0, result.output
    assert result.stdout == '{"ok": true}\n'
    assert "emitted" in result.stderr
