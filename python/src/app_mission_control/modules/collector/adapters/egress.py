"""The collector service's way out: a proxy that opens a tunnel to GitHub's API and nothing else.

The local run's collector is on a Compose network with no route off the machine (design D20).
This is the `egress` service beside it, on that network and on one that has a route: the one
door. It speaks only ``CONNECT``, and only to a target on its allowlist, by name and port
exactly; then it carries bytes both ways and reads none of them (the tunnel holds TLS, end to
end, between the collector and GitHub). It holds no credential and sees none.

Anything else is refused and closed: another method, another target, a request head that is too
long or too slow. A refusal says nothing the request sent.
"""

import asyncio
import contextlib
import re

import structlog

MAX_HEAD_BYTES = 8192
HEAD_TIMEOUT_S = 10.0
CONNECT_TIMEOUT_S = 10.0
_CONNECT = re.compile(rb"CONNECT ([A-Za-z0-9.-]{1,253}):([0-9]{1,5}) HTTP/1\.[01]")
_TARGET = re.compile(r"[a-z0-9.-]{1,253}:[0-9]{1,5}")
_CHUNK = 65536

REFUSED = b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
BAD_REQUEST = b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
UNREACHABLE = b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
ESTABLISHED = b"HTTP/1.1 200 Connection established\r\n\r\n"


def allowed(targets: list[str]) -> frozenset[str]:
    """The allowlist, from ``host:port`` texts, in lower case.

    Raises:
        ValueError: One is not a host name and a port.
    """
    lowered = frozenset(target.lower() for target in targets)
    wrong = sorted(target for target in lowered if _TARGET.fullmatch(target) is None)
    if wrong or not lowered:
        msg = "--allow takes a host name and a port, as in api.github.com:443"
        raise ValueError(msg)
    return lowered


class EgressProxy:
    """A ``CONNECT`` proxy for the targets in ``allow`` (``host:port``, lower case) alone."""

    def __init__(self, allow: frozenset[str]) -> None:
        self._allow = allow

    async def serve(self, host: str, port: int) -> None:
        """Listen on ``host:port`` until cancelled."""
        server = await asyncio.start_server(self.handle, host, port)
        structlog.get_logger(__name__).info(
            "egress_listening", port=port, allow=sorted(self._allow)
        )
        async with server:
            await server.serve_forever()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """One connection: a tunnel to an allowed target, or a refusal."""
        try:
            await self._handle(reader, writer)
        finally:
            await _closed(writer)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        log = structlog.get_logger(__name__)
        try:
            async with asyncio.timeout(HEAD_TIMEOUT_S):
                head = await reader.readuntil(b"\r\n\r\n")
        except TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError:
            writer.write(BAD_REQUEST)
            return
        asked = _CONNECT.fullmatch(head.split(b"\r\n", 1)[0])
        if asked is None or len(head) > MAX_HEAD_BYTES:
            log.warning("egress_refused", reason="not a CONNECT to a host name and a port")
            writer.write(REFUSED)
            return
        host, port = asked.group(1).decode().lower(), int(asked.group(2))
        if f"{host}:{port}" not in self._allow:
            # The name is letters, digits, dots and dashes, by the pattern: safe to log.
            log.warning("egress_refused", reason="not on the allowlist", target=f"{host}:{port}")
            writer.write(REFUSED)
            return
        try:
            async with asyncio.timeout(CONNECT_TIMEOUT_S):
                far_reader, far_writer = await asyncio.open_connection(host, port)
        except TimeoutError, OSError:
            log.warning("egress_unreachable", target=f"{host}:{port}")
            writer.write(UNREACHABLE)
            return
        try:
            writer.write(ESTABLISHED)
            await writer.drain()
            async with asyncio.TaskGroup() as both:
                both.create_task(_carry(reader, far_writer))
                both.create_task(_carry(far_reader, writer))
        except* OSError:
            pass  # either side went away: the tunnel is over
        finally:
            await _closed(far_writer)


async def _carry(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
    """Bytes from ``source`` to ``sink`` until ``source`` ends; then ``sink`` is told so."""
    while chunk := await source.read(_CHUNK):
        sink.write(chunk)
        await sink.drain()
    if sink.can_write_eof():
        sink.write_eof()


async def _closed(writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(OSError):
        writer.close()
        await writer.wait_closed()
