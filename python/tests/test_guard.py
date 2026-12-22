"""The request guard of design D7, in front of every route the app serves."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.types import Message, Scope
from starlette.websockets import WebSocket, WebSocketDisconnect

from app_mission_control.guard import HostAllowlist, RequestGuard, split_host
from app_mission_control.main import create_app
from app_mission_control.settings import Settings
from tests.conftest import example

LOCAL = "http://127.0.0.1:8000"
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "smoke", "version": "0"},
    },
}
# One route of each kind the app serves: ops, REST read, REST write, MCP, the docs, static files.
EVERY_KIND = [
    ("GET", "/healthz"),
    ("GET", "/api/snapshots"),
    ("GET", "/api/workstreams/overview"),
    ("PUT", "/api/snapshots/github"),
    ("POST", "/mcp"),
    ("GET", "/docs"),
    ("GET", "/openapi.json"),
    ("GET", "/static/index.html"),
    ("GET", "/nowhere"),
]


@pytest.fixture
def default_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """The settings a real run starts with: the tests' own allowed host removed."""
    monkeypatch.delenv("APP_MISSION_CONTROL_ALLOWED_HOSTS")
    return Settings()


def app_client(settings: Settings, static: Path) -> TestClient:
    """A client for the fully wired app plus a static mount; enter it to run the lifespan."""
    static.mkdir(exist_ok=True)
    (static / "index.html").write_text("<h1>mission control</h1>")
    app = create_app(settings)
    app.mount("/static", StaticFiles(directory=static))  # as the local run serves the web app
    return TestClient(app, base_url=LOCAL)


@pytest.fixture(scope="module")
def local(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    """The fully wired app with the default settings, reached as the local run is.

    One app for the module (the cases below are many, and each full app costs memory): built
    before any test's environment is set, so without the tests' own allowed host.
    """
    root = tmp_path_factory.mktemp("guard")
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("APP_MISSION_CONTROL_ALLOWED_HOSTS", raising=False)
        patch.setenv("APP_MISSION_CONTROL_SNAPSHOTS_DIR", str(root / "snapshots"))
        settings = Settings()
        assert settings.allowed_hosts == ("127.0.0.1", "localhost")
        client = app_client(settings, root / "static")
    with client:
        yield client


def send(client: TestClient, method: str, path: str, headers: dict[str, str]):
    if method == "GET":
        return client.get(path, headers=headers)
    body = INITIALIZE if path == "/mcp" else example("snapshot-github")
    return client.request(method, path, json=body, headers={**MCP_HEADERS, **headers})


def test_the_default_allowlist_is_loopback_only(default_settings: Settings) -> None:
    assert default_settings.allowed_hosts == ("127.0.0.1", "localhost")


@pytest.mark.parametrize(("method", "path"), EVERY_KIND)
def test_every_route_answers_an_allowed_host(local: TestClient, method: str, path: str) -> None:
    r = send(local, method, path, {})
    assert r.status_code == (404 if path == "/nowhere" else 200), r.text


@pytest.mark.parametrize(("method", "path"), EVERY_KIND)
@pytest.mark.parametrize(
    "host",
    [
        "evil.example",  # a page that rebound its DNS name to 127.0.0.1
        "evil.example:8000",
        "127.0.0.1.evil.example:8000",
        "localhost.evil.example",
        "192.168.1.20:8000",
        "0.0.0.0:8000",
        "",
    ],
)
def test_a_rebinding_style_request_is_refused_on_every_route(
    local: TestClient, method: str, path: str, host: str
) -> None:
    r = send(local, method, path, {"Host": host})
    assert (r.status_code, r.json()) == (403, {"detail": "host not allowed"})


@pytest.mark.parametrize(("method", "path"), EVERY_KIND)
@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example",
        "http://evil.example:8000",
        "http://127.0.0.1.evil.example:8000",
        "null",  # a sandboxed frame, a file: page
        "file://",
        "ftp://127.0.0.1:8000",
        "127.0.0.1:8000",
    ],
)
def test_a_foreign_origin_is_refused_on_every_route(
    local: TestClient, method: str, path: str, origin: str
) -> None:
    r = send(local, method, path, {"Origin": origin})
    assert (r.status_code, r.json()) == (403, {"detail": "origin not allowed"})


def test_a_refused_write_stores_nothing(local: TestClient) -> None:
    valid = example("snapshot-sessions")
    for headers in ({"Host": "evil.example"}, {"Origin": "https://evil.example"}):
        assert local.put("/api/snapshots/sessions", json=valid, headers=headers).status_code == 403
    assert local.get("/api/snapshots").json()["sources"][1]["state"] == "absent"
    assert local.put("/api/snapshots/sessions", json=valid).status_code == 200  # it was storable
    assert local.get("/api/snapshots").json()["sources"][1]["state"] == "reported"


@pytest.mark.parametrize(
    ("host", "origin"),
    [
        ("127.0.0.1:8000", None),  # curl, the collector, the image's HEALTHCHECK
        ("localhost:8000", None),
        ("LOCALHOST:8000", None),
        ("127.0.0.1:8000", "http://127.0.0.1:8000"),  # the built web app's own writes
        ("localhost:8000", "http://localhost:8000"),
        ("127.0.0.1", None),
    ],
)
def test_the_local_run_is_allowed(local: TestClient, host: str, origin: str | None) -> None:
    headers = {"Host": host} | ({"Origin": origin} if origin else {})
    assert local.get("/api/workstreams/overview", headers=headers).status_code == 200
    assert send(local, "PUT", "/api/snapshots/github", headers).status_code == 200


def test_the_dev_servers_are_allowed(local: TestClient) -> None:
    """Docker assigns the dev servers' host ports, so the default allows loopback on any port.

    The browser reaches Vite at ``127.0.0.1:<assigned>``, and Vite proxies ``/api`` and ``/mcp`` to
    the app with that Host kept and, for a write, that Origin.
    """
    vite = {"Host": "127.0.0.1:49173", "Origin": "http://127.0.0.1:49173"}
    assert local.get("/api/workstreams/overview", headers={"Host": vite["Host"]}).status_code == 200
    assert (
        send(local, "PUT", "/api/snapshots/sessions", vite).status_code == 422
    )  # reached the route
    assert local.get("/healthz", headers={"Host": "localhost:49180"}).status_code == 200


def test_the_templates_smoke_test_is_allowed(local: TestClient) -> None:
    """``make smoke`` probes inside the prod container: /healthz, then an MCP initialize."""
    assert local.get("/healthz", headers={"Host": "127.0.0.1:8000"}).json() == {"status": "ok"}
    r = local.post(
        "/mcp",
        json=INITIALIZE,
        headers={**MCP_HEADERS, "Content-Type": "application/json", "Host": "127.0.0.1:8000"},
    )
    assert r.status_code == 200
    assert r.json()["result"]["serverInfo"]["name"] == "app-mission-control"


def test_an_allowlist_entry_with_a_port_allows_that_port_only(tmp_path: Path) -> None:
    """How the local run pins its address (``APP_MISSION_CONTROL_ALLOWED_HOSTS``)."""
    settings = Settings(allowed_hosts=("127.0.0.1:8000", "localhost:8000"))
    with app_client(settings, tmp_path / "static") as client:
        assert client.get("/healthz").status_code == 200
        assert (
            client.get("/healthz", headers={"Origin": "http://localhost:8000"}).status_code == 200
        )
        for headers in (
            {"Host": "127.0.0.1:9000"},
            {"Host": "127.0.0.1"},
            {"Origin": "http://127.0.0.1:5173"},
        ):
            assert client.get("/healthz", headers=headers).status_code == 403


@pytest.mark.parametrize(("method", "path"), EVERY_KIND)
@pytest.mark.parametrize("origin", [None, "http://127.0.0.1:8000", "https://evil.example"])
def test_no_cors_header_is_ever_sent(
    local: TestClient, method: str, path: str, origin: str | None
) -> None:
    headers = {"Origin": origin} if origin else {}
    for response in (
        send(local, method, path, headers),
        local.options(
            path, headers={**headers, "Access-Control-Request-Method": method}
        ),  # a preflight
    ):
        assert not [name for name in response.headers if name.startswith("access-control-")]


def test_a_preflight_is_never_granted(local: TestClient) -> None:
    preflight = {"Origin": "https://evil.example", "Access-Control-Request-Method": "PUT"}
    assert local.options("/api/snapshots/github", headers=preflight).status_code == 403
    same = {"Origin": LOCAL, "Access-Control-Request-Method": "PUT"}
    assert local.options("/api/snapshots/github", headers=same).status_code == 405


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("content_type", [None, "text/plain", "multipart/form-data; boundary=x"])
def test_a_write_must_be_json(local: TestClient, method: str, content_type: str | None) -> None:
    """A form or text post is what a browser sends across origins without a preflight."""
    headers = {"Content-Type": content_type} if content_type else {}
    for path in ("/api/snapshots/github", "/mcp", "/nowhere"):
        r = local.request(method, path, content=b"{}", headers=headers)
        assert (r.status_code, r.json()) == (
            415,
            {"detail": "content type must be application/json"},
        )


# The guard on its own, around a small app.


async def echo(request: Request) -> JSONResponse:
    return JSONResponse({"bytes": len(await request.body())})


async def cors(_request: Request) -> PlainTextResponse:
    headers = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Credentials": "true"}
    return PlainTextResponse("ok", headers={**headers, "X-Kept": "yes"})


async def socket(websocket: WebSocket) -> None:
    await websocket.accept()
    await websocket.close()


def guarded(max_body_bytes: int = 10) -> TestClient:
    inner = Starlette(
        routes=[
            Route("/echo", echo, methods=["POST"]),
            Route("/cors", cors),
            WebSocketRoute("/ws", socket),
        ]
    )
    guard = RequestGuard(inner, allowed_hosts=("testserver",), max_body_bytes=max_body_bytes)
    return TestClient(guard)


JSON = {"Content-Type": "application/json"}


def test_a_body_up_to_the_cap_reaches_the_app_whole() -> None:
    client = guarded()
    assert client.post("/echo", content=b"0123456789", headers=JSON).json() == {"bytes": 10}
    assert client.post("/echo", content=b"", headers=JSON).json() == {"bytes": 0}
    chunks = iter([b"0123", b"4567", b"89"])
    assert client.post("/echo", content=chunks, headers=JSON).json() == {"bytes": 10}


def test_a_body_over_the_cap_is_a_413_declared_or_streamed() -> None:
    client = guarded()
    declared = client.post("/echo", content=b"0123456789a", headers=JSON)
    streamed = client.post("/echo", content=iter([b"012345", b"6789a"]), headers=JSON)
    for response in (declared, streamed):
        assert (response.status_code, response.json()) == (413, {"detail": "body over 10 bytes"})


def test_a_cors_header_the_app_sets_never_leaves() -> None:
    response = guarded().get("/cors")
    assert (response.status_code, response.text, response.headers["x-kept"]) == (200, "ok", "yes")
    assert not [name for name in response.headers if name.startswith("access-control-")]


def test_a_websocket_is_closed_unanswered() -> None:
    with pytest.raises(WebSocketDisconnect) as closed, guarded().websocket_connect("/ws"):
        pass
    assert closed.value.code == 1008


@pytest.mark.anyio
async def test_a_request_without_a_host_is_refused() -> None:
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def record(message: Message) -> None:
        sent.append(message)

    async def never(_scope: Scope, _receive: object, _send: object) -> None:
        raise AssertionError

    scope: Scope = {"type": "http", "method": "GET", "path": "/", "headers": []}
    await RequestGuard(never, allowed_hosts=("localhost",), max_body_bytes=1)(
        scope, receive, record
    )
    assert sent[0]["status"] == 403


@pytest.mark.anyio
async def test_a_client_that_leaves_mid_body_is_not_answered_twice() -> None:
    """The app gets what was read, then the disconnect: the guard adds nothing of its own."""
    messages: list[Message] = [
        {"type": "http.request", "body": b"01", "more_body": True},
        {"type": "http.disconnect"},
        {"type": "http.disconnect"},
    ]
    seen: list[Message] = []

    async def receive() -> Message:
        return messages.pop(0)

    async def ignore(_message: Message) -> None:
        return None

    async def reads_twice(_scope: Scope, inner_receive, _send: object) -> None:
        seen.append(await inner_receive())
        seen.append(await inner_receive())

    scope: Scope = {
        "type": "http",
        "method": "POST",
        "path": "/",
        "headers": [(b"host", b"localhost"), (b"content-type", b"application/json")],
    }
    guard = RequestGuard(reads_twice, allowed_hosts=("localhost",), max_body_bytes=10)
    await guard(scope, receive, ignore)
    assert seen == [
        {"type": "http.request", "body": b"01", "more_body": False},
        {"type": "http.disconnect"},
    ]


@pytest.mark.parametrize(
    ("value", "parts"),
    [
        ("localhost", ("localhost", None)),
        ("LocalHost:8000", ("localhost", "8000")),
        (" 127.0.0.1:8000 ", ("127.0.0.1", "8000")),
        ("[::1]:8000", ("[::1]", "8000")),
        ("[::1]", ("[::1]", None)),
        ("::1", ("::1", None)),
        ("localhost:", ("localhost:", None)),
        ("localhost:http", ("localhost:http", None)),
        ("", ("", None)),
    ],
)
def test_hosts_split_into_a_name_and_a_port(value: str, parts: tuple[str, str | None]) -> None:
    assert split_host(value) == parts


def test_the_allowlist_matches_a_name_on_any_port_or_on_its_port() -> None:
    hosts = HostAllowlist(["Localhost", "127.0.0.1:8000", "[::1]"])
    for allowed in ("localhost", "localhost:5173", "LOCALHOST:1", "127.0.0.1:8000", "[::1]:8000"):
        assert hosts.allows(allowed), allowed
    for refused in ("127.0.0.1", "127.0.0.1:8001", "localhost.example", "example", "", ":8000"):
        assert not hosts.allows(refused), refused
    assert hosts.allows_origin("http://localhost:5173")
    assert hosts.allows_origin("https://127.0.0.1:8000")
    for refused in ("http://127.0.0.1", "http://user@evil.example", "null", "localhost:5173", ""):
        assert not hosts.allows_origin(refused), refused
    assert not HostAllowlist([]).allows("localhost")
