"""The command runner, against real child processes (this interpreter)."""

import asyncio
import os
import sys
import time
from pathlib import Path

import pytest

from app_mission_control.modules.collector.adapters.command import (
    MAX_OUTPUT_BYTES,
    SubprocessRunner,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandError,
)


def python(code: str) -> list[str]:
    return [sys.executable, "-c", code]


@pytest.mark.anyio
async def test_a_command_answers_with_its_exit_code_and_what_it_wrote() -> None:
    code = "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"
    result = await SubprocessRunner().run(python(code))
    assert (result.returncode, result.stdout, result.stderr) == (3, "out\n", "err\n")


@pytest.mark.anyio
async def test_a_command_reads_no_input_and_no_shell_reads_its_arguments() -> None:
    code = "import sys; print(repr(sys.stdin.read()), sys.argv[1])"
    result = await SubprocessRunner().run([*python(code), "$HOME; echo no"])
    assert (result.returncode, result.stdout) == (0, "'' $HOME; echo no\n")


@pytest.mark.anyio
async def test_output_that_is_not_utf8_is_still_an_answer() -> None:
    result = await SubprocessRunner().run(python("import sys; sys.stdout.buffer.write(b'a\\xffb')"))
    assert result.stdout == "a�b"


@pytest.mark.anyio
@pytest.mark.parametrize("argv", [["no-such-command-for-the-collector"], []])
async def test_a_command_that_cannot_be_started_is_an_error_naming_it(argv: list[str]) -> None:
    with pytest.raises(CommandError, match="could not be started") as raised:
        await SubprocessRunner().run(argv)
    assert str(raised.value).startswith(argv[0] if argv else "(no command)")


@pytest.mark.anyio
async def test_a_file_that_is_not_a_program_cannot_be_started(tmp_path: Path) -> None:
    file = tmp_path / "data.txt"
    file.write_text("not a program")
    with pytest.raises(CommandError, match="could not be started"):
        await SubprocessRunner().run([str(file)])


@pytest.mark.anyio
async def test_a_command_that_does_not_finish_in_time_is_killed() -> None:
    with pytest.raises(CommandError, match=r"did not finish in 0\.2 s"):
        await SubprocessRunner().run(python("import time; time.sleep(60)"), timeout_s=0.2)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "argv",
    [
        ["echo", "before\0after"],
        ["echo", "fine", "\0"],
        ["ec\0ho", "fine"],
    ],
)
async def test_an_argument_with_a_nul_is_refused_before_anything_runs(argv: list[str]) -> None:
    with pytest.raises(CommandError, match="could not be started: an argument contains a NUL") as e:
        await SubprocessRunner().run(argv)
    assert "\0" not in str(e.value)


FLOOD = "import sys\nwhile True: sys.{stream}.write('x' * 65536)"


@pytest.mark.anyio
@pytest.mark.parametrize("stream", ["stdout", "stderr"])
async def test_a_command_that_writes_more_than_the_bound_is_killed(stream: str) -> None:
    """It would write for ever: the runner stops reading at the bound, and stops the command."""
    runner = SubprocessRunner(max_output_bytes=100_000)
    started = time.monotonic()
    with pytest.raises(CommandError, match="wrote more than 100000 bytes"):
        await runner.run(python(FLOOD.format(stream=stream)), timeout_s=30)
    assert time.monotonic() - started < 20  # the bound ended it, not the timeout


@pytest.mark.anyio
async def test_output_up_to_the_bound_is_an_answer() -> None:
    code = "import sys; sys.stdout.write('o' * 1000); sys.stderr.write('e' * 1000)"
    result = await SubprocessRunner(max_output_bytes=1000).run(python(code))
    assert (result.returncode, result.stdout, result.stderr) == (0, "o" * 1000, "e" * 1000)
    with pytest.raises(CommandError, match="wrote more than 999 bytes"):
        await SubprocessRunner(max_output_bytes=999).run(python(code))


def test_the_default_bound_is_32_mib() -> None:
    assert MAX_OUTPUT_BYTES == 32 * 1024 * 1024


BEAT = "import sys, time\nwhile True:\n    open(sys.argv[1], 'a').write('x')\n    time.sleep(0.02)"
FAMILY = f"""
import subprocess, sys, time
subprocess.Popen([sys.executable, "-c", {BEAT!r}, sys.argv[1]])
open(sys.argv[2], "w").write("up")
time.sleep(60)
"""
"""A command that starts a child of its own, which writes to a file until it dies."""


def written(file: Path) -> str:
    """What ``file`` holds, once it holds something (sync: run in a thread beside the command)."""
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if file.exists() and (text := file.read_text()):
            return text
        time.sleep(0.02)
    msg = f"nothing was written to {file.name}"
    raise AssertionError(msg)


def still(file: Path) -> bool:
    """Whether nothing writes to ``file`` any more."""
    time.sleep(0.2)  # a write under way when the kill landed
    size = file.stat().st_size
    time.sleep(0.5)
    return file.stat().st_size == size


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


PID = "import os, sys, time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(60)"


@pytest.mark.anyio
async def test_a_cancelled_run_leaves_no_child_process_alive(tmp_path: Path) -> None:
    file = tmp_path / "pid"
    run = asyncio.create_task(SubprocessRunner().run([*python(PID), str(file)]))
    pid = int(await asyncio.to_thread(written, file))
    assert alive(pid)
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    assert not alive(pid)  # killed and reaped before the cancellation went on


@pytest.mark.anyio
async def test_a_cancelled_run_kills_what_the_command_started_too(tmp_path: Path) -> None:
    beat, up = tmp_path / "beat", tmp_path / "up"
    run = asyncio.create_task(SubprocessRunner().run([*python(FAMILY), str(beat), str(up)]))
    await asyncio.to_thread(written, beat)
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    assert await asyncio.to_thread(still, beat)


@pytest.mark.anyio
async def test_a_command_out_of_time_is_killed_with_what_it_started(tmp_path: Path) -> None:
    beat, up = tmp_path / "beat", tmp_path / "up"
    with pytest.raises(CommandError, match="did not finish in 5 s"):
        await SubprocessRunner().run([*python(FAMILY), str(beat), str(up)], timeout_s=5)
    assert await asyncio.to_thread(written, beat)
    assert await asyncio.to_thread(still, beat)


# --- a command whose first process exits and leaves a member of its group holding the pipes

ORPHAN = f"""
import subprocess, sys
subprocess.Popen([sys.executable, "-c", {BEAT!r}, sys.argv[1]])
"""
"""A command that starts a child in its own group, with its own pipes, and exits at once."""
ORPHAN_FLOOD = f"""
import subprocess, sys
subprocess.Popen([sys.executable, "-c", {FLOOD.format(stream="stdout")!r}])
"""
"""The same, and the child it leaves writes to the command's stdout for ever."""


def open_files() -> int:
    """How many file descriptors this process holds (the listing's own is one, each time)."""
    return len(list(Path("/dev/fd").iterdir()))


@pytest.mark.anyio
async def test_what_a_command_left_holding_its_pipes_is_killed_when_time_runs_out(
    tmp_path: Path,
) -> None:
    """The command itself is gone in a moment: what it started keeps the run from ending."""
    beat = tmp_path / "beat"
    before = open_files()
    with pytest.raises(CommandError, match="did not finish in 2 s"):
        await SubprocessRunner().run([*python(ORPHAN), str(beat)], timeout_s=2)
    assert await asyncio.to_thread(written, beat)
    assert await asyncio.to_thread(still, beat)
    assert open_files() == before  # the runner's ends of both pipes are closed


@pytest.mark.anyio
async def test_what_a_command_left_holding_its_pipes_is_killed_when_the_run_is_cancelled(
    tmp_path: Path,
) -> None:
    beat = tmp_path / "beat"
    before = open_files()
    run = asyncio.create_task(SubprocessRunner().run([*python(ORPHAN), str(beat)]))
    await asyncio.to_thread(written, beat)
    await asyncio.sleep(0.5)  # the command has exited by now; what it started has not
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    assert await asyncio.to_thread(still, beat)
    assert open_files() == before


@pytest.mark.anyio
async def test_what_a_command_left_writing_is_killed_at_the_bound() -> None:
    runner = SubprocessRunner(max_output_bytes=100_000)
    before = open_files()
    started = time.monotonic()
    with pytest.raises(CommandError, match="wrote more than 100000 bytes"):
        await runner.run(python(ORPHAN_FLOOD), timeout_s=30)
    assert time.monotonic() - started < 20  # the bound ended it, not the timeout
    assert open_files() == before


ESCAPED = f"""
import subprocess, sys
subprocess.Popen([sys.executable, "-c", {PID!r}, sys.argv[1]], start_new_session=True)
"""
"""A command that leaves a child outside its process group, holding the command's pipes."""


@pytest.mark.anyio
async def test_pipes_held_from_outside_the_group_are_closed_all_the_same(tmp_path: Path) -> None:
    """The group's kill does not reach it: the run still ends on time, with nothing left open."""
    file = tmp_path / "pid"
    before = open_files()
    started = time.monotonic()
    try:
        with pytest.raises(CommandError, match="did not finish in 2 s"):
            await SubprocessRunner().run([*python(ESCAPED), str(file)], timeout_s=2)
        assert time.monotonic() - started < 10
        assert open_files() == before
    finally:
        os.kill(int(await asyncio.to_thread(written, file)), 9)


@pytest.mark.anyio
async def test_a_command_that_ended_is_reaped(tmp_path: Path) -> None:
    file = tmp_path / "pid"
    code = "import os, sys; open(sys.argv[1], 'w').write(str(os.getpid()))"
    result = await SubprocessRunner().run([*python(code), str(file)])
    assert result.returncode == 0
    assert not alive(int(file.read_text()))  # no zombie is left behind
