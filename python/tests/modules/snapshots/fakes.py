"""Test doubles for the module's ports."""

from app_mission_control.modules.snapshots.domain.models import (
    Snapshot,
    SnapshotList,
    SnapshotReceipt,
    SourceName,
    StoredSnapshot,
)
from app_mission_control.modules.snapshots.ports.outbound import (
    StoreUnreadableError,
)
from tests.conftest import NOW


class MemoryStore:
    """A ``SnapshotStore`` in memory; ``unreadable`` makes a source's snapshot corrupt."""

    def __init__(self) -> None:
        self.stored: dict[SourceName, StoredSnapshot] = {}
        self.unreadable: dict[SourceName, str] = {}

    async def save(self, stored: StoredSnapshot) -> None:
        self.stored[stored.snapshot.source] = stored

    async def load(self, source: SourceName) -> StoredSnapshot | None:
        if source in self.unreadable:
            raise StoreUnreadableError(self.unreadable[source])
        return self.stored.get(source)


class RecordingUseCases:
    """A use-case port double that records what an interface asked for."""

    def __init__(self) -> None:
        self.puts: list[tuple[SourceName, Snapshot]] = []
        self.listed = 0

    async def put(self, source: SourceName, snapshot: Snapshot) -> SnapshotReceipt:
        self.puts.append((source, snapshot))
        return SnapshotReceipt(source=source, received_at=NOW, counts={"recorded": 1})

    async def sources(self) -> SnapshotList:
        self.listed += 1
        return SnapshotList(sources=[])

    async def latest(self, source: SourceName) -> StoredSnapshot | None:
        del source
        return None
