"""Test doubles for the ports the module reads through, and for its own use-case port."""

from pydantic import TypeAdapter

from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotUnreadableError,
)
from app_mission_control.modules.snapshots.ports.models import (
    GithubSnapshot,
    ItemRef,
    SessionsSnapshot,
    Snapshot,
    SnapshotList,
    SnapshotReceipt,
    SourceName,
    StoredSnapshot,
    SystemSnapshot,
)
from app_mission_control.modules.workstreams.domain.models import (
    MilestonesResponse,
    OverviewResponse,
    PullsResponse,
    SessionsResponse,
    SystemResponse,
    WorkstreamResponse,
)
from app_mission_control.modules.workstreams.ports.inbound import (
    WorkstreamNotFoundError,
)
from tests.conftest import example

SNAPSHOT: TypeAdapter[GithubSnapshot | SessionsSnapshot | SystemSnapshot] = TypeAdapter(Snapshot)
RECEIVED = "2026-01-01T12:00:35Z"


def stored(name: str) -> StoredSnapshot:
    """A committed snapshot example, as the store holds it."""
    return StoredSnapshot.model_validate({"received_at": RECEIVED, "snapshot": example(name)})


class FakeSnapshots:
    """The snapshots module's use-case port over a dict; ``unreadable`` makes a source corrupt."""

    def __init__(self) -> None:
        self.stored: dict[SourceName, StoredSnapshot] = {}
        self.unreadable: set[SourceName] = set()

    async def put(self, source: SourceName, snapshot: Snapshot) -> SnapshotReceipt:
        raise NotImplementedError

    async def sources(self) -> SnapshotList:
        raise NotImplementedError

    async def latest(self, source: SourceName) -> StoredSnapshot | None:
        if source in self.unreadable:
            raise SnapshotUnreadableError(source, f"{source}.json is not JSON")
        return self.stored.get(source)


class ExampleUseCases:
    """The module's use-case port answering the committed examples: what an interface serves."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    async def overview(self) -> OverviewResponse:
        self.asked.append("overview")
        return OverviewResponse.model_validate(example("read-overview"))

    async def get(self, ref: ItemRef) -> WorkstreamResponse:
        self.asked.append(f"get {ref}")
        if ref != "acme/rocket#1":
            freshness = OverviewResponse.model_validate(example("read-overview")).freshness
            raise WorkstreamNotFoundError(ref, freshness)
        return WorkstreamResponse.model_validate(example("read-workstream"))

    async def sessions(self) -> SessionsResponse:
        self.asked.append("sessions")
        return SessionsResponse.model_validate(example("read-sessions"))

    async def milestones(self) -> MilestonesResponse:
        self.asked.append("milestones")
        return MilestonesResponse.model_validate(example("read-milestones"))

    async def pulls(self) -> PullsResponse:
        self.asked.append("pulls")
        return PullsResponse.model_validate(example("read-pulls"))

    async def system(self) -> SystemResponse:
        self.asked.append("system")
        return SystemResponse.model_validate(example("read-system"))
