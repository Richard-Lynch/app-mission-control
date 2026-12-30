"""Driving port: the read API's queries (design section 5), one per endpoint and MCP tool."""

from typing import Protocol

from app_mission_control.modules.snapshots.ports.models import (
    ItemRef,
)
from app_mission_control.modules.workstreams.domain.models import (
    Freshness,
    MilestonesResponse,
    OverviewResponse,
    PullsResponse,
    SessionsResponse,
    SystemResponse,
    WorkstreamResponse,
)


class WorkstreamNotFoundError(Exception):
    """The ref is not a workstream: not an open issue with sub-issues and no parent (D5).

    That is read from the latest GitHub snapshot, so the error carries ``freshness``: with the
    source missing, stale or partial, "not a workstream" is only "not one the app holds".
    """

    def __init__(self, ref: ItemRef, freshness: Freshness) -> None:
        super().__init__(f"{ref} is not a workstream")
        self.ref = ref
        self.freshness = freshness


class WorkstreamsUseCases(Protocol):
    """What the outside world can ask of this module. Every query reads the latest snapshots.

    Each may raise the snapshots module's ``SnapshotUnreadableError`` when a stored snapshot is
    corrupt or of another schema: that is never answered as "no data".
    """

    async def overview(self) -> OverviewResponse:
        """A1: counts, the attention list, a card per workstream, and what is in none."""
        ...

    async def get(self, ref: ItemRef) -> WorkstreamResponse:
        """A2: one workstream, by its epic's ref.

        Raises:
            WorkstreamNotFoundError: ``ref`` is not a workstream; it carries the freshness.
        """
        ...

    async def sessions(self) -> SessionsResponse:
        """A3: every session, as a forest by lineage."""
        ...

    async def milestones(self) -> MilestonesResponse:
        """A4: every milestone, with the workstreams that have an issue in it."""
        ...

    async def pulls(self) -> PullsResponse:
        """A5: every pull request, placed in its workstream."""
        ...

    async def system(self) -> SystemResponse:
        """A6: the Mac's resources, split between the live sessions and the rest."""
        ...
