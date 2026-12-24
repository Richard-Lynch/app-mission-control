"""The collector service's way out: a proxy that opens a tunnel to GitHub's API and nothing else.

The local run's collector is on a Compose network with no route off the machine (design D20).
This is the `egress` service beside it, on that network and on one that has a route: the one
door. It speaks only ``CONNECT``, and only to a target on its allowlist, by name and port
exactly; then it carries bytes both ways and reads none of them (the tunnel holds TLS, end to
end, between the collector and GitHub). It holds no credential and sees none.

Anything else is refused and closed: another method, another target, a request head that is too
long or too slow. A refusal says nothing the request sent.

It asks no one who they are: anything on either of its networks can open a tunnel, to the
allowlist's targets alone. So what it can be made to spend is bounded: at most
``MAX_CONNECTIONS`` connections at once (one more is answered 503 and closed), a tunnel that
carries nothing either way for ``IDLE_TIMEOUT_S`` is closed, and a close that the other side
holds up is cut short after ``CLOSE_TIMEOUT_S``; a connection counts until it is really closed.
"""

import asyncio
import contextlib
import re

import structlog

MAX_HEAD_BYTES = 8192
HEAD_TIMEOUT_S = 10.0
CONNECT_TIMEOUT_S = 10.0
IDLE_TIMEOUT_S = 120.0
"""A tunnel that carries nothing in either direction for this long is closed. The collector's own
requests end within 60 s and each opens its own tunnel."""
CLOSE_TIMEOUT_S = 5.0
"""How long a close may wait for the other side to take what is still to be sent."""
MAX_CONNECTIONS = 32
"""Connections at once, tunnels and requests being read alike. A cycle makes its requests a few
at a time."""
_CONNECT = re.compile(rb"CONNECT ([A-Za-z0-9.-]{1,253}):([0-9]{1,5}) HTTP/1\.[01]")
_TARGET = re.compile(r"[a-z0-9.-]{1,253}:[0-9]{1,5}")
_CHUNK = 65536

REFUSED = b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
BAD_REQUEST = b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
UNREACHABLE = b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
ESTABLISHED = b"HTTP/1.1 200 Connection established\r\n\r\n"
BUSY = b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"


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
        self._open = 0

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
        if self._open >= MAX_CONNECTIONS:
            structlog.get_logger(__name__).warning("egress_busy", open=self._open)
            with contextlib.suppress(OSError):
                writer.write(BUSY)
            await _closed(writer)
            return
        self._open += 1
        try:
            try:
                await self._handle(reader, writer)
            finally:
                await _closed(writer)
        finally:
            # Only now: a connection counts until it is really gone, so a peer that stalls
            # its close cannot make room for one more than the cap.
            self._open -= 1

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
            await _tunnel(reader, writer, far_reader, far_writer)
        except TimeoutError:
            log.info("egress_idle_tunnel_closed", target=f"{host}:{port}")
        except OSError:
            pass  # the near side went away before the tunnel was open
        finally:
            await _closed(far_writer)


async def _tunnel(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    far_reader: asyncio.StreamReader,
    far_writer: asyncio.StreamWriter,
) -> None:
    """Carry bytes both ways until both sides have ended, or one has gone away.

    Raises:
        TimeoutError: Nothing was carried either way for ``IDLE_TIMEOUT_S``.
    """
    async with asyncio.timeout(IDLE_TIMEOUT_S) as idle:
        try:
            async with asyncio.TaskGroup() as both:
                both.create_task(_carry(reader, far_writer, idle))
                both.create_task(_carry(far_reader, writer, idle))
        except* OSError:
            pass  # either side went away: the tunnel is over


async def _carry(
    source: asyncio.StreamReader, sink: asyncio.StreamWriter, idle: asyncio.Timeout
) -> None:
    """Bytes from ``source`` to ``sink`` until ``source`` ends; then ``sink`` is told so.

    Each chunk carried puts the tunnel's idle limit off again.
    """
    while chunk := await source.read(_CHUNK):
        idle.reschedule(asyncio.get_running_loop().time() + IDLE_TIMEOUT_S)
        sink.write(chunk)
        await sink.drain()
    if sink.can_write_eof():
        sink.write_eof()


async def _closed(writer: asyncio.StreamWriter) -> None:
    """Close ``writer`` and wait until it is closed, for ``CLOSE_TIMEOUT_S`` at most.

    A close waits for what is still to be sent, which a peer that reads nothing can hold up
    for ever: after the limit the connection is dropped as it is.
    """
    try:
        writer.close()
        async with asyncio.timeout(CLOSE_TIMEOUT_S):
            await writer.wait_closed()
    except TimeoutError:
        writer.transport.abort()
    except OSError:
        pass
