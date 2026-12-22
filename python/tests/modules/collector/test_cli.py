"""The commands, through Typer's CliRunner, mounted as the app's command line mounts them."""

import asyncio
import json
from collections.abc import Sequence
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner, Result

from app_mission_control.cli import (
    app as full_app,
)
from app_mission_control.cli import (
    logs_to_stderr,
)
from app_mission_control.modules.collector.adapters.cli import (
    build_cli,
)
from app_mission_control.modules.collector.adapters.command import (
    SubprocessRunner,
)
from app_mission_control.modules.collector.application.service import (
    CollectorService,
)
from app_mission_control.modules.collector.domain.models import (
    CollectorConfig,
    RunReport,
)
from app_mission_control.modules.collector.module import (
    SOURCE_BUILDERS,
    build_module,
)
from app_mission_control.modules.collector.ports.inbound import (
    CollectorUseCases,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandRunner,
    ConfigError,
    SnapshotSource,
    SourceBuilder,
)
from app_mission_control.modules.collector.settings import (
    CollectorSettings,
)
from app_mission_control.modules.common.ports.outbound import (
    Clock,
)
from app_mission_control.modules.snapshots.ports.models import (
    SOURCES,
    SourceName,
)
from tests.conftest import FixedClock
from tests.modules.collector.conftest import COLLECTOR
from tests.modules.collector.fakes import (
    CONFIG,
    FakeRunner,
    FakeSource,
    RecordingSender,
    RecordingUseCases,
    StaticLoader,
    report,
)

SENT = report(("github", "sent", None), ("sessions", "skipped", None))
FAILED = report(("github", "failed", "gh is not signed in"), ("sessions", "sent", None))


def invoke(use_cases: CollectorUseCases, *args: str) -> Result:
    """``<app> <module> <args>``: the module's commands, mounted as ``cli.py`` mounts them."""
    app = typer.Typer()
    app.add_typer(
        build_cli(use_cases),
        name="collector",
        callback=logs_to_stderr,
    )
    return CliRunner().invoke(app, ["collector", *args])


def test_run_prints_what_happened_to_each_source(service: CollectorService) -> None:
    result = invoke(service, "run")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {  # | jq works
        "results": [
            {"source": "github", "outcome": "sent", "detail": None},
            {"source": "sessions", "outcome": "sent", "detail": None},
        ]
    }
    assert "snapshot_sent" in result.stderr


def test_run_exits_1_when_a_source_failed() -> None:
    result = invoke(RecordingUseCases([FAILED]), "run")
    assert result.exit_code == 1
    assert json.loads(result.stdout)["results"][0]["detail"] == "gh is not signed in"


def test_run_passes_the_config_and_the_sources_chosen() -> None:
    use_cases = RecordingUseCases([SENT, SENT])
    assert invoke(use_cases, "run").exit_code == 0
    chosen = invoke(use_cases, "run", "--config", "x.toml", "--source", "sessions")
    assert chosen.exit_code == 0, chosen.output
    assert use_cases.runs == [(None, None), (Path("x.toml"), ["sessions"])]


def test_an_unknown_source_is_a_usage_error(service: CollectorService) -> None:
    result = invoke(service, "run", "--source", "gitlab")
    assert result.exit_code == 2
    assert "--source" in result.output


class WatchStoppedError(Exception):
    """Ends a watch from a test's sleep, as an interrupt ends a real one."""


class Watched:
    """Use cases and the sleep of a watch: each source answers its ``outcomes`` in turn.

    A source in ``stuck`` never finishes a cycle. The slow clock (GitHub's 900 s) never comes
    round; the watch is stopped when the fast one has waited ``cycles`` times.
    """

    def __init__(
        self,
        outcomes: dict[SourceName, list[str]],
        *,
        stuck: tuple[SourceName, ...] = (),
        cycles: int = 3,
    ) -> None:
        self.outcomes = outcomes
        self.stuck = stuck
        self.cycles = cycles
        self.slept: list[float] = []

    async def config(self, path: Path | None = None) -> CollectorConfig:
        del path
        return CONFIG

    async def run(
        self, path: Path | None = None, sources: Sequence[SourceName] | None = None
    ) -> RunReport:
        del path
        assert sources is not None  # a watch asks for one source at a time: its own clock
        (source,) = sources
        if source in self.stuck:
            await asyncio.Event().wait()
        outcome = self.outcomes[source].pop(0)
        if outcome == "no config":
            msg = "collector config not found: x.toml"
            raise ConfigError(msg)
        return report((source, outcome, "why" if outcome == "failed" else None))

    async def sleep(self, seconds: float, /) -> None:
        self.slept.append(seconds)
        if seconds == CONFIG.interval_s("github"):
            await asyncio.Event().wait()
        if self.slept.count(seconds) == self.cycles:
            raise WatchStoppedError
        await asyncio.sleep(0)


def watch(watched: Watched, *args: str) -> list[tuple[str, str]]:
    """Run ``run --watch`` until ``watched`` stops it; each line's source and outcome."""
    app = typer.Typer()
    app.add_typer(build_cli(watched, watched.sleep), name="collector", callback=logs_to_stderr)
    result = CliRunner().invoke(app, ["collector", "run", "--watch", *args])
    assert isinstance(result.exception, ExceptionGroup)
    assert [type(error) for error in result.exception.exceptions] == [WatchStoppedError]
    lines = [json.loads(line)["results"] for line in result.stdout.splitlines()]
    assert all(len(results) == 1 for results in lines)  # a line is one source's cycle
    return [(results[0]["source"], results[0]["outcome"]) for results in lines]


def test_watch_runs_each_source_on_its_own_interval() -> None:
    watched = Watched({"github": ["sent"], "sessions": ["sent", "sent", "sent"]})
    lines = watch(watched)
    assert sorted(watched.slept) == [60, 60, 60, 900]  # each section's interval_s
    assert lines.count(("github", "sent")) == 1  # once, then its 900 s
    assert lines.count(("sessions", "sent")) == 3  # meanwhile, every 60 s


def test_watch_keeps_going_after_a_failed_cycle() -> None:
    watched = Watched({"github": ["failed"], "sessions": ["failed", "sent", "failed"]})
    lines = watch(watched)
    assert [outcome for source, outcome in lines if source == "sessions"] == [
        "failed",
        "sent",
        "failed",
    ]


def test_a_slow_source_never_delays_the_other() -> None:
    watched = Watched({"sessions": ["sent", "sent", "sent"]}, stuck=("github",))
    assert watch(watched) == [("sessions", "sent")] * 3
    assert watched.slept == [60, 60, 60]


def test_watch_takes_the_sources_chosen() -> None:
    watched = Watched({"sessions": ["sent"]}, cycles=1)
    assert watch(watched, "--source", "sessions") == [("sessions", "sent")]
    assert watched.slept == [60]


def test_watch_reports_a_config_that_broke_and_keeps_going() -> None:
    watched = Watched({"sessions": ["no config", "sent"]}, stuck=("github",), cycles=2)
    assert watch(watched) == [("sessions", "sent")]


def test_watch_does_not_start_without_a_config(tmp_path: Path) -> None:
    service = CollectorService(
        loader=StaticLoader(None),
        sources=(FakeSource("github", None),),
        sender=RecordingSender(),
        clock=FixedClock(),
        collector=COLLECTOR,
    )
    result = invoke(service, "run", "--watch", "--config", str(tmp_path / "nowhere.toml"))
    assert (result.exit_code, result.stdout) == (2, "")
    assert "collector config not found" in result.stderr


def test_config_prints_the_config_as_read() -> None:
    use_cases = RecordingUseCases()
    result = invoke(use_cases, "config", "--config", "x.toml")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["app_url"] == "http://127.0.0.1:8000/"
    assert use_cases.configs == [Path("x.toml")]


@pytest.mark.parametrize("command", ["config", "run"])
def test_a_missing_config_exits_2_naming_the_file(command: str, tmp_path: Path) -> None:
    missing = tmp_path / "nowhere.toml"
    service = CollectorService(
        loader=StaticLoader(None),
        sources=(FakeSource("github", None),),
        sender=RecordingSender(),
        clock=FixedClock(),
        collector=COLLECTOR,
    )
    result = invoke(service, command, "--config", str(missing))
    assert result.exit_code == 2
    assert result.stdout == ""
    assert f"collector config not found: {missing}" in result.stderr


def test_an_unknown_option_is_a_usage_error(service: CollectorService) -> None:
    result = invoke(service, "run", "--nope")
    assert result.exit_code == 2
    assert "--nope" in result.output


def test_no_command_shows_the_modules_commands(service: CollectorService) -> None:
    output = invoke(service).output
    assert "run" in output
    assert "config" in output


def test_the_real_module_reads_the_settings_file_and_sends_what_its_sources_gather(
    tmp_path: Path, github: FakeSource, sessions: FakeSource
) -> None:
    """The module as ``registry.py`` builds it, real loader and sender, over fake sources."""
    built: list[tuple[Clock, CommandRunner]] = []

    def builder(source: FakeSource) -> SourceBuilder:
        def build(*, clock: Clock, runner: CommandRunner) -> SnapshotSource:
            built.append((clock, runner))
            return source

        return build

    file = tmp_path / "collector.toml"
    module = build_module(CollectorSettings(config=file), (builder(github), builder(sessions)))
    assert [type(runner) for _, runner in built] == [SubprocessRunner, SubprocessRunner]
    missing = invoke_module(module.cli, "run")
    assert missing.exit_code == 2
    assert f"collector config not found: {file}" in missing.stderr

    file.write_text('app_url = "http://127.0.0.1:9"\n')  # the discard port: nothing answers
    result = invoke_module(module.cli, "run")
    assert result.exit_code == 1
    results = json.loads(result.stdout)["results"]
    assert [(line["source"], line["outcome"]) for line in results] == [
        ("github", "failed"),
        ("sessions", "failed"),
    ]
    assert all("http://127.0.0.1:9" in line["detail"] for line in results)


def test_the_module_builds_one_source_per_source_of_the_contract() -> None:
    """Whatever a source's adapter does, ``module.py`` builds it, in the contract's order."""
    sources = [build(clock=FixedClock(), runner=FakeRunner()) for build in SOURCE_BUILDERS]
    assert [source.name for source in sources] == list(SOURCES)


def invoke_module(cli: typer.Typer, *args: str) -> Result:
    app = typer.Typer()
    app.add_typer(cli, name="collector", callback=logs_to_stderr)
    return CliRunner().invoke(app, ["collector", *args])


def test_the_app_mounts_the_collector_group() -> None:
    """What ``make collect ARGS=--help`` runs on the host."""
    result = CliRunner().invoke(full_app, ["collector", "run", "--help"])
    assert result.exit_code == 0
    for option in ("--config", "--source", "--watch"):
        assert option in result.output
