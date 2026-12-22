"""The ingest API, served by the app behind the request guard (design section 4)."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app_mission_control.main import create_app
from app_mission_control.modules.snapshots.adapters.json_store import (
    JsonFileSnapshotStore,
)
from app_mission_control.modules.snapshots.adapters.rest import (
    build_router,
)
from app_mission_control.modules.snapshots.application.service import (
    SnapshotsService,
)
from app_mission_control.modules.snapshots.domain.models import (
    GithubSnapshot,
)
from app_mission_control.modules.snapshots.module import (
    build_module,
)
from app_mission_control.settings import Settings
from tests.conftest import FixedClock, Json, changed, example
from tests.modules.snapshots.conftest import MAX_BODY_BYTES
from tests.modules.snapshots.fakes import RecordingUseCases

SNAPSHOTS = "/api/snapshots"
GITHUB = f"{SNAPSHOTS}/github"
SESSIONS = f"{SNAPSHOTS}/sessions"
RECEIVED = "2026-01-02T03:04:05Z"


def states(client: TestClient) -> dict[str, str]:
    listed = client.get(SNAPSHOTS)
    assert listed.status_code == 200
    return {source["source"]: source["state"] for source in listed.json()["sources"]}


def test_nothing_reported_lists_every_source_as_absent(client: TestClient) -> None:
    assert states(client) == {"github": "absent", "sessions": "absent"}


def test_put_stores_a_valid_snapshot_whole(client: TestClient, directory: Path) -> None:
    r = client.put(GITHUB, json=example("snapshot-github"))
    assert (r.status_code, r.json()) == (
        200,
        {
            "source": "github",
            "received_at": RECEIVED,
            "counts": {"repos": 2, "milestones": 2, "issues": 6, "pulls": 3},
        },
    )
    on_disk = json.loads((directory / "github.json").read_text())
    assert on_disk == {"received_at": RECEIVED, "snapshot": example("snapshot-github")}


def test_get_lists_what_each_source_last_sent(client: TestClient) -> None:
    client.put(SESSIONS, json=example("snapshot-sessions"))
    github, sessions = client.get(SNAPSHOTS).json()["sources"]
    assert github["state"] == "absent"
    assert sessions == {
        "source": "sessions",
        "state": "reported",
        "detail": None,
        "collected_at": "2026-01-01T12:00:30Z",
        "received_at": RECEIVED,
        "collector": {"host": "example-mac", "version": "0.1.0"},
        "complete": False,
        "errors": [{"target": "a2", "message": "crew approvals could not be read"}],
        "counts": {"accounts": 2, "sessions": 4},
    }


def test_a_put_replaces_the_previous_snapshot_whole_even_when_partial(
    client: TestClient, directory: Path
) -> None:
    """D2: the old data is not kept or merged, and the new one says it is partial."""
    client.put(GITHUB, json=example("snapshot-github"))
    partial = changed(example("snapshot-github"), ("data", "issues"), [])
    partial = changed(partial, ("complete",), value=False)
    partial = changed(partial, ("errors",), [{"target": "acme/rocket", "message": "HTTP 502"}])
    assert client.put(GITHUB, json=partial).status_code == 200
    assert json.loads((directory / "github.json").read_text())["snapshot"] == partial
    github = client.get(SNAPSHOTS).json()["sources"][0]
    assert (github["complete"], github["counts"]["issues"]) == (False, 0)


def rejected(client: TestClient, directory: Path, url: str, body: Json) -> int:
    """PUT ``body`` over a stored snapshot; the status, having checked nothing was stored."""
    before = (directory / "github.json").read_text()
    status = client.put(url, json=body).status_code
    assert (directory / "github.json").read_text() == before
    assert sorted(path.name for path in directory.iterdir()) == ["github.json"]
    return status


@pytest.fixture
def seeded(client: TestClient) -> TestClient:
    """The client, with a GitHub snapshot already stored."""
    assert client.put(GITHUB, json=example("snapshot-github")).status_code == 200
    return client


def test_an_unknown_schema_is_a_422_and_stores_nothing(seeded: TestClient, directory: Path) -> None:
    body = changed(example("snapshot-github"), ("schema",), 2)
    assert rejected(seeded, directory, GITHUB, body) == 422


def test_a_source_that_differs_from_the_path_is_a_422_and_stores_nothing(
    seeded: TestClient, directory: Path
) -> None:
    assert rejected(seeded, directory, SESSIONS, example("snapshot-github")) == 422
    assert rejected(seeded, directory, GITHUB, example("snapshot-sessions")) == 422
    assert states(seeded) == {"github": "reported", "sessions": "absent"}


def test_the_mismatch_says_which_source_it_was(seeded: TestClient) -> None:
    r = seeded.put(SESSIONS, json=example("snapshot-github"))
    assert r.json() == {"detail": "the snapshot's source is 'github', sent to 'sessions'"}


@pytest.mark.parametrize(
    "body",
    [
        {},
        changed(example("snapshot-github"), ("data", "repos", 0, "url"), "https://example.com/x"),
        changed(example("snapshot-github"), ("collected_at",), "2026-01-01T12:00:00+00:00"),
        changed(example("snapshot-github"), ("data", "pulls", 0, "merge_state"), "MERGEABLE"),
        changed(example("snapshot-github"), ("data", "issues", 0, "body"), "never carried"),
    ],
)
def test_an_invalid_body_is_a_422_and_stores_nothing(
    seeded: TestClient, directory: Path, body: Json
) -> None:
    assert rejected(seeded, directory, GITHUB, body) == 422


def test_an_unknown_source_is_a_422(seeded: TestClient, directory: Path) -> None:
    assert rejected(seeded, directory, f"{SNAPSHOTS}/gitlab", example("snapshot-github")) == 422


def test_a_body_that_is_not_json_is_a_422(seeded: TestClient, directory: Path) -> None:
    before = (directory / "github.json").read_text()
    r = seeded.put(GITHUB, content=b"{not json", headers={"Content-Type": "application/json"})
    assert r.status_code == 422
    assert (directory / "github.json").read_text() == before


@pytest.mark.parametrize("content_type", ["text/plain", "application/x-www-form-urlencoded", None])
def test_a_content_type_that_is_not_json_is_a_415_and_stores_nothing(
    seeded: TestClient, directory: Path, content_type: str | None
) -> None:
    before = (directory / "github.json").read_text()
    later = changed(example("snapshot-github"), ("collected_at",), "2026-01-01T13:00:00Z")
    headers = {"Content-Type": content_type} if content_type else {}
    r = seeded.put(GITHUB, content=json.dumps(later).encode(), headers=headers)
    assert (r.status_code, r.json()) == (415, {"detail": "content type must be application/json"})
    assert (directory / "github.json").read_text() == before


def oversized() -> bytes:
    """A valid snapshot, padded past the tests' size cap."""
    padded = changed(
        example("snapshot-github"), ("data", "issues", 0, "title"), "x" * MAX_BODY_BYTES
    )
    GithubSnapshot.model_validate(padded)
    return json.dumps(padded).encode()


def test_a_body_over_the_cap_is_a_413_and_stores_nothing(
    seeded: TestClient, directory: Path
) -> None:
    before = (directory / "github.json").read_text()
    r = seeded.put(GITHUB, content=oversized(), headers={"Content-Type": "application/json"})
    assert (r.status_code, r.json()) == (413, {"detail": f"body over {MAX_BODY_BYTES} bytes"})
    assert (directory / "github.json").read_text() == before


def test_a_streamed_body_over_the_cap_is_a_413_and_stores_nothing(
    seeded: TestClient, directory: Path
) -> None:
    """No Content-Length to check: the guard counts the body as it arrives."""
    before = (directory / "github.json").read_text()
    body = oversized()

    def chunks() -> Iterator[bytes]:
        for start in range(0, len(body), 4096):
            yield body[start : start + 4096]

    r = seeded.put(GITHUB, content=chunks(), headers={"Content-Type": "application/json"})
    assert "content-length" not in r.request.headers
    assert r.status_code == 413
    assert (directory / "github.json").read_text() == before


def test_a_body_at_the_cap_is_stored(seeded: TestClient) -> None:
    body = json.dumps(example("snapshot-github")).encode()
    assert len(body) < MAX_BODY_BYTES
    r = seeded.put(
        GITHUB, content=body, headers={"Content-Type": "application/json; charset=utf-8"}
    )
    assert r.status_code == 200


def test_the_default_cap_is_20_mb() -> None:
    assert Settings().max_body_bytes == 20 * 1024 * 1024


def test_the_snapshots_survive_a_restart_of_the_app(seeded: TestClient, directory: Path) -> None:
    restarted = SnapshotsService(store=JsonFileSnapshotStore(directory), clock=FixedClock())
    with TestClient(create_app(Settings(), modules=(build_module(restarted),))) as client:
        github = client.get(SNAPSHOTS).json()["sources"][0]
    assert (github["state"], github["received_at"]) == ("reported", RECEIVED)
    assert github == seeded.get(SNAPSHOTS).json()["sources"][0]


@pytest.mark.parametrize(
    ("content", "detail"),
    [
        ("{corrupt", "github.json is not JSON"),
        (json.dumps({"snapshot": {"schema": 2}}), "github.json holds schema 2, not schema 1"),
    ],
)
def test_a_corrupt_or_other_schema_file_is_listed_as_unreadable_never_absent(
    seeded: TestClient, directory: Path, content: str, detail: str
) -> None:
    (directory / "github.json").write_text(content)
    github = seeded.get(SNAPSHOTS).json()["sources"][0]
    assert github["state"] == "unreadable"
    assert github["detail"].startswith(detail)
    assert github["collected_at"] is None
    # and a valid snapshot replaces it
    assert seeded.put(GITHUB, json=example("snapshot-github")).status_code == 200
    assert states(seeded)["github"] == "reported"


@pytest.mark.parametrize(
    "content",
    ["{corrupt", "", "[]", json.dumps({"snapshot": {"schema": 2}}), "\x00\x01"],
)
def test_a_put_replaces_a_corrupt_stored_file(
    seeded: TestClient, directory: Path, content: str
) -> None:
    """What is on disk is never read on the way in: a bad file cannot block its own repair."""
    (directory / "github.json").write_text(content)
    later = changed(example("snapshot-github"), ("collected_at",), "2026-01-01T13:00:00Z")
    r = seeded.put(GITHUB, json=later)
    assert (r.status_code, r.json()["source"]) == (200, "github")
    assert json.loads((directory / "github.json").read_text())["snapshot"] == later
    github = seeded.get(SNAPSHOTS).json()["sources"][0]
    assert (github["state"], github["collected_at"]) == ("reported", "2026-01-01T13:00:00Z")
    assert sorted(path.name for path in directory.iterdir()) == ["github.json"]


def test_routes_delegate_to_the_use_case_port() -> None:
    use_cases = RecordingUseCases()
    app = FastAPI()
    app.include_router(build_router(use_cases), prefix="/s")
    client = TestClient(app)

    assert client.put("/s/github", json=example("snapshot-github")).json()["counts"] == {
        "recorded": 1
    }
    assert client.get("/s").json() == {"sources": []}
    assert [source for source, _ in use_cases.puts] == ["github"]
    assert use_cases.listed == 1


def test_the_openapi_document_names_the_contract(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    assert set(spec["paths"]) >= {SNAPSHOTS, f"{SNAPSHOTS}/{{source}}"}
    assert set(spec["paths"][f"{SNAPSHOTS}/{{source}}"]) == {"put"}
    assert set(spec["paths"][SNAPSHOTS]) == {"get"}
    assert set(spec["components"]["schemas"]) >= {
        "GithubSnapshot",
        "SessionsSnapshot",
        "GithubData",
        "SessionsData",
        "GithubRepo",
        "GithubMilestone",
        "GithubIssue",
        "GithubPull",
        "PullChecks",
        "SessionAccount",
        "SessionRecord",
        "CollectorInfo",
        "SnapshotError",
        "SnapshotList",
        "SourceStatus",
        "SnapshotReceipt",
    }
    envelope = spec["components"]["schemas"]["GithubSnapshot"]
    assert "schema" in envelope["properties"]
    assert "schema_version" not in envelope["properties"]
