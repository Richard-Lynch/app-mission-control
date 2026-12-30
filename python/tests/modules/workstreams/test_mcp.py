"""MCP interface, through a real in-memory FastMCP client and through the app's /mcp."""

import json
from collections.abc import AsyncIterator

import pytest
from fastapi.testclient import TestClient
from fastmcp import Client
from fastmcp.client.transports import FastMCPTransport
from fastmcp.exceptions import ToolError

from app_mission_control.modules.workstreams.adapters.mcp import (
    build_mcp_server,
)
from app_mission_control.modules.workstreams.application.service import (
    WorkstreamsService,
)
from tests.conftest import example
from tests.modules.workstreams.fakes import ExampleUseCases, FakeSnapshots

type McpClient = Client[FastMCPTransport]

TOOLS = {"overview", "get", "sessions", "milestones", "pulls", "system"}


@pytest.fixture
async def mcp(service: WorkstreamsService) -> AsyncIterator[McpClient]:
    async with Client(build_mcp_server(service)) as client:
        yield client


@pytest.fixture
async def example_mcp(examples: ExampleUseCases) -> AsyncIterator[McpClient]:
    async with Client(build_mcp_server(examples)) as client:
        yield client


@pytest.mark.anyio
async def test_exposes_exactly_the_contract_tools_read_only(mcp: McpClient) -> None:
    tools = {tool.name: tool for tool in await mcp.list_tools()}
    assert set(tools) == TOOLS
    for tool in tools.values():
        assert tool.description
        assert tool.output_schema is not None
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True


@pytest.mark.anyio
async def test_each_tool_answers_a_valid_empty_response(mcp: McpClient) -> None:
    never = {"github": None, "sessions": None, "system": None}
    for name, key in (("milestones", "milestones"), ("pulls", "pulls")):
        result = await mcp.call_tool(name, {})
        assert result.structured_content == {"freshness": never, key: []}
    sessions = await mcp.call_tool("sessions", {})
    assert sessions.structured_content == {"freshness": never, "teams": [], "state_unknown": None}
    overview = (await mcp.call_tool("overview", {})).structured_content
    assert overview is not None
    assert overview["workstreams"] == []


@pytest.mark.anyio
@pytest.mark.usefixtures("stocked")
@pytest.mark.parametrize(
    ("tool", "arguments", "name"),
    [
        ("overview", {}, "read-overview"),
        ("get", {"ref": "acme/rocket#1"}, "read-workstream"),
        ("sessions", {}, "read-sessions"),
        ("milestones", {}, "read-milestones"),
        ("pulls", {}, "read-pulls"),
        ("system", {}, "read-system"),
    ],
)
async def test_each_tool_answers_its_example_for_the_snapshot_examples(
    mcp: McpClient, tool: str, arguments: dict[str, object], name: str
) -> None:
    """The real service behind the real tools: what a person sees, an agent can ask."""
    result = await mcp.call_tool(tool, arguments)
    assert result.structured_content == example(name)


@pytest.mark.anyio
async def test_an_unreadable_snapshot_is_a_tool_error_never_empty_data(
    mcp: McpClient, snapshots: FakeSnapshots
) -> None:
    snapshots.unreadable = {"sessions"}
    for tool, arguments in (
        ("overview", {}),
        ("get", {"ref": "acme/rocket#1"}),
        ("sessions", {}),
        ("milestones", {}),
        ("pulls", {}),
        ("system", {}),
    ):
        with pytest.raises(ToolError, match="the stored sessions snapshot is unreadable"):
            await mcp.call_tool(tool, arguments)


@pytest.mark.usefixtures("stocked")
def test_the_app_names_the_tools_as_the_design_lists_them(client: TestClient) -> None:
    def rpc(method: str, params: dict[str, object]) -> dict[str, object]:
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        reply = client.post(
            "/mcp", json=body, headers={"Accept": "application/json, text/event-stream"}
        )
        result: dict[str, object] = reply.json()["result"]
        return result

    listed = rpc("tools/list", {})["tools"]
    assert isinstance(listed, list)
    assert sorted(tool["name"] for tool in listed) == [
        "workstreams_get",
        "workstreams_milestones",
        "workstreams_overview",
        "workstreams_pulls",
        "workstreams_sessions",
        "workstreams_system",
    ]
    called = rpc("tools/call", {"name": "workstreams_overview", "arguments": {}})
    assert called["structuredContent"] == example("read-overview")
    assert called["structuredContent"] == client.get("/api/workstreams/overview").json()


@pytest.mark.anyio
async def test_get_of_what_is_not_a_workstream_is_a_tool_error(mcp: McpClient) -> None:
    with pytest.raises(ToolError, match="acme/rocket#1 is not a workstream"):
        await mcp.call_tool("get", {"ref": "acme/rocket#1"})


@pytest.mark.anyio
async def test_the_tool_error_is_the_404s_document_with_its_freshness(
    mcp: McpClient, stocked: FakeSnapshots
) -> None:
    """An agent can tell "not a workstream" from "GitHub data is missing", as the REST 404 lets."""
    with pytest.raises(ToolError) as current:
        await mcp.call_tool("get", {"ref": "acme/rocket#999"})
    assert json.loads(str(current.value)) == {
        "detail": "acme/rocket#999 is not a workstream",
        "freshness": example("read-overview")["freshness"],
    }

    stocked.stored = {}
    with pytest.raises(ToolError) as never:
        await mcp.call_tool("get", {"ref": "acme/rocket#1"})
    assert json.loads(str(never.value)) == {
        "detail": "acme/rocket#1 is not a workstream",
        "freshness": {"github": None, "sessions": None, "system": None},
    }


@pytest.mark.anyio
@pytest.mark.usefixtures("stocked")
async def test_every_tool_names_each_sources_stale_limit(mcp: McpClient) -> None:
    for tool, arguments in (
        ("overview", {}),
        ("get", {"ref": "acme/rocket#1"}),
        ("sessions", {}),
        ("milestones", {}),
        ("pulls", {}),
        ("system", {}),
    ):
        answer = (await mcp.call_tool(tool, arguments)).structured_content
        assert answer is not None
        freshness = answer["freshness"]
        limits = {source: fresh["stale_after_s"] for source, fresh in freshness.items()}
        assert limits == {"github": 1800, "sessions": 900, "system": 300}


@pytest.mark.anyio
async def test_a_malformed_ref_is_a_tool_error(mcp: McpClient) -> None:
    with pytest.raises(ToolError, match="ref"):
        await mcp.call_tool("get", {"ref": "rocket"})


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "arguments", "name"),
    [
        ("overview", {}, "read-overview"),
        ("get", {"ref": "acme/rocket#1"}, "read-workstream"),
        ("sessions", {}, "read-sessions"),
        ("milestones", {}, "read-milestones"),
        ("pulls", {}, "read-pulls"),
        ("system", {}, "read-system"),
    ],
)
async def test_each_tool_serves_its_example_unchanged(
    example_mcp: McpClient, tool: str, arguments: dict[str, object], name: str
) -> None:
    result = await example_mcp.call_tool(tool, arguments)
    assert result.structured_content == example(name)


def test_the_app_serves_the_tools_over_mcp_in_agreement_with_rest(
    example_client: TestClient,
) -> None:
    call = example_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "workstreams_get", "arguments": {"ref": "acme/rocket#1"}},
        },
        headers={"Accept": "application/json, text/event-stream"},
    ).json()
    assert call["result"]["isError"] is False
    rest = example_client.get("/api/workstreams/items/acme/rocket/1").json()
    assert call["result"]["structuredContent"] == rest
