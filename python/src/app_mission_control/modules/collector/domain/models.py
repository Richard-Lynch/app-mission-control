"""The collector's own shapes: its config file, what a source gathered and what a run did.

The snapshots it builds are the snapshot contract's (the ``snapshots`` module's ``ports/models``).
"""

from typing import Literal

from pydantic import Field, HttpUrl

from app_mission_control.modules.collector.domain.base import (
    Model,
)
from app_mission_control.modules.collector.domain.github_config import (
    GithubConfig,
)
from app_mission_control.modules.collector.domain.sessions_config import (
    SessionsConfig,
)
from app_mission_control.modules.snapshots.ports.models import (
    GithubData,
    SessionsData,
    SnapshotError,
    SourceName,
)

# The config file: on the host, outside git (D10). `docs/collector.example.toml` is an invented one.
# Each source's section is a model in its own file, which that source's stream owns.


class CollectorConfig(Model):
    """The collector's config file."""

    app_url: HttpUrl = Field(
        description=(
            "Where the app is: snapshots go to <app_url>/api/... A file that leaves it out gets "
            "APP_MISSION_CONTROL_COLLECTOR_APP_URL, which `make collect` sets to the local run."
        )
    )
    github: GithubConfig = Field(default_factory=GithubConfig)
    sessions: SessionsConfig = Field(default_factory=SessionsConfig)

    def interval_s(self, source: SourceName) -> int:
        """Seconds between two collections of ``source`` under --watch: each has its own."""
        return self.github.interval_s if source == "github" else self.sessions.interval_s


# What a source's tool answered, what a source hands back, and what a run reports.


class CommandResult(Model):
    """What a host command answered: a source decides what its exit code means."""

    returncode: int
    stdout: str
    stderr: str


class Collection(Model):
    """What one source gathered in one cycle: the snapshot's ``data``, and how whole it is."""

    data: GithubData | SessionsData
    complete: bool
    errors: tuple[SnapshotError, ...] = ()


class SourceResult(Model):
    """What happened to one source in one cycle."""

    source: SourceName
    outcome: Literal["sent", "skipped", "failed"] = Field(
        description=(
            "sent: the app stored the snapshot. skipped: the source chose to send nothing this "
            "cycle (D14). failed: nothing was stored; detail says why."
        )
    )
    detail: str | None


class RunReport(Model):
    """What one collection cycle did, per source."""

    results: tuple[SourceResult, ...]

    @property
    def ok(self) -> bool:
        """Whether no source failed."""
        return all(result.outcome != "failed" for result in self.results)
