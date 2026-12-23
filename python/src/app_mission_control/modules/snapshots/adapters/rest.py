"""REST interface: ``main.py`` serves these routes under ``/api/snapshots`` (design section 4).

The request guard (``guard.py``) has already refused a body that is not JSON (415) or is over the
size cap (413) before a route runs; a body that fails the contract is a 422 that names what is
wrong and where, never the values sent (``validation.py``).
"""

from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Body, HTTPException

from app_mission_control.modules.snapshots.domain.models import (
    Snapshot,
    SnapshotList,
    SnapshotReceipt,
    SourceName,
)
from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotOverLimitError,
    SnapshotSourceMismatchError,
    SnapshotsUseCases,
)


def build_router(use_cases: SnapshotsUseCases) -> APIRouter:
    """Create the routes, delegating every call to ``use_cases``."""
    router = APIRouter()

    @router.get("")
    async def sources() -> SnapshotList:
        """Each source's latest snapshot, without its data; one that never reported is absent."""
        return await use_cases.sources()

    @router.put("/{source}")
    async def put(source: SourceName, snapshot: Annotated[Snapshot, Body()]) -> SnapshotReceipt:
        """Store a snapshot whole as the latest of its source, replacing the previous one."""
        try:
            return await use_cases.put(source, snapshot)
        except (SnapshotSourceMismatchError, SnapshotOverLimitError) as error:
            raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, detail=str(error)) from error

    return router
