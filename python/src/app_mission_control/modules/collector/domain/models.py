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
from app_mission_control.modules.collector.domain.system_config import (
    DEFAULT_INTERVAL_S,
    SystemConfig,
)
from app_mission_control.modules.snapshots.ports.models import (
    GithubData,
    SessionsData,
    SnapshotError,
    SourceName,
    SystemData,
)

DEFAULT_SOURCES: tuple[SourceName, ...] = ("github", "sessions")
"""What a run or a watch collects when it names no source. `system` is not among them: it runs only
where it has an SSH key, which is its own service of the local run, and there it is named (D21)."""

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
    system: SystemConfig | None = Field(
        default=None, description="Without it the system source is off (D21)."
    )

    def interval_s(self, source: SourceName) -> int:
        """Seconds between two collections of ``source`` under --watch: each has its own."""
        if source == "system":
            return self.system.interval_s if self.system is not None else DEFAULT_INTERVAL_S
        return self.github.interval_s if source == "github" else self.sessions.interval_s


# What a source's tool answered, what a source hands back, and what a run reports.


class CommandResult(Model):
    """What a host command answered: a source decides what its exit code means."""

    returncode: int
    stdout: str
    stderr: str


class Usage(Model):
    """What one cycle spent of a budget its source shares with others (GitHub's rate limit)."""

    queries: int = Field(description="How many queries the cycle sent.")
    rate_limit_cost: int = Field(description="The rate-limit points those queries cost.")
    rate_limit_remaining: int = Field(
        description="The points left: the lowest number any answer of the cycle gave."
    )
    rate_limit_limit: int = Field(description="The points an hour the sign-in is allowed.")
    rate_limit_per_hour: int = Field(
        description=(
            "What cycles of this cost and duration spend in an hour under --watch, which "
            "waits interval_s after each cycle ends: cost * 3600 // (interval_s + the "
            "cycle's seconds). To hold against rate_limit_limit less the floor."
        )
    )


class Collection(Model):
    """What one source gathered in one cycle: the snapshot's ``data``, and how whole it is."""

    data: GithubData | SessionsData | SystemData
    complete: bool
    errors: tuple[SnapshotError, ...] = ()
    usage: Usage | None = Field(
        default=None,
        description="What the cycle spent, for a source that spends a shared budget; else None.",
    )


class Skipped(Model):
    """A source's word that it sends nothing this cycle, and why (D14).

    ``reason`` is fixed words with numbers: the same in the host's log, in a run's report and in
    a dry run's, so what one says would be skipped is what the others say was.
    """

    reason: str
    usage: Usage | None = Field(
        default=None,
        description="What the cycle had spent when it was skipped, for a source that counts it.",
    )


class SourceResult(Model):
    """What happened to one source in one cycle."""

    source: SourceName
    outcome: Literal["sent", "skipped", "failed"] = Field(
        description=(
            "sent: the app stored the snapshot. skipped: the source chose to send nothing this "
            "cycle (D14), so the app keeps its last snapshot; detail says why. failed: nothing "
            "was stored; detail says why."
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


class SourceTrial(Model):
    """What one source would have sent in a dry run: numbers and fixed words, no item text."""

    source: SourceName
    outcome: Literal["collected", "skipped", "failed"] = Field(
        description=(
            "collected: a snapshot was built and held to the contract; nothing was sent. "
            "skipped: the source would send nothing this cycle (D14); detail says why, in a "
            "run's own words. failed: nothing could be collected; detail says why."
        )
    )
    detail: str | None
    complete: bool | None = Field(description="Whether the snapshot would be sent as complete.")
    counts: dict[str, int] = Field(description="Items per list of the snapshot's data.")
    errors: tuple[SnapshotError, ...] = Field(
        description="What could not be read or was refused, and why: the snapshot's own errors."
    )
    usage: Usage | None
    snapshot_bytes: int | None = Field(
        description="The size of the snapshot as it would be sent (the app's cap is 20 MB)."
    )
    duration_s: float = Field(description="How long the collection took.")


class DryRunReport(Model):
    """What a dry run found, per source: nothing was sent anywhere."""

    dry_run: Literal[True] = True
    results: tuple[SourceTrial, ...]

    @property
    def ok(self) -> bool:
        """Whether no source failed."""
        return all(result.outcome != "failed" for result in self.results)
