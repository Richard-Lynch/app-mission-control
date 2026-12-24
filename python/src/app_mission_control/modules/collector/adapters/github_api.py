"""GitHub's API called directly, for the collector service: what ``gh api`` does, without ``gh``.

The GitHub source (``github.py``) asks for everything as a ``gh api`` command through the
command runner. On the host that runs the host's ``gh`` on its own sign-in. In the collector
service of the local run (design D20) there is no ``gh`` and no sign-in: this runner answers the
same three commands itself, over HTTPS, with a token from the token directory
(``github_tokens.py``), and hands every other command to the runner it wraps. So the source,
its queries and its tests are the same code in both places, and the host path is not touched.

What it answers, and nothing else:

- ``gh api --hostname github.com graphql -f query=... [-f|-F name=value]...``: one
  ``POST /graphql``, with the token of the owner the query's ``owner`` variable names;
- ``gh api --hostname github.com --method GET repos/<owner>/<name>``: one ``GET``, with that
  owner's token;
- ``gh api --hostname github.com --method GET rate_limit``: one ``GET`` per token in the
  directory, answered with the one that has the fewest GraphQL points left, so the floor (D14)
  is held against the tightest budget. This is the look before a cycle, so it is also where
  every token is read again from its file.

Every request only reads: a ``POST`` is sent to ``/graphql`` alone, and the source's documents
are all queries. A redirect is not followed, and the environment's proxy settings are not
read. GitHub's certificate is checked against the CA bundle the package is locked to
(``tls_context``).

A token is sent in the ``Authorization`` header and is nowhere else: not in a log, not in an
error, not in what is handed back. What is handed back for a failure is what ``github_gh.py``
reads: one of its fixed texts about a token, or a text with the HTTP status and no more. An
answer's body is handed back only for a 2xx.
"""

import json
import re
import ssl
from collections.abc import Mapping, Sequence

import certifi
import httpx2
import structlog

from app_mission_control.modules.collector.adapters.github import GH_API
from app_mission_control.modules.collector.adapters.github_gh import (
    NO_TOKENS,
    REFUSED_BY_GITHUB,
    UNREADABLE_ANSWER,
)
from app_mission_control.modules.collector.adapters.github_tokens import (
    TokenDirectory,
    TokenError,
)
from app_mission_control.modules.collector.domain.models import (
    CommandResult,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandError,
    CommandRunner,
)
from app_mission_control.outbound.http import make_client

MAX_ANSWER_BYTES = 32 * 1024 * 1024
"""The most read of one answer: the bound the command runner puts on a command's output."""
CONNECT_TIMEOUT_S = 10.0
UNAUTHORIZED = 401
RATE_LIMIT_STATUSES = frozenset({403, 429})
_REPO_PATH = re.compile(r"repos/([A-Za-z0-9_.-]{1,100})/[A-Za-z0-9_.-]{1,100}")
_EXPIRY = re.compile(r"[0-9A-Za-z:+ -]{1,40}")
"""What GitHub's token-expiry header may hold to be logged: a date and time, nothing else."""
EXPIRY_HEADER = "github-authentication-token-expiration"

UNREACHABLE = "error connecting to GitHub"
"""Read by ``github_gh.failure`` as ``gh``'s own words for no answer."""


class _Request:
    """One request to GitHub's API: what to send, and whose token sends it."""

    def __init__(self, method: str, path: str, owner: str, body: str | None = None) -> None:
        self.method = method
        self.path = path
        self.owner = owner
        self.body = body


class GithubApiRunner:
    """Implements ``CommandRunner``: ``gh api`` commands over HTTPS, the rest by ``fallback``."""

    def __init__(
        self,
        *,
        tokens: TokenDirectory,
        api_url: str,
        fallback: CommandRunner,
        proxy: str | None = None,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        """``transport`` is for tests (``httpx2.MockTransport``); ``proxy`` is the way out."""
        self._tokens = tokens
        self._api_url = api_url.rstrip("/")
        self._fallback = fallback
        self._proxy = proxy
        self._transport = transport
        self._held: dict[str, str] = {}
        """The token each owner's requests are sent with, until the next cycle's look or a 401."""

    async def run(self, argv: Sequence[str], *, timeout_s: float = 60.0) -> CommandResult:
        """Answer a ``gh api`` command from GitHub's API; run any other with ``fallback``.

        Returns:
            Exit code 0 and the answer's body for a 2xx; else exit code 1, no body, and a
            text ``github_gh.failure`` reads.

        Raises:
            CommandError: A ``gh api`` command the GitHub source does not send, or an answer
                longer than ``MAX_ANSWER_BYTES``.
        """
        if tuple(argv[: len(GH_API)]) != GH_API:
            return await self._fallback.run(argv, timeout_s=timeout_s)
        rest = list(argv[len(GH_API) :])
        if rest == ["--method", "GET", "rate_limit"]:
            return await self._look(timeout_s)
        return await self._send(_request(rest), timeout_s)

    async def _look(self, timeout_s: float) -> CommandResult:
        """``GET /rate_limit`` with every token: the answer with the fewest GraphQL points.

        A cycle starts here, so every token is read again. A token that is refused or cannot
        be read does not fail the look while another answers: its owner's own queries say so.
        """
        self._held.clear()
        owners = self._tokens.owners()
        if not owners:
            return _failed(NO_TOKENS)
        answers = [
            await self._send(_Request("GET", "/rate_limit", owner), timeout_s) for owner in owners
        ]
        good = [answer for answer in answers if answer.returncode == 0]
        if not good:
            return answers[0]
        return min(good, key=_points_left)

    async def _send(self, request: _Request, timeout_s: float) -> CommandResult:
        """One request with its owner's token; once more when a 401 meets a newer token."""
        try:
            token = self._token(request.owner)
            response = await self._ask(request, token, timeout_s)
            if response.status_code == UNAUTHORIZED:
                # The file may have been replaced since it was read: read it again, and ask
                # again only when it now holds another token.
                self._held.pop(request.owner, None)
                newer = self._token(request.owner)
                if newer != token:
                    response = await self._ask(request, newer, timeout_s)
        except TokenError as error:
            return _failed(str(error))
        except httpx2.TransportError:
            # Its text can name the proxy or the address: the fixed words are enough.
            return _failed(UNREACHABLE)
        except httpx2.HTTPError, httpx2.StreamError:
            # Any other failure of the client's: an answer whose coding is broken, say. One
            # failed query, in fixed words, where an exception would end the whole cycle.
            return _failed(UNREADABLE_ANSWER)
        if response.status_code == UNAUTHORIZED:
            self._held.pop(request.owner, None)
            structlog.get_logger(__name__).warning("github_token_refused", owner=request.owner)
            return _failed(REFUSED_BY_GITHUB)
        if response.is_success:
            _log_expiry(request, response.headers)
            return CommandResult(returncode=0, stdout=response.text, stderr="")
        told = response.headers
        limited = response.status_code in RATE_LIMIT_STATUSES and (
            told.get("x-ratelimit-remaining") == "0" or "retry-after" in told
        )
        status = f"HTTP {response.status_code}"
        return _failed(f"rate limit ({status})" if limited else status)

    def _token(self, owner: str) -> str:
        if owner not in self._held:
            self._held[owner] = self._tokens.read(owner)
        return self._held[owner]

    async def _ask(self, request: _Request, token: str, timeout_s: float) -> httpx2.Response:
        """Send ``request`` and read its answer whole, up to the bound.

        Raises:
            CommandError: The answer is longer than ``MAX_ANSWER_BYTES``.
            httpx2.TransportError: No answer came.
        """
        transport = self._transport
        if transport is None:
            # trust_env off: a proxy named in the environment is not this service's way out.
            transport = httpx2.AsyncHTTPTransport(
                verify=tls_context(), proxy=self._proxy, trust_env=False
            )
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if request.body is not None:
            headers["Content-Type"] = "application/json"
        timeout = httpx2.Timeout(timeout_s, connect=CONNECT_TIMEOUT_S)
        async with (
            make_client(
                self._api_url, headers=headers, timeout=timeout, transport=transport
            ) as client,
            client.stream(request.method, request.path, content=request.body) as response,
        ):
            read = bytearray()
            async for chunk in response.aiter_bytes():
                read += chunk
                if len(read) > MAX_ANSWER_BYTES:
                    msg = f"GitHub answered more than {MAX_ANSWER_BYTES} bytes"
                    raise CommandError(msg)
            return httpx2.Response(
                response.status_code, headers=_kept(response.headers), content=bytes(read)
            )


def tls_context() -> ssl.SSLContext:
    """What GitHub's certificate is checked against: the CA bundle this package is locked to.

    The production image has no CA store of its own, and the HTTP client reads the system's
    on Linux, so left to itself it could verify nothing and every request would fail. The
    bundle (``certifi``) comes with the package at ``uv.lock``'s version; no variable of the
    environment names another.
    """
    return ssl.create_default_context(cafile=certifi.where())


def _kept(headers: httpx2.Headers) -> dict[str, str]:
    """The answer's headers this module reads: the body is kept decoded, so its coding is not."""
    names = ("x-ratelimit-remaining", "retry-after", EXPIRY_HEADER)
    return {name: headers[name] for name in names if name in headers}


def _request(rest: Sequence[str]) -> _Request:
    """The request a ``gh api`` command stands for, after its first four words.

    Raises:
        CommandError: It is not one of the commands the GitHub source sends.
    """
    match rest:
        case ["--method", "GET", path] if (repo := _REPO_PATH.fullmatch(path)) is not None:
            return _Request("GET", f"/{path}", repo.group(1))
        case ["graphql", "-f", document, *fields] if document.startswith("query="):
            variables = _variables(fields)
            owner = variables.get("owner")
            if isinstance(owner, str):
                body = json.dumps(
                    {"query": document.removeprefix("query="), "variables": variables}
                )
                return _Request("POST", "/graphql", owner, body)
        case _:
            pass
    msg = "not a GitHub request the collector makes"
    raise CommandError(msg)


def _variables(fields: Sequence[str]) -> dict[str, str | int]:
    """A query's variables from ``gh``'s ``-f name=text`` and ``-F name=number`` pairs.

    Raises:
        CommandError: The fields are not such pairs.
    """
    variables: dict[str, str | int] = {}
    if len(fields) % 2:
        msg = "not a GitHub request the collector makes"
        raise CommandError(msg)
    for flag, field in zip(fields[::2], fields[1::2], strict=True):
        name, found, value = field.partition("=")
        if flag == "-f" and found:
            variables[name] = value
        elif flag == "-F" and found and value.lstrip("-").isdigit():
            variables[name] = int(value)
        else:
            msg = "not a GitHub request the collector makes"
            raise CommandError(msg)
    return variables


def _failed(words: str) -> CommandResult:
    return CommandResult(returncode=1, stdout="", stderr=words)


def _points_left(answer: CommandResult) -> int:
    """The GraphQL points ``GET /rate_limit`` answered; 0 for an answer that names none.

    An answer that is not what the source expects sorts first, so the source reads it and
    says so, instead of a cycle starting on a budget nobody read.
    """
    try:
        document: object = json.loads(answer.stdout)
    except ValueError:
        return 0
    for key in ("resources", "graphql", "remaining"):
        document = document.get(key) if isinstance(document, Mapping) else None
    return document if isinstance(document, int) else 0


def _log_expiry(request: _Request, headers: httpx2.Headers) -> None:
    """Say when an owner's token expires, once a cycle: at the look, from GitHub's header."""
    expires = headers.get(EXPIRY_HEADER)
    if request.path != "/rate_limit" or expires is None or _EXPIRY.fullmatch(expires) is None:
        return
    structlog.get_logger(__name__).info(
        "github_token_expires", owner=request.owner, expires=expires
    )
