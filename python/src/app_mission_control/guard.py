"""The request guard of design D7: every request the app serves passes it, or is refused.

The app has no login in v1 and publishes on loopback only. What stops a web page from reading the
data or forging a snapshot (by rebinding its DNS name to 127.0.0.1, or by posting across origins)
is this middleware, in front of every route: REST, MCP over HTTP, the docs and static files alike.

- ``Host`` must be in the allowlist (403 otherwise): a rebinding page's requests carry its own name.
- ``Origin``, when sent, must be in the allowlist too (403): a browser sends it on every
  cross-origin request and on every same-origin write.
- A request with a body must be ``Content-Type: application/json`` (415), and no larger than the
  cap (413), whether it declares its length or streams it.
- No ``Access-Control-*`` header ever leaves the app: the browser reaches it through one origin.

An allowlist entry is a host name or address, with or without a port: ``localhost`` allows that
name on any port, ``localhost:8000`` on that port only.
"""

from collections.abc import Iterable
from http import HTTPStatus
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

BODY_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
JSON = "application/json"


def split_host(value: str) -> tuple[str, str | None]:
    """``host[:port]`` as a lower-cased name and its port; an IPv6 address keeps its brackets.

    Returns:
        The name, and the port when there is one.
    """
    value = value.strip().lower()
    name, separator, port = value.rpartition(":")
    if separator and port.isdigit() and not name.endswith(":"):
        return name, port
    return value, None


class HostAllowlist:
    """The hosts the app answers to, each with one port or any."""

    def __init__(self, entries: Iterable[str]) -> None:
        self._entries = frozenset(split_host(entry) for entry in entries)

    def allows(self, host: str) -> bool:
        """Whether ``host`` (a ``Host`` header, or an origin's authority) is in the list."""
        name, port = split_host(host)
        return bool(name) and ((name, None) in self._entries or (name, port) in self._entries)

    def allows_origin(self, origin: str) -> bool:
        """Whether an ``Origin`` header names an http(s) origin whose authority is in the list."""
        parts = urlsplit(origin)
        return parts.scheme in {"http", "https"} and self.allows(parts.netloc)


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
        refusal = self._refusal(str(scope["method"]), Headers(scope=scope))
        if refusal is not None:
            status, detail = refusal
            await JSONResponse({"detail": detail}, status_code=status)(scope, receive, send)
            return
        await self._serve(scope, receive, send)

    def _refusal(self, method: str, headers: Headers) -> tuple[HTTPStatus, str] | None:
        """Why the request is refused, from its head alone; None when it may go on."""
        if not self._hosts.allows(headers.get("host", "")):
            return HTTPStatus.FORBIDDEN, "host not allowed"
        origin = headers.get("origin")
        if origin is not None and not self._hosts.allows_origin(origin):
            return HTTPStatus.FORBIDDEN, "origin not allowed"
        if method not in BODY_METHODS:
            return None
        media_type = headers.get("content-type", "").partition(";")[0].strip().lower()
        if media_type != JSON:
            return HTTPStatus.UNSUPPORTED_MEDIA_TYPE, f"content type must be {JSON}"
        length = headers.get("content-length", "")
        if length.isdigit() and int(length) > self._max_body_bytes:
            return HTTPStatus.CONTENT_TOO_LARGE, self._too_large
        return None

    @property
    def _too_large(self) -> str:
        return f"body over {self._max_body_bytes} bytes"

    async def _serve(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Run the app on a body within the cap, dropping any CORS header it sets."""
        replay = receive
        if scope["method"] in BODY_METHODS:
            body = await self._read_body(receive)
            if body is None:
                response = JSONResponse(
                    {"detail": self._too_large}, status_code=HTTPStatus.CONTENT_TOO_LARGE
                )
                await response(scope, receive, send)
                return
            replay = _replay(body, receive)

        async def without_cors(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name in [key for key in headers if key.startswith("access-control-")]:
                    del headers[name]
            await send(message)

        await self._app(scope, replay, without_cors)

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
