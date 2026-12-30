"""The commands, through Typer's CliRunner, mounted as the app's command line mounts them."""

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Coroutine, Iterator, Sequence
from pathlib import Path

import pytest
import typer
from pydantic import HttpUrl, ValidationError
from typer.testing import CliRunner, Result

from app_mission_control.cli import (
    app as full_app,
)
from app_mission_control.cli import (
    logs_to_stderr,
)
from app_mission_control.modules.collector.adapters.cli import (
    StoppedError,
    build_cli,
    stoppable,
)
from app_mission_control.modules.collector.adapters.command import (
    SubprocessRunner,
)
from app_mission_control.modules.collector.adapters.egress import (
    EgressProxy,
)
from app_mission_control.modules.collector.adapters.github_api import (
    GithubApiRunner,
)
from app_mission_control.modules.collector.application.service import (
    CollectorService,
)
from app_mission_control.modules.collector.domain.models import (
    DEFAULT_SOURCES,
    Collection,
    CollectorConfig,
    DryRunReport,
    RunReport,
    SourceTrial,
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
    skipped,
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


def test_a_dry_run_prints_its_report_and_sends_nothing(
    service: CollectorService, sender: RecordingSender
) -> None:
    result = invoke(service, "run", "--dry-run", "--source", "github")
    assert result.exit_code == 0, result.output
    printed = json.loads(result.stdout)
    assert printed["dry_run"] is True
    (github,) = printed["results"]
    assert (github["source"], github["outcome"], github["complete"]) == (
        "github",
        "collected",
        True,
    )
    assert set(github) == {
        "source",
        "outcome",
        "detail",
        "complete",
        "counts",
        "errors",
        "usage",
        "snapshot_bytes",
        "duration_s",
    }
    assert sender.sent == []
    assert "snapshot_not_sent" in result.stderr


def test_a_dry_run_passes_the_config_and_the_sources_chosen_and_exits_1_on_a_failure() -> None:
    failed = DryRunReport(
        results=(
            SourceTrial(
                source="github",
                outcome="failed",
                detail="gh is not signed in",
                complete=None,
                counts={},
                errors=(),
                usage=None,
                snapshot_bytes=None,
                duration_s=0.5,
            ),
        )
    )
    use_cases = RecordingUseCases(trials=[failed])
    result = invoke(use_cases, "run", "--dry-run", "--config", "wide.toml", "--source", "github")
    assert result.exit_code == 1
    assert json.loads(result.stdout)["results"][0]["detail"] == "gh is not signed in"
    assert use_cases.dry_runs == [(Path("wide.toml"), ["github"])]
    assert use_cases.runs == []


def test_a_dry_run_cannot_be_watched() -> None:
    use_cases = RecordingUseCases()
    result = invoke(use_cases, "run", "--dry-run", "--watch")
    assert result.exit_code == 2
    assert "--dry-run" in result.stderr
    assert (use_cases.runs, use_cases.dry_runs, use_cases.configs) == ([], [], [])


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

    async def dry_run(
        self, path: Path | None = None, sources: Sequence[SourceName] | None = None
    ) -> DryRunReport:
        del path, sources
        msg = "a watch never asks for a dry run"
        raise NotImplementedError(msg)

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

    async def collect(self, config: CollectorConfig) -> Collection:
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
    """Whether ``pid`` is still in the process table: running, or exited and not yet reaped."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def killed(pid: int, *, within_s: float = 10.0) -> bool:
    """Whether ``pid`` has stopped running within ``within_s``: gone, or exited and unreaped.

    For a stop the collector may leave before it has reaped the command it killed (a second
    signal ends the clean-up: ``stoppable``). The command is then dead and whatever adopts it
    reaps it, which a container whose first process reaps nothing never does: the process id
    stays, as a zombie, and ``alive`` alone would call a killed command running.
    """
    deadline = time.monotonic() + within_s
    while alive(pid) and not _is_zombie(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


def _is_zombie(pid: int) -> bool:
    """Whether ``pid`` has exited and waits to be reaped (Linux's ``/proc``, else ``ps``)."""
    try:
        # The state is the first field after the command's name, which is in brackets.
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] == "Z"
    except OSError, IndexError:
        pass
    try:
        state = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] no shell: a fixed argv and a number
            ["ps", "-o", "stat=", "-p", str(pid)],  # ruff: ignore[start-process-with-partial-path] ps from PATH, in a test
            capture_output=True,
            text=True,
            check=False,
        ).stdout
    except OSError:
        return False
    return state.strip().startswith("Z")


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


FAILING_GH = """#!{python}
import os, sys
open(os.environ["GH_PID_FILE"], "a").write("x")
sys.exit(1)
"""
"""A ``gh`` that fails at once, and leaves a mark each time it is run."""


def collector_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gh: str, *mode: str
) -> tuple[subprocess.Popen[str], Path]:
    """The real command line over ``gh`` on its PATH; the file that ``gh`` writes to."""
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "gh").write_text(gh.format(python=sys.executable))
    (tools / "gh").chmod(0o755)
    marks = tmp_path / "gh.pid"
    monkeypatch.setenv("PATH", str(tools), prepend=os.pathsep)
    monkeypatch.setenv("GH_PID_FILE", str(marks))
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
    return collector, marks


def marked(collector: subprocess.Popen[str], marks: Path) -> str:
    """What ``gh`` wrote, once it has: the collector is slow to start on a busy host."""
    deadline = time.monotonic() + 180
    while not (marks.exists() and marks.read_text()):
        assert collector.poll() is None, collector.communicate()
        assert time.monotonic() < deadline, "gh was never started"
        time.sleep(0.02)
    return marks.read_text()


@pytest.mark.parametrize("stop", [signal.SIGTERM, signal.SIGHUP])
def test_a_watch_told_to_stop_between_two_rounds_stops(
    stop: signal.Signals, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No command is running: the round failed at once, and the watch waits out its interval."""
    collector, marks = collector_process(tmp_path, monkeypatch, FAILING_GH, "--watch")
    try:
        marked(collector, marks)
        assert collector.stdout is not None
        line = collector.stdout.readline()  # the round's report: the wait for the next began
        assert [result["outcome"] for result in json.loads(line)["results"]] == ["failed"]
        collector.send_signal(stop)
        stdout, stderr = collector.communicate(timeout=60)
        assert collector.returncode == 128 + stop, stderr
        assert stdout == ""  # no second round
        assert marks.read_text() == "x"
        assert f"stopped by {stop.name}" in stderr
        assert "Traceback" not in stderr
    finally:
        collector.kill()
        collector.wait()


@pytest.mark.parametrize("mode", [(), ("--watch",)])
def test_two_stop_signals_in_a_row_stop_the_collector_as_one_does(
    mode: tuple[str, ...], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second finds the run already stopping, or stopped: the exit is the first one's.

    The command is killed either way. Whether the collector also reaped it depends on where the
    second signal found the stop: one that arrives after the kill, while the collector waits to
    reap, ends that wait (a second signal ends a stuck clean-up), and the collector goes with
    its command dead and not yet reaped. So this holds ``killed``, not ``not alive``.
    """
    collector, marks = collector_process(tmp_path, monkeypatch, SLOW_GH, *mode)
    gh_pid = None
    try:
        gh_pid = int(marked(collector, marks))
        collector.send_signal(signal.SIGTERM)
        collector.send_signal(signal.SIGHUP)
        time.sleep(0.05)
        if collector.poll() is None:
            collector.send_signal(signal.SIGTERM)  # and one more, wherever the stop has got to
        _, stderr = collector.communicate(timeout=60)
        assert collector.returncode in {128 + signal.SIGTERM, 128 + signal.SIGHUP}, stderr
        assert killed(gh_pid)
        assert "stopped by SIG" in stderr
        assert "Traceback" not in stderr
    finally:
        collector.kill()
        collector.wait()
        if gh_pid is not None and alive(gh_pid):
            os.kill(gh_pid, signal.SIGKILL)


# --- a stop that is still cleaning up, and a second signal

STUCK_S = 60
"""How long the clean-up below would take: far longer than the test allows."""


@pytest.fixture
def stop_signals() -> Iterator[None]:
    """Give the stop signals back as they were: a stopped run leaves them ignored."""
    before = [signal.getsignal(signum) for signum in (signal.SIGTERM, signal.SIGHUP)]
    yield
    for signum, handler in zip((signal.SIGTERM, signal.SIGHUP), before, strict=True):
        signal.signal(signum, handler)


class Stuck:
    """A run whose clean-up does not end by itself, as a command that cannot be reaped."""

    def __init__(self, clean_up_s: float) -> None:
        self.clean_up_s = clean_up_s
        self.cleaning = 0
        self.cleaned = 0

    async def once(self) -> None:
        try:
            await asyncio.Event().wait()
        finally:
            self.cleaning += 1
            await asyncio.shield(asyncio.sleep(self.clean_up_s))
            self.cleaned += 1

    async def watch(self) -> None:
        """Shaped as ``--watch`` is: a clock per source, in a task group."""
        async with asyncio.TaskGroup() as clocks:
            clocks.create_task(self.once())
            clocks.create_task(self.once())


def stopped_after(run: Coroutine[object, object, None], *signals: signal.Signals) -> float:
    """Run ``run`` under ``stoppable`` and send it ``signals`` 0.3 s apart; how long it took."""

    async def main() -> None:
        loop = asyncio.get_running_loop()
        for turn, signum in enumerate(signals, start=1):
            loop.call_later(0.3 * turn, os.kill, os.getpid(), signum)
        await stoppable(run)

    started = time.monotonic()
    with pytest.raises(StoppedError) as raised:
        asyncio.run(main())
    assert raised.value.signum == signals[0]  # the first signal names the stop
    assert str(raised.value) == f"stopped by {signals[0].name}"
    return time.monotonic() - started


@pytest.mark.usefixtures("stop_signals")
@pytest.mark.parametrize("shape", ["once", "watch"])
def test_one_stop_signal_lets_the_clean_up_finish(shape: str) -> None:
    stuck = Stuck(clean_up_s=1)
    took = stopped_after(getattr(stuck, shape)(), signal.SIGTERM)
    tasks = 1 if shape == "once" else 2
    assert (stuck.cleaning, stuck.cleaned) == (tasks, tasks)
    assert took >= 1


@pytest.mark.usefixtures("stop_signals")
@pytest.mark.parametrize("shape", ["once", "watch"])
@pytest.mark.parametrize("second", [signal.SIGTERM, signal.SIGHUP])
def test_a_second_stop_signal_ends_a_clean_up_that_is_still_waiting(
    shape: str, second: signal.Signals
) -> None:
    """One run or a watch alike: the task group of a watch does not get to wait it out."""
    stuck = Stuck(clean_up_s=STUCK_S)
    took = stopped_after(getattr(stuck, shape)(), signal.SIGHUP, second)
    assert stuck.cleaning == (1 if shape == "once" else 2)  # the first signal began the clean-up
    assert stuck.cleaned == 0  # and the second did not wait for it
    assert took < STUCK_S / 2


@pytest.mark.usefixtures("stop_signals")
def test_a_stopped_run_ignores_the_stop_signals_from_then_on() -> None:
    """It is on its way out: a late signal must not end it with another exit code."""
    stopped_after(Stuck(clean_up_s=0).once(), signal.SIGTERM)
    assert signal.getsignal(signal.SIGTERM) == signal.SIG_IGN
    assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN


@pytest.mark.usefixtures("stop_signals")
def test_a_run_no_signal_stopped_leaves_the_signals_as_they_were() -> None:
    before = [signal.getsignal(signum) for signum in (signal.SIGTERM, signal.SIGHUP)]

    async def answer() -> int:
        return 7

    assert asyncio.run(stoppable(answer())) == 7
    assert [signal.getsignal(signum) for signum in (signal.SIGTERM, signal.SIGHUP)] == before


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
        sources=(FakeSource("github", skipped()),),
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
        sources=(FakeSource("github", skipped()),),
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


def test_the_module_builds_one_source_per_source_a_run_collects_by_default() -> None:
    """Whatever a source's adapter does, ``module.py`` builds it, in the contract's order. The
    system source is not one of them: it needs a key, and runs only when named (D21)."""
    sources = [build(clock=FixedClock(), runner=FakeRunner()) for build in SOURCE_BUILDERS]
    assert [source.name for source in sources] == list(DEFAULT_SOURCES)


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


# --- the collector service's wiring and its way out (design D20)


def test_with_a_token_directory_the_github_commands_go_to_the_api_and_the_rest_to_the_host(
    tmp_path: Path, github: FakeSource, sessions: FakeSource
) -> None:
    built: list[CommandRunner] = []

    def build(*, clock: Clock, runner: CommandRunner) -> SnapshotSource:
        del clock
        built.append(runner)
        return github if len(built) == 1 else sessions

    settings = CollectorSettings(
        config=tmp_path / "collector.toml",
        github_tokens_dir=tmp_path,
        github_proxy=HttpUrl("http://egress:3128"),
        app_via=HttpUrl("http://app:8000"),
    )
    build_module(settings, (build, build))
    assert [type(runner) for runner in built] == [GithubApiRunner, GithubApiRunner]
    host = asyncio.run(built[0].run([sys.executable, "-c", "print('the host ran it')"]))
    assert host.stdout == "the host ran it\n"
    look = ["gh", "api", "--hostname", "github.com", "--method", "GET", "rate_limit"]
    no_token = asyncio.run(built[0].run(look))
    assert no_token.stderr == "the token directory holds no token, or cannot be read"


def test_the_settings_of_the_service_are_unset_on_the_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "APP_VIA",
        "GITHUB_TOKENS_DIR",
        "GITHUB_API_URL",
        "GITHUB_PROXY",
        "GITHUB_API_PLAIN_HTTP_FOR_TESTS",
    ):
        monkeypatch.delenv(f"APP_MISSION_CONTROL_COLLECTOR_{name}", raising=False)
    settings = CollectorSettings()
    assert (settings.github_tokens_dir, settings.github_proxy, settings.app_via) == (
        None,
        None,
        None,
    )
    assert str(settings.github_api_url) == "https://api.github.com/"
    monkeypatch.setenv("APP_MISSION_CONTROL_COLLECTOR_GITHUB_TOKENS_DIR", "/run/github-tokens")
    assert CollectorSettings().github_tokens_dir == Path("/run/github-tokens")


def test_an_api_address_that_is_not_https_is_refused_unless_a_test_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A token sent to a plain-HTTP address would go in clear (design D20)."""
    monkeypatch.delenv(
        "APP_MISSION_CONTROL_COLLECTOR_GITHUB_API_PLAIN_HTTP_FOR_TESTS", raising=False
    )
    monkeypatch.setenv("APP_MISSION_CONTROL_COLLECTOR_GITHUB_API_URL", "http://github-fake:8080")
    with pytest.raises(ValidationError, match="must be an https address"):
        CollectorSettings()
    monkeypatch.setenv("APP_MISSION_CONTROL_COLLECTOR_GITHUB_API_PLAIN_HTTP_FOR_TESTS", "true")
    assert str(CollectorSettings().github_api_url) == "http://github-fake:8080/"
    monkeypatch.setenv("APP_MISSION_CONTROL_COLLECTOR_GITHUB_API_URL", "https://api.github.com")
    monkeypatch.delenv("APP_MISSION_CONTROL_COLLECTOR_GITHUB_API_PLAIN_HTTP_FOR_TESTS")
    assert CollectorSettings().github_api_plain_http_for_tests is False


def test_egress_refuses_an_allowlist_that_is_not_hosts_and_ports(
    service: CollectorService,
) -> None:
    result = invoke(service, "egress", "--allow", "api.github.com")
    assert result.exit_code == 2
    assert "--allow takes a host name and a port" in result.output
    assert invoke(service, "egress").exit_code == 2  # no allowlist at all


def test_egress_serves_its_allowlist_until_stopped(
    service: CollectorService, monkeypatch: pytest.MonkeyPatch
) -> None:
    served: list[tuple[frozenset[str], str, int]] = []

    async def serve(self: EgressProxy, host: str, port: int) -> None:
        served.append((self._allow, host, port))

    monkeypatch.setattr(EgressProxy, "serve", serve)
    result = invoke(service, "egress", "--allow", "API.github.com:443", "--port", "3128")
    assert result.exit_code == 0
    assert served == [(frozenset({"api.github.com:443"}), "0.0.0.0", 3128)]  # ruff: ignore[hardcoded-bind-all-interfaces] the command's default, read back

    async def stopped(self: EgressProxy, host: str, port: int) -> None:
        del self, host, port
        raise StoppedError(signal.SIGTERM)

    monkeypatch.setattr(EgressProxy, "serve", stopped)
    result = invoke(service, "egress", "--allow", "api.github.com:443")
    assert result.exit_code == 128 + signal.SIGTERM
    assert "stopped by SIGTERM" in result.output
