"""The probe: valid for the Mac's Python 3.9, pinned by its hash, and right about what the Mac's
tools print (recorded output with invented numbers, ``mac_output.py``)."""

import ast
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app_mission_control.modules.collector.adapters import (
    mac_probe,
)
from app_mission_control.modules.collector.adapters.system import (
    PROBE,
    PROBE_FAILED_EXIT,
    REFUSED_EXIT,
    ProbeReport,
)
from tests.local_scripts import local_script
from tests.modules.collector.mac_output import SESSIONS, SWAP, TOP, VM_STAT

SYSTEM_PY = local_script("system")
MAX_PROBE_BYTES = 262144
SHA256 = "5c9479126972feab0e574375ed6ed79feea60ed4e28aeeda727ffe01ff8dc28c"
"""Changing the probe changes this, and stops the source on the Mac until its authorized_keys line
is replaced with what `make system-authorized-key` prints: say so in the pull request."""

PRINTED = {"/usr/bin/top": TOP, "/usr/bin/vm_stat": VM_STAT, "/usr/sbin/sysctl": SWAP}


@pytest.fixture
def mac(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """What each of the Mac's tools prints to the probe; a test changes it."""
    printed = {**PRINTED, "ccs": SESSIONS}
    monkeypatch.setattr(mac_probe, "run", lambda *argv: printed[argv[0]])
    return printed


def test_the_probe_is_the_one_the_mac_was_told_to_run() -> None:
    assert hashlib.sha256(PROBE.read_bytes()).hexdigest() == SHA256


def test_the_probe_is_python_3_9_and_fits_the_gate() -> None:
    source = PROBE.read_bytes()
    assert len(source) < MAX_PROBE_BYTES
    tree = ast.parse(source, feature_version=(3, 9))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert imported <= sys.stdlib_module_names
    assert not [node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]


def test_the_report_is_numbers_and_session_ids(
    mac: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert mac
    assert mac_probe.main() == 0
    out = capsys.readouterr().out
    report = ProbeReport.model_validate_json(out)
    page = 16384
    assert report.cpu_idle_percent == 57.5  # the second sample's
    assert report.memory_compressed_bytes == 190_000 * page
    assert report.memory_used_bytes == (600_000 - 10_000 + 200_000 + 190_000) * page
    assert (report.swap_total_bytes, report.swap_used_bytes) == (4096 << 20, 2049 << 19)
    assert report.processes == (
        (100, 1, 120.5, 1500 << 20),
        (0, 0, 107.0, 78 << 20),
        (101, 100, 4.5, 400 << 20),
        (200, 101, 10.0, 600 << 20),
        (201, 200, 3.0, 9296 << 10),
        (300, 1, 50.0, 2 << 30),
    )
    assert report.sessions == (("s-outer", 100), ("s-inner", 200), ("s-gone", 999))
    assert report.sessions_whole
    assert "invented" not in out  # neither a session's name nor its path


@pytest.mark.parametrize(
    "printed",
    ["", "not JSON", "[]", '{"sessions": [], "sources": {"process table": "timed out"}}'],
)
def test_sessions_that_cannot_all_be_listed_are_said_not_hidden(
    mac: dict[str, str], capsys: pytest.CaptureFixture[str], printed: str
) -> None:
    mac["ccs"] = printed
    assert mac_probe.main() == 0
    report = json.loads(capsys.readouterr().out)
    assert (report["sessions"], report["sessions_whole"]) == ([], False)


@pytest.mark.parametrize("tool", sorted(PRINTED))
def test_a_tool_the_probe_cannot_read_is_a_failure_that_repeats_nothing(
    mac: dict[str, str], capsys: pytest.CaptureFixture[str], tool: str
) -> None:
    mac[tool] = "something private"
    assert mac_probe.main() == PROBE_FAILED_EXIT
    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith("probe failed: ")
    assert "private" not in err


def gated(sent: bytes, home: Path) -> subprocess.CompletedProcess[bytes]:
    """The forced command as the Mac runs it, through a shell, with this interpreter."""
    command = SYSTEM_PY.gate(PROBE.read_bytes()).replace("/usr/bin/python3", sys.executable, 1)
    return subprocess.run(  # ruff: ignore[subprocess-popen-with-shell-equals-true] sshd hands a forced command to the user's shell
        command, shell=True, input=sent, capture_output=True, check=False, env={"HOME": str(home)}
    )


def test_the_gate_runs_the_real_probe_and_refuses_any_other(tmp_path: Path) -> None:
    """The bytes that ship reach the probe's own code: here, off a Mac, that is its failure to
    find top. One byte more, one less, or nothing at all is refused before anything runs."""
    real = PROBE.read_bytes()
    ran = gated(real, tmp_path)
    assert (ran.returncode, ran.stdout) == (PROBE_FAILED_EXIT, b"")
    assert ran.stderr.startswith(b"probe failed: ")
    for altered in (real + b"\n", real[:-1], b"print('mine')", b"", real + b"#" * MAX_PROBE_BYTES):
        refused = gated(altered, tmp_path)
        assert (refused.returncode, refused.stdout) == (REFUSED_EXIT, b"")
        assert refused.stderr.decode().strip() == "refused"
