"""The commands, through Typer's CliRunner, mounted as the app's command line mounts them."""

import json
import time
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
from app_mission_control.modules.collector.module import (
    SOURCE_BUILDERS,
    build_module,
)
from app_mission_control.modules.collector.ports.inbound import (
    CollectorUseCases,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandRunner,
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
)
from tests.conftest import FixedClock
from tests.modules.collector.conftest import COLLECTOR
from tests.modules.collector.fakes import (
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


def test_watch_repeats_every_interval_whatever_happens(monkeypatch: pytest.MonkeyPatch) -> None:
    use_cases = RecordingUseCases([FAILED, SENT, SENT])
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        if len(slept) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(time, "sleep", sleep)
    result = invoke(use_cases, "run", "--watch")
    assert slept == [300, 300, 300]  # the config's interval_s
    lines = [json.loads(line) for line in result.stdout.splitlines()]
    assert [line["results"][0]["outcome"] for line in lines] == ["failed", "sent", "sent"]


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
