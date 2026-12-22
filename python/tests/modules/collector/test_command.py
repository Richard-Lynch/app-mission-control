"""The command runner, against real child processes (this interpreter)."""

import sys
from pathlib import Path

import pytest

from app_mission_control.modules.collector.adapters.command import (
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
