"""The use cases over an in-memory store: what is stored, listed and reported."""

from datetime import UTC, datetime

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
)
from app_mission_control.modules.snapshots.ports.inbound import (
    SnapshotSourceMismatchError,
    SnapshotUnreadableError,
)
from tests.conftest import NOW, FixedClock, example
from tests.modules.snapshots.fakes import MemoryStore

SNAPSHOT: TypeAdapter[GithubSnapshot | SessionsSnapshot] = TypeAdapter(Snapshot)
GITHUB = SNAPSHOT.validate_python(example("snapshot-github"))
SESSIONS = SNAPSHOT.validate_python(example("snapshot-sessions"))
GITHUB_COUNTS = {"repos": 2, "milestones": 2, "issues": 6, "pulls": 3}


@pytest.fixture
def memory() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def service(memory: MemoryStore) -> SnapshotsService:
    return SnapshotsService(store=memory, clock=FixedClock())


def test_counts_are_per_list_of_the_data() -> None:
    assert counts(GITHUB) == GITHUB_COUNTS
    assert counts(SESSIONS) == {"accounts": 2, "sessions": 4}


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
