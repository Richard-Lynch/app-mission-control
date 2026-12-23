"""Implements the use cases (``ports/inbound.py``). Framework-free: its collaborators are ports."""

from collections.abc import Sequence
from pathlib import Path

import structlog

from app_mission_control.modules.collector.domain.models import (
    Collection,
    CollectorConfig,
    RunReport,
    SourceResult,
)
from app_mission_control.modules.collector.ports.inbound import (
    CollectorUseCases,
)
from app_mission_control.modules.collector.ports.outbound import (
    ConfigLoader,
    SendError,
    SnapshotSender,
    SnapshotSource,
    SourceError,
)
from app_mission_control.modules.common.ports.outbound import (
    Clock,
)
from app_mission_control.modules.snapshots.ports.models import (
    SCHEMA,
    CollectorInfo,
    GithubData,
    GithubSnapshot,
    SessionsSnapshot,
    Snapshot,
    SourceName,
)


class CollectorService(CollectorUseCases):
    """Implements the module's use-case port (subclassed, so the type checker holds it to it)."""

    def __init__(
        self,
        *,
        loader: ConfigLoader,
        sources: Sequence[SnapshotSource],
        sender: SnapshotSender,
        clock: Clock,
        collector: CollectorInfo,
    ) -> None:
        self._loader = loader
        self._sources = tuple(sources)
        self._sender = sender
        self._clock = clock
        self._collector = collector

    async def config(self, path: Path | None = None) -> CollectorConfig:
        """The validated config, from ``path`` or the default place.

        Returns:
            The config.
        """
        return self._loader.load(path)

    async def run(
        self, path: Path | None = None, sources: Sequence[SourceName] | None = None
    ) -> RunReport:
        """Collect once from each chosen source and send what it built.

        Returns:
            What happened to each source: sent, skipped or failed.
        """
        config = self._loader.load(path)
        chosen = [source for source in self._sources if sources is None or source.name in sources]
        return RunReport(results=tuple([await self._cycle(source, config) for source in chosen]))

    async def _cycle(self, source: SnapshotSource, config: CollectorConfig) -> SourceResult:
        # A logger per call: cached loggers would ignore later configuration (tests' capture_logs).
        log = structlog.get_logger(__name__).bind(source=source.name)
        try:
            collection = await source.collect(config)
            if collection is None:
                log.info("collection_skipped")
                return SourceResult(source=source.name, outcome="skipped", detail=None)
            await self._sender.send(str(config.app_url), self._snapshot(source.name, collection))
        except (SourceError, SendError) as error:
            log.error("collection_failed", detail=str(error))  # ruff: ignore[logging-error-instead-of-exception]  (no traceback: told)
            return SourceResult(source=source.name, outcome="failed", detail=str(error))
        except Exception as error:
            # Not one of the module's own errors: a command runner or a source that raised what
            # it should not. The traceback is logged here, on the host; the report carries the
            # error's type alone, since its text can hold anything (a host path, say).
            log.exception("collection_crashed")
            detail = f"unexpected error: {type(error).__name__}"
            return SourceResult(source=source.name, outcome="failed", detail=detail)
        log.info("snapshot_sent", complete=collection.complete)
        return SourceResult(source=source.name, outcome="sent", detail=None)

    def _snapshot(self, source: SourceName, collection: Collection) -> Snapshot:
        """The envelope around what ``source`` gathered, stamped with the clock's time.

        Raises:
            SourceError: The source handed back another source's data.
        """
        envelope = {
            "schema": SCHEMA,
            "collected_at": self._clock.now().replace(microsecond=0),
            "collector": self._collector,
            "complete": collection.complete,
            "errors": list(collection.errors),
        }
        is_github = isinstance(collection.data, GithubData)
        if is_github != (source == "github"):
            msg = f"the {source} source built {type(collection.data).__name__}"
            raise SourceError(msg)
        model = GithubSnapshot if is_github else SessionsSnapshot
        return model.model_validate({**envelope, "source": source, "data": collection.data})
