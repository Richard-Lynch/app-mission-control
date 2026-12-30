"""The use cases over an in-memory store: what is stored, listed and reported."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import TypeAdapter
from structlog.testing import capture_logs

from app_mission_control.modules.snapshots.application.service import (
    SnapshotsService,
    counts,
)
from app_mission_control.modules.snapshots.domain.models import (
    GithubSnapshot,
    SessionsSnapshot,
    Snapshot,
    StoredSnapshot,
    SystemSnapshot,
)
from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotSourceMismatchError,
    SnapshotUnreadableError,
)
from tests.conftest import GITHUB_COUNTS, NOW, SESSIONS_COUNTS, FixedClock, example
from tests.modules.snapshots.fakes import MemoryStore

SNAPSHOT: TypeAdapter[GithubSnapshot | SessionsSnapshot | SystemSnapshot] = TypeAdapter(Snapshot)
GITHUB = SNAPSHOT.validate_python(example("snapshot-github"))
SESSIONS = SNAPSHOT.validate_python(example("snapshot-sessions"))


@pytest.fixture
def memory() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def service(memory: MemoryStore) -> SnapshotsService:
    return SnapshotsService(store=memory, clock=FixedClock())


def test_counts_are_per_list_of_the_data() -> None:
    assert counts(GITHUB) == GITHUB_COUNTS
    # Lists only: ``state_unknown`` is a count already, of sessions that are in no list.
    assert counts(SESSIONS) == SESSIONS_COUNTS


@pytest.mark.anyio
async def test_put_stores_the_snapshot_whole_stamped_with_the_clock(
    service: SnapshotsService, memory: MemoryStore
) -> None:
    receipt = await service.put("github", GITHUB)
    assert receipt.model_dump() == {"source": "github", "received_at": NOW, "counts": GITHUB_COUNTS}
    assert memory.stored == {"github": StoredSnapshot(received_at=NOW, snapshot=GITHUB)}
    assert await service.latest("github") == StoredSnapshot(received_at=NOW, snapshot=GITHUB)


@pytest.mark.anyio
async def test_received_at_is_to_the_second(memory: MemoryStore) -> None:
    clock = FixedClock(datetime(2026, 1, 2, 3, 4, 5, 678901, tzinfo=UTC))
    receipt = await SnapshotsService(store=memory, clock=clock).put("sessions", SESSIONS)
    assert receipt.received_at == NOW


@pytest.mark.anyio
async def test_a_snapshot_sent_to_another_source_stores_nothing(
    service: SnapshotsService, memory: MemoryStore
) -> None:
    with pytest.raises(SnapshotSourceMismatchError, match="'github', sent to 'sessions'"):
        await service.put("sessions", GITHUB)
    assert memory.stored == {}


@pytest.mark.anyio
async def test_sources_lists_a_source_that_never_reported_as_absent(
    service: SnapshotsService,
) -> None:
    await service.put("github", GITHUB)
    listed = (await service.sources()).model_dump(mode="json")
    assert listed == {
        "sources": [
            {
                "source": "github",
                "state": "reported",
                "detail": None,
                "collected_at": "2026-01-01T12:00:00Z",
                "received_at": "2026-01-02T03:04:05Z",
                "collector": {"host": "example-mac", "version": "0.1.0"},
                "complete": True,
                "errors": [],
                "counts": GITHUB_COUNTS,
            },
            {
                "source": "sessions",
                "state": "absent",
                "detail": None,
                "collected_at": None,
                "received_at": None,
                "collector": None,
                "complete": None,
                "errors": [],
                "counts": {},
            },
            {
                "source": "system",
                "state": "absent",
                "detail": None,
                "collected_at": None,
                "received_at": None,
                "collector": None,
                "complete": None,
                "errors": [],
                "counts": {},
            },
        ]
    }


@pytest.mark.anyio
async def test_a_partial_snapshot_is_listed_with_its_errors(service: SnapshotsService) -> None:
    await service.put("sessions", SESSIONS)
    sessions = (await service.sources()).sources[1]
    assert (sessions.state, sessions.complete) == ("reported", False)
    assert [error.target for error in sessions.errors] == ["a2"]


@pytest.mark.anyio
async def test_an_unreadable_snapshot_is_reported_never_absent(
    service: SnapshotsService, memory: MemoryStore
) -> None:
    memory.unreadable["github"] = "github.json is not JSON"
    with capture_logs() as logs, pytest.raises(SnapshotUnreadableError, match="not JSON") as raised:
        await service.latest("github")
    assert (raised.value.source, raised.value.detail) == ("github", "github.json is not JSON")
    assert [log["event"] for log in logs] == ["snapshot_unreadable"]
    github = (await service.sources()).sources[0]
    assert (github.state, github.detail) == ("unreadable", "github.json is not JSON")
    assert github.collected_at is None


@pytest.mark.anyio
async def test_each_stored_snapshot_is_logged_without_its_data(service: SnapshotsService) -> None:
    with capture_logs() as logs:
        await service.put("github", GITHUB)
    assert logs == [
        {
            "event": "snapshot_stored",
            "source": "github",
            "complete": True,
            "counts": GITHUB_COUNTS,
            "log_level": "info",
        }
    ]


class SlowFirstStore(MemoryStore):
    """A store whose first save is the slowest, so an unordered second one would finish first."""

    def __init__(self) -> None:
        super().__init__()
        self.saves = 0

    async def save(self, stored: StoredSnapshot) -> None:
        self.saves += 1
        for _ in range(10 if self.saves == 1 else 0):
            await asyncio.sleep(0)  # the first save is still writing while the second arrives
        await super().save(stored)


class TickingClock:
    """A clock one second later each time it is asked."""

    def __init__(self) -> None:
        self.at = NOW

    def now(self) -> datetime:
        self.at += timedelta(seconds=1)
        return self.at


@pytest.mark.anyio
async def test_concurrent_puts_to_one_source_leave_the_later_one_stored() -> None:
    """Puts to a source are stored in the order they are received: the last received stays."""
    store = SlowFirstStore()
    service = SnapshotsService(store=store, clock=TickingClock())
    later = GITHUB.model_copy(update={"complete": False})
    first, second = await asyncio.gather(
        service.put("github", GITHUB), service.put("github", later)
    )
    assert first.received_at < second.received_at
    kept = store.stored["github"]
    assert (kept.received_at, kept.snapshot) == (second.received_at, later)


@pytest.mark.anyio
async def test_puts_to_different_sources_do_not_wait_for_each_other() -> None:
    store = SlowFirstStore()
    service = SnapshotsService(store=store, clock=TickingClock())
    await asyncio.gather(service.put("github", GITHUB), service.put("sessions", SESSIONS))
    assert list(store.stored) == ["sessions", "github"]  # the slow github save did not block it
