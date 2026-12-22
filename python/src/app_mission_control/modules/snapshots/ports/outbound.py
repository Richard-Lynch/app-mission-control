"""Driven ports: what this module needs from the outside world, implemented in ``adapters/``."""

from typing import Protocol

from app_mission_control.modules.snapshots.domain.models import (
    SourceName,
    StoredSnapshot,
)


class StoreUnreadableError(Exception):
    """The store holds something for a source that is not a schema-1 snapshot (or cannot say)."""


class SnapshotStore(Protocol):
    """Keeps the latest snapshot of each source, whole (D2, D4)."""

    async def save(self, stored: StoredSnapshot) -> None:
        """Replace the snapshot of ``stored.snapshot.source``, atomically and durably."""
        ...

    async def load(self, source: SourceName) -> StoredSnapshot | None:
        """The stored snapshot of ``source``, or None when there is none.

        Raises:
            StoreUnreadableError: Something is stored but is corrupt or of another schema.
        """
        ...
