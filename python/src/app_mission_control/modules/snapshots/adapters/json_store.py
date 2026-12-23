"""The snapshot store as JSON files in one directory: ``<directory>/<source>.json`` (D4).

A write goes to a temporary file in the same directory, is flushed to disk and then renamed over
the previous one, so a reader or a crash sees the old snapshot or the new one, never a part of
either; the directory is then flushed too, so the rename itself survives a crash. A write that a
crash cut short leaves its temporary file behind: the next start removes it. A file that is not a
schema-1 snapshot of its source is an error, never "no snapshot".

Which temporary file is a write in progress is a question of who holds the directory's lock, never
of a file's age: a write holds the lock shared from before it makes its temporary file until it
has renamed it, and a start removes temporary files only while it holds the lock alone. The
kernel drops a lock when its holder ends, however it ends, so no clock is read: the container's
and the file system's may disagree by any amount.
"""

import asyncio
import contextlib
import fcntl
import json
import os
import tempfile
from collections.abc import Generator
from pathlib import Path

from pydantic import ValidationError

from app_mission_control.modules.snapshots.domain.models import (
    SCHEMA,
    SOURCES,
    SourceName,
    StoredSnapshot,
)
from app_mission_control.modules.snapshots.ports.outbound import (
    StoreUnreadableError,
)


@contextlib.contextmanager
def _locked(directory: Path, how: int) -> Generator[int]:
    """Hold the advisory lock on ``directory`` (``fcntl.flock``), yielding its descriptor.

    The lock is on the directory itself, so it adds no file to it, and it is every process's that
    opens the same directory (the server, a command beside it). It is released when the
    descriptor is closed, which the kernel also does when the process ends.

    Raises:
        OSError: The directory cannot be opened or locked; ``BlockingIOError`` when ``how`` asks
            not to wait and another holder is in the way.
    """
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(descriptor, how)
        yield descriptor
    finally:
        os.close(descriptor)


class JsonFileSnapshotStore:
    """Implements ``SnapshotStore`` over files; the directory is created on the first write.

    Building one is the store's start: it removes the temporary files earlier, unfinished writes
    left in the directory, unless a write is in progress there.
    """

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._remove_stale_temporaries()

    def path(self, source: SourceName) -> Path:
        """Where the snapshot of ``source`` is kept."""
        return self._directory / f"{source}.json"

    async def save(self, stored: StoredSnapshot) -> None:
        """Replace the snapshot of ``stored.snapshot.source``, atomically and durably."""
        await asyncio.to_thread(self._save, stored)

    async def load(self, source: SourceName) -> StoredSnapshot | None:
        """The stored snapshot of ``source``, or None when there is no file.

        Returns:
            The snapshot and when it was received.

        Raises:
            StoreUnreadableError: The file is not a schema-1 snapshot of ``source``.
        """
        return await asyncio.to_thread(self._load, source)

    def _save(self, stored: StoredSnapshot) -> None:
        self._directory.mkdir(parents=True, exist_ok=True)
        target = self.path(stored.snapshot.source)
        # Shared: writes do not wait for each other, and a start that finds the lock held removes
        # nothing. Taken before the temporary file exists, so there is no moment in which the
        # file is there and the lock is not. A directory that cannot be locked fails the write:
        # an unlocked one is what a start would take for a write that never finished.
        with _locked(self._directory, fcntl.LOCK_SH) as directory:
            descriptor, name = tempfile.mkstemp(
                dir=self._directory, prefix=_temporary_prefix(target)
            )
            temporary = Path(name)
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                    file.write(stored.model_dump_json())
                    file.flush()
                    os.fsync(file.fileno())
                temporary.replace(target)
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
            # The rename is an entry in the directory: until the directory is flushed, a crash
            # can bring the previous snapshot back.
            os.fsync(directory)

    def _remove_stale_temporaries(self) -> None:
        """Remove the temporary files of writes that never finished; never a snapshot.

        Only while this start holds the directory's lock alone: every write holds it shared, so
        then no write is in progress and every temporary file is one a write left behind,
        whatever its age. When the lock is held (a write is in progress in this process or
        another) or cannot be taken at all, nothing is removed, and a later start does it. A
        directory that is not there, or a file that cannot be removed, is left: the store says
        what it cannot read when it is asked to.
        """
        prefixes = tuple(_temporary_prefix(self.path(source)) for source in SOURCES)
        with (
            contextlib.suppress(OSError),
            _locked(self._directory, fcntl.LOCK_EX | fcntl.LOCK_NB),
        ):
            for path in self._directory.iterdir():
                if path.name.startswith(prefixes):
                    with contextlib.suppress(OSError):
                        path.unlink()

    def _load(self, source: SourceName) -> StoredSnapshot | None:
        path = self.path(source)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as error:
            msg = f"{path.name} cannot be read: {error}"
            raise StoreUnreadableError(msg) from error
        try:
            document: object = json.loads(text)
        except ValueError as error:
            msg = f"{path.name} is not JSON: {error}"
            raise StoreUnreadableError(msg) from error
        schema = _schema_of(document)
        if schema != SCHEMA:
            msg = f"{path.name} holds schema {schema!r}, not schema {SCHEMA}"
            raise StoreUnreadableError(msg)
        try:
            stored = StoredSnapshot.model_validate(document)
        except ValidationError as error:
            msg = f"{path.name} is not a schema-{SCHEMA} snapshot: {error.error_count()} errors"
            raise StoreUnreadableError(msg) from error
        if stored.snapshot.source != source:
            msg = f"{path.name} holds a {stored.snapshot.source} snapshot"
            raise StoreUnreadableError(msg)
        return stored


def _temporary_prefix(target: Path) -> str:
    """How the temporary files of writes to ``target`` are named: hidden, and never a source's."""
    return f".{target.name}."


def _schema_of(document: object) -> object:
    """The ``schema`` a stored document names, or None when it has no such place."""
    if not isinstance(document, dict):
        return None
    snapshot: object = document.get("snapshot")
    if not isinstance(snapshot, dict):
        return None
    return snapshot.get("schema")
