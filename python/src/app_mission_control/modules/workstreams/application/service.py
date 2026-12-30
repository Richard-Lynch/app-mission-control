"""Implements the use cases (``ports/inbound.py``). Framework-free: its collaborators are ports.

Every query reads the latest snapshot of each source and the time, hands them to the pure join
(``domain/join.py``) and answers one view of the read model. A source that never reported joins as
empty and is answered with its ``freshness`` null (and rule R1); a stored snapshot that cannot be
read fails the query, so it is never answered as empty data.
"""

from datetime import datetime

from app_mission_control.modules.common.ports.outbound import (
    Clock,
)
from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotsUseCases,
    SnapshotUnreadableError,
)
from app_mission_control.modules.snapshots.ports.models import (
    GithubSnapshot,
    ItemRef,
    SessionsSnapshot,
    SourceName,
    SystemSnapshot,
)
from app_mission_control.modules.workstreams.domain.join import (
    ReadModel,
    join,
    source_freshness,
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
from app_mission_control.modules.workstreams.ports.inbound import (
    WorkstreamNotFoundError,
    WorkstreamsUseCases,
)

DEFAULT_STALE_AFTER_S = 15 * 60
DEFAULT_SYSTEM_STALE_AFTER_S = 5 * 60
_OTHER_SOURCE = "it holds another source's snapshot"


class WorkstreamsService(WorkstreamsUseCases):
    """Implements the module's use-case port (subclassed, so the type checker holds it to it)."""

    def __init__(
        self,
        snapshots: SnapshotsUseCases,
        clock: Clock,
        *,
        stale_after_s: int = DEFAULT_STALE_AFTER_S,
        github_stale_after_s: int | None = None,
        system_stale_after_s: int = DEFAULT_SYSTEM_STALE_AFTER_S,
    ) -> None:
        """``github_stale_after_s`` is the GitHub source's own limit; None: ``stale_after_s``."""
        self._snapshots = snapshots
        self._clock = clock
        self._stale_after_s = stale_after_s
        self._github_stale_after_s = (
            github_stale_after_s if github_stale_after_s is not None else stale_after_s
        )
        self._system_stale_after_s = system_stale_after_s

    async def freshness(self) -> Freshness:
        """How current each source is, at the clock's time; null for one that never reported.

        Returns:
            The ``freshness`` every response carries.
        """
        now = self._clock.now()
        return self._freshness(
            await self._github(), await self._sessions(), await self._system(), now
        )

    async def overview(self) -> OverviewResponse:
        """A1: counts, the attention list, a card per workstream, and what is in none.

        Returns:
            The overview, beside the freshness.
        """
        model = await self._read()
        return OverviewResponse(
            freshness=model.freshness,
            counts=model.counts,
            attention=list(model.attention),
            workstreams=list(model.cards),
            unattached=list(model.unattached),
        )

    async def get(self, ref: ItemRef) -> WorkstreamResponse:
        """A2: one workstream, by its epic's ref.

        Returns:
            Its card, tree, pull requests, sessions, milestones and attention items.

        Raises:
            WorkstreamNotFoundError: ``ref`` is not a workstream; it carries the freshness, which
                says whether the GitHub data it was looked for in can be trusted.
        """
        model = await self._read()  # an unreadable store is an error here too, not a 404
        card = next((card for card in model.cards if card.id == ref), None)
        if card is None:
            raise WorkstreamNotFoundError(ref, model.freshness)
        return WorkstreamResponse(
            freshness=model.freshness,
            workstream=card,
            tree=model.trees[ref],
            pulls=[pull for pull in model.pulls if pull.workstream == ref],
            sessions=[session for session in model.sessions if session.workstream == ref],
            milestones=[m for m in model.milestones if ref in m.workstreams],
            attention=[item for item in model.attention if item.workstream == ref],
        )

    async def sessions(self) -> SessionsResponse:
        """A3: every session, as a forest by lineage, and how many more are set aside (D16).

        Returns:
            The teams and the count of sessions in the tool's state ``unknown``, beside the
            freshness.
        """
        model = await self._read()
        return SessionsResponse(
            freshness=model.freshness, teams=list(model.teams), state_unknown=model.state_unknown
        )

    async def milestones(self) -> MilestonesResponse:
        """A4: every milestone, with the workstreams that have an issue in it.

        Returns:
            The milestones, beside the freshness.
        """
        model = await self._read()
        return MilestonesResponse(freshness=model.freshness, milestones=list(model.milestones))

    async def pulls(self) -> PullsResponse:
        """A5: every pull request, placed in its workstream.

        Returns:
            The pull requests, beside the freshness.
        """
        model = await self._read()
        return PullsResponse(freshness=model.freshness, pulls=list(model.pulls))

    async def system(self) -> SystemResponse:
        """A6: the Mac's resources, split between the live sessions and the rest (D21).

        Returns:
            The system view, beside the freshness; null when the source never reported.
        """
        model = await self._read()
        return SystemResponse(freshness=model.freshness, system=model.system)

    async def _read(self) -> ReadModel:
        """The read model of the latest snapshots, at the clock's time."""
        now = self._clock.now()
        github = await self._github()
        sessions = await self._sessions()
        system = await self._system()
        return join(
            github.data if github is not None else None,
            sessions.data if sessions is not None else None,
            self._freshness(github, sessions, system, now),
            now,
            system.data if system is not None else None,
        )

    def _freshness(
        self,
        github: GithubSnapshot | None,
        sessions: SessionsSnapshot | None,
        system: SystemSnapshot | None,
        now: datetime,
    ) -> Freshness:
        # Each source against its own limit (rule R1): they are collected on different intervals.
        return Freshness(
            github=None
            if github is None
            else source_freshness(github, now, self._github_stale_after_s),
            sessions=None
            if sessions is None
            else source_freshness(sessions, now, self._stale_after_s),
            system=None
            if system is None
            else source_freshness(system, now, self._system_stale_after_s),
        )

    async def _github(self) -> GithubSnapshot | None:
        source: SourceName = "github"
        stored = await self._snapshots.latest(source)
        if stored is None:
            return None
        if not isinstance(stored.snapshot, GithubSnapshot):
            raise SnapshotUnreadableError(source, _OTHER_SOURCE)
        return stored.snapshot

    async def _sessions(self) -> SessionsSnapshot | None:
        source: SourceName = "sessions"
        stored = await self._snapshots.latest(source)
        if stored is None:
            return None
        if not isinstance(stored.snapshot, SessionsSnapshot):
            raise SnapshotUnreadableError(source, _OTHER_SOURCE)
        return stored.snapshot

    async def _system(self) -> SystemSnapshot | None:
        source: SourceName = "system"
        stored = await self._snapshots.latest(source)
        if stored is None:
            return None
        if not isinstance(stored.snapshot, SystemSnapshot):
            raise SnapshotUnreadableError(source, _OTHER_SOURCE)
        return stored.snapshot
