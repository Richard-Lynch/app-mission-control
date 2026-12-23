"""The request guard of design D7: every request the app serves passes it, or is refused.

The app has no login in v1 and publishes on loopback only. What stops a web page from reading the
data or forging a snapshot (by rebinding its DNS name to 127.0.0.1, or by posting across origins)
is this middleware, in front of every route: REST, MCP over HTTP, the docs and static files alike.

- ``Host`` must be in the allowlist (403 otherwise): a rebinding page's requests carry its own name.
- ``Origin``, when sent, must be in the allowlist too (403): a browser sends it on every
  cross-origin request and on every same-origin write. It is exactly ``scheme://host[:port]``,
  as a browser writes it: a value with anything more (a path, a query, a fragment, a user, a
  space or a tab) is refused, never tidied up and then matched.
- A request with a body, of any method, must be ``Content-Type: application/json`` (415), and no
  larger than the cap (413), whether it declares its length or streams it. A writing method
  (POST, PUT, PATCH, DELETE) must be JSON even with no body.
- ``Host``, ``Origin`` and ``Content-Length`` are sent once at most, and ``Content-Length`` is
  ASCII digits (400 otherwise): two values, or a number the guard and the server could read
  differently, are how a request is smuggled past a check.
- No ``Access-Control-*`` header ever leaves the app: the browser reaches it through one origin.

Whatever a request carries, the guard answers with one of these refusals or passes it on; it never
raises. It reads the raw header list, in any case, and not through a parsed view of it: a server
lower-cases header names, but nothing here depends on that.

An allowlist entry is a host name or address, with or without a port: ``localhost`` allows that
name on any port, ``localhost:8000`` on that port only.
"""

import re
from collections.abc import Iterable, Mapping
from http import HTTPStatus

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

BODY_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
JSON = "application/json"
SENT_ONCE = ("host", "origin", "content-length")
CORS_PREFIX = b"access-control-"

# An origin as a browser serialises it: a lower-case scheme, then a host name, an IPv4 address
# or a bracketed IPv6 address, then a port or nothing. Matched whole (``fullmatch``), in ASCII.
ORIGIN = re.compile(
    r"https?://(?P<authority>(?:[A-Za-z0-9._-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]+)?)", re.ASCII
)

type Refusal = tuple[HTTPStatus, str]


def is_ascii_digits(value: str) -> bool:
    """Whether ``value`` is one or more of 0-9: ``str.isdigit`` alone also takes ``²`` and ``٣``."""
    return value.isascii() and value.isdigit()


def split_host(value: str) -> tuple[str, str | None]:
    """``host[:port]`` as a lower-cased name and its port; an IPv6 address keeps its brackets.

    Returns:
        The name, and the port when there is one.
    """
    value = value.strip().lower()
    name, separator, port = value.rpartition(":")
    if separator and is_ascii_digits(port) and not name.endswith(":"):
        return name, port
    return value, None


def header_values(scope: Scope) -> dict[str, list[str]]:
    """Every value of each request header, under its lower-cased name, in the order sent."""
    raw: Iterable[tuple[bytes, bytes]] = scope.get("headers", ())
    values: dict[str, list[str]] = {}
    for name, value in raw:
        values.setdefault(name.lower().decode("latin-1"), []).append(value.decode("latin-1"))
    return values


class HostAllowlist:
    """The hosts the app answers to, each with one port or any."""

    def __init__(self, entries: Iterable[str]) -> None:
        self._entries = frozenset(split_host(entry) for entry in entries)

    def allows(self, host: str) -> bool:
        """Whether ``host`` (a ``Host`` header, or an origin's authority) is in the list."""
        name, port = split_host(host)
        return bool(name) and ((name, None) in self._entries or (name, port) in self._entries)

    def allows_origin(self, origin: str) -> bool:
        """Whether an ``Origin`` header is exactly an http(s) origin whose authority is listed.

        Never parsed as a URL: a URL parser drops tabs and line breaks and sets a path, a query
        and a fragment aside, so a value that is not an origin would come out looking like one.
        """
        match = ORIGIN.fullmatch(origin)
        return match is not None and self.allows(match["authority"])


class RequestGuard:
    """ASGI middleware: refuses what D7 forbids before any route runs."""

    def __init__(self, app: ASGIApp, *, allowed_hosts: Iterable[str], max_body_bytes: int) -> None:
        self._app = app
        self._hosts = HostAllowlist(allowed_hosts)
        self._max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Serve one connection: pass it on, or answer with the refusal."""
        if scope["type"] == "lifespan":
            await self._app(scope, receive, send)
            return
        if scope["type"] != "http":  # nothing else is served: a websocket is closed unanswered
            await send({"type": "websocket.close", "code": 1008})
            return
        headers = header_values(scope)
        refusal = self._refusal(str(scope["method"]), headers)
        if refusal is None:
            # The body is read whole before any route runs, whatever the method: a GET can carry
            # one too, and a route that reads it must get no more than the cap, and only JSON.
            body = await self._read_body(receive)
            if body is None:
                refusal = self._too_large
            elif body and not _is_json(headers):
                refusal = _NOT_JSON
            else:
                await self._serve(scope, _replay(body, receive), send)
                return
        status, detail = refusal
        await JSONResponse({"detail": detail}, status_code=status)(scope, receive, send)

    def _refusal(self, method: str, headers: Mapping[str, list[str]]) -> Refusal | None:
        """Why the request is refused, from its head alone; None when it may go on."""
        for name in SENT_ONCE:
            if len(headers.get(name, ())) > 1:
                return HTTPStatus.BAD_REQUEST, f"more than one {name} header"
        if not self._hosts.allows("".join(headers.get("host", ()))):
            return HTTPStatus.FORBIDDEN, "host not allowed"
        for origin in headers.get("origin", ()):
            if not self._hosts.allows_origin(origin):
                return HTTPStatus.FORBIDDEN, "origin not allowed"
        return self._body_refusal(method, headers)

    def _body_refusal(self, method: str, headers: Mapping[str, list[str]]) -> Refusal | None:
        """Why the body the head announces is refused, before any of it is read."""
        declared = 0
        for length in headers.get("content-length", ()):
            if not is_ascii_digits(length):
                return HTTPStatus.BAD_REQUEST, "content-length must be digits"
            # Compared by its digits first: int() refuses a number thousands of digits long.
            digits = length.lstrip("0")
            declared = (
                self._max_body_bytes + 1
                if len(digits) > len(str(self._max_body_bytes))
                else int(digits or "0")
            )
        has_body = declared > 0 or "transfer-encoding" in headers
        if (method in BODY_METHODS or has_body) and not _is_json(headers):
            return _NOT_JSON
        if declared > self._max_body_bytes:
            return self._too_large
        return None

    @property
    def _too_large(self) -> Refusal:
        return HTTPStatus.CONTENT_TOO_LARGE, f"body over {self._max_body_bytes} bytes"

    async def _serve(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Run the app, dropping any CORS header it sets, however it spells the name."""

        async def without_cors(message: Message) -> None:
            if message["type"] == "http.response.start":
                sent: Iterable[tuple[bytes, bytes]] = message.get("headers", ())
                kept = [(name, value) for name, value in sent if not _is_cors(name)]
                message = {**message, "headers": kept}
            await send(message)

        await self._app(scope, receive, without_cors)

    async def _read_body(self, receive: Receive) -> bytes | None:
        """The whole body, read before any route runs; None as soon as it goes over the cap.

        A body that streams without declaring its length is counted here, so nothing downstream
        ever holds more than the cap. A client that goes away mid-body leaves what was read: the
        app then fails to parse it, and nobody is there for the answer.
        """
        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                break
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > self._max_body_bytes:
                return None
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        return b"".join(chunks)


_NOT_JSON: Refusal = (HTTPStatus.UNSUPPORTED_MEDIA_TYPE, f"content type must be {JSON}")


def _is_json(headers: Mapping[str, list[str]]) -> bool:
    """Whether the request names JSON as its content type, once and only once."""
    media_types = [
        value.partition(";")[0].strip().lower() for value in headers.get("content-type", ())
    ]
    return media_types == [JSON]


def _is_cors(name: bytes) -> bool:
    return name.lower().startswith(CORS_PREFIX)


def _replay(body: bytes, receive: Receive) -> Receive:
    """A ``receive`` that hands the app ``body`` once, then whatever the connection says next."""
    sent = False

    async def replay() -> Message:
        nonlocal sent
        if sent:
            return await receive()
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return replay
