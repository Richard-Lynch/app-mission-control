"""Implements the use cases (``ports/inbound.py``). Framework-free: its collaborators are ports."""

from collections.abc import Sequence
from pathlib import Path
from typing import Literal

import structlog

from app_mission_control.modules.collector.domain.models import (
    DEFAULT_SOURCES,
    Collection,
    CollectorConfig,
    DryRunReport,
    RunReport,
    Skipped,
    SourceResult,
    SourceTrial,
    Usage,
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
    Contract,
    GithubData,
    GithubSnapshot,
    SessionsData,
    SessionsSnapshot,
    Snapshot,
    SourceName,
    SystemData,
    SystemSnapshot,
)

_SNAPSHOTS: dict[
    SourceName, tuple[type[GithubSnapshot | SessionsSnapshot | SystemSnapshot], type[Contract]]
] = {
    "github": (GithubSnapshot, GithubData),
    "sessions": (SessionsSnapshot, SessionsData),
    "system": (SystemSnapshot, SystemData),
}
"""Each source's snapshot, and the data it holds."""


def where_raised(error: BaseException) -> str:
    """Where ``error`` was raised, ``file.py:line in function``: the file's name, not its path."""
    trace = error.__traceback__
    if trace is None:
        return "unknown"
    while trace.tb_next is not None:
        trace = trace.tb_next
    code = trace.tb_frame.f_code
    return f"{Path(code.co_filename).name}:{trace.tb_lineno} in {code.co_name}"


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
        chosen = self._chosen(sources)
        return RunReport(results=tuple([await self._cycle(source, config) for source in chosen]))

    async def dry_run(
        self, path: Path | None = None, sources: Sequence[SourceName] | None = None
    ) -> DryRunReport:
        """Collect once from each chosen source, build its snapshot, and send nothing.

        Returns:
            Per source: what the snapshot would hold, in numbers, and what the cycle cost.
        """
        config = self._loader.load(path)
        chosen = self._chosen(sources)
        return DryRunReport(results=tuple([await self._trial(source, config) for source in chosen]))

    def _chosen(self, sources: Sequence[SourceName] | None) -> list[SnapshotSource]:
        names = sources if sources is not None else DEFAULT_SOURCES
        return [source for source in self._sources if source.name in names]

    async def _trial(self, source: SnapshotSource, config: CollectorConfig) -> SourceTrial:
        """One source's dry run: ``_cycle`` without the sender, and with what it found counted."""
        log = structlog.get_logger(__name__).bind(source=source.name)
        started = self._clock.now()

        def trial(
            outcome: Literal["skipped", "failed"], detail: str, usage: Usage | None = None
        ) -> SourceTrial:
            return SourceTrial(
                source=source.name,
                outcome=outcome,
                detail=detail,
                complete=None,
                counts={},
                errors=(),
                usage=usage,
                snapshot_bytes=None,
                duration_s=(self._clock.now() - started).total_seconds(),
            )

        try:
            collection = await source.collect(config)
            if isinstance(collection, Skipped):
                # The words a run reports for the same cycle: a dry run says what would be.
                log.info("collection_skipped", detail=collection.reason, dry_run=True)
                return trial("skipped", collection.reason, collection.usage)
            snapshot = self._snapshot(source.name, collection)
        except SourceError as error:
            log.error("collection_failed", detail=str(error), dry_run=True)  # ruff: ignore[logging-error-instead-of-exception]  (no traceback: told)
            return trial("failed", str(error))
        except Exception as error:  # ruff: ignore[catch-exception-or-base-exception] whatever it is, the next source still runs: logged, reported
            log.error(  # ruff: ignore[logging-error-instead-of-exception] no traceback: as in _cycle
                "collection_crashed",
                error=type(error).__qualname__,
                where=where_raised(error),
                dry_run=True,
            )
            return trial("failed", f"unexpected error: {type(error).__name__}")
        log.info("snapshot_not_sent", complete=collection.complete, dry_run=True)
        return SourceTrial(
            source=source.name,
            outcome="collected",
            detail=None,
            complete=collection.complete,
            counts={name: len(value) for name, value in collection.data if isinstance(value, list)},
            errors=collection.errors,
            usage=collection.usage,
            snapshot_bytes=len(snapshot.model_dump_json().encode()),
            duration_s=(self._clock.now() - started).total_seconds(),
        )

    async def _cycle(self, source: SnapshotSource, config: CollectorConfig) -> SourceResult:
        # A logger per call: cached loggers would ignore later configuration (tests' capture_logs).
        log = structlog.get_logger(__name__).bind(source=source.name)
        try:
            collection = await source.collect(config)
            if isinstance(collection, Skipped):
                log.info("collection_skipped", detail=collection.reason)
                return SourceResult(source=source.name, outcome="skipped", detail=collection.reason)
            await self._sender.send(str(config.app_url), self._snapshot(source.name, collection))
        except (SourceError, SendError) as error:
            log.error("collection_failed", detail=str(error))  # ruff: ignore[logging-error-instead-of-exception]  (no traceback: told)
            return SourceResult(source=source.name, outcome="failed", detail=str(error))
        except Exception as error:  # ruff: ignore[catch-exception-or-base-exception] whatever it is, the next source still runs: logged, reported
            # Not one of the module's own errors: a command runner or a source that raised what
            # it should not. Its text can hold anything (a host path, what a tool printed), so
            # the log names its type and where it was raised, with no message and no traceback,
            # and the report carries its type alone.
            log.error(  # ruff: ignore[logging-error-instead-of-exception] no traceback: see above
                "collection_crashed", error=type(error).__qualname__, where=where_raised(error)
            )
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
        model, data = _SNAPSHOTS[source]
        if not isinstance(collection.data, data):
            msg = f"the {source} source built {type(collection.data).__name__}"
            raise SourceError(msg)
        return model.model_validate({**envelope, "source": source, "data": collection.data})
