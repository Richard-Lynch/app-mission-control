"""The snapshot store as JSON files in one directory: ``<directory>/<source>.json`` (D4).

A write goes to a temporary file in the same directory, is flushed to disk and then renamed over
the previous one, so a reader or a crash sees the old snapshot or the new one, never a part of
either; the directory is then flushed too, so the rename itself survives a crash. A write that a
crash cut short leaves its temporary file behind: the next start removes it. A file that is not a
schema-1 snapshot of its source is an error, never "no snapshot".
"""

import asyncio
import contextlib
import json
import os
import tempfile
import time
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

STALE_TEMPORARY_S = 60.0
"""How old a temporary file is before a start removes it: a write takes far less, so anything
older was left by a write that never finished, and anything newer may be a write in progress in
another process over the same directory (a command beside the server)."""


class JsonFileSnapshotStore:
    """Implements ``SnapshotStore`` over files; the directory is created on the first write.

    Building one is the store's start: it removes the temporary files earlier, unfinished writes
    left in the directory.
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
        descriptor, name = tempfile.mkstemp(dir=self._directory, prefix=_temporary_prefix(target))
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
        # The rename is an entry in the directory: until the directory is flushed, a crash can
        # bring the previous snapshot back.
        directory = os.open(self._directory, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def _remove_stale_temporaries(self) -> None:
        """Remove the temporary files of writes that never finished; never a snapshot.

        A directory that is not there, or a file that cannot be looked at or removed, is left:
        the store says what it cannot read when it is asked to.
        """
        prefixes = tuple(_temporary_prefix(self.path(source)) for source in SOURCES)
        oldest_kept = time.time() - STALE_TEMPORARY_S
        with contextlib.suppress(OSError):
            for path in self._directory.iterdir():
                if not path.name.startswith(prefixes):
                    continue
                with contextlib.suppress(OSError):
                    status = path.lstat()
                    if status.st_mtime < oldest_kept:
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
