"""The command runner: a host command as a child process, never through a shell.

The child leads a process group of its own, so when it must be stopped (it ran out of time, wrote
more than the bound, or the run was cancelled) its whole group is killed: the command and whatever
it started that stayed in the group. The runner then closes its own ends of the command's pipes,
whoever still holds the other ends.

The child is kept unreaped until it has ended by itself or been stopped, which is why this is
``subprocess.Popen`` and not asyncio's own subprocess support. asyncio collects a child's exit
status as soon as it exits, and from then on the child's process id, which is also its group's,
may be handed to something else: a member of the group that outlived the command while holding
its pipes (so the run never ends by itself) could no longer be killed without the risk of killing
a stranger. Here the exit status is collected in one place (``_ended``), on the event loop's
thread, and only after the pipes have ended or the group has been killed: until then the number
is the command's, on Linux and on macOS alike.
"""

import asyncio
import contextlib
import os
import signal
import subprocess
import tempfile
from collections.abc import Sequence
from typing import IO

from app_mission_control.modules.collector.domain.models import (
    CommandResult,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandError,
)

MAX_OUTPUT_BYTES = 32 * 1024 * 1024
"""The most a command may write to stdout, and to stderr: well over the app's 20 MB body cap."""
_CHUNK_BYTES = 64 * 1024
_POLL_S = 0.05
"""The longest wait between two looks at whether a command whose pipes have ended has exited."""

type _Child = subprocess.Popen[bytes]


class SubprocessRunner:
    """Implements ``CommandRunner`` with a child process."""

    def __init__(
        self, *, max_output_bytes: int = MAX_OUTPUT_BYTES, stdin: bytes | None = None
    ) -> None:
        """``stdin`` is what every command of this runner reads; None is a command with no input."""
        self._max_output_bytes = max_output_bytes
        self._stdin = stdin

    async def run(self, argv: Sequence[str], *, timeout_s: float = 60.0) -> CommandResult:
        """Run ``argv`` and wait for it to finish: its pipes to end, then the command itself.

        Returns:
            Its exit code, and its output decoded as UTF-8 (a byte that is not is replaced).

        Raises:
            CommandError: It could not be started (no command, or an argument holding a NUL,
                included), did not finish in ``timeout_s``, or wrote more than the bound. Its
                process group is killed in the last two cases, and when the run is cancelled.
        """
        name = (argv[0] if argv else "(no command)").replace("\0", "\\0")
        if not argv:
            msg = f"{name} could not be started: no command was given"
            raise CommandError(msg)
        if any("\0" in argument for argument in argv):
            # Refused here, in words: the operating system cannot carry a NUL in an argument.
            msg = f"{name} could not be started: an argument contains a NUL"
            raise CommandError(msg)
        try:
            # Popen answers once the child has started, as asyncio's own does underneath.
            with _input(self._stdin) as given:
                child = subprocess.Popen(  # ruff: ignore[create-subprocess-in-async-function, subprocess-without-shell-equals-true] see the module's docstring: asyncio's subprocess reaps too early; no shell, the caller's argv
                    list(argv),
                    stdin=given,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    start_new_session=True,  # its own process group: see _kill
                )
        except (OSError, TypeError, ValueError) as error:
            # OSError: not found, not executable. TypeError, ValueError: an argument the
            # operating system cannot carry.
            msg = f"{name} could not be started: {error}"
            raise CommandError(msg) from error
        pipes: list[asyncio.ReadTransport] = []
        stdout: bytes | None = None
        stderr: bytes | None = None
        returncode: int | None = None
        try:
            async with asyncio.timeout(timeout_s):
                streams = [await _stream(file, pipes) for file in (child.stdout, child.stderr)]
                stdout, stderr = await asyncio.gather(
                    *(self._read(stream, pipes) for stream in streams)
                )
                if stdout is not None and stderr is not None:
                    returncode = await _ended(child)
        except TimeoutError as error:
            msg = f"{name} did not finish in {timeout_s:g} s"
            raise CommandError(msg) from error
        finally:
            # Whatever ended the wait (time, the bound, a cancelled run, any error): the group
            # is killed and the pipes are closed at once, with no await before them, and the
            # child is reaped before this returns or raises.
            _kill(child)
            _close(child, pipes)
            await asyncio.shield(_ended(child))
        if stdout is None or stderr is None or returncode is None:
            msg = f"{name} wrote more than {self._max_output_bytes} bytes"
            raise CommandError(msg)
        return CommandResult(
            returncode=returncode,
            stdout=stdout.decode("utf-8", errors="replace"),
            stderr=stderr.decode("utf-8", errors="replace"),
        )

    async def _read(
        self, stream: asyncio.StreamReader, pipes: Sequence[asyncio.ReadTransport]
    ) -> bytes | None:
        """All ``stream`` holds; None once it goes over the bound.

        Going over closes both pipes, so the read of the other one ends as well, whoever holds
        it open; ``run`` then kills the command.
        """
        chunks: list[bytes] = []
        size = 0
        while chunk := await stream.read(_CHUNK_BYTES):
            size += len(chunk)
            if size > self._max_output_bytes:
                for pipe in pipes:
                    pipe.close()
                return None
            chunks.append(chunk)
        return b"".join(chunks)


def _input(stdin: bytes | None) -> IO[bytes]:
    """What a command reads: ``stdin``, or nothing.

    A file and not a pipe, so a command that reads slowly, or never, holds nothing up here. The
    child has its own copy of the descriptor once it has started.
    """
    given = tempfile.TemporaryFile()  # ruff: ignore[open-file-without-context-manager] the caller's `with` closes it
    given.write(stdin or b"")
    given.seek(0)
    return given


async def _stream(
    file: IO[bytes] | None, pipes: list[asyncio.ReadTransport]
) -> asyncio.StreamReader:
    """A reader over one of the child's pipes; its transport is added to ``pipes``."""
    stream = asyncio.StreamReader()
    if file is None:  # never: both are pipes. The type says it may be.
        stream.feed_eof()
        return stream
    transport, _ = await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(stream), file
    )
    pipes.append(transport)
    return stream


async def _ended(child: _Child) -> int:
    """The child's exit code, once it has exited: this is where it is reaped, and nowhere else.

    It is looked at rather than waited for in another thread, so that reaping only ever happens
    on the event loop's thread, never beside a kill (``_kill``). A command has almost always
    exited by the time its pipes end, so the first look is usually the last.
    """
    wait = 0.001
    while (code := child.poll()) is None:
        await asyncio.sleep(wait)
        wait = min(wait * 2, _POLL_S)
    return code


def _kill(child: _Child) -> None:
    """Kill ``child``'s process group, if the child has not been reaped yet.

    Until it is reaped the process id is the child's, and so is the id of the group it leads,
    whether the child still runs or has exited and left other members behind; afterwards the
    number may belong to something else, and nothing is sent.
    """
    if child.returncode is not None:
        return
    # PermissionError: macOS answers it for a group whose only member is already a zombie.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(child.pid, signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.kill(child.pid, signal.SIGKILL)


def _close(child: _Child, pipes: Sequence[asyncio.ReadTransport]) -> None:
    """Close this end of the child's pipes, now: nothing is read from them any more.

    A pipe that ended was closed by its transport already. One that something still holds open
    (a process the command started outside its group) is closed here all the same.
    """
    for pipe in pipes:
        pipe.close()
    for file in (child.stdout, child.stderr):
        if file is not None:
            file.close()
