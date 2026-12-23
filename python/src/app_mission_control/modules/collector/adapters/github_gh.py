"""What a failed ``gh`` command means, in fixed words.

``gh`` writes its failures to stderr as free text: GitHub's own message, a URL, sometimes a path
on the host. None of it may reach a snapshot's ``errors``, which the app stores and the web app
shows, so a failure is told apart by what the text matches and named in words chosen here. The
only part of stderr that is ever repeated is an HTTP status, as three digits.
"""

import re

from app_mission_control.modules.collector.domain.models import (
    CommandResult,
)

_HTTP_STATUS = re.compile(r"\bHTTP (\d{3})\b")
_SERVER_ERROR = re.compile(r"\bHTTP 5\d\d\b")

RATE_LIMITED = "GitHub's rate limit was reached"
NOT_SIGNED_IN = "gh is not signed in"
UNREACHABLE = "GitHub could not be reached"

_KNOWN = (
    (re.compile(r"rate limit", re.IGNORECASE), RATE_LIMITED),
    (re.compile(r"gh auth login|not logged in|bad credentials", re.IGNORECASE), NOT_SIGNED_IN),
    (
        re.compile(r"error connecting|dial tcp|no such host|timed? ?out", re.IGNORECASE),
        UNREACHABLE,
    ),
)
_BY_STATUS = {401: NOT_SIGNED_IN, 403: "GitHub refused access", 404: "not found"}


def server_error(result: CommandResult) -> bool:
    """Whether ``gh`` failed on an HTTP 5xx: GitHub's fault, and often gone a moment later."""
    return result.returncode != 0 and _SERVER_ERROR.search(result.stderr) is not None


def failure(result: CommandResult) -> str:
    """Why a ``gh`` command failed, in fixed words: never a line of its stderr."""
    for pattern, text in _KNOWN:
        if pattern.search(result.stderr):
            return text
    status = _HTTP_STATUS.search(result.stderr)
    if status is None:
        return f"gh exited {result.returncode}"
    code = int(status.group(1))
    if code >= 500:  # ruff: ignore[magic-value-comparison] the first HTTP server-error status
        return f"GitHub had a server error (HTTP {code})"
    return _BY_STATUS.get(code, f"GitHub answered HTTP {code}")
