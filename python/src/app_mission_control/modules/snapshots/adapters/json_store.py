"""The snapshot store as JSON files in one directory: ``<directory>/<source>.json`` (D4).

A write goes to a temporary file in the same directory, is flushed to disk and then renamed over
the previous one, so a reader or a crash sees the old snapshot or the new one, never a part of
either. A file that is not a schema-1 snapshot of its source is an error, never "no snapshot".
"""

import asyncio
import json
import os
import tempfile
from pathlib import Path

from pydantic import ValidationError

from app_mission_control.modules.snapshots.domain.models import (
    SCHEMA,
    SourceName,
    StoredSnapshot,
)
from app_mission_control.modules.snapshots.ports.outbound import (
    StoreUnreadableError,
)


class JsonFileSnapshotStore:
    """Implements ``SnapshotStore`` over files; the directory is created on the first write."""

    def __init__(self, directory: Path) -> None:
        self._directory = directory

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
        descriptor, name = tempfile.mkstemp(dir=self._directory, prefix=f".{target.name}.")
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


def _schema_of(document: object) -> object:
    """The ``schema`` a stored document names, or None when it has no such place."""
    if not isinstance(document, dict):
        return None
    snapshot: object = document.get("snapshot")
    if not isinstance(snapshot, dict):
        return None
    return snapshot.get("schema")
