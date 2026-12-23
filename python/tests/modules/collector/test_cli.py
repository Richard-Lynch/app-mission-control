"""The commands, through Typer's CliRunner, mounted as the app's command line mounts them."""

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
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
    Collection,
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


SECRET = "example-token-0123456789abcdef"  # ruff: ignore[hardcoded-password-string] invented
"""What an exception out of a cycle may carry, in its message or a frame's locals."""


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
        if outcome == "raises":
            token = SECRET  # a local variable of the frame that raises, and in its message
            msg = f"the {source} source broke: {token}"
            raise RuntimeError(msg)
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


def watch_result(watched: Watched, *args: str) -> Result:
    """Run ``run --watch`` until ``watched`` stops it, and nothing else does."""
    app = typer.Typer()
    app.add_typer(build_cli(watched, watched.sleep), name="collector", callback=logs_to_stderr)
    result = CliRunner().invoke(app, ["collector", "run", "--watch", *args])
    assert isinstance(result.exception, ExceptionGroup)
    assert [type(error) for error in result.exception.exceptions] == [WatchStoppedError]
    return result


def watch(watched: Watched, *args: str) -> list[tuple[str, str]]:
    """Run ``run --watch`` until ``watched`` stops it; each line's source and outcome."""
    result = watch_result(watched, *args)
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


def test_a_source_that_raises_is_logged_and_tries_again_after_its_interval() -> None:
    """Not a failure the service reports: an exception nothing expected, out of ``run`` itself."""
    watched = Watched({"github": ["sent"], "sessions": ["raises", "sent", "raises"]})
    result = watch_result(watched)
    lines = [json.loads(line)["results"][0] for line in result.stdout.splitlines()]
    assert [line["outcome"] for line in lines if line["source"] == "sessions"] == ["sent"]
    assert sorted(watched.slept) == [60, 60, 60, 900]  # its interval, after a raise as after a send
    assert result.stderr.count("watch_cycle_raised") == 2
    assert "error=RuntimeError" in result.stderr
    assert "where='test_cli.py:" in result.stderr  # the file's name and line, in `run`
    assert "retry_in_s=60" in result.stderr


def test_what_a_raised_exception_carries_is_not_logged() -> None:
    """Its message and its frames' locals can hold a tool's output or the config's names."""
    watched = Watched({"sessions": ["raises", "raises"]}, stuck=("github",), cycles=2)
    result = watch_result(watched)
    assert result.stderr.count("watch_cycle_raised") == 2
    for leaked in (SECRET, "source broke", "Traceback", str(Path(__file__).parent)):
        assert leaked not in result.output  # neither stream


def test_a_source_that_raises_leaves_the_other_sources_clock_alone() -> None:
    watched = Watched({"github": ["raises"], "sessions": ["sent", "sent", "sent"]})
    assert watch(watched) == [("sessions", "sent")] * 3
    assert sorted(watched.slept) == [60, 60, 60, 900]  # GitHub's waits its own 900 s to retry


class CrashingSource:
    """A sessions source that raises what no source should, holding a secret in a local."""

    name: SourceName = "sessions"

    def __init__(self) -> None:
        self.asked = 0

    async def collect(self, config: CollectorConfig) -> Collection | None:
        del config
        self.asked += 1
        token = SECRET  # a local variable of the frame that raises, and in its message
        msg = f"the sessions source broke: {token}"
        raise RuntimeError(msg)


def test_the_real_service_keeps_watching_a_source_that_crashes_and_logs_no_locals(
    loader: StaticLoader, github: FakeSource, sender: RecordingSender
) -> None:
    """The service reports a crash as a failed cycle and logs its type and place, no more."""
    broken = CrashingSource()
    service = CollectorService(
        loader=loader,
        sources=(github, broken),
        sender=sender,
        clock=FixedClock(),
        collector=COLLECTOR,
    )
    watched = Watched({}, cycles=2)
    app = typer.Typer()
    app.add_typer(build_cli(service, watched.sleep), name="collector", callback=logs_to_stderr)
    result = CliRunner().invoke(app, ["collector", "run", "--watch"])
    assert isinstance(result.exception, ExceptionGroup)
    assert [type(error) for error in result.exception.exceptions] == [WatchStoppedError]
    assert broken.asked == 2  # it crashed, waited its interval, and was asked again
    assert sorted(watched.slept) == [60, 60, 900]
    lines = [json.loads(line)["results"][0] for line in result.stdout.splitlines()]
    assert sorted((line["source"], line["outcome"]) for line in lines) == [
        ("github", "sent"),
        ("sessions", "failed"),
        ("sessions", "failed"),
    ]
    assert result.stderr.count("collection_crashed") == 2
    assert "watch_cycle_raised" not in result.stderr  # the service took it: the watch saw a report
    assert "error=RuntimeError" in result.stderr
    assert "where='test_cli.py:" in result.stderr
    assert "in collect" in result.stderr
    # Neither its message, nor a traceback, nor a frame's local variables, on either stream.
    for leaked in (SECRET, "source broke", "Traceback", str(Path(__file__).parent)):
        assert leaked not in result.output


def test_a_crash_in_one_run_is_logged_on_stderr_without_its_message(
    loader: StaticLoader, github: FakeSource, sender: RecordingSender
) -> None:
    """``collection_crashed`` withholds what ``watch_cycle_raised`` does, watch or not."""
    service = CollectorService(
        loader=loader,
        sources=(github, CrashingSource()),
        sender=sender,
        clock=FixedClock(),
        collector=COLLECTOR,
    )
    result = invoke(service, "run")
    assert result.exit_code == 1
    assert json.loads(result.stdout)["results"][1] == {
        "source": "sessions",
        "outcome": "failed",
        "detail": "unexpected error: RuntimeError",
    }
    (crashed,) = [line for line in result.stderr.splitlines() if "collection_crashed" in line]
    assert "source=sessions" in crashed
    assert "error=RuntimeError" in crashed
    assert "where='test_cli.py:" in crashed
    for leaked in (SECRET, "source broke", "Traceback", str(Path(__file__).parent)):
        assert leaked not in result.output


SLOW_GH = """#!{python}
import os, sys, time
open(os.environ["GH_PID_FILE"], "w").write(str(os.getpid()))
time.sleep(120)
"""
"""A ``gh`` that never answers: it writes its process id where the test reads it, and waits."""


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.parametrize("stop", [signal.SIGTERM, signal.SIGHUP])
@pytest.mark.parametrize("mode", [(), ("--watch",)])
def test_a_collector_told_to_stop_mid_run_kills_its_command_first(
    stop: signal.Signals, mode: tuple[str, ...], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real command in a process of its own, over a ``gh`` on its PATH that never ends.

    ``gh`` runs in a process group of its own, so the signal that stops the collector does not
    reach it: only the collector's cancelled run ends it.
    """
    tools = tmp_path / "bin"
    tools.mkdir()
    gh = tools / "gh"
    gh.write_text(SLOW_GH.format(python=sys.executable))
    gh.chmod(0o755)
    pid_file = tmp_path / "gh.pid"
    monkeypatch.setenv("PATH", str(tools), prepend=os.pathsep)
    monkeypatch.setenv("GH_PID_FILE", str(pid_file))
    file = tmp_path / "collector.toml"
    file.write_text('app_url = "http://127.0.0.1:9"\n[github]\nowners = ["acme"]\n')
    command = "from app_mission_control.cli import app; app()"
    args = ("collector", "run", "--source", "github", "--config", str(file), *mode)
    collector = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] this interpreter, fixed arguments
        [sys.executable, "-c", command, *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    gh_pid = None
    try:
        deadline = time.monotonic() + 180  # the command line is slow to start on a busy host
        while not (pid_file.exists() and pid_file.read_text()):
            assert collector.poll() is None, collector.communicate()
            assert time.monotonic() < deadline, "gh was never started"
            time.sleep(0.02)
        gh_pid = int(pid_file.read_text())
        assert alive(gh_pid)
        collector.send_signal(stop)
        stdout, stderr = collector.communicate(timeout=60)
        assert collector.returncode == 128 + stop, stderr
        assert not alive(gh_pid)  # killed and reaped before the collector went
        assert stdout == ""  # no report: the run did not end
        assert f"stopped by {stop.name}" in stderr
        assert "Traceback" not in stderr
    finally:
        collector.kill()
        collector.wait()
        if gh_pid is not None and alive(gh_pid):
            os.kill(gh_pid, signal.SIGKILL)


def test_a_repeated_source_is_watched_once() -> None:
    watched = Watched({"sessions": ["sent"]}, cycles=1)
    assert watch(watched, "--source", "sessions", "--source", "sessions") == [("sessions", "sent")]
    assert watched.slept == [60]  # one clock, not two


def test_a_repeated_source_is_collected_once(
    service: CollectorService, github: FakeSource, sessions: FakeSource
) -> None:
    use_cases = RecordingUseCases([SENT])
    args = ("--source", "sessions", "--source", "github", "--source", "sessions")
    assert invoke(use_cases, "run", *args).exit_code == 0
    assert use_cases.runs == [(None, ["sessions", "github"])]
    result = invoke(service, "run", "--source", "github", "--source", "github")
    assert [line["source"] for line in json.loads(result.stdout)["results"]] == ["github"]
    assert (len(github.configs), len(sessions.configs)) == (1, 0)


def test_the_report_alone_goes_to_stdout_and_the_logs_to_stderr(tmp_path: Path) -> None:
    """The command as the host runs it, in a process of its own: ``make collect | jq`` works."""
    file = tmp_path / "collector.toml"
    file.write_text(
        'app_url = "http://127.0.0.1:9"\n[sessions]\ncommand = "no-such-sessions-tool"\n'
    )
    command = "from app_mission_control.cli import app; app()"
    args = ("collector", "run", "--source", "sessions", "--config", str(file))
    done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] this interpreter, fixed arguments
        [sys.executable, "-c", command, *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 1, done.stderr
    (line,) = done.stdout.splitlines()  # the report and nothing else
    assert [result["outcome"] for result in json.loads(line)["results"]] == ["failed"]
    for event in ("sessions_command_failed", "collection_failed"):
        assert event in done.stderr
        assert event not in done.stdout


def test_a_watch_prints_reports_alone_to_stdout_and_the_logs_to_stderr() -> None:
    watched = Watched({"sessions": ["no config", "raises", "sent"]}, stuck=("github",))
    result = watch_result(watched)
    assert [json.loads(line)["results"][0]["outcome"] for line in result.stdout.splitlines()] == [
        "sent"
    ]
    for logged in ("collector config not found: x.toml", "watch_cycle_raised"):
        assert logged in result.stderr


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
