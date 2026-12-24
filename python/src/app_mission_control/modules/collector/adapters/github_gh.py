"""What a failed ``gh`` command, and an error in a GraphQL answer, mean: in fixed words.

``gh`` writes its failures to stderr as free text: GitHub's own message, a URL, sometimes a path
on the host. A GraphQL answer's ``errors`` carry a message GitHub wrote, which can name a repo or
anything else. None of it may reach a snapshot's ``errors``, which the app stores and the web app
shows, so a failure is told apart by what the text matches, or by the error's type, and named in
words chosen here. The only parts ever repeated are an HTTP status, as three digits, and a
GraphQL error type that is nothing but capitals and underscores.
"""

import re
from collections.abc import Sequence

from app_mission_control.modules.collector.adapters.github_wire import (
    GraphError,
)
from app_mission_control.modules.collector.domain.models import (
    CommandResult,
)

_HTTP_STATUS = re.compile(r"\bHTTP (\d{3})\b")
_SERVER_ERROR = re.compile(r"\bHTTP 5\d\d\b")

RATE_LIMITED = "GitHub's rate limit was reached"
NOT_SIGNED_IN = "gh is not signed in"
UNREACHABLE = "GitHub could not be reached"

MISSING_FILE = "no token for this owner: the token directory has no file named after it"
UNREADABLE_FILE = "the token file for this owner cannot be read, or holds no token"
REFUSED_BY_GITHUB = (
    "GitHub refused the token for this owner (HTTP 401): it has expired or been revoked, or "
    "is not a token"
)
NO_TOKENS = "the token directory holds no token, or cannot be read"
UNREADABLE_ANSWER = "GitHub's answer could not be read"
OWN_WORDS = frozenset(
    {MISSING_FILE, UNREADABLE_FILE, REFUSED_BY_GITHUB, NO_TOKENS, UNREADABLE_ANSWER}
)
"""What the collector service's own GitHub client (``github_api.py``) says in place of ``gh``'s
stderr when a token is the problem, or an answer it could not read: fixed words, told as they
are. Only a text that is exactly one of these is, so nothing ``gh`` or GitHub wrote can pass as
one."""

NOT_FOUND = "not found"
REFUSED = "GitHub refused access"

_RATE_LIMIT = re.compile(r"rate limit", re.IGNORECASE)
_SIGN_IN = re.compile(r"gh auth login|not logged in|bad credentials", re.IGNORECASE)
_NO_ANSWER = re.compile(r"error connecting|dial tcp|no such host|timed? ?out", re.IGNORECASE)
_BY_STATUS = {401: NOT_SIGNED_IN, 403: REFUSED, 404: NOT_FOUND}

GRAPHQL_TYPE = re.compile(r"[A-Z_]{1,40}")
"""A GraphQL error type that may be repeated: any other is not named."""
_BY_TYPE = {
    "RATE_LIMITED": RATE_LIMITED,
    "NOT_FOUND": NOT_FOUND,
    "FORBIDDEN": REFUSED,
    "INSUFFICIENT_SCOPES": "gh's sign-in lacks a scope the query needs",
    "MAX_NODE_LIMIT_EXCEEDED": "the query asks for more than GitHub's node limit",
}
MAX_GRAPHQL_REASONS = 3
"""How many different reasons one answer's errors are told in; the rest are counted."""


def server_error(result: CommandResult) -> bool:
    """Whether ``gh`` failed on an HTTP 5xx: GitHub's fault, and often gone a moment later."""
    return result.returncode != 0 and _SERVER_ERROR.search(result.stderr) is not None


def failure(result: CommandResult) -> str:
    """Why a command of the GitHub source failed, in fixed words: never a line of its stderr.

    The collector service's own client says a problem with a token in words of its own
    (``OWN_WORDS``), told as they are; anything else is read as ``gh``'s.
    """
    return result.stderr if result.stderr in OWN_WORDS else _gh_failure(result)


def _gh_failure(result: CommandResult) -> str:
    """Why a ``gh`` command failed, in fixed words: never a line of its stderr.

    An HTTP status in the text means GitHub answered, so it is read before the words that mean
    no answer came: a 504 is ``Gateway Timeout``, and still a server error.
    """
    if _RATE_LIMIT.search(result.stderr):
        return RATE_LIMITED
    if _SIGN_IN.search(result.stderr):
        return NOT_SIGNED_IN
    status = _HTTP_STATUS.search(result.stderr)
    if status is None:
        if _NO_ANSWER.search(result.stderr):
            return UNREACHABLE
        return f"gh exited {result.returncode}"
    code = int(status.group(1))
    if code >= 500:  # ruff: ignore[magic-value-comparison] the first HTTP server-error status
        return f"GitHub had a server error (HTTP {code})"
    return _BY_STATUS.get(code, f"GitHub answered HTTP {code}")


def rate_limited(error: GraphError) -> bool:
    """Whether a GraphQL error says the rate limit was reached, by its type or its message."""
    return error.type == "RATE_LIMITED" or _RATE_LIMIT.search(error.message) is not None


def graphql_failure(errors: Sequence[GraphError]) -> str:
    """What a GraphQL answer's ``errors`` say, in fixed words: never a message as GitHub wrote it.

    Each error is named by its type: in words for a type known here, by the type itself when it
    is only capitals and underscores, and as an error of no known type otherwise. Each reason is
    told once, the first ``MAX_GRAPHQL_REASONS`` of them, and the others are counted.
    """
    reasons = list(dict.fromkeys(_graphql_reason(error) for error in errors))
    told = "; ".join(reasons[:MAX_GRAPHQL_REASONS])
    more = len(reasons) - MAX_GRAPHQL_REASONS
    return told if more <= 0 else f"{told}; and {more} more"


def _graphql_reason(error: GraphError) -> str:
    if rate_limited(error):
        return RATE_LIMITED
    if error.type is None or GRAPHQL_TYPE.fullmatch(error.type) is None:
        return "GitHub answered an error of no known type"
    return _BY_TYPE.get(error.type, f"GitHub answered an error of type {error.type}")
