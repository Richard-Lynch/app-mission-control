"""The command runner: a host command as a child process, never through a shell."""

import asyncio
from collections.abc import Sequence

from app_mission_control.modules.collector.domain.models import (
    CommandResult,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandError,
)


class SubprocessRunner:
    """Implements ``CommandRunner`` with a child process; the command reads no input."""

    async def run(self, argv: Sequence[str], *, timeout_s: float = 60.0) -> CommandResult:
        """Run ``argv`` and wait for it to finish.

        Returns:
            Its exit code, and its output decoded as UTF-8 (a byte that is not is replaced).

        Raises:
            CommandError: It could not be started, or did not finish in ``timeout_s`` (it is
                then killed).
        """
        name = argv[0] if argv else "(no command)"
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except (OSError, TypeError) as error:  # not found, not executable; TypeError: no argv
            msg = f"{name} could not be started: {error}"
            raise CommandError(msg) from error
        try:
            async with asyncio.timeout(timeout_s):
                stdout, stderr = await process.communicate()
        except TimeoutError as error:
            process.kill()
            await process.wait()
            msg = f"{name} did not finish in {timeout_s:g} s"
            raise CommandError(msg) from error
        return CommandResult(
            returncode=await process.wait(),
            stdout=stdout.decode("utf-8", errors="replace"),
            stderr=stderr.decode("utf-8", errors="replace"),
        )
