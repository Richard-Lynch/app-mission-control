"""Implements the use cases (``ports/inbound.py``). Framework-free: its collaborators are ports.

This is the contract's scaffolding (stream S1): every query answers a valid response with real
``freshness`` and an empty payload. The join, the attention rules and the trees are the read-model
stream's (S4), which fills each method in here against ``contract/examples/``.
"""

from datetime import datetime

from app_mission_control.modules.common.ports.outbound import (
    Clock,
)
from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotsUseCases,
)
from app_mission_control.modules.snapshots.ports.models import (
    ItemRef,
    StoredSnapshot,
)
from app_mission_control.modules.workstreams.domain.models import (
    Counts,
    Freshness,
    MilestonesResponse,
    OverviewResponse,
    PullsResponse,
    SessionsResponse,
    SourceFreshness,
    WorkstreamResponse,
)
from app_mission_control.modules.workstreams.ports.inbound import (
    WorkstreamNotFoundError,
    WorkstreamsUseCases,
)

DEFAULT_STALE_AFTER_S = 15 * 60


class WorkstreamsService(WorkstreamsUseCases):
    """Implements the module's use-case port (subclassed, so the type checker holds it to it)."""

    def __init__(
        self,
        snapshots: SnapshotsUseCases,
        clock: Clock,
        *,
        stale_after_s: int = DEFAULT_STALE_AFTER_S,
    ) -> None:
        self._snapshots = snapshots
        self._clock = clock
        self._stale_after_s = stale_after_s

    async def freshness(self) -> Freshness:
        """How current each source is, at the clock's time; null for one that never reported.

        Returns:
            The ``freshness`` every response carries.
        """
        now = self._clock.now()
        return Freshness(
            github=self._freshness(await self._snapshots.latest("github"), now),
            sessions=self._freshness(await self._snapshots.latest("sessions"), now),
        )

    def _freshness(self, stored: StoredSnapshot | None, now: datetime) -> SourceFreshness | None:
        if stored is None:
            return None
        snapshot = stored.snapshot
        age_s = max(0, int((now - snapshot.collected_at).total_seconds()))
        return SourceFreshness(
            collected_at=snapshot.collected_at,
            age_s=age_s,
            stale=age_s > self._stale_after_s,
            complete=snapshot.complete,
            errors=snapshot.errors,
        )

    async def overview(self) -> OverviewResponse:
        """A1, empty until the read-model stream joins the snapshots.

        Returns:
            Zero counts and empty lists, beside the real freshness.
        """
        return OverviewResponse(
            freshness=await self.freshness(),
            counts=Counts(
                workstreams=0,
                open_issues=0,
                open_pulls=0,
                live_sessions=0,
                attention_act=0,
                attention_watch=0,
            ),
            attention=[],
            workstreams=[],
            unattached=[],
        )

    async def get(self, ref: ItemRef) -> WorkstreamResponse:
        """A2: no workstream exists until the read-model stream joins the snapshots.

        Raises:
            WorkstreamNotFoundError: Always, for now: ``ref`` is not a workstream.
        """
        await self.freshness()  # an unreadable store is an error here too, not a 404
        raise WorkstreamNotFoundError(ref)

    async def sessions(self) -> SessionsResponse:
        """A3, empty until the read-model stream joins the snapshots.

        Returns:
            No teams, beside the real freshness.
        """
        return SessionsResponse(freshness=await self.freshness(), teams=[])

    async def milestones(self) -> MilestonesResponse:
        """A4, empty until the read-model stream joins the snapshots.

        Returns:
            No milestones, beside the real freshness.
        """
        return MilestonesResponse(freshness=await self.freshness(), milestones=[])

    async def pulls(self) -> PullsResponse:
        """A5, empty until the read-model stream joins the snapshots.

        Returns:
            No pulls, beside the real freshness.
        """
        return PullsResponse(freshness=await self.freshness(), pulls=[])
