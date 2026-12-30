"""MCP interface: ``main.py`` mounts it under the module's name, so ``get`` is ``workstreams_get``.

The same queries as the REST routes, so an agent can ask what a person sees (design section 5).
"""

from collections.abc import Generator
from contextlib import contextmanager

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotUnreadableError,
)
from app_mission_control.modules.snapshots.ports.models import (
    ItemRef,
)
from app_mission_control.modules.workstreams.domain.models import (
    MilestonesResponse,
    NotFoundResponse,
    OverviewResponse,
    PullsResponse,
    SessionsResponse,
    SystemResponse,
    WorkstreamResponse,
)
from app_mission_control.modules.workstreams.ports.inbound import (
    WorkstreamNotFoundError,
    WorkstreamsUseCases,
)

# MCP tool annotations (the spec's camelCase keys): a read-only, repeatable, closed-world tool.
_READ_ONLY = {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}


@contextmanager
def _unreadable_is_told() -> Generator[None]:
    """Say that a stored snapshot cannot be read: any other error's text is kept from clients.

    Raises:
        ToolError: It cannot, in the words of the REST route's 503.
    """
    try:
        yield
    except SnapshotUnreadableError as error:
        raise ToolError(str(error)) from error


def build_mcp_server(use_cases: WorkstreamsUseCases) -> FastMCP:
    """Create the tools, delegating every call to ``use_cases``."""
    server = FastMCP(name="workstreams")

    @server.tool(annotations=_READ_ONLY)
    async def overview() -> OverviewResponse:
        """Counts, the attention list, a card per workstream, and what is in none."""
        with _unreadable_is_told():
            return await use_cases.overview()

    @server.tool(annotations=_READ_ONLY)
    async def get(ref: ItemRef) -> WorkstreamResponse:
        """One workstream by its id (its epic's ref, owner/name#number).

        What is not a workstream is an error whose text is the REST 404's JSON: `detail`, and
        `freshness`, which says whether the GitHub data it was looked for in is there, current
        and complete.

        Raises:
            ToolError: `ref` is not a workstream in the latest GitHub snapshot.
        """
        try:
            with _unreadable_is_told():
                return await use_cases.get(ref)
        except WorkstreamNotFoundError as error:
            body = NotFoundResponse(freshness=error.freshness, detail=str(error))
            raise ToolError(body.model_dump_json()) from error

    @server.tool(annotations=_READ_ONLY)
    async def sessions() -> SessionsResponse:
        """Every session, as a forest by crew lineage.

        `state_unknown` is how many more the sessions tool lists in a state it does not know:
        each may be live, and none is in `teams`. Null when that is not known.
        """
        with _unreadable_is_told():
            return await use_cases.sessions()

    @server.tool(annotations=_READ_ONLY)
    async def milestones() -> MilestonesResponse:
        """Every milestone, with the workstreams that have an issue in it."""
        with _unreadable_is_told():
            return await use_cases.milestones()

    @server.tool(annotations=_READ_ONLY)
    async def pulls() -> PullsResponse:
        """Every pull request, placed in its workstream."""
        with _unreadable_is_told():
            return await use_cases.pulls()

    @server.tool(annotations=_READ_ONLY)
    async def system() -> SystemResponse:
        """The Mac's CPU, memory, swap, load and disk, split between live sessions and the rest.

        Every `cpu_percent` is a share of the whole Mac. `system` is null when the Mac is not
        set up to report this; `freshness.system` says how old it is.
        """
        with _unreadable_is_told():
            return await use_cases.system()

    return server
