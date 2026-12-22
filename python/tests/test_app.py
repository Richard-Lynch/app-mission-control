"""Composition root: settings, CORS, observability, and every registered module served.

Seeded by template-core: yours.
"""

import json

import pytest
import structlog
import typer
from dirty_equals import IsDatetime
from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from fastmcp import FastMCP

from app_mission_control import __version__, observability
from app_mission_control.main import API_PREFIX, SERVICE, app, create_app
from app_mission_control.module import Module
from app_mission_control.registry import build_modules
from app_mission_control.settings import Settings

ORIGIN = "http://localhost:5173"
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


def a_module(name: str) -> Module:
    """A module serving nothing, for the composition root's own checks."""
    return Module(
        name=name,
        description="d",
        router=APIRouter(),
        mcp=FastMCP(name="m"),
        cli=typer.Typer(),
    )


def rpc(client: TestClient, method: str, params: dict[str, object] | None = None) -> object:
    """One JSON-RPC call to /mcp; the ``result`` of the reply."""
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    reply = client.post("/mcp", json=body, headers=MCP_HEADERS, follow_redirects=False)
    assert reply.status_code == 200
    return reply.json()["result"]


def test_settings_read_the_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_MISSION_CONTROL_CORS_ORIGINS", f'["{ORIGIN}"]')
    monkeypatch.setenv("CORS_ORIGINS", '["https://unprefixed.example"]')
    assert Settings().cors_origins == (ORIGIN,)


def test_module_level_app_is_wired() -> None:
    assert isinstance(app, FastAPI)
    assert (app.title, app.version) == (SERVICE, __version__)


def test_healthz(client: TestClient) -> None:
    r = client.get("/healthz")
    assert (r.status_code, r.json()) == (200, {"status": "ok"})


def test_no_cors_headers_by_default(client: TestClient) -> None:
    r = client.get("/healthz", headers={"Origin": ORIGIN})
    assert "access-control-allow-origin" not in r.headers


def test_cors_enabled_only_for_configured_origins() -> None:
    client = TestClient(create_app(Settings(cors_origins=(ORIGIN,))))
    assert (
        client.get("/healthz", headers={"Origin": ORIGIN}).headers["access-control-allow-origin"]
        == ORIGIN
    )
    other = client.get("/healthz", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in other.headers


def test_create_app_reads_settings_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_MISSION_CONTROL_CORS_ORIGINS", f'["{ORIGIN}"]')
    r = TestClient(create_app()).get("/healthz", headers={"Origin": ORIGIN})
    assert r.headers["access-control-allow-origin"] == ORIGIN


def test_observability_renders_json_lines(capsys: pytest.CaptureFixture[str]) -> None:
    observability.configure(service="test", level="DEBUG", json=True)
    structlog.get_logger().info("checked", answer=42)
    line = json.loads(capsys.readouterr().out)
    assert line == {
        "event": "checked",
        "answer": 42,
        "level": "info",
        "timestamp": IsDatetime(iso_string=True),
    }


def test_observability_filters_below_the_level(capsys: pytest.CaptureFixture[str]) -> None:
    observability.configure(service="test", level="WARNING", json=False)
    structlog.get_logger().info("hidden")
    structlog.get_logger().warning("shown")
    out = capsys.readouterr().out
    assert "shown" in out
    assert "hidden" not in out


def test_mcp_endpoint_answers_initialize(client: TestClient) -> None:
    result = rpc(
        client,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "0"},
        },
    )
    assert isinstance(result, dict)
    info = result["serverInfo"]
    assert (info["name"], info["version"]) == (SERVICE, __version__)
    for module in build_modules():
        if module.mcp is None:  # a command-only module
            continue
        assert f"- {module.name}_*: {module.description}" in result["instructions"]


def test_mcp_endpoint_does_not_shadow_other_routes(client: TestClient) -> None:
    assert client.get("/mcp/nope").json() == {"detail": "Not Found"}


def test_each_module_route_is_paired_with_its_mcp_tool(client: TestClient) -> None:
    """Each module route ``x`` (by function name) is paired with the tool ``<module>_x``."""
    tools = rpc(client, "tools/list")
    assert isinstance(tools, dict)
    routes = {
        f"{module.name}_{route.name}"
        for module in build_modules()
        if module.router is not None  # a command-only module has neither routes nor tools
        for route in module.router.routes
        if isinstance(route, APIRoute)
    }
    assert {tool["name"] for tool in tools["tools"]} == routes


def test_modules_are_served_under_their_own_prefix(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    for module in build_modules():
        if module.router is None:  # a command-only module
            continue
        assert any(path.startswith(f"{API_PREFIX}/{module.name}/") for path in paths), module.name


def test_every_module_is_wired_in() -> None:
    """The composition root serves whatever modules it is given (none, or one with no tools)."""
    served = create_app(Settings(), modules=(a_module("notes"),))
    with TestClient(served) as client:
        assert client.get("/healthz").status_code == 200


def test_a_command_only_module_is_served_by_the_cli_alone() -> None:
    """A ``make module KIND=cli`` module has only commands: the app serves it nothing else."""
    ops = Module(name="ops", description="Ops commands.", cli=typer.Typer())
    with TestClient(create_app(Settings(), modules=(ops,))) as client:
        assert client.get("/healthz").status_code == 200
        paths = client.get("/openapi.json").json()["paths"]
        assert not [path for path in paths if path.startswith(f"{API_PREFIX}/")]
        assert rpc(client, "tools/list") == {"tools": []}


def test_module_names_must_be_unique() -> None:
    module = a_module("notes")
    with pytest.raises(ValueError, match="unique"):
        create_app(Settings(), modules=(module, module))


@pytest.mark.parametrize("name", ["", "Notes", "two words", "kebab-case", "_private", "x__y"])
def test_module_names_must_be_snake_case(name: str) -> None:
    with pytest.raises(ValueError, match="snake_case"):
        a_module(name)


def test_unknown_route_is_a_json_404(client: TestClient) -> None:
    r = client.get("/api/nope")
    assert (r.status_code, r.json()) == (404, {"detail": "Not Found"})
