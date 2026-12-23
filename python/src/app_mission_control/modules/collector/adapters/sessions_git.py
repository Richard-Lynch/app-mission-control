"""What git says of a session's working directory: its GitHub repo and its branch.

Two read-only git commands per directory, through the command runner. Every way this can fail (the
directory is gone, is not a checkout, has no GitHub remote, git is missing or hangs) answers with
nulls, never an error: most ended sessions' directories no longer exist. The path goes to git and
nowhere else. What git prints as the branch is sent only when it is one by the contract (design
section 4.2): anything else, a path or a line of text, is sent as no branch. The contract's
length cap and its control-character rule are its own, tighter than git's, so a branch git
accepts can be refused too: the inspector remembers which directories' were (``branch_refused``).
"""

import re
from pathlib import Path
from typing import NamedTuple

from pydantic import TypeAdapter, ValidationError

from app_mission_control.modules.collector.ports.outbound import (
    CommandError,
    CommandRunner,
)
from app_mission_control.modules.snapshots.ports.models import (
    BranchName,
)

GIT_TIMEOUT_S = 10.0
# A session's directory is untrusted: its repo config must never get git to run a program. These
# override the two settings that name one (a filesystem monitor, a hooks directory). The two
# subcommands used read only refs and config. NEVER add one that reads the index or the work tree
# (status, diff, add, checkout...): those are what run a monitor, filters and hooks. The shared
# command runner passes no environment, so GIT_OPTIONAL_LOCKS=0 cannot be set here; neither
# subcommand takes a lock.
SAFE_CONFIG = ("-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null")
_NAME = r"[A-Za-z0-9_.-]+"
# https://github.com/o/r(.git), with or without a user; git@github.com:o/r(.git);
# ssh://git@github.com/o/r(.git); git://github.com/o/r(.git). Only owner and name are kept: a
# credential in the URL never leaves this function.
_GITHUB_REMOTE = re.compile(
    r"^(?:https?://(?:[^@/\s]+@)?github\.com/|(?:ssh://)?git@github\.com[:/]|git://github\.com/)"
    rf"(?P<owner>{_NAME})/(?P<name>{_NAME}?)(?:\.git)?/?$",
    re.IGNORECASE,
)


_BRANCH: TypeAdapter[str] = TypeAdapter(BranchName)


class Checkout(NamedTuple):
    """What a working directory is a checkout of; both None when it is not one."""

    repo: str | None
    branch: str | None


NO_CHECKOUT = Checkout(repo=None, branch=None)


def github_repo(remote_url: str) -> str | None:
    """``owner/name`` from a GitHub remote URL, or None when it is not one."""
    match = _GITHUB_REMOTE.match(remote_url.strip())
    return f"{match['owner']}/{match['name']}" if match else None


def branch_name(printed: str | None) -> str | None:
    """What git printed as the branch when the contract takes it as one, else None."""
    if not printed:
        return None
    try:
        return _BRANCH.validate_python(printed)
    except ValidationError:
        return None


def directory_name(directory: str | None) -> str:
    """The directory's own name, never its path; ``?`` (as the tool shows it) when it has none."""
    name = Path(directory).name if directory else ""
    plain = name.isprintable() and "\\" not in name  # no backslash, line break or control character
    return name if name and name not in {".", ".."} and plain else "?"


class GitInspector:
    """Reads repo and branch from working directories, each directory once per collection."""

    def __init__(self, runner: CommandRunner) -> None:
        self._runner = runner
        self._seen: dict[str, Checkout] = {}
        self._refused: set[str] = set()

    def branch_refused(self, directory: str | None) -> bool:
        """Whether git printed a branch for ``directory`` that the contract does not take."""
        return directory in self._refused

    async def inspect(self, directory: str | None) -> Checkout:
        """The checkout at ``directory``.

        Returns:
            Its GitHub repo and current branch. Both None when the directory is gone, is not a
            checkout or has no GitHub ``origin``; the branch alone is None on a detached head.
        """
        if not directory:
            return NO_CHECKOUT
        if directory not in self._seen:
            self._seen[directory] = await self._read(directory)
        return self._seen[directory]

    async def _read(self, directory: str) -> Checkout:
        if not _is_directory(directory):
            return NO_CHECKOUT
        remote = await self._git(directory, "remote", "get-url", "origin")
        repo = github_repo(remote) if remote else None
        if repo is None:
            return NO_CHECKOUT
        printed = await self._git(directory, "symbolic-ref", "--short", "-q", "HEAD")
        branch = branch_name(printed)
        if printed and branch is None:
            self._refused.add(directory)
        return Checkout(repo=repo, branch=branch)

    async def _git(self, directory: str, *args: str) -> str | None:
        """One git command's output, stripped; None when it failed in any way."""
        try:
            result = await self._runner.run(
                ("git", "-C", directory, *SAFE_CONFIG, *args), timeout_s=GIT_TIMEOUT_S
            )
        except CommandError:
            return None
        return result.stdout.strip() if result.returncode == 0 else None


def _is_directory(directory: str) -> bool:
    path = Path(directory)
    try:
        return path.is_absolute() and path.is_dir()
    except OSError:
        return False
