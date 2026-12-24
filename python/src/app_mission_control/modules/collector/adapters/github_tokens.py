"""The token directory: one read-only GitHub token per owner, each in a file of its own.

The collector service's alone (design D20): on the host the GitHub source runs ``gh`` on its own
sign-in and nothing here is used. A fine-grained token reaches one owner's repos, so the
directory holds a file per owner, named after the owner in lower case. Whatever keeps the
directory (``make collector-tokens`` today, a minter of short-lived tokens later) replaces a
file by renaming a new one over it, and the directory is mounted whole, so the next read sees
the new token with no restart.

A token is never logged, never put in an error and never compared with anything but another
read of its own file: a failure says which of three fixed things went wrong, and no more.
"""

import re
from pathlib import Path

from app_mission_control.modules.collector.adapters.github_gh import (
    MISSING_FILE,
    UNREADABLE_FILE,
)

MAX_TOKEN_BYTES = 8192
"""More than any token GitHub issues: a file that is longer is not a token file."""
_TOKEN = re.compile(r"[\x21-\x7e]{1,4096}")
"""Printable ASCII with no space: what can go in a header as it is. Anything else is refused."""
_OWNER_FILE = re.compile(r"[a-z0-9_-][a-z0-9_.-]{0,99}")
"""A file named after an owner, in lower case. A name starting with a dot is never one: that
is what a file being written, and a mounted secret's own bookkeeping, are called."""


class TokenError(Exception):
    """An owner's token could not be read: the message is one of the fixed reasons, only."""


class TokenDirectory:
    """Reads the token of an owner from its file, each time it is asked."""

    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def owners(self) -> list[str]:
        """The owners the directory holds a file for, sorted; none when it cannot be listed."""
        try:
            names = [entry.name for entry in self._directory.iterdir()]
        except OSError:
            return []
        return sorted(name for name in names if _OWNER_FILE.fullmatch(name))

    def read(self, owner: str) -> str:
        """The token in ``owner``'s file as it is now, without the white space around it.

        Raises:
            TokenError: There is no such file, or it cannot be read, or what it holds is not
                one line of printable characters. The message is fixed words.
        """
        name = owner.lower()
        if _OWNER_FILE.fullmatch(name) is None:
            raise TokenError(MISSING_FILE)
        try:
            with (self._directory / name).open("rb") as file:
                raw = file.read(MAX_TOKEN_BYTES + 1)
        except FileNotFoundError:
            raise TokenError(MISSING_FILE) from None
        except OSError:
            # Its text names the path, and nothing of it is needed: the reason is enough.
            raise TokenError(UNREADABLE_FILE) from None
        try:
            token = raw.decode("ascii").strip()
        except UnicodeDecodeError:
            raise TokenError(UNREADABLE_FILE) from None
        if len(raw) > MAX_TOKEN_BYTES or _TOKEN.fullmatch(token) is None:
            raise TokenError(UNREADABLE_FILE)
        return token
