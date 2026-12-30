"""REST interface: ``main.py`` serves these routes under ``/api/workstreams`` (design section 5).

Each route shares its function name with an MCP tool (``tests/test_app.py`` checks the pairing).
"""

from collections.abc import Awaitable
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path
from fastapi.responses import JSONResponse

from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotUnreadableError,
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

_NAME = r"^[A-Za-z0-9_.-]+$"
_UNREADABLE: dict[int | str, dict[str, object]] = {
    HTTPStatus.SERVICE_UNAVAILABLE.value: {
        "description": "A stored snapshot is corrupt or of another schema."
    }
}
_NOT_FOUND: dict[int | str, dict[str, object]] = {
    HTTPStatus.NOT_FOUND.value: {
        "description": (
            "It is not a workstream in the latest GitHub snapshot; `freshness` says whether that "
            "snapshot is there, current and complete."
        ),
        "model": NotFoundResponse,
    }
}


async def _answer[T](query: Awaitable[T]) -> T:
    """A query's response, or its failure as the status that says what it is.

    Returns:
        What the use case answered.

    Raises:
        HTTPException: 503 for an unreadable snapshot, which is never answered as empty data.
    """
    try:
        return await query
    except SnapshotUnreadableError as error:
        raise HTTPException(HTTPStatus.SERVICE_UNAVAILABLE, detail=str(error)) from error


def build_router(use_cases: WorkstreamsUseCases) -> APIRouter:
    """Create the routes, delegating every call to ``use_cases``."""
    router = APIRouter(responses=_UNREADABLE)

    @router.get("/overview")
    async def overview() -> OverviewResponse:
        """Counts, the attention list, a card per workstream, and what is in none."""
        return await _answer(use_cases.overview())

    @router.get(
        "/items/{owner}/{repo}/{number}",
        response_model=WorkstreamResponse,
        responses=_NOT_FOUND,
    )
    async def get(
        owner: Annotated[str, Path(pattern=_NAME)],
        repo: Annotated[str, Path(pattern=_NAME)],
        number: Annotated[int, Path(ge=1)],
    ) -> WorkstreamResponse | JSONResponse:
        """One workstream: its card, issue tree, pull requests, sessions and milestones.

        A 404 carries `freshness` beside `detail`, as every answer does: "not a workstream" is
        read from the GitHub snapshot, and is only as good as that snapshot.
        """
        try:
            return await _answer(use_cases.get(f"{owner}/{repo}#{number}"))
        except WorkstreamNotFoundError as error:
            body = NotFoundResponse(freshness=error.freshness, detail=str(error))
            return JSONResponse(body.model_dump(mode="json"), HTTPStatus.NOT_FOUND)

    @router.get("/sessions")
    async def sessions() -> SessionsResponse:
        """Every session, as a forest by crew lineage, and how many more are in no known state."""
        return await _answer(use_cases.sessions())

    @router.get("/milestones")
    async def milestones() -> MilestonesResponse:
        """Every milestone, with the workstreams that have an issue in it."""
        return await _answer(use_cases.milestones())

    @router.get("/pulls")
    async def pulls() -> PullsResponse:
        """Every pull request, placed in its workstream."""
        return await _answer(use_cases.pulls())

    @router.get("/system")
    async def system() -> SystemResponse:
        """The Mac's resources, split between the live sessions and the rest; null when off."""
        return await _answer(use_cases.system())

    return router
