"""The request guard against hostile input, driven as a server drives it: raw ASGI.

A client library would refuse to send most of these, and a browser would never: they are what a
hand-built request can carry. Whatever arrives, the guard answers with one of its own refusals or
passes on a request within its rules; it never raises, and so never answers 500.
"""

import asyncio
from collections.abc import Sequence

import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from starlette.types import Message, Receive, Scope, Send

from app_mission_control.guard import HostAllowlist, RequestGuard, split_host

CAP = 10
HOST = (b"host", b"localhost:8000")
JSON = (b"content-type", b"application/json")
type RawHeaders = Sequence[tuple[bytes, bytes]]


class Inner:
    """The app behind the guard: reads the whole body, answers 200 with CORS headers set."""

    def __init__(self) -> None:
        self.bodies: list[bytes] = []

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        assert scope["type"] == "http"
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body", False):
                break
        self.bodies.append(body)
        headers = [
            (b"Access-Control-Allow-Origin", b"*"),
            (b"ACCESS-CONTROL-ALLOW-CREDENTIALS", b"true"),
            (b"access-control-allow-methods", b"PUT"),
            (b"X-Kept", b"yes"),
        ]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        await send({"type": "http.response.body", "body": b"ok"})


class Answer:
    """What the guard sent back, and what the app behind it was given."""

    def __init__(self, sent: list[Message], bodies: list[bytes]) -> None:
        self.status = int(sent[0]["status"])
        self.headers = [name for name, _ in sent[0].get("headers", [])]
        self.bodies = bodies


def ask(method: str, headers: RawHeaders, chunks: Sequence[bytes] = (b"",)) -> Answer:
    """One request through the guard (cap: 10 bytes; allowed host: localhost on any port)."""
    inner = Inner()
    guard = RequestGuard(inner, allowed_hosts=("localhost",), max_body_bytes=CAP)
    pending = [
        {"type": "http.request", "body": chunk, "more_body": index < len(chunks) - 1}
        for index, chunk in enumerate(chunks)
    ]
    sent: list[Message] = []

    async def receive() -> Message:
        return pending.pop(0) if pending else {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {"type": "http", "method": method, "path": "/", "headers": list(headers)}
    asyncio.run(guard(scope, receive, send))
    return Answer(sent, inner.bodies)


def test_a_plain_request_passes() -> None:
    assert ask("GET", [HOST]).status == 200
    assert ask("PUT", [HOST, JSON, (b"content-length", b"2")], [b"{}"]).bodies == [b"{}"]


# 1. Content-Length, and a port, are ASCII digits or they are refused.


@pytest.mark.parametrize(
    "length",
    [b"\xb2", b"\xb9\xb2\xb3", b"-1", b"+5", b"1e3", b"0x10", b"5 5", b"five", b"", b"1.0", b"5,5"],
)
@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_a_malformed_content_length_is_a_400(method: str, length: bytes) -> None:
    answer = ask(method, [HOST, JSON, (b"content-length", length)], [b"{}"])
    assert (answer.status, answer.bodies) == (400, [])


def test_more_than_one_content_length_is_a_400() -> None:
    answer = ask("PUT", [HOST, JSON, (b"content-length", b"2"), (b"content-length", b"2")], [b"{}"])
    assert (answer.status, answer.bodies) == (400, [])


@pytest.mark.parametrize("length", [b"11", b"9" * 30, b"9" * 5000])
def test_a_declared_length_over_the_cap_is_a_413_however_long_the_number(length: bytes) -> None:
    answer = ask("PUT", [HOST, JSON, (b"content-length", length)], [b"{}"])
    assert (answer.status, answer.bodies) == (413, [])


@pytest.mark.parametrize(
    "host", ["localhost:\xb2", "localhost:٣", f"localhost:{chr(0xFF18)}{chr(0xFF10)}"]
)
def test_a_port_is_ascii_digits(host: str) -> None:
    """Superscript, Arabic-Indic and fullwidth digits are digits to ``str.isdigit``, not ports."""
    assert split_host(host) == (host, None)
    assert not HostAllowlist(["localhost"]).allows(host)


def test_a_host_with_a_port_that_is_not_ascii_digits_is_a_403() -> None:
    assert ask("GET", [(b"host", b"localhost:\xb2")]).status == 403


# 2. An Origin that cannot be parsed is refused, not an error.


@pytest.mark.parametrize(
    "origin",
    [b"http://[::1", b"http://[", b"https://[localhost]:x", b"http://]", b"//[", b"\xff\xfe", b""],
)
def test_an_origin_that_cannot_be_parsed_is_a_403(origin: bytes) -> None:
    assert not HostAllowlist(["localhost"]).allows_origin(origin.decode("latin-1"))
    answer = ask("GET", [HOST, (b"origin", origin)])
    assert (answer.status, answer.bodies) == (403, [])


@pytest.mark.parametrize(
    "origin",
    [
        b"http://local\thost:8000",  # a URL parser drops the tab and reads localhost
        b"http://localhost:8000\t",
        b"\thttp://localhost:8000",
        b"http://localhost:8000#fragment",
        b"http://localhost:8000?query=1",
        b"http://localhost:8000/",
        b"http://localhost:8000/path",
        b"http://localhost:8000 ",
        b" http://localhost:8000",
        b"http://user@localhost:8000",
        b"http://localhost:",
        b"http://localhost:8000:8000",
        b"http://:8000",
        b"http:///localhost:8000",
        b"http:localhost:8000",
        b"HTTP://localhost:8000",
        b"http://localhost:8000\n",
        b"http://localhost:8000\x00",
        b"http://localhost:\xb2",
        b"http://localhost:8000, http://localhost:8000",
    ],
)
def test_an_origin_that_is_more_than_scheme_host_and_port_is_a_403(origin: bytes) -> None:
    """Each of these names an allowed host to a parser that tidies its input: none is an origin."""
    assert not HostAllowlist(["localhost"]).allows_origin(origin.decode("latin-1"))
    answer = ask("GET", [HOST, (b"origin", origin)])
    assert (answer.status, answer.bodies) == (403, [])


@pytest.mark.parametrize(
    "origin",
    [
        b"http://localhost:8000",
        b"https://localhost:8000",
        b"http://localhost",
        b"http://LOCALHOST:1",
    ],
)
def test_an_exact_origin_of_an_allowed_host_passes(origin: bytes) -> None:
    assert ask("GET", [HOST, (b"origin", origin)]).status == 200


def test_an_ipv6_origin_is_matched_with_its_brackets() -> None:
    hosts = HostAllowlist(["[::1]:8000"])
    assert hosts.allows_origin("http://[::1]:8000")
    for refused in ("http://[::1]", "http://[::1]:8001", "http://::1:8000", "http://[::1]:8000/"):
        assert not hosts.allows_origin(refused), refused


HEADER_VALUES = st.one_of(
    st.binary(max_size=24),
    st.text(alphabet="[]:/@.%#?0123456789\xb2 \t-+htplocas", max_size=24).map(
        lambda text: text.encode("latin-1")
    ),
    st.sampled_from([b"localhost", b"localhost:8000", b"http://localhost:8000", b"10", b"11"]),
)
HEADER_NAMES = st.sampled_from(
    [b"host", b"origin", b"content-length", b"content-type", b"transfer-encoding"]
)


@given(
    method=st.sampled_from(["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE", ""]),
    headers=st.lists(st.tuples(HEADER_NAMES, HEADER_VALUES), max_size=6),
    chunks=st.lists(st.binary(max_size=8), min_size=1, max_size=3),
)
@example(method="PUT", headers=[HOST, JSON, (b"content-length", b"\xb2")], chunks=[b"{}"])
@example(method="GET", headers=[HOST, (b"origin", b"http://[::1")], chunks=[b""])
@example(method="GET", headers=[(b"host", b"localhost:\xb2")], chunks=[b""])
def test_no_header_value_makes_the_guard_raise(
    method: str, headers: list[tuple[bytes, bytes]], chunks: list[bytes]
) -> None:
    """Any Host, Origin, Content-Length or body: one of the guard's answers, never an exception."""
    answer = ask(method, headers, chunks)
    assert answer.status in {200, 400, 403, 413, 415}
    if answer.status != 200:
        assert answer.bodies == []  # a refused request never reaches the app
    else:
        (body,) = answer.bodies
        assert len(body) <= CAP
        assert not [name for name in answer.headers if name.lower().startswith(b"access-control-")]


# 3. No request of any method delivers more than the cap, or a body that is not JSON.


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS", "TRACE", "QUERY", "PUT"])
def test_a_body_over_the_cap_is_a_413_on_any_method(method: str) -> None:
    streamed = ask(method, [HOST, JSON], [b"012345", b"6789a"])
    declared = ask(method, [HOST, JSON, (b"content-length", b"11")], [b"0123456789a"])
    chunked = ask(method, [HOST, JSON, (b"transfer-encoding", b"chunked")], [b"0123456789a"])
    for answer in (streamed, declared, chunked):
        assert (answer.status, answer.bodies) == (413, [])


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS", "TRACE", "QUERY"])
def test_a_body_must_be_json_on_any_method(method: str) -> None:
    for headers in ([HOST], [HOST, (b"content-type", b"text/plain")]):
        answer = ask(method, headers, [b"a=1"])
        assert (answer.status, answer.bodies) == (415, [])
    declared = ask(method, [HOST, (b"content-length", b"3")], [b"a=1"])
    assert (declared.status, declared.bodies) == (415, [])


@pytest.mark.parametrize("method", ["GET", "QUERY"])
def test_a_json_body_within_the_cap_reaches_the_app_whole_on_any_method(method: str) -> None:
    answer = ask(method, [HOST, JSON], [b"01234", b"56789"])
    assert (answer.status, answer.bodies) == (200, [b"0123456789"])


def test_a_request_without_a_body_needs_no_content_type() -> None:
    assert ask("GET", [HOST]).bodies == [b""]
    assert ask("GET", [HOST, (b"content-length", b"0")]).status == 200


# 4. One Host, and at most one Origin.


@pytest.mark.parametrize(
    "headers",
    [
        [HOST, HOST],
        [HOST, (b"host", b"evil.example")],
        [(b"host", b"evil.example"), HOST],
        [HOST, (b"Host", b"evil.example")],
        [HOST, (b"origin", b"http://localhost:8000"), (b"origin", b"https://evil.example")],
        [HOST, (b"origin", b"https://evil.example"), (b"origin", b"http://localhost:8000")],
        [HOST, (b"origin", b"http://localhost:8000"), (b"Origin", b"http://localhost:8000")],
    ],
)
def test_more_than_one_host_or_origin_is_refused(headers: RawHeaders) -> None:
    answer = ask("GET", headers)
    assert (answer.status, answer.bodies) == (400, [])


# 5. No CORS header leaves, however the app spells it.


def test_a_cors_header_is_dropped_whatever_its_case() -> None:
    answer = ask("GET", [HOST])
    assert (answer.status, answer.headers) == (200, [b"X-Kept"])
