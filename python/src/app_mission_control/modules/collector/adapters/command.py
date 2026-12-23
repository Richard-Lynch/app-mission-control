"""The command runner: a host command as a child process, never through a shell.

The child gets a process group of its own, so when it must be stopped (it ran out of time, wrote
more than the bound, or the run was cancelled) it is killed with everything it started, and
nothing is left running behind the collector.
"""

import asyncio
import contextlib
import os
import signal
from asyncio.subprocess import Process
from collections.abc import Sequence

from app_mission_control.modules.collector.domain.models import (
    CommandResult,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandError,
)

MAX_OUTPUT_BYTES = 32 * 1024 * 1024
"""The most a command may write to stdout, and to stderr: well over the app's 20 MB body cap."""
_CHUNK_BYTES = 64 * 1024
_DISCARD_S = 2.0


class SubprocessRunner:
    """Implements ``CommandRunner`` with a child process; the command reads no input."""

    def __init__(self, *, max_output_bytes: int = MAX_OUTPUT_BYTES) -> None:
        self._max_output_bytes = max_output_bytes

    async def run(self, argv: Sequence[str], *, timeout_s: float = 60.0) -> CommandResult:
        """Run ``argv`` and wait for it to finish.

        Returns:
            Its exit code, and its output decoded as UTF-8 (a byte that is not is replaced).

        Raises:
            CommandError: It could not be started (an argument holding a NUL included), did not
                finish in ``timeout_s``, or wrote more than the bound. It is killed in the last
                two cases, and when the run is cancelled.
        """
        name = (argv[0] if argv else "(no command)").replace("\0", "\\0")
        if any("\0" in argument for argument in argv):
            # Refused here, in words: the operating system cannot carry a NUL in an argument.
            msg = f"{name} could not be started: an argument contains a NUL"
            raise CommandError(msg)
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,  # its own process group: see _kill
            )
        except (OSError, TypeError, ValueError) as error:
            # OSError: not found, not executable. TypeError: no argv. ValueError: an argument the
            # operating system cannot carry.
            msg = f"{name} could not be started: {error}"
            raise CommandError(msg) from error
        try:
            async with asyncio.timeout(timeout_s):
                stdout, stderr = await asyncio.gather(
                    self._read(process, process.stdout), self._read(process, process.stderr)
                )
                returncode = await process.wait()
        except TimeoutError as error:
            msg = f"{name} did not finish in {timeout_s:g} s"
            raise CommandError(msg) from error
        finally:
            # Whatever ended the wait (time, the bound, a cancelled run, any error), the child
            # and what it started are gone, and the child reaped, before this returns or raises.
            if process.returncode is None:
                _kill(process)
                await asyncio.shield(process.wait())
            await asyncio.shield(_discard(process.stdout, process.stderr))
        if stdout is None or stderr is None:
            msg = f"{name} wrote more than {self._max_output_bytes} bytes"
            raise CommandError(msg)
        return CommandResult(
            returncode=returncode,
            stdout=stdout.decode("utf-8", errors="replace"),
            stderr=stderr.decode("utf-8", errors="replace"),
        )

    async def _read(self, process: Process, stream: asyncio.StreamReader | None) -> bytes | None:
        """All ``stream`` holds; None, with the command killed, once it goes over the bound."""
        chunks: list[bytes] = []
        size = 0
        # ``stream`` is never None: both are pipes. The type says it may be.
        while stream is not None and (chunk := await stream.read(_CHUNK_BYTES)):
            size += len(chunk)
            if size > self._max_output_bytes:
                _kill(process)
                return None
            chunks.append(chunk)
        return b"".join(chunks)


async def _discard(*streams: asyncio.StreamReader | None) -> None:
    """Read what is left of ``streams`` and drop it, so the pipes of a stopped command close.

    A killed command's pipes end at once. One that something outside its process group still
    holds open is given ``_DISCARD_S`` and then left.
    """
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(_DISCARD_S):
            for stream in streams:
                while stream is not None and await stream.read(_CHUNK_BYTES):
                    pass


def _kill(process: Process) -> None:
    """Kill ``process`` and its process group, if it has not been reaped yet.

    Only while ``returncode`` is None: until then the process id is still the child's, and so is
    the group it leads; afterwards the number may belong to something else.
    """
    if process.returncode is not None:
        return
    # PermissionError: macOS answers it for a group whose only member is already a zombie.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError):
        process.kill()
