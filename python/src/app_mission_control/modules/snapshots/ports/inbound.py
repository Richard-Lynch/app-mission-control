"""Driving port: the use cases the interfaces, and the modules that read snapshots, call."""

from typing import Protocol

from app_mission_control.modules.snapshots.domain.models import (
    Snapshot,
    SnapshotList,
    SnapshotReceipt,
    SourceName,
    StoredSnapshot,
)


class SnapshotSourceMismatchError(Exception):
    """A snapshot was sent to another source's address: nothing is stored."""


class SnapshotOverLimitError(Exception):
    """A snapshot goes past a limit ingest holds (``domain/limits.py``): nothing is stored."""


class SnapshotUnreadableError(Exception):
    """What the store holds for a source is corrupt or of another schema: it is not "absent"."""

    def __init__(self, source: SourceName, detail: str) -> None:
        super().__init__(f"the stored {source} snapshot is unreadable: {detail}")
        self.source: SourceName = source
        self.detail = detail


class SnapshotsUseCases(Protocol):
    """What the outside world can ask of this module."""

    async def put(self, source: SourceName, snapshot: Snapshot) -> SnapshotReceipt:
        """Store ``snapshot`` whole as the latest of ``source``, replacing the previous one (D2).

        Raises:
            SnapshotSourceMismatchError: The snapshot names another source; nothing is stored.
            SnapshotOverLimitError: A ref's number is too long, a parent chain too deep, a PR
                has no ``head_repo`` key, or a system snapshot names a session twice; nothing
                is stored.
        """
        ...

    async def sources(self) -> SnapshotList:
        """Every source's latest snapshot without its data; one that never reported is absent."""
        ...

    async def latest(self, source: SourceName) -> StoredSnapshot | None:
        """The latest snapshot of ``source``, or None when it never reported.

        Raises:
            SnapshotUnreadableError: What the store holds is corrupt or of another schema.
        """
        ...
