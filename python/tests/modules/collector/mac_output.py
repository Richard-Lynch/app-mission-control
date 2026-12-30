"""What the Mac's own tools print, recorded and then made up: the format is macOS 27's, and every
number, id and name is invented."""

TOP = """\
Processes: 6 total, 2 running, 4 sleeping, 40 threads
2026/01/01 12:00:40
Load Avg: 4.12, 3.87, 3.50
CPU usage: 9.9% user, 9.9% sys, 80.20% idle
SharedLibs: 500M resident, 100M data, 40M linkedit.
MemRegions: 9000 total, 9G resident, 300M private, 2G shared.
PhysMem: 21G used (3G wired, 3G compressor), 11G unused.
VM: 90T vsize, 5G framework vsize, 1(0) swapins, 2(0) swapouts.
Networks: packets: 1/1M in, 1/1M out.
Disks: 1/1G read, 1/1G written.

PID    PPID  %CPU MEM
100    1     0.0  1M
200    100   0.0  1M

Processes: 6 total, 3 running, 3 sleeping, 40 threads
2026/01/01 12:00:42
Load Avg: 4.12, 3.87, 3.50
CPU usage: 30.25% user, 12.25% sys, 57.50% idle
SharedLibs: 500M resident, 100M data, 40M linkedit.
MemRegions: 9000 total, 9G resident, 300M private, 2G shared.
PhysMem: 21G used (3G wired, 3G compressor), 11G unused.
VM: 90T vsize, 5G framework vsize, 1(0) swapins, 2(0) swapouts.
Networks: packets: 1/1M in, 1/1M out.
Disks: 1/1G read, 1/1G written.

PID    PPID  %CPU  MEM
100    1     120.5 1500M+
0      0     107.0 78M-
101*   100   4.5   400M
200    101   10.0  600M
201    200   3.0   9296K+
300    1     50.0  2G
"""
VM_STAT = """\
Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                   5000.
Pages active:                               400000.
Pages inactive:                             390000.
Pages speculative:                            2000.
Pages throttled:                                 0.
Pages wired down:                           200000.
Pages purgeable:                             10000.
"Translation faults":                   1234567890.
Pages copy-on-write:                       1234567.
File-backed pages:                          150000.
Anonymous pages:                            600000.
Pages stored in compressor:                 900000.
Pages occupied by compressor:               190000.
"""
SWAP = "total = 4096.00M  used = 1024.50M  free = 3071.50M  (encrypted)\n"
SESSIONS = """\
{"sessions": [
  {"session_id": "s-outer", "pid": 100, "name": "invented name", "cwd": "/invented/path"},
  {"session_id": "s-inner", "pid": 200, "name": "another", "cwd": "/invented/path"},
  {"session_id": "s-ended", "pid": null},
  {"session_id": "s-gone", "pid": 999}
], "sources": {"claude agents --json (a1)": "ok", "process table": "ok", "another": "failed"}}
"""
