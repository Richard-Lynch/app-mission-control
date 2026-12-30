"""The shared sender: one PUT per snapshot, and every failure is loud."""

import json

import httpx2
import pytest
from fastapi.testclient import TestClient

from app_mission_control.main import create_app
from app_mission_control.modules.collector.adapters.http import (
    HttpSnapshotSender,
)
from app_mission_control.modules.collector.ports.outbound import (
    AppUnreachableError,
    SendError,
    SnapshotRejectedError,
)
from tests.conftest import changed, example
from tests.modules.collector.fakes import SNAPSHOT

GITHUB = SNAPSHOT.validate_python(example("snapshot-github"))
SESSIONS = SNAPSHOT.validate_python(example("snapshot-sessions"))
APP = "http://127.0.0.1:8000"


def answering(status: int, body: object, seen: list[httpx2.Request]) -> HttpSnapshotSender:
    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(status, json=body)

    return HttpSnapshotSender(transport=httpx2.MockTransport(handler))


@pytest.mark.anyio
@pytest.mark.parametrize("app_url", [APP, f"{APP}/"])
async def test_a_snapshot_is_put_whole_as_json_to_its_sources_route(app_url: str) -> None:
    seen: list[httpx2.Request] = []
    await answering(200, {}, seen).send(app_url, SESSIONS)
    (request,) = seen
    assert (request.method, str(request.url)) == ("PUT", f"{APP}/api/snapshots/sessions")
    assert request.headers["content-type"] == "application/json"
    assert request.headers["host"] == "127.0.0.1:8000"  # what the app's request guard allows
    assert request.headers["user-agent"].startswith("app-mission-control/")
    assert json.loads(request.content) == example("snapshot-sessions")


@pytest.mark.anyio
@pytest.mark.parametrize("status", [400, 403, 404, 413, 415, 422])
async def test_a_refusal_fails_loudly_with_the_status_and_the_reason(status: int) -> None:
    sender = answering(status, {"detail": "host not allowed"}, [])
    with pytest.raises(SnapshotRejectedError) as raised:
        await sender.send(APP, GITHUB)
    assert (raised.value.status, raised.value.body) == (status, '{"detail":"host not allowed"}')
    assert str(raised.value) == (
        f'the app refused the github snapshot: HTTP {status}: {{"detail":"host not allowed"}}'
    )
    assert isinstance(raised.value, SendError)


@pytest.mark.anyio
async def test_an_unexpected_answer_is_a_refusal_too() -> None:
    with pytest.raises(SnapshotRejectedError, match="HTTP 302"):
        await answering(302, {}, []).send(APP, GITHUB)


@pytest.mark.anyio
async def test_a_long_refusal_is_cut_short() -> None:
    with pytest.raises(SnapshotRejectedError) as raised:
        await answering(422, {"detail": "x" * 5000}, []).send(APP, GITHUB)
    assert len(raised.value.body) == 2000


@pytest.mark.anyio
@pytest.mark.parametrize("status", [500, 502, 503])
async def test_a_failing_app_is_unreachable(status: int) -> None:
    with pytest.raises(AppUnreachableError, match=f"failed: HTTP {status}"):
        await answering(status, {}, []).send(APP, GITHUB)


@pytest.mark.anyio
@pytest.mark.parametrize("error", [httpx2.ConnectError, httpx2.ReadTimeout])
async def test_an_app_that_does_not_answer_is_unreachable(
    error: type[httpx2.TransportError],
) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        msg = "no answer"
        raise error(msg, request=request)

    sender = HttpSnapshotSender(transport=httpx2.MockTransport(handler))
    with pytest.raises(AppUnreachableError, match=rf"did not answer: {error.__name__}: no answer"):
        await sender.send(APP, GITHUB)


@pytest.mark.anyio
async def test_the_real_app_stores_what_the_sender_sends(client: TestClient) -> None:
    """The sender against the app's own ingest route, guard and all: the two halves agree."""
    sender = HttpSnapshotSender(transport=httpx2.ASGITransport(app=create_app()))
    await sender.send("http://testserver", GITHUB)
    await sender.send("http://testserver", SESSIONS)
    with pytest.raises(SnapshotRejectedError, match=r"HTTP 403.*host not allowed"):
        await sender.send("http://mission.example", GITHUB)
    listed = client.get("/api/snapshots").json()["sources"]
    assert [(source["state"], source["collected_at"]) for source in listed] == [
        ("reported", "2026-01-01T12:00:00Z"),
        ("reported", "2026-01-01T12:00:30Z"),
        ("absent", None),
    ]


@pytest.mark.anyio
async def test_the_real_app_refuses_another_schema_loudly() -> None:
    """What a newer collector would meet: the app's 422, raised with its reason."""

    def as_schema_2(request: httpx2.Request) -> httpx2.Request:
        body = changed(json.loads(request.content), ("schema",), 2)
        return httpx2.Request(
            request.method, request.url, headers={"Content-Type": "application/json"}, json=body
        )

    app = httpx2.ASGITransport(app=create_app())

    class Newer(httpx2.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            return await app.handle_async_request(as_schema_2(request))

    with pytest.raises(SnapshotRejectedError, match="HTTP 422") as raised:
        await HttpSnapshotSender(transport=Newer()).send("http://testserver", GITHUB)
    assert "schema" in raised.value.body


@pytest.mark.anyio
async def test_an_app_reached_by_another_address_is_still_asked_for_by_its_own() -> None:
    """The collector service: it connects to the app's name on the Compose network, and the
    request names the one origin the app's guard answers to (design D7, D20)."""
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json={})

    sender = HttpSnapshotSender(transport=httpx2.MockTransport(handler), via="http://app:8000/")
    await sender.send("http://127.0.0.1:8642/", GITHUB)
    (request,) = seen
    assert str(request.url) == "http://app:8000/api/snapshots/github"
    assert request.headers["host"] == "127.0.0.1:8642"


@pytest.mark.anyio
async def test_the_real_app_answers_a_sender_that_reaches_it_by_another_address() -> None:
    sender = HttpSnapshotSender(
        transport=httpx2.ASGITransport(app=create_app()), via="http://app:8000"
    )
    await sender.send("http://testserver", GITHUB)  # the guard sees the app's own name
    refused = HttpSnapshotSender(transport=httpx2.ASGITransport(app=create_app()))
    with pytest.raises(SnapshotRejectedError, match=r"HTTP 403.*host not allowed"):
        await refused.send("http://app:8000", GITHUB)  # the network's name is not allowed
