"""The JSON-file store: atomic, durable across restarts, and loud about what it cannot read."""

import asyncio
import json
import os
from pathlib import Path

import pytest

from app_mission_control.modules.snapshots.adapters.json_store import (
    JsonFileSnapshotStore,
)
from app_mission_control.modules.snapshots.domain.models import (
    StoredSnapshot,
)
from app_mission_control.modules.snapshots.ports.outbound import (
    StoreUnreadableError,
)
from tests.conftest import changed, example


def stored(
    name: str = "snapshot-github", received_at: str = "2026-01-01T12:00:05Z"
) -> StoredSnapshot:
    return StoredSnapshot.model_validate({"received_at": received_at, "snapshot": example(name)})


def listing(directory: Path) -> list[str] | None:
    """The names in ``directory``, or None when it does not exist (sync: for the async tests)."""
    return sorted(path.name for path in directory.iterdir()) if directory.is_dir() else None


def put(path: Path, content: str | bytes) -> None:
    """Write ``content`` where the store keeps a snapshot, as something else on disk would."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content)


@pytest.mark.anyio
async def test_nothing_stored_is_none_and_creates_nothing(
    store: JsonFileSnapshotStore, directory: Path
) -> None:
    assert await store.load("github") is None
    assert listing(directory) is None


@pytest.mark.anyio
async def test_a_saved_snapshot_is_loaded_whole(store: JsonFileSnapshotStore) -> None:
    await store.save(stored())
    assert await store.load("github") == stored()
    assert await store.load("sessions") is None


@pytest.mark.anyio
async def test_a_save_replaces_the_previous_snapshot(store: JsonFileSnapshotStore) -> None:
    await store.save(stored())
    later = StoredSnapshot.model_validate(
        {
            "received_at": "2026-01-01T12:10:05Z",
            "snapshot": changed(example("snapshot-github"), ("data", "issues"), []),
        }
    )
    await store.save(later)
    assert await store.load("github") == later


@pytest.mark.anyio
async def test_the_snapshots_survive_a_restart(
    store: JsonFileSnapshotStore, directory: Path
) -> None:
    await store.save(stored())
    await store.save(stored("snapshot-sessions"))
    restarted = JsonFileSnapshotStore(directory)
    assert await restarted.load("github") == stored()
    assert await restarted.load("sessions") == stored("snapshot-sessions")


@pytest.mark.anyio
async def test_a_save_leaves_only_the_snapshot_files(
    store: JsonFileSnapshotStore, directory: Path
) -> None:
    await store.save(stored())
    await store.save(stored())
    assert listing(directory) == ["github.json"]


@pytest.mark.anyio
async def test_a_failed_write_keeps_the_previous_snapshot(
    store: JsonFileSnapshotStore, directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await store.save(stored())

    def fail(_descriptor: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(OSError, match="No space left"):
        await store.save(stored(received_at="2026-01-01T13:00:00Z"))
    assert await store.load("github") == stored()
    assert listing(directory) == ["github.json"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("{not json", "is not JSON"),
        ("", "is not JSON"),
        ("[]", "holds schema None"),
        ("{}", "holds schema None"),
        (json.dumps({"snapshot": []}), "holds schema None"),
        (
            json.dumps({"received_at": "2026-01-01T12:00:05Z", "snapshot": {"schema": 2}}),
            "schema 2",
        ),
        (json.dumps({"received_at": "2026-01-01T12:00:05Z", "snapshot": {"schema": 1}}), "errors"),
        (stored("snapshot-sessions").model_dump_json(), "holds a sessions snapshot"),
    ],
)
async def test_a_file_that_is_not_this_sources_schema_1_snapshot_is_an_error(
    store: JsonFileSnapshotStore, directory: Path, content: str, reason: str
) -> None:
    put(store.path("github"), content)
    with pytest.raises(StoreUnreadableError, match=reason) as raised:
        await store.load("github")
    assert "github.json" in str(raised.value)
    assert str(directory) not in str(raised.value)  # the file's name, never a host path


@pytest.mark.anyio
async def test_a_file_that_cannot_be_read_is_an_error(
    store: JsonFileSnapshotStore, directory: Path
) -> None:
    put(store.path("github") / "inside", "")  # a directory where the file should be
    with pytest.raises(StoreUnreadableError, match="cannot be read"):
        await store.load("github")
    assert listing(directory) == ["github.json"]


@pytest.mark.anyio
async def test_bytes_that_are_not_text_are_an_error(
    store: JsonFileSnapshotStore, directory: Path
) -> None:
    put(store.path("github"), b"\xff\xfe\x00")
    with pytest.raises(StoreUnreadableError, match="cannot be read"):
        await store.load("github")


@pytest.mark.anyio
async def test_concurrent_saves_leave_one_whole_snapshot_and_nothing_else(
    store: JsonFileSnapshotStore, directory: Path
) -> None:
    """Each save writes its own temporary file and renames it: a reader never sees a torn one."""
    candidates = [stored(received_at=f"2026-01-01T12:00:{second:02d}Z") for second in range(20)]
    seen: list[StoredSnapshot | None] = []

    async def read() -> None:
        seen.append(await store.load("github"))

    await asyncio.gather(*(job for one in candidates for job in (store.save(one), read())))
    assert await store.load("github") in candidates
    assert all(found is None or found in candidates for found in seen)
    assert listing(directory) == ["github.json"]
