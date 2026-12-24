"""Driven ports: the sources that gather data on the host, and the sender that delivers it."""

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from app_mission_control.modules.collector.domain.models import (
    Collection,
    CollectorConfig,
    CommandResult,
    Skipped,
)
from app_mission_control.modules.common.ports.outbound import (
    Clock,
)
from app_mission_control.modules.snapshots.ports.models import (
    Snapshot,
    SourceName,
)


class ConfigError(Exception):
    """The collector's config file is missing or invalid: the message names the file."""


class SourceError(Exception):
    """A source could not collect at all this cycle (its tool is missing, say)."""


class CommandError(Exception):
    """A host command gave no answer.

    It could not be started, did not finish in time, or wrote more than the runner reads.
    """


class SendError(Exception):
    """A snapshot was not stored: the app refused it, or could not be reached."""


class SnapshotRejectedError(SendError):
    """The app answered and refused the snapshot: sending the same one again will not help."""

    def __init__(self, source: SourceName, status: int, body: str) -> None:
        super().__init__(f"the app refused the {source} snapshot: HTTP {status}: {body}")
        self.status = status
        self.body = body


class AppUnreachableError(SendError):
    """The app did not answer (down, wrong URL, timeout) or failed: a later cycle may succeed."""


class ConfigLoader(Protocol):
    """Reads the collector's config from the host."""

    def load(self, path: Path | None = None) -> CollectorConfig:
        """The validated config, from ``path`` or the default place.

        Raises:
            ConfigError: The file is missing or invalid; the message names it.
        """
        ...


class CommandRunner(Protocol):
    """Runs a command on the host (``gh``, ``ccs``, ``git``) for a source."""

    async def run(self, argv: Sequence[str], *, timeout_s: float = 60.0) -> CommandResult:
        """Run ``argv`` (never through a shell) and wait for it to finish.

        Returns:
            Its exit code and what it wrote; a non-zero exit code is an answer, not an error.

        Raises:
            CommandError: It could not be started (an argument holding a NUL included), did
                not finish in ``timeout_s``, or wrote more than the runner's bound. A command
                that is still running then, or when the run is cancelled, is killed.
        """
        ...


class SnapshotSource(Protocol):
    """One source of snapshots on the host (``github``, ``sessions``).

    A source stream implements this in ``adapters/<name>.py`` and nothing else changes: the
    service runs every source ``module.py`` builds, makes the envelope and sends it.
    """

    @property
    def name(self) -> SourceName:
        """The source this collects: the ``source`` of the snapshots built from it."""
        ...

    async def collect(self, config: CollectorConfig) -> Collection | Skipped:
        """Gather this source's data once. ``Skipped`` sends nothing this cycle (D14).

        What could not be read goes in the collection's ``errors`` with ``complete`` false: a
        partial snapshot is still sent (D2, D3).

        Raises:
            SourceError: Nothing could be collected at all.
        """
        ...


class SourceBuilder(Protocol):
    """What each source's adapter file exports as ``build_source``.

    ``module.py`` calls every builder with the same things, by keyword: all a source may need
    from outside. Its config is not among them: it arrives with each ``collect``.
    """

    def __call__(self, *, clock: Clock, runner: CommandRunner) -> SnapshotSource:
        """Build the source over the clock and the command runner it is given."""
        ...


class SnapshotSender(Protocol):
    """Delivers a snapshot to the app."""

    async def send(self, app_url: str, snapshot: Snapshot) -> None:
        """PUT ``snapshot`` to ``<app_url>/api/snapshots/<source>``.

        Raises:
            SnapshotRejectedError: The app refused it.
            AppUnreachableError: The app did not answer, or failed.
        """
        ...
