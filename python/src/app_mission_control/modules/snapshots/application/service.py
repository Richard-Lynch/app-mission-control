"""Implements the use cases (``ports/inbound.py``). Framework-free: its collaborators are ports."""

import asyncio
from datetime import datetime
from typing import Literal

import structlog

from app_mission_control.modules.common.ports.outbound import (
    Clock,
)
from app_mission_control.modules.snapshots.domain.limits import (
    limit_broken,
)
from app_mission_control.modules.snapshots.domain.models import (
    SOURCES,
    Snapshot,
    SnapshotList,
    SnapshotReceipt,
    SourceName,
    SourceStatus,
    StoredSnapshot,
)
from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotOverLimitError,
    SnapshotSourceMismatchError,
    SnapshotsUseCases,
    SnapshotUnreadableError,
)
from app_mission_control.modules.snapshots.ports.outbound import (
    SnapshotStore,
    StoreUnreadableError,
)


def counts(snapshot: Snapshot) -> dict[str, int]:
    """Items per list of the snapshot's data.

    Returns:
        The length of each list, by its name in ``data``. What is not a list (a sessions
        snapshot's ``state_unknown``, itself a count of what is in no list) is not in it.
    """
    data = snapshot.data
    values = ((name, getattr(data, name)) for name in type(data).model_fields)
    return {name: len(value) for name, value in values if isinstance(value, list)}


class SnapshotsService(SnapshotsUseCases):
    """Implements the module's use-case port (subclassed, so the type checker holds it to it)."""

    def __init__(self, store: SnapshotStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock
        # One lock per source: a put is stamped and saved under it, so puts to a source are
        # stored in the order they were stamped and the latest received is the one that stays.
        self._ordering: dict[SourceName, asyncio.Lock] = {
            source: asyncio.Lock() for source in SOURCES
        }

    def _now(self) -> datetime:
        return self._clock.now().replace(microsecond=0)

    async def put(self, source: SourceName, snapshot: Snapshot) -> SnapshotReceipt:
        """Store ``snapshot`` as the latest of ``source``, stamped with the clock's time.

        Returns:
            What was stored: when, and how many items.

        Raises:
            SnapshotSourceMismatchError: The snapshot names another source; nothing is stored.
            SnapshotOverLimitError: A ref's number is too long, a parent chain too deep, a PR
                has no ``head_repo`` key, or a sessions snapshot has no ``state_unknown`` count;
                nothing is stored.
        """
        if snapshot.source != source:
            msg = f"the snapshot's source is {snapshot.source!r}, sent to {source!r}"
            raise SnapshotSourceMismatchError(msg)
        broken = limit_broken(snapshot)
        if broken is not None:
            raise SnapshotOverLimitError(broken)
        async with self._ordering[source]:
            stored = StoredSnapshot(received_at=self._now(), snapshot=snapshot)
            await self._store.save(stored)
        receipt = SnapshotReceipt(
            source=source, received_at=stored.received_at, counts=counts(snapshot)
        )
        # A logger per call: cached loggers would ignore later configuration (tests' capture_logs).
        structlog.get_logger(__name__).info(
            "snapshot_stored", source=source, complete=snapshot.complete, counts=receipt.counts
        )
        return receipt

    async def sources(self) -> SnapshotList:
        """Every source's latest snapshot without its data.

        Returns:
            One status per source: reported, absent, or unreadable with the reason.
        """
        return SnapshotList(sources=[await self._status(source) for source in SOURCES])

    async def latest(self, source: SourceName) -> StoredSnapshot | None:
        """The latest snapshot of ``source``.

        Returns:
            The stored snapshot, or None when the source never reported.

        Raises:
            SnapshotUnreadableError: What the store holds is corrupt or of another schema.
        """
        try:
            return await self._store.load(source)
        except StoreUnreadableError as error:
            structlog.get_logger(__name__).error(
                "snapshot_unreadable", source=source, detail=str(error)
            )
            raise SnapshotUnreadableError(source, str(error)) from error

    async def _status(self, source: SourceName) -> SourceStatus:
        try:
            stored = await self.latest(source)
        except SnapshotUnreadableError as error:
            return _without_snapshot(source, "unreadable", error.detail)
        if stored is None:
            return _without_snapshot(source, "absent", None)
        snapshot = stored.snapshot
        return SourceStatus(
            source=source,
            state="reported",
            detail=None,
            collected_at=snapshot.collected_at,
            received_at=stored.received_at,
            collector=snapshot.collector,
            complete=snapshot.complete,
            errors=snapshot.errors,
            counts=counts(snapshot),
        )


def _without_snapshot(
    source: SourceName, state: Literal["absent", "unreadable"], detail: str | None
) -> SourceStatus:
    return SourceStatus(
        source=source,
        state=state,
        detail=detail,
        collected_at=None,
        received_at=None,
        collector=None,
        complete=None,
        errors=[],
        counts={},
    )
