"""The egress proxy: a tunnel to a target on its allowlist, and a refusal for anything else."""

import asyncio
import contextlib
import socket
from collections.abc import AsyncIterator

import pytest
from structlog.testing import capture_logs

from app_mission_control.modules.collector.adapters import egress
from app_mission_control.modules.collector.adapters.egress import (
    EgressProxy,
    allowed,
)


async def echo(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """The far side: says what it was sent, in capitals, until the near side is done."""
    while data := await reader.read(1024):
        writer.write(data.upper())
        await writer.drain()
    writer.close()


def port_of(server: asyncio.Server) -> int:
    port = server.sockets[0].getsockname()[1]
    assert isinstance(port, int)
    return port


@pytest.fixture
async def far() -> AsyncIterator[int]:
    server = await asyncio.start_server(echo, "127.0.0.1", 0)
    async with server:
        yield port_of(server)


@pytest.fixture
async def proxy(far: int) -> AsyncIterator[int]:
    """A proxy that allows the far side alone."""
    targets = allowed([f"127.0.0.1:{far}"])
    server = await asyncio.start_server(EgressProxy(targets).handle, "127.0.0.1", 0)
    async with server:
        yield port_of(server)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    assert isinstance(port, int)
    return port


LIMIT_S = 20.0
"""How long a test waits on the proxy: one that lets too much through fails here, not by hanging."""


async def ask(proxy: int, head: bytes) -> tuple[bytes, asyncio.StreamReader, asyncio.StreamWriter]:
    async with asyncio.timeout(LIMIT_S):
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy)
        writer.write(head)
        await writer.drain()
        return await reader.readuntil(b"\r\n\r\n"), reader, writer


async def shut(writer: asyncio.StreamWriter) -> None:
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()


async def rest(reader: asyncio.StreamReader) -> bytes:
    """What is left to read until the proxy closes the connection."""
    async with asyncio.timeout(LIMIT_S):
        return await reader.read()


@pytest.mark.anyio
async def test_a_tunnel_to_an_allowed_target_carries_bytes_both_ways(proxy: int, far: int) -> None:
    head = f"CONNECT 127.0.0.1:{far} HTTP/1.1\r\nHost: 127.0.0.1:{far}\r\n\r\n".encode()
    answer, reader, writer = await ask(proxy, head)
    assert answer == b"HTTP/1.1 200 Connection established\r\n\r\n"
    writer.write(b"hello")
    await writer.drain()
    assert await reader.readexactly(5) == b"HELLO"
    writer.write_eof()
    assert await rest(reader) == b""  # the far side ended, and so does the tunnel
    writer.close()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "head",
    [
        b"CONNECT example.com:443 HTTP/1.1\r\n\r\n",
        b"CONNECT 127.0.0.1:1 HTTP/1.1\r\n\r\n",
        b"GET http://127.0.0.1:{far}/ HTTP/1.1\r\n\r\n",
        b"GET / HTTP/1.1\r\nHost: 127.0.0.1:{far}\r\n\r\n",
        b"CONNECT 127.0.0.1:{far}/path HTTP/1.1\r\n\r\n",
        b"CONNECT user@127.0.0.1:{far} HTTP/1.1\r\n\r\n",
        b"CONNECT 127.0.0.1:{far} HTTP/1.1 extra\r\n\r\n",
        b"connect 127.0.0.1:{far} HTTP/1.1\r\n\r\n",
        b"POST 127.0.0.1:{far} HTTP/1.1\r\n\r\n",  # the allowed target, by another method
        b"GET 127.0.0.1:{far} HTTP/1.1\r\n\r\n",
        b"OPTIONS 127.0.0.1:{far} HTTP/1.1\r\n\r\n",
        b"CONNECT 127.0.0.1:{far} HTTP/1.1\r\nX-Pad: " + b"x" * 9000 + b"\r\n\r\n",
        b"\r\n\r\n",
    ],
)
async def test_anything_else_is_refused_and_closed(head: bytes, proxy: int, far: int) -> None:
    with capture_logs() as logs:
        answer, reader, writer = await ask(proxy, head.replace(b"{far}", str(far).encode()))
        assert answer.startswith(b"HTTP/1.1 403 Forbidden\r\n")
        assert await rest(reader) == b""
        writer.close()
    (refusal,) = logs
    assert refusal["event"] == "egress_refused"
    assert "X-Pad" not in str(refusal)


@pytest.mark.anyio
async def test_a_target_is_matched_by_name_whatever_its_case(far: int) -> None:
    targets = allowed([f"LocalHost:{far}"])
    assert targets == {f"localhost:{far}"}
    server = await asyncio.start_server(EgressProxy(targets).handle, "127.0.0.1", 0)
    async with server:
        answer, _, writer = await ask(
            port_of(server), f"CONNECT LOCALHOST:{far} HTTP/1.1\r\n\r\n".encode()
        )
        assert answer.startswith(b"HTTP/1.1 200 ")
        writer.close()


@pytest.mark.anyio
async def test_a_request_head_that_never_ends_is_a_bad_request(
    proxy: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(egress, "HEAD_TIMEOUT_S", 0.2)
    answer, reader, writer = await ask(proxy, b"CONNECT example.com:443 HTTP/1.1\r\n")
    assert answer.startswith(b"HTTP/1.1 400 Bad Request\r\n")
    assert await rest(reader) == b""
    writer.close()


@pytest.mark.anyio
async def test_a_connection_closed_before_its_head_is_dropped(proxy: int) -> None:
    reader, writer = await asyncio.open_connection("127.0.0.1", proxy)
    writer.write(b"CONNECT exam")
    writer.write_eof()
    assert (await rest(reader)).startswith(b"HTTP/1.1 400 ")
    writer.close()


@pytest.mark.anyio
async def test_an_allowed_target_that_does_not_answer_is_a_bad_gateway() -> None:
    closed = free_port()  # nothing listens there
    server = await asyncio.start_server(
        EgressProxy(allowed([f"127.0.0.1:{closed}"])).handle, "127.0.0.1", 0
    )
    async with server:
        with capture_logs() as logs:
            head = f"CONNECT 127.0.0.1:{closed} HTTP/1.1\r\n\r\n".encode()
            answer, _, writer = await ask(port_of(server), head)
            assert answer.startswith(b"HTTP/1.1 502 Bad Gateway\r\n")
            writer.close()
    assert [entry["event"] for entry in logs] == ["egress_unreachable"]


@pytest.mark.anyio
async def test_a_near_side_that_goes_away_ends_the_tunnel(proxy: int, far: int) -> None:
    answer, _, writer = await ask(proxy, f"CONNECT 127.0.0.1:{far} HTTP/1.1\r\n\r\n".encode())
    assert answer.startswith(b"HTTP/1.1 200 ")
    writer.transport.abort()
    await asyncio.sleep(0.1)  # nothing is left running, and nothing was raised into the loop


@pytest.mark.anyio
async def test_a_tunnel_that_carries_nothing_is_closed_after_the_idle_limit(
    proxy: int, far: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(egress, "IDLE_TIMEOUT_S", 0.4)
    with capture_logs() as logs:
        answer, reader, writer = await ask(
            proxy, f"CONNECT 127.0.0.1:{far} HTTP/1.1\r\n\r\n".encode()
        )
        assert answer.startswith(b"HTTP/1.1 200 ")
        for _ in range(4):  # 0.8 s in all: each chunk carried puts the limit off again
            await asyncio.sleep(0.2)
            writer.write(b"hello")
            await writer.drain()
            async with asyncio.timeout(LIMIT_S):
                assert await reader.readexactly(5) == b"HELLO"
        assert [entry["event"] for entry in logs] == []
        assert await rest(reader) == b""  # nothing more is sent, and the proxy ends it
        await shut(writer)
    assert [entry["event"] for entry in logs] == ["egress_idle_tunnel_closed"]


@pytest.mark.anyio
async def test_a_tunnel_whose_near_side_has_ended_does_not_outlive_the_idle_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A far side that never closes: the half-open tunnel is not kept for ever."""
    monkeypatch.setattr(egress, "IDLE_TIMEOUT_S", 0.3)
    silent = asyncio.Event()

    async def never_closes(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        del reader
        await silent.wait()
        writer.close()

    far = await asyncio.start_server(never_closes, "127.0.0.1", 0)
    target = f"127.0.0.1:{port_of(far)}"
    server = await asyncio.start_server(EgressProxy(allowed([target])).handle, "127.0.0.1", 0)
    async with far, server:
        answer, reader, writer = await ask(
            port_of(server), f"CONNECT {target} HTTP/1.1\r\n\r\n".encode()
        )
        assert answer.startswith(b"HTTP/1.1 200 ")
        writer.write_eof()
        assert await rest(reader) == b""
        await shut(writer)
        silent.set()


@pytest.mark.anyio
async def test_one_connection_more_than_the_cap_is_answered_busy_and_closed(
    proxy: int, far: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(egress, "MAX_CONNECTIONS", 2)
    head = f"CONNECT 127.0.0.1:{far} HTTP/1.1\r\n\r\n".encode()
    held = [await ask(proxy, head) for _ in range(2)]
    assert all(answer.startswith(b"HTTP/1.1 200 ") for answer, _, _ in held)
    with capture_logs() as logs:
        # Answered before anything is read of it, so this one sends nothing first.
        async with asyncio.timeout(LIMIT_S):
            reader, writer = await asyncio.open_connection("127.0.0.1", proxy)
        assert (await rest(reader)).startswith(b"HTTP/1.1 503 Service Unavailable\r\n")
        await shut(writer)
    assert [entry["event"] for entry in logs] == ["egress_busy"]
    _, first_reader, first_writer = held[0]
    first_writer.write_eof()
    assert await rest(first_reader) == b""  # one tunnel ends, and its place is free again
    await shut(first_writer)
    for _ in range(100):
        try:
            answer, _, writer = await ask(proxy, head)
        except OSError, asyncio.IncompleteReadError:  # still busy: closed with the head unread
            await asyncio.sleep(0.05)
            continue
        await shut(writer)
        if answer.startswith(b"HTTP/1.1 200 "):
            break
        await asyncio.sleep(0.05)
    else:
        pytest.fail("the place of a tunnel that ended was not given to another")
    await shut(held[1][2])


@pytest.mark.anyio
async def test_a_connection_whose_close_is_stalled_still_counts_until_it_is_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A near side that reads nothing holds its close up: its place is not free meanwhile."""
    monkeypatch.setattr(egress, "MAX_CONNECTIONS", 2)
    monkeypatch.setattr(egress, "IDLE_TIMEOUT_S", 0.3)
    monkeypatch.setattr(egress, "CLOSE_TIMEOUT_S", 4.0)

    async def floods(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        del reader
        writer.write(b"x" * 32_000_000)  # more than the near side, reading nothing, will take
        with contextlib.suppress(OSError):
            await writer.drain()
        writer.close()

    far = await asyncio.start_server(floods, "127.0.0.1", 0)
    target = f"127.0.0.1:{port_of(far)}"
    server = await asyncio.start_server(EgressProxy(allowed([target])).handle, "127.0.0.1", 0)
    head = f"CONNECT {target} HTTP/1.1\r\n\r\n".encode()

    async def refused() -> bool:
        async with asyncio.timeout(LIMIT_S):
            reader, writer = await asyncio.open_connection("127.0.0.1", port_of(server))
        try:
            return (await rest(reader)).startswith(b"HTTP/1.1 503 ")
        finally:
            writer.transport.abort()

    async with far, server:
        with capture_logs() as logs:
            held = [await ask(port_of(server), head) for _ in range(2)]  # and read no more
            for _ in range(200):  # until both tunnels are ended as idle, and being closed
                if [entry["event"] for entry in logs].count("egress_idle_tunnel_closed") == 2:
                    break
                await asyncio.sleep(0.05)
            else:
                pytest.fail("the two tunnels were not ended as idle")
            assert await refused()  # both closes are held up: neither place is free yet
        for _ in range(200):  # until a held-up close is cut short, and its place given on
            try:
                answer, _, writer = await ask(port_of(server), head)
            except OSError, asyncio.IncompleteReadError:
                await asyncio.sleep(0.05)
                continue
            writer.transport.abort()
            if answer.startswith(b"HTTP/1.1 200 "):
                break
            await asyncio.sleep(0.05)
        else:
            pytest.fail("a close that was held up was never cut short")
        for _, _, writer in held:
            writer.transport.abort()


@pytest.mark.parametrize("targets", [[], ["api.github.com"], ["api.github.com:https"], ["a b:1"]])
def test_an_allowlist_is_host_names_with_ports_and_never_empty(targets: list[str]) -> None:
    with pytest.raises(ValueError, match="--allow takes a host name and a port"):
        allowed(targets)


@pytest.mark.anyio
async def test_it_serves_until_cancelled(far: int) -> None:
    port = free_port()
    serving = asyncio.create_task(
        EgressProxy(allowed([f"127.0.0.1:{far}"])).serve("127.0.0.1", port)
    )
    for _ in range(100):
        try:
            answer, _, writer = await ask(
                port, f"CONNECT 127.0.0.1:{far} HTTP/1.1\r\n\r\n".encode()
            )
        except OSError:
            await asyncio.sleep(0.05)
            continue
        assert answer.startswith(b"HTTP/1.1 200 ")
        writer.close()
        break
    else:
        pytest.fail("the proxy never listened")
    serving.cancel()
    with pytest.raises(asyncio.CancelledError):
        await serving
