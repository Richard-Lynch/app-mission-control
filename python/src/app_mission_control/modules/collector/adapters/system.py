"""The ``system`` source: this Mac's resources and each live session's share (design D21).

A container cannot see the Mac's processes, so each run asks the Mac over SSH: the probe
(``mac_probe.py``) goes in on ssh's stdin, one line of JSON comes back, and nothing stays there.
The key it signs in with can run that probe and nothing else (its authorized_keys line pins the
probe's hash); the Mac's host key is pinned in a ``known_hosts`` of the key's own directory.

What the probe prints is held to a shape and to bounds before anything is made of it. A failure
is one of this file's own sentences: what ssh or the probe wrote on stderr is read for which one,
and never repeated.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, ValidationError

from app_mission_control.modules.collector.domain.base import (
    Model,
)
from app_mission_control.modules.collector.domain.models import (
    Collection,
    CollectorConfig,
    CommandResult,
)
from app_mission_control.modules.collector.domain.system_config import (
    SystemConfig,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandError,
    CommandRunner,
    SourceError,
)
from app_mission_control.modules.snapshots.ports.models import (
    MAX_BYTES,
    MAX_CPUS,
    MAX_LOAD,
    MAX_PROCESSES,
    SafeName,
    SnapshotError,
    SystemData,
    SystemMachine,
    SystemSession,
    SystemUsage,
)

PROBE = Path(__file__).with_name("mac_probe.py")
KEY_FILE = "id_ed25519"
KNOWN_HOSTS_FILE = "known_hosts"
TIMEOUT_S = 75.0
"""Above what the probe's own commands may take together, so it is the probe that gives up."""
MAX_ANSWER_CHARS = 2_000_000
MAX_CPU_OF_A_CORE = 100.0 * MAX_CPUS
REFUSED_EXIT = 1
PROBE_FAILED_EXIT = 3
SSH_FAILED_EXIT = 255
TARGET = "sessions"
"""What an error of a partial snapshot is about."""

NOT_CONFIGURED = "the collector's config file has no [system] section"
NO_KEY_DIRECTORY = (
    "the system source runs in the local run's own service, which has the SSH key: "
    "`make local-up` starts it"
)
HOST_KEY_REFUSED = "the Mac's SSH host key is not the one pinned in known_hosts"
KEY_REFUSED = "the Mac refused the SSH key"
UNREACHABLE = "the Mac could not be reached over SSH"
PROBE_REFUSED = (
    "the Mac refused the probe: its authorized_keys line is missing its forced command or is "
    "for another version of the probe; `make system-authorized-key` prints the current one"
)
PROBE_FAILED = "the probe could not measure the Mac"
NOT_AN_ANSWER = "the Mac's answer is not the probe's"
NO_ANSWER = "the Mac gave no answer in time, or ssh could not be started"
SESSIONS_UNREAD = (
    "not every session could be listed on the Mac: what the missing ones use is counted "
    "outside the sessions"
)

Bytes = Annotated[int, Field(strict=True, ge=0, le=MAX_BYTES)]
Pid = Annotated[int, Field(strict=True, ge=0, le=2**31)]
OfACore = Annotated[float, Field(strict=True, ge=0, le=MAX_CPU_OF_A_CORE, allow_inf_nan=False)]
OneLoad = Annotated[float, Field(strict=True, ge=0, le=MAX_LOAD, allow_inf_nan=False)]
Process = tuple[Pid, Pid, OfACore, Bytes]
"""A process: its id, its parent's, its CPU as a share of one core, its memory footprint."""


class ProbeReport(Model):
    """What the probe prints, and nothing more: an unknown field is refused."""

    probe: Literal[1]
    cpu_count: Annotated[int, Field(strict=True, ge=1, le=MAX_CPUS)]
    cpu_idle_percent: Annotated[float, Field(strict=True, ge=0, le=100, allow_inf_nan=False)]
    load: tuple[OneLoad, OneLoad, OneLoad]
    memory_total_bytes: Bytes
    memory_used_bytes: Bytes
    memory_compressed_bytes: Bytes
    swap_total_bytes: Bytes
    swap_used_bytes: Bytes
    disk_total_bytes: Bytes
    disk_free_bytes: Bytes
    processes: Annotated[tuple[Process, ...], Field(min_length=1, max_length=MAX_PROCESSES)]
    sessions: tuple[tuple[SafeName, Pid], ...]
    sessions_whole: bool


def owners(processes: Sequence[Process], sessions: Mapping[int, str]) -> dict[int, str | None]:
    """The session each process belongs to, by pid: its nearest ancestor's, itself included.

    So a session started from within another's tree keeps its own processes, and each process
    is counted once. None is a process in no session's tree.
    """
    parent_of = {pid: parent for pid, parent, _, _ in processes}
    found: dict[int, str | None] = {}
    for start in parent_of:
        path: list[int] = []
        pid = start
        while pid in parent_of and pid not in found and pid not in sessions and pid not in path:
            path.append(pid)
            pid = parent_of[pid]
        found |= dict.fromkeys([*path, start], sessions.get(pid, found.get(pid)))
    return found


def _usage(processes: Sequence[Process], cpu_count: int) -> SystemUsage:
    """The sum over ``processes``, its CPU as a share of the whole Mac."""
    return SystemUsage(
        cpu_percent=min(100.0, round(sum(cpu for _, _, cpu, _ in processes) / cpu_count, 1)),
        memory_bytes=min(MAX_BYTES, sum(memory for _, _, _, memory in processes)),
        processes=len(processes),
    )


def split(report: ProbeReport) -> SystemData:
    """The report as the contract has it: the Mac's totals, each session's share, and the rest."""
    running = {pid for pid, _, _, _ in report.processes}
    # The first row of an id or a process stands. A session whose process ended before the
    # processes were read has no share to tell, which is not the same as a share of zero.
    by_pid: dict[int, str] = {}
    for session_id, pid in report.sessions:
        if pid in running and pid not in by_pid and session_id not in by_pid.values():
            by_pid[pid] = session_id
    owned = owners(report.processes, by_pid)
    shares: dict[str | None, list[Process]] = {session_id: [] for session_id in by_pid.values()}
    for process in report.processes:
        shares.setdefault(owned[process[0]], []).append(process)
    rest = shares.pop(None, [])
    used = min(report.memory_used_bytes, report.memory_total_bytes)
    return SystemData(
        machine=SystemMachine(
            cpu_percent=round(100.0 - report.cpu_idle_percent, 1),
            cpu_count=report.cpu_count,
            load_1m=round(report.load[0], 2),
            load_5m=round(report.load[1], 2),
            load_15m=round(report.load[2], 2),
            memory_total_bytes=report.memory_total_bytes,
            # Each was read at its own moment, so a part can pass its whole by a little.
            memory_used_bytes=used,
            memory_compressed_bytes=min(report.memory_compressed_bytes, used),
            swap_total_bytes=report.swap_total_bytes,
            swap_used_bytes=min(report.swap_used_bytes, report.swap_total_bytes),
            disk_total_bytes=report.disk_total_bytes,
            disk_free_bytes=min(report.disk_free_bytes, report.disk_total_bytes),
        ),
        sessions=[
            SystemSession(session_id=session_id, **_usage(share, report.cpu_count).model_dump())
            for session_id, share in shares.items()
            if session_id is not None
        ],
        other=_usage(rest, report.cpu_count),
    )


def ssh_command(config: SystemConfig, ssh_dir: Path, proxy: str | None) -> list[str]:
    """The ssh command that runs the probe: one key, one pinned host, no prompt, no forwarding.

    The command it asks for is ``false``: the key's forced command runs in its place. Were the
    key's line ever without one, the Mac would run ``false``, and not a shell over the probe.
    """
    options = [
        "BatchMode=yes",
        "IdentitiesOnly=yes",
        "IdentityAgent=none",
        "PreferredAuthentications=publickey",
        "StrictHostKeyChecking=yes",
        f"UserKnownHostsFile={ssh_dir / KNOWN_HOSTS_FILE}",
        "GlobalKnownHostsFile=/dev/null",
        "UpdateHostKeys=no",
        "ForwardAgent=no",
        "ForwardX11=no",
        "ClearAllForwardings=yes",
        "ConnectTimeout=15",
        "ServerAliveInterval=15",
        "ServerAliveCountMax=3",
        "LogLevel=ERROR",
    ]
    if proxy is not None:
        options.append(f"ProxyCommand=nc -X connect -x {proxy} %h %p")
    return [
        "ssh",
        "-F",
        "none",
        "-T",
        *(part for option in options for part in ("-o", option)),
        "-i",
        str(ssh_dir / KEY_FILE),
        "-l",
        config.user,
        "-p",
        "22",
        "--",
        config.host,
        "/usr/bin/false",
    ]


def _failure(result: CommandResult) -> str:
    """Why a run failed, in this file's words; ssh's own only pick which."""
    if result.returncode == REFUSED_EXIT:
        return PROBE_REFUSED
    if result.returncode == PROBE_FAILED_EXIT:
        return PROBE_FAILED
    if result.returncode != SSH_FAILED_EXIT:
        return NOT_AN_ANSWER
    if "Host key verification failed" in result.stderr:
        return HOST_KEY_REFUSED
    return KEY_REFUSED if "Permission denied" in result.stderr else UNREACHABLE


class SystemSource:
    """Implements ``SnapshotSource`` for ``system``."""

    name: Literal["system"] = "system"

    def __init__(
        self, *, runner: CommandRunner, ssh_dir: Path | None, proxy: str | None = None
    ) -> None:
        """``runner`` hands each command it starts the probe on stdin (``module.py``).

        ``ssh_dir`` holds the key and ``known_hosts``; None is a place that has none, where the
        source cannot run. ``proxy`` is the way out, as ``host:port``.
        """
        self._runner = runner
        self._ssh_dir = ssh_dir
        self._proxy = proxy

    async def collect(self, config: CollectorConfig) -> Collection:
        """Measure the Mac once.

        Returns:
            Its totals and each live session's share; not ``complete`` when the sessions could
            not all be listed.

        Raises:
            SourceError: The source is not set up, or the Mac gave no measurement: nothing is
                sent, so the app keeps its last snapshot, which goes stale.
        """
        if config.system is None:
            raise SourceError(NOT_CONFIGURED)
        if self._ssh_dir is None:
            raise SourceError(NO_KEY_DIRECTORY)
        command = ssh_command(config.system, self._ssh_dir, self._proxy)
        try:
            result = await self._runner.run(command, timeout_s=TIMEOUT_S)
        except CommandError as error:
            raise SourceError(NO_ANSWER) from error
        if result.returncode != 0:
            raise SourceError(_failure(result))
        if len(result.stdout) > MAX_ANSWER_CHARS:
            raise SourceError(NOT_AN_ANSWER)
        try:
            report = ProbeReport.model_validate_json(result.stdout)
        except ValidationError:
            # Its text quotes the answer: the fixed words are all that is said.
            raise SourceError(NOT_AN_ANSWER) from None
        unread = SnapshotError(target=TARGET, message=SESSIONS_UNREAD)
        return Collection(
            data=split(report),
            complete=report.sessions_whole,
            errors=() if report.sessions_whole else (unread,),
        )
