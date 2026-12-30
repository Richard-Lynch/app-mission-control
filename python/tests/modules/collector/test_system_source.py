"""The system source: what it asks ssh for, what it makes of the probe's answer, and that a
failure is said in its own words. Every number and id is invented."""

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from app_mission_control.modules.collector.adapters import (
    mac_probe,
)
from app_mission_control.modules.collector.adapters.command import (
    SubprocessRunner,
)
from app_mission_control.modules.collector.adapters.system import (
    HOST_KEY_REFUSED,
    KEY_REFUSED,
    MAX_ANSWER_CHARS,
    NO_ANSWER,
    NO_KEY_DIRECTORY,
    NOT_AN_ANSWER,
    NOT_CONFIGURED,
    PROBE_FAILED,
    PROBE_REFUSED,
    SESSIONS_UNREAD,
    UNREACHABLE,
    SystemSource,
    owners,
)
from app_mission_control.modules.collector.domain.models import (
    CollectorConfig,
    CommandResult,
)
from app_mission_control.modules.collector.module import (
    build_module,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandError,
    SourceError,
)
from app_mission_control.modules.snapshots.ports.models import (
    SystemData,
    SystemUsage,
)
from tests.conftest import changed
from tests.modules.collector.mac_output import SESSIONS, SWAP, TOP, VM_STAT

CONFIG = CollectorConfig.model_validate(
    {"app_url": "http://127.0.0.1:9", "system": {"user": "example"}}
)
SSH_DIR = Path("/invented/ssh")
GIB = 1 << 30


class FakeSsh:
    """A command runner that answers one result, and keeps what it was asked."""

    def __init__(self, result: CommandResult | CommandError) -> None:
        self._result = result
        self.asked: list[tuple[list[str], float]] = []

    async def run(self, argv: Sequence[str], *, timeout_s: float = 60.0) -> CommandResult:
        self.asked.append((list(argv), timeout_s))
        if isinstance(self._result, CommandError):
            raise self._result
        return self._result


def source(result: CommandResult | CommandError, ssh_dir: Path | None = SSH_DIR) -> SystemSource:
    return SystemSource(runner=FakeSsh(result), ssh_dir=ssh_dir, proxy="system-egress:3128")


def ended(returncode: int, stdout: str, stderr: str) -> CommandResult:
    return CommandResult(returncode=returncode, stdout=stdout, stderr=stderr)


def answer(document: object) -> CommandResult:
    return CommandResult(returncode=0, stdout=json.dumps(document), stderr="")


@pytest.fixture
def printed(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """What the real probe prints over the recorded output of the Mac's tools."""
    tools = {
        "/usr/bin/top": TOP,
        "/usr/bin/vm_stat": VM_STAT,
        "/usr/sbin/sysctl": SWAP,
        "ccs": SESSIONS,
    }
    monkeypatch.setattr(mac_probe, "run", lambda *argv: tools[argv[0]])
    document: object = json.loads(json.dumps(mac_probe.report()))
    assert isinstance(document, dict)
    return {**document, "cpu_count": 10, "memory_total_bytes": 32 * GIB}


@pytest.mark.anyio
async def test_each_process_counts_once_for_its_nearest_session(printed: dict[str, object]) -> None:
    collected = await source(answer(printed)).collect(CONFIG)
    assert (collected.complete, collected.errors) == (True, ())
    data = collected.data
    assert isinstance(data, SystemData)
    # s-inner runs in s-outer's tree and keeps its own; s-gone has no process to measure.
    assert {session.session_id: session.model_dump() for session in data.sessions} == {
        "s-outer": {
            "session_id": "s-outer",
            "cpu_percent": 12.5,  # (120.5 + 4.5) percent of a core, over ten cores
            "memory_bytes": 1900 << 20,
            "processes": 2,
        },
        "s-inner": {
            "session_id": "s-inner",
            "cpu_percent": 1.3,
            "memory_bytes": (600 << 20) + (9296 << 10),
            "processes": 2,
        },
    }
    assert data.other == SystemUsage(
        cpu_percent=15.7, memory_bytes=(78 << 20) + 2 * GIB, processes=2
    )
    assert (data.machine.cpu_percent, data.machine.cpu_count) == (42.5, 10)


@pytest.mark.anyio
async def test_a_part_read_a_moment_after_its_whole_never_passes_it(
    printed: dict[str, object],
) -> None:
    over = {
        "memory_used_bytes": 40 * GIB,
        "memory_compressed_bytes": 41 * GIB,
        "swap_total_bytes": 0,
        "swap_used_bytes": 1,
    }
    data = (await source(answer({**printed, **over})).collect(CONFIG)).data
    assert isinstance(data, SystemData)
    assert data.machine.memory_used_bytes == data.machine.memory_compressed_bytes == 32 * GIB
    assert data.machine.swap_used_bytes == 0


@pytest.mark.anyio
async def test_sessions_not_all_listed_are_a_partial_snapshot(printed: dict[str, object]) -> None:
    unread = {**printed, "sessions": [], "sessions_whole": False}
    collected = await source(answer(unread)).collect(CONFIG)
    assert collected.complete is False
    assert [error.message for error in collected.errors] == [SESSIONS_UNREAD]
    assert isinstance(collected.data, SystemData)
    assert collected.data.sessions == []
    assert collected.data.other.processes == 6


def test_a_loop_of_parents_ends_and_belongs_to_no_session() -> None:
    loop = [(1, 2, 0.0, 0), (2, 1, 0.0, 0), (3, 2, 0.0, 0), (4, 4, 0.0, 0), (5, 4, 0.0, 0)]
    assert owners(loop, {}) == dict.fromkeys(range(1, 6))
    assert owners(loop, {2: "s"}) == {1: "s", 2: "s", 3: "s", 4: None, 5: None}


@pytest.mark.anyio
async def test_ssh_is_asked_for_one_pinned_host_with_one_key_and_no_shell(
    printed: dict[str, object],
) -> None:
    ssh = FakeSsh(answer(printed))
    await SystemSource(runner=ssh, ssh_dir=SSH_DIR, proxy="system-egress:3128").collect(CONFIG)
    ((argv, _),) = ssh.asked
    assert argv[:4] == ["ssh", "-F", "none", "-T"]
    assert argv[-9:] == [
        "-i", "/invented/ssh/id_ed25519", "-l", "example", "-p", "22",
        "--", "host.docker.internal", "/usr/bin/false",
    ]  # fmt: skip
    options = {argv[at + 1] for at, word in enumerate(argv) if word == "-o"}
    assert {
        "BatchMode=yes",
        "StrictHostKeyChecking=yes",
        "UserKnownHostsFile=/invented/ssh/known_hosts",
        "GlobalKnownHostsFile=/dev/null",
        "IdentitiesOnly=yes",
        "IdentityAgent=none",
        "ForwardAgent=no",
        "ClearAllForwardings=yes",
        "ProxyCommand=nc -X connect -x system-egress:3128 %h %p",
    } <= options


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("result", "said"),
    [
        (ended(255, "", "Host key verification failed. SECRET"), HOST_KEY_REFUSED),
        (ended(255, "", "SECRET: Permission denied (publickey)."), KEY_REFUSED),
        (ended(255, "", "connect to SECRET: refused"), UNREACHABLE),
        (ended(1, "", "refused"), PROBE_REFUSED),
        (ended(3, "", "probe failed: SECRET"), PROBE_FAILED),
        (ended(127, "SECRET", "no python3"), NOT_AN_ANSWER),
        (ended(0, "SECRET", ""), NOT_AN_ANSWER),
        (ended(0, " " * (MAX_ANSWER_CHARS + 1), ""), NOT_AN_ANSWER),
        (CommandError("ssh SECRET did not finish"), NO_ANSWER),
    ],
)
async def test_a_failure_is_said_in_fixed_words(
    result: CommandResult | CommandError, said: str
) -> None:
    with pytest.raises(SourceError) as raised:
        await source(result).collect(CONFIG)
    assert str(raised.value) == said


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("host",), "a-name"),  # nothing the shape does not have
        (("probe",), 2),
        (("cpu_count",), 0),
        (("cpu_idle_percent",), 101.0),
        (("memory_total_bytes",), -1),
        (("disk_free_bytes",), "1"),
        (("processes",), []),
        (("processes", 0, 1), -1),
        (("sessions", 0, 0), "a name with spaces"),
    ],
)
async def test_an_answer_outside_the_shape_or_its_bounds_is_refused_whole(
    printed: dict[str, object], path: tuple[str | int, ...], value: object
) -> None:
    with pytest.raises(SourceError, match=NOT_AN_ANSWER):
        await source(answer(changed(printed, path, value))).collect(CONFIG)


@pytest.mark.anyio
async def test_a_source_that_is_not_set_up_says_so_and_runs_nothing() -> None:
    bare = CollectorConfig.model_validate({"app_url": "http://127.0.0.1:9"})
    never = CommandError("never run")
    with pytest.raises(SourceError, match=r"no \[system\] section"):
        await source(never).collect(bare)
    with pytest.raises(SourceError) as raised:
        await source(never, ssh_dir=None).collect(CONFIG)
    assert str(raised.value) == NO_KEY_DIRECTORY
    assert NOT_CONFIGURED != NO_KEY_DIRECTORY


@pytest.mark.parametrize("name", ["-oProxyCommand=x", "a b", "", "a;b"])
def test_neither_the_user_nor_the_host_can_be_an_option(name: str) -> None:
    for field in ("user", "host"):
        with pytest.raises(ValueError, match=field):
            CollectorConfig.model_validate(
                {"app_url": "http://127.0.0.1:9", "system": {"user": "example", field: name}}
            )


@pytest.mark.anyio
async def test_a_runner_with_an_input_hands_it_to_each_command() -> None:
    runner = SubprocessRunner(stdin=b"the probe")
    for _ in range(2):
        assert (await runner.run(["cat"])).stdout == "the probe"


def test_the_app_builds_the_module_with_the_probe_it_ships() -> None:
    assert build_module().name == "collector"
