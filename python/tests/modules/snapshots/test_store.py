"""The JSON-file store: atomic, durable across restarts, and loud about what it cannot read."""

import asyncio
import fcntl
import json
import os
import stat
import tempfile
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import pytest

from app_mission_control.modules.snapshots.adapters.json_store import (
    JsonFileSnapshotStore,
)
from app_mission_control.modules.snapshots.domain.models import (
    GithubSnapshot,
    StoredSnapshot,
)
from app_mission_control.modules.snapshots.ports.outbound import (
    StoreUnreadableError,
)
from tests.conftest import GITHUB_COUNTS, changed, example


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


@pytest.mark.anyio
async def test_a_save_syncs_the_file_then_the_directory_after_the_rename(
    store: JsonFileSnapshotStore, directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rename is an entry in the directory: it is durable once the directory is synced."""
    await store.save(stored())
    later = stored(received_at="2026-01-01T13:00:00Z")
    synced: list[tuple[str, list[str], bool]] = []
    real = os.fsync

    def record(descriptor: int) -> None:
        kind = "directory" if stat.S_ISDIR(os.fstat(descriptor).st_mode) else "file"
        if kind == "directory":
            assert os.path.samestat(os.fstat(descriptor), directory.stat())
        renamed = (
            json.loads(store.path("github").read_text())["received_at"] == "2026-01-01T13:00:00Z"
        )
        synced.append((kind, sorted(path.name for path in directory.iterdir()), renamed))
        real(descriptor)

    monkeypatch.setattr(os, "fsync", record)
    await store.save(later)
    (file, names, _), last = synced
    assert (file, len(names)) == ("file", 2)  # the temporary file, beside the previous snapshot
    assert last == ("directory", ["github.json"], True)  # after the rename, and nothing left over
    assert await store.load("github") == later


@pytest.mark.anyio
async def test_a_directory_that_cannot_be_synced_fails_the_save(
    store: JsonFileSnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Durable or an error: a save never says it is stored when the rename may not survive."""
    real = os.fsync

    def fail_on_the_directory(descriptor: int) -> None:
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise OSError(5, "Input/output error")
        real(descriptor)

    monkeypatch.setattr(os, "fsync", fail_on_the_directory)
    with pytest.raises(OSError, match="Input/output error"):
        await store.save(stored())


@pytest.mark.anyio
async def test_a_snapshot_stored_before_head_repo_existed_still_loads(
    store: JsonFileSnapshotStore,
) -> None:
    """Ingest refuses a PR without the key (``limits.py``); a file that already holds one reads."""
    document = json.loads(stored().model_dump_json())
    for pull in document["snapshot"]["data"]["pulls"]:
        del pull["head_repo"]
    put(store.path("github"), json.dumps(document))
    loaded = await store.load("github")
    assert loaded is not None
    assert isinstance(loaded.snapshot, GithubSnapshot)
    assert [pull.head_repo for pull in loaded.snapshot.data.pulls] == [None] * GITHUB_COUNTS[
        "pulls"
    ]


# --- a start removes what unfinished writes left, and never a write in progress


def aged(path: Path, seconds: float) -> Path:
    """``path``, written and last changed ``seconds`` ago (a negative number: in the future)."""
    put(path, "{half a snapsh")
    then = time.time() - seconds
    os.utime(path, (then, then))
    return path


@contextmanager
def writing(directory: Path) -> Generator[None]:
    """Hold the directory as a write in progress does, from another open of it."""
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_SH)
        yield
    finally:
        os.close(descriptor)


@pytest.mark.parametrize("seconds", [86400, 120, 0, -86400])
def test_a_start_removes_the_temporary_files_of_writes_that_never_finished(
    directory: Path, seconds: float
) -> None:
    """Whatever their age says: no write is in progress, so each is one a write left behind."""
    put(directory / "github.json", stored().model_dump_json())
    aged(directory / ".github.json.abc123", seconds)
    aged(directory / ".sessions.json.x9", seconds)
    JsonFileSnapshotStore(directory)
    assert listing(directory) == ["github.json"]


@pytest.mark.parametrize("seconds", [86400, 120, 0, -86400])
def test_a_start_removes_no_temporary_file_while_a_write_is_in_progress(
    directory: Path, seconds: float
) -> None:
    """The file's time is far in the past, as it is when the file system's clock is behind the
    container's, and its writer is alive: it is kept. Once the writer is gone, it is removed."""
    put(directory / "github.json", stored().model_dump_json())
    aged(directory / ".github.json.abc123", seconds)
    with writing(directory):
        JsonFileSnapshotStore(directory)
        assert listing(directory) == [".github.json.abc123", "github.json"]
    JsonFileSnapshotStore(directory)
    assert listing(directory) == ["github.json"]


@pytest.mark.anyio
async def test_a_start_in_the_middle_of_a_real_write_leaves_it_whole(
    store: JsonFileSnapshotStore, directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another process starts while this one is between its temporary file and the rename, and
    the two clocks are a day apart: the write still lands."""
    await store.save(stored())
    later = stored(received_at="2026-01-01T13:00:00Z")
    real = os.fsync
    seen: list[list[str]] = []

    def start_another(descriptor: int) -> None:
        if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
            (temporary,) = (path for path in directory.iterdir() if path.name != "github.json")
            then = time.time() - 86400
            os.utime(temporary, (then, then))
            JsonFileSnapshotStore(directory)
            seen.append(sorted(path.name for path in directory.iterdir()))
        real(descriptor)

    monkeypatch.setattr(os, "fsync", start_another)
    await store.save(later)
    assert [len(names) for names in seen] == [2]  # the temporary file was still there
    assert await store.load("github") == later
    assert listing(directory) == ["github.json"]


@pytest.mark.anyio
async def test_a_write_holds_the_directory_from_before_its_temporary_file_until_the_rename(
    store: JsonFileSnapshotStore, directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await store.save(stored())
    held: list[bool] = []
    real_mkstemp = tempfile.mkstemp
    real_fsync = os.fsync

    def alone() -> bool:
        """Whether the directory's lock can be taken alone, as a start takes it."""
        descriptor = os.open(directory, os.O_RDONLY)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        finally:
            os.close(descriptor)
        return True

    def mkstemp(*, dir: Path, prefix: str) -> tuple[int, str]:  # ruff: ignore[builtin-parameter-shadowing] tempfile's own name for it
        held.append(not alone())
        return real_mkstemp(dir=dir, prefix=prefix)

    def fsync(descriptor: int) -> None:
        held.append(not alone())
        real_fsync(descriptor)

    monkeypatch.setattr(tempfile, "mkstemp", mkstemp)
    monkeypatch.setattr(os, "fsync", fsync)
    await store.save(stored(received_at="2026-01-01T13:00:00Z"))
    assert held == [True, True, True]  # before the file, with it written, after the rename
    assert alone()  # and released once the write is done


@pytest.mark.anyio
async def test_a_directory_that_cannot_be_locked_fails_the_write_and_stores_nothing(
    store: JsonFileSnapshotStore, directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unlocked write is what a start would take for one that never finished."""
    await store.save(stored())

    def unsupported(_descriptor: int, _how: int) -> None:
        raise OSError(95, "Operation not supported")

    monkeypatch.setattr(fcntl, "flock", unsupported)
    with pytest.raises(OSError, match="not supported"):
        await store.save(stored(received_at="2026-01-01T13:00:00Z"))
    assert await store.load("github") == stored()
    assert listing(directory) == ["github.json"]


def test_a_start_that_cannot_lock_the_directory_removes_nothing(
    directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    aged(directory / ".github.json.abc123", 86400)

    def unsupported(_descriptor: int, _how: int) -> None:
        raise OSError(95, "Operation not supported")

    monkeypatch.setattr(fcntl, "flock", unsupported)
    JsonFileSnapshotStore(directory)
    assert listing(directory) == [".github.json.abc123"]


def test_a_start_removes_nothing_else(directory: Path) -> None:
    """Not a snapshot, and not a file it did not make."""
    kept = [
        aged(directory / "github.json", 86400),
        aged(directory / "sessions.json", 86400),
        aged(directory / ".gitlab.json.abc123", 86400),
        aged(directory / ".github.jsonx", 86400),
        aged(directory / "github.json.abc123", 86400),
        aged(directory / "notes.txt", 86400),
    ]
    JsonFileSnapshotStore(directory)
    assert listing(directory) == sorted(path.name for path in kept)


def test_a_start_with_no_directory_creates_none(directory: Path) -> None:
    JsonFileSnapshotStore(directory)
    assert listing(directory) is None


def test_a_start_over_something_that_is_not_a_directory_is_not_an_error(tmp_path: Path) -> None:
    file = tmp_path / "store"
    file.write_text("not a directory")
    JsonFileSnapshotStore(file)
    assert file.read_text() == "not a directory"


@pytest.mark.anyio
async def test_a_stale_temporary_file_is_gone_after_a_restart_and_the_snapshot_is_kept(
    store: JsonFileSnapshotStore, directory: Path
) -> None:
    await store.save(stored())
    aged(directory / ".github.json.crashed", 3600)
    restarted = JsonFileSnapshotStore(directory)
    assert listing(directory) == ["github.json"]
    assert await restarted.load("github") == stored()
