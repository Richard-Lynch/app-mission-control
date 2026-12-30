"""Test doubles for the module's ports."""

from collections.abc import Sequence
from pathlib import Path

from pydantic import TypeAdapter

from app_mission_control.modules.collector.domain.models import (
    Collection,
    CollectorConfig,
    CommandResult,
    DryRunReport,
    RunReport,
    Skipped,
    SourceResult,
)
from app_mission_control.modules.collector.ports.outbound import (
    ConfigError,
)
from app_mission_control.modules.snapshots.ports.models import (
    GithubData,
    GithubSnapshot,
    SessionsData,
    SessionsSnapshot,
    Snapshot,
    SourceName,
    SystemSnapshot,
)
from tests.conftest import example

SNAPSHOT: TypeAdapter[GithubSnapshot | SessionsSnapshot | SystemSnapshot] = TypeAdapter(Snapshot)
CONFIG = CollectorConfig.model_validate({"app_url": "http://127.0.0.1:8000"})


def github_data() -> GithubData:
    return GithubData.model_validate(example("snapshot-github")["data"])


SKIP_REASON = "rate limit: 12 points are left, below the floor of 1000; the cycle is skipped"
"""A reason as a source words one: the service repeats it, and reads nothing in it."""


def skipped() -> Skipped:
    return Skipped(reason=SKIP_REASON)


def sessions_data() -> SessionsData:
    return SessionsData.model_validate(example("snapshot-sessions")["data"])


class StaticLoader:
    """A ``ConfigLoader`` that hands back ``config``, or fails as a missing file does."""

    def __init__(self, config: CollectorConfig | None = CONFIG) -> None:
        self.config = config
        self.paths: list[Path | None] = []

    def load(self, path: Path | None = None) -> CollectorConfig:
        self.paths.append(path)
        if self.config is None:
            msg = f"collector config not found: {path}"
            raise ConfigError(msg)
        return self.config


class FakeSource:
    """A ``SnapshotSource`` that hands back ``result``, or raises it."""

    def __init__(self, name: SourceName, result: Collection | Skipped | Exception) -> None:
        self.name: SourceName = name
        self.result = result
        self.configs: list[CollectorConfig] = []

    async def collect(self, config: CollectorConfig) -> Collection | Skipped:
        self.configs.append(config)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeRunner:
    """A ``CommandRunner`` that records each command and answers with the next of ``answers``."""

    def __init__(self, answers: Sequence[CommandResult | Exception] = ()) -> None:
        self.answers = list(answers)
        self.commands: list[tuple[str, ...]] = []

    async def run(self, argv: Sequence[str], *, timeout_s: float = 60.0) -> CommandResult:
        del timeout_s
        self.commands.append(tuple(argv))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class RecordingSender:
    """A ``SnapshotSender`` that records what it was given, or raises ``failure``."""

    def __init__(self, failure: Exception | None = None) -> None:
        self.failure = failure
        self.sent: list[tuple[str, GithubSnapshot | SessionsSnapshot | SystemSnapshot]] = []

    async def send(self, app_url: str, snapshot: Snapshot) -> None:
        if self.failure is not None:
            raise self.failure
        self.sent.append((app_url, snapshot))


class RecordingUseCases:
    """A use-case port double that records what a command asked for."""

    def __init__(
        self, reports: Sequence[RunReport] = (), trials: Sequence[DryRunReport] = ()
    ) -> None:
        self.reports = list(reports)
        self.trials = list(trials)
        self.dry_runs: list[tuple[Path | None, Sequence[SourceName] | None]] = []
        self.runs: list[tuple[Path | None, Sequence[SourceName] | None]] = []
        self.configs: list[Path | None] = []

    async def config(self, path: Path | None = None) -> CollectorConfig:
        self.configs.append(path)
        return CONFIG

    async def run(
        self, path: Path | None = None, sources: Sequence[SourceName] | None = None
    ) -> RunReport:
        self.runs.append((path, sources))
        return self.reports.pop(0)

    async def dry_run(
        self, path: Path | None = None, sources: Sequence[SourceName] | None = None
    ) -> DryRunReport:
        self.dry_runs.append((path, sources))
        return self.trials.pop(0)


def report(*outcomes: tuple[SourceName, str, str | None]) -> RunReport:
    return RunReport(
        results=tuple(
            SourceResult.model_validate({"source": source, "outcome": outcome, "detail": detail})
            for source, outcome, detail in outcomes
        )
    )
