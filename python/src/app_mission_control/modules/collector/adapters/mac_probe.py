"""The probe: what the system source runs on the Mac (design D21). Prints one line of JSON.

No file of it is ever on the Mac: the collector sends these bytes over SSH's stdin on each run,
and the key's forced command runs them only when their sha256 is the one in its authorized_keys
line. So **a change to this file, a comment included, needs that line replaced**:
`make system-authorized-key` prints the new one, and a test pins the hash so that no change is
made by accident.

It is not imported by the app. It runs on the Mac's own /usr/bin/python3: Python 3.9, standard
library only (`ruff.toml` holds this one file to 3.9).

It prints numbers and session ids, and nothing else: no process's name, command line or path, no
user, no session's name. Exit code 3 is a measurement that failed.
"""

import json
import os
import re
import shutil
import subprocess
import sys

VERSION = 1
FAILED = 3
TIMEOUT_S = 15
# A shell that is not a login shell has none of these, and the sessions tool runs others.
TOOL_DIRS = ("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin")
SYSTEM_DIRS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
UNITS = {"B": 1, "K": 1 << 10, "M": 1 << 20, "G": 1 << 30, "T": 1 << 40}
NUMBER = r"([0-9]+(?:\.[0-9]+)?)"
# PID, PPID, %CPU, MEM: a number can carry a mark of what changed since the last sample.
ROW = re.compile(
    rf"\s*([0-9]+)[*+-]?\s+([0-9]+)[*+-]?\s+{NUMBER}[*+-]?\s+{NUMBER}([BKMGT])[*+-]?\s*"
)
IDLE = rf"CPU usage:.*?{NUMBER}% idle"
SWAP = rf"total = {NUMBER}([BKMGT])\s+used = {NUMBER}([BKMGT])"
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
# The sessions tool's sources that say which sessions run, and as which process.
LISTINGS = ("claude agents --json", "process table")


def run(*argv):
    """What a command printed, whatever its exit code."""
    path = os.pathsep.join([os.path.expanduser(d) for d in TOOL_DIRS] + list(SYSTEM_DIRS))
    return subprocess.run(
        argv,
        env={**os.environ, "PATH": path},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=TIMEOUT_S,
        check=False,
    ).stdout.decode("utf-8", "replace")


def find(pattern, text):
    """What ``pattern`` found; a tool that printed something else is a measurement that failed."""
    found = re.search(pattern, text, re.MULTILINE)
    if found is None:
        raise ValueError("a tool printed something else")
    return found


def size(number, unit):
    return int(float(number) * UNITS[unit])


def processes(text):
    """The idle share and the processes of top's second sample (the first has no CPU yet)."""
    samples = re.split(r"^Processes:", text, flags=re.MULTILINE)[1:]
    if len(samples) != 2:
        raise ValueError("top did not give two samples")
    rows = [row for row in map(ROW.fullmatch, samples[1].splitlines()) if row]
    return float(find(IDLE, samples[1]).group(1)), [
        [int(row[1]), int(row[2]), float(row[3]), size(row[4], row[5])] for row in rows
    ]


def memory(text):
    """Used memory as Activity Monitor counts it (app, wired, compressed), and the compressed."""
    page = int(find(r"page size of ([0-9]+) bytes", text).group(1))

    def pages(name):
        return int(find(rf"^{name}:\s+([0-9]+)\.", text).group(1)) * page

    compressed = pages("Pages occupied by compressor")
    app = max(0, pages("Anonymous pages") - pages("Pages purgeable"))
    return app + pages("Pages wired down") + compressed, compressed


def sessions(text):
    """`[session id, pid]` of each session with a process, and whether all could be listed."""
    listing = json.loads(text)
    found = [
        [row["session_id"], row["pid"]]
        for row in listing["sessions"]
        if type(row.get("pid")) is int
        and row["pid"] > 0
        and SESSION_ID.fullmatch(str(row.get("session_id")))
    ]
    whole = all(
        status in ("ok", "not present")
        for source, status in listing.get("sources", {}).items()
        if source.startswith(LISTINGS)
    )
    return found, whole


def listed():
    """The sessions, or none and "not whole": the Mac's own numbers are still worth sending."""
    try:
        return sessions(run("ccs", "list", "--json", "--all"))
    except Exception:
        return [], False


def report():
    found, whole = listed()
    idle, table = processes(run("/usr/bin/top", "-l", "2", "-s", "1", "-stats", "pid,ppid,cpu,mem"))
    used, compressed = memory(run("/usr/bin/vm_stat"))
    swap = find(SWAP, run("/usr/sbin/sysctl", "-n", "vm.swapusage"))
    disk = shutil.disk_usage(os.path.expanduser("~"))
    return {
        "probe": VERSION,
        "cpu_count": os.cpu_count(),
        "cpu_idle_percent": idle,
        "load": list(os.getloadavg()),
        "memory_total_bytes": os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"),
        "memory_used_bytes": used,
        "memory_compressed_bytes": compressed,
        "swap_total_bytes": size(swap[1], swap[2]),
        "swap_used_bytes": size(swap[3], swap[4]),
        "disk_total_bytes": disk.total,
        "disk_free_bytes": disk.free,
        "processes": table,
        "sessions": found,
        "sessions_whole": whole,
    }


def main():
    try:
        line = json.dumps(report())
    except Exception as error:
        # Its type alone: its text can hold what a tool printed.
        sys.stderr.write("probe failed: " + type(error).__name__ + "\n")
        return FAILED
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
