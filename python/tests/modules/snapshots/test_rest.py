"""The ingest API, served by the app behind the request guard (design section 4)."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app_mission_control.main import create_app
from app_mission_control.module import Module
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
from app_mission_control.validation import FIXED_MESSAGES, MAX_ERRORS, UNKNOWN_STEP
from tests.conftest import (
    GITHUB_COUNTS,
    SESSIONS_COUNTS,
    FixedClock,
    Json,
    changed,
    example,
    example_item,
)
from tests.modules.snapshots.conftest import MAX_BODY_BYTES
from tests.modules.snapshots.fakes import RecordingUseCases

SNAPSHOTS = "/api/snapshots"
GITHUB = f"{SNAPSHOTS}/github"
SESSIONS = f"{SNAPSHOTS}/sessions"

# Where each example item these tests change is, found by what names it (``example_item``).
REPO = example_item("snapshot-github", "acme/launchpad").path
ISSUE = example_item("snapshot-github", "acme/launchpad#7").path
OTHER_ISSUE = example_item("snapshot-github", "acme/launchpad#8").path
PULL = example_item("snapshot-github", "acme/launchpad#9").path
ACCOUNT = example_item("snapshot-sessions", "a1").path
SESSION = example_item("snapshot-sessions", "11111111-1111-4111-8111-111111111111").path
RECEIVED = "2026-01-02T03:04:05Z"


def states(client: TestClient) -> dict[str, str]:
    listed = client.get(SNAPSHOTS)
    assert listed.status_code == 200
    return {source["source"]: source["state"] for source in listed.json()["sources"]}


def test_nothing_reported_lists_every_source_as_absent(client: TestClient) -> None:
    assert states(client) == {"github": "absent", "sessions": "absent", "system": "absent"}


def test_put_stores_a_valid_snapshot_whole(client: TestClient, directory: Path) -> None:
    r = client.put(GITHUB, json=example("snapshot-github"))
    assert (r.status_code, r.json()) == (
        200,
        {
            "source": "github",
            "received_at": RECEIVED,
            "counts": GITHUB_COUNTS,
        },
    )
    on_disk = json.loads((directory / "github.json").read_text())
    assert on_disk == {"received_at": RECEIVED, "snapshot": example("snapshot-github")}


def test_get_lists_what_each_source_last_sent(client: TestClient) -> None:
    client.put(SESSIONS, json=example("snapshot-sessions"))
    github, sessions, _ = client.get(SNAPSHOTS).json()["sources"]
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
        "counts": SESSIONS_COUNTS,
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
    assert states(seeded) == {"github": "reported", "sessions": "absent", "system": "absent"}


def test_the_mismatch_says_which_source_it_was(seeded: TestClient) -> None:
    r = seeded.put(SESSIONS, json=example("snapshot-github"))
    assert r.json() == {"detail": "the snapshot's source is 'github', sent to 'sessions'"}


@pytest.mark.parametrize(
    "body",
    [
        {},
        changed(example("snapshot-github"), (*REPO, "url"), "https://example.com/x"),
        changed(example("snapshot-github"), ("collected_at",), "2026-01-01T12:00:00+00:00"),
        changed(example("snapshot-github"), (*PULL, "merge_state"), "MERGEABLE"),
        changed(example("snapshot-github"), (*ISSUE, "body"), "never carried"),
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
    padded = changed(example("snapshot-github"), (*ISSUE, "title"), "x" * MAX_BODY_BYTES)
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


# --- a 422 says what is wrong, never what was sent


MARK = "never-sent-back"


def test_a_422_does_not_echo_a_large_invalid_body(seeded: TestClient, directory: Path) -> None:
    """FastAPI's own 422 carries each refused value: this body would come back several times."""
    filler = MARK * 150
    body = changed(example("snapshot-github"), (*ISSUE, "state"), filler)
    body = changed(body, (*OTHER_ISSUE, filler), filler)  # a field's name is the sender's
    body = changed(body, ("data", "pulls"), [filler] * 12)
    body = changed(body, ("data", "repos"), [{"repo": filler}] * 8)
    body = changed(body, ("collector",), {"host": [filler], "version": {filler: filler}})
    sent = json.dumps(body)
    assert MAX_BODY_BYTES // 2 < len(sent) < MAX_BODY_BYTES
    r = seeded.put(GITHUB, content=sent, headers={"Content-Type": "application/json"})
    assert r.status_code == 422
    assert MARK not in r.text  # not a value, and not a field's name either
    assert len(r.content) < 8 * 1024
    answer = r.json()
    assert set(answer) == {"detail", "error_count"}
    assert answer["error_count"] > MAX_ERRORS == len(answer["detail"])
    assert all(set(error) == {"type", "loc", "msg"} for error in answer["detail"])
    assert json.loads((directory / "github.json").read_text())["snapshot"] == example(
        "snapshot-github"
    )


def test_a_422_still_says_what_is_wrong_and_where(seeded: TestClient) -> None:
    body = changed(example("snapshot-github"), (*PULL, "merge_state"), "MERGEABLE")
    r = seeded.put(GITHUB, json=body)
    assert r.status_code == 422
    (error,) = r.json()["detail"]
    assert error["type"] == "literal_error"
    assert error["loc"] == ["body", "github", *PULL, "merge_state"]
    assert error["msg"].startswith("Input should be 'clean'")
    assert "MERGEABLE" not in r.text
    assert r.json()["error_count"] == 1


@pytest.mark.parametrize("tag", [MARK, MARK * 500, f"'{MARK}'", ""])
def test_a_422_for_a_wrong_source_tag_carries_none_of_it(seeded: TestClient, tag: str) -> None:
    """pydantic's own message is "Input tag '<what was sent>' found using 'source' ..."."""
    r = seeded.put(GITHUB, json=changed(example("snapshot-github"), ("source",), tag))
    assert r.status_code == 422
    assert MARK not in r.text
    assert r.json() == {
        "detail": [
            {
                "type": "union_tag_invalid",
                "loc": ["body"],
                "msg": FIXED_MESSAGES["union_tag_invalid"],
            }
        ],
        "error_count": 1,
    }


def test_a_422_does_not_echo_a_body_that_is_not_json(seeded: TestClient) -> None:
    broken = seeded.put(
        GITHUB, content=b"{" + MARK.encode() * 500, headers={"Content-Type": "application/json"}
    )
    assert (broken.status_code, MARK in broken.text) == (422, False)
    assert broken.json()["detail"][0]["msg"] == FIXED_MESSAGES["json_invalid"]


def test_a_422_names_a_field_outside_the_contract_by_where_it_is_not_by_its_name(
    seeded: TestClient,
) -> None:
    body = changed(example("snapshot-github"), (*ISSUE, MARK), 1)
    r = seeded.put(GITHUB, json=body)
    assert r.json() == {
        "detail": [
            {
                "type": "extra_forbidden",
                "loc": ["body", "github", *ISSUE, UNKNOWN_STEP],
                "msg": "Extra inputs are not permitted",
            }
        ],
        "error_count": 1,
    }


def places(node: object, path: tuple[str | int, ...] = ()) -> Iterator[tuple[str | int, ...]]:
    """The path of every value in a document, containers included."""
    if path:
        yield path
    if isinstance(node, dict):
        for key, value in node.items():
            yield from places(value, (*path, key))
    elif isinstance(node, list):
        for index, value in enumerate(node[:1]):  # one item of a list stands for the rest
            yield from places(value, (*path, index))


@pytest.mark.parametrize("name", ["github", "sessions"])
def test_a_marker_sent_anywhere_in_a_snapshot_is_in_no_422(client: TestClient, name: str) -> None:
    """As each value in turn, as a field's name beside it, and as the only key of an object."""
    document = example(f"snapshot-{name}")
    url = f"{SNAPSHOTS}/{name}"
    refusals = 0
    for path in places(document):
        bodies = [
            changed(document, path, MARK),
            changed(document, path, {MARK: MARK}),
            changed(document, path, [MARK]),
            changed(document, (*path[:-1], MARK), MARK) if isinstance(path[-1], str) else None,
        ]
        for body in bodies:
            if body is None:
                continue
            r = client.put(url, json=body)
            assert MARK not in r.text, path
            refusals += r.status_code == 422
    assert refusals > 100  # most of them are refused: a title or a label is free text, and stored


def test_a_path_that_fails_validation_is_not_echoed_either(seeded: TestClient) -> None:
    r = seeded.put(f"{SNAPSHOTS}/{MARK * 100}", json=example("snapshot-github"))
    assert (r.status_code, MARK in r.text) == (422, False)


# --- ingest bounds what the read side would otherwise have to survive


@pytest.fixture
def roomy(module: Module) -> Iterator[TestClient]:
    """The app with the default size cap: a chain of a hundred items is tens of kilobytes."""
    with TestClient(create_app(Settings(), modules=(module,))) as test_client:
        yield test_client


def issue_chain(length: int, top_parent: str | None = None, *, flat: bool = False) -> Json:
    """A GitHub snapshot of ``length`` issues, each the parent of the next.

    ``flat`` makes every issue but the first a child of the first instead.
    """
    first = example_item("snapshot-github", "acme/launchpad#7").value
    issues = [
        {
            **first,
            "ref": f"acme/rocket#{n}",
            "parent": f"acme/rocket#{1 if flat else n - 1}" if n > 1 else top_parent,
            "blocked_by": [],
        }
        for n in range(1, length + 1)
    ]
    body = changed(example("snapshot-github"), ("data", "issues"), issues)
    return changed(body, ("data", "pulls"), [])


def session_chain(length: int, top_parent: str | None = None) -> Json:
    """A sessions snapshot of ``length`` sessions, each started by the one before."""
    first = example_item("snapshot-sessions", "11111111-1111-4111-8111-111111111111").value
    sessions = [
        {**first, "session_id": f"s{n}", "parent_session_id": f"s{n - 1}" if n > 1 else top_parent}
        for n in range(1, length + 1)
    ]
    return changed(example("snapshot-sessions"), ("data", "sessions"), sessions)


def refused(client: TestClient, url: str, body: Json, detail: str) -> None:
    r = client.put(url, json=body)
    assert (r.status_code, r.json()) == (422, {"detail": detail})
    assert states(client) == {
        "github": "absent",
        "sessions": "absent",
        "system": "absent",
    }  # nothing was stored


NUMBER = "a ref's number is longer than 10 digits"
ISSUES = "an issue's parent chain is deeper than 100, or loops"
SESSION_CHAIN = "a session's parent chain is deeper than 100, or loops"


@pytest.mark.parametrize(
    "path",
    [
        (*ISSUE, "ref"),
        (*ISSUE, "parent"),
        (*ISSUE, "blocked_by"),
        (*PULL, "ref"),
        (*PULL, "closes"),
    ],
)
@pytest.mark.parametrize("digits", [11, 5000])
def test_a_ref_number_over_ten_digits_is_a_422_wherever_the_ref_is(
    client: TestClient, path: tuple[str | int, ...], digits: int
) -> None:
    ref = f"acme/rocket#{'9' * digits}"
    value = [ref] if path[-1] in {"blocked_by", "closes"} else ref
    refused(client, GITHUB, changed(example("snapshot-github"), path, value), NUMBER)


def test_a_session_attached_to_a_ref_number_over_ten_digits_is_a_422(client: TestClient) -> None:
    path = (*SESSION, "attached_to")
    body = changed(example("snapshot-sessions"), path, f"acme/rocket#{'9' * 11}")
    refused(client, SESSIONS, body, NUMBER)


def test_a_ref_number_of_ten_digits_is_stored(client: TestClient) -> None:
    ref = f"acme/rocket#{'9' * 10}"
    body = changed(example("snapshot-github"), (*ISSUE, "blocked_by"), [ref])
    assert client.put(GITHUB, json=body).status_code == 200
    attached = changed(example("snapshot-sessions"), (*SESSION, "attached_to"), ref)
    assert client.put(SESSIONS, json=attached).status_code == 200


def test_an_issue_with_a_hundred_ancestors_is_stored_and_one_more_is_a_422(
    roomy: TestClient,
) -> None:
    refused(roomy, GITHUB, issue_chain(102), ISSUES)
    r = roomy.put(GITHUB, json=issue_chain(101))
    assert (r.status_code, r.json()["counts"]["issues"]) == (200, 101)


def test_a_session_with_a_hundred_ancestors_is_stored_and_one_more_is_a_422(
    roomy: TestClient,
) -> None:
    refused(roomy, SESSIONS, session_chain(102), SESSION_CHAIN)
    r = roomy.put(SESSIONS, json=session_chain(101))
    assert (r.status_code, r.json()["counts"]["sessions"]) == (200, 101)


def test_a_far_deeper_chain_is_a_422_not_a_crash(roomy: TestClient) -> None:
    refused(roomy, GITHUB, issue_chain(5000), ISSUES)
    refused(roomy, SESSIONS, session_chain(5000), SESSION_CHAIN)


def test_a_parent_chain_that_loops_is_a_422(client: TestClient) -> None:
    """A loop has no depth: the first issue's parent is the last, and a session is its own."""
    refused(client, GITHUB, issue_chain(3, top_parent="acme/rocket#3"), ISSUES)
    refused(client, GITHUB, issue_chain(1, top_parent="acme/rocket#1"), ISSUES)
    refused(client, SESSIONS, session_chain(2, top_parent="s2"), SESSION_CHAIN)
    refused(client, SESSIONS, session_chain(1, top_parent="s1"), SESSION_CHAIN)


def test_a_parent_outside_the_snapshot_ends_a_chain(roomy: TestClient) -> None:
    """Depth counts ancestors in the snapshot: a parent that is not in it is not followed."""
    assert (
        roomy.put(GITHUB, json=issue_chain(101, top_parent="acme/elsewhere#7")).status_code == 200
    )
    assert roomy.put(SESSIONS, json=session_chain(101, top_parent="gone")).status_code == 200


def test_many_shallow_chains_are_stored(roomy: TestClient) -> None:
    """Width is not depth: every issue but the first is a child of the first."""
    assert roomy.put(GITHUB, json=issue_chain(300, flat=True)).status_code == 200


# --- a PR's head_repo must be sent; only what the store already holds may lack it


def without_head_repo() -> Json:
    """The GitHub example with the key left out of one of its PRs."""
    found = example_item("snapshot-github", "acme/launchpad#9")
    pull = {k: v for k, v in found.value.items() if k != "head_repo"}
    return changed(example("snapshot-github"), found.path, pull)


def test_a_pull_without_a_head_repo_key_is_a_422_and_stores_nothing(
    seeded: TestClient, directory: Path
) -> None:
    """A collector that leaves it out has stopped asking GitHub for it: every PR would lose its
    sessions without a word, so it is told."""
    assert rejected(seeded, directory, GITHUB, without_head_repo()) == 422
    r = seeded.put(GITHUB, json=without_head_repo())
    assert r.json() == {"detail": "a pull has no head_repo: send it, null when GitHub names none"}


def test_a_pull_whose_head_repo_is_null_is_stored(client: TestClient, directory: Path) -> None:
    """Null is an answer (the fork was deleted); a missing key is not."""
    body = changed(example("snapshot-github"), (*PULL, "head_repo"), None)
    assert client.put(GITHUB, json=body).status_code == 200
    assert json.loads((directory / "github.json").read_text())["snapshot"] == body


def test_a_stored_snapshot_from_before_head_repo_is_still_listed_and_read(
    client: TestClient, directory: Path
) -> None:
    """What ingest now refuses, the store still reads: the file was written before the field."""
    directory.mkdir(parents=True)
    old = {"received_at": RECEIVED, "snapshot": without_head_repo()}
    (directory / "github.json").write_text(json.dumps(old))
    github = client.get(SNAPSHOTS).json()["sources"][0]
    assert (github["state"], github["counts"]) == ("reported", GITHUB_COUNTS)


# --- a sessions snapshot says how many sessions the tool cannot classify (D16)


def without_state_unknown() -> Json:
    """The sessions example as a collector from before the count sends it."""
    data = example("snapshot-sessions")["data"]
    assert isinstance(data, dict)
    before = {k: v for k, v in data.items() if k != "state_unknown"}
    return changed(example("snapshot-sessions"), ("data",), before)


def test_a_sessions_snapshot_without_its_unknown_count_is_a_422_and_stores_nothing(
    seeded: TestClient, directory: Path
) -> None:
    """A collector that leaves it out has stopped counting: those sessions would go unaccounted
    for without a word, so it is told. Null is no count either."""
    null = changed(example("snapshot-sessions"), ("data", "state_unknown"), None)
    for body in (without_state_unknown(), null):
        assert rejected(seeded, directory, SESSIONS, body) == 422
        assert seeded.put(SESSIONS, json=body).json() == {
            "detail": (
                "sessions has no state_unknown: send how many sessions the tool lists in a "
                "state it does not know, 0 when none"
            )
        }


@pytest.mark.parametrize("path", [("data", "state_unknown"), (*SESSION, "pending_approvals")])
@pytest.mark.parametrize("count", [True, "2", 2.0, 1_000_001, 2**53, 10**30, 10**400])
def test_a_count_that_is_loose_or_over_its_bound_is_a_422_and_stores_nothing(
    seeded: TestClient, directory: Path, path: tuple[str | int, ...], count: object
) -> None:
    """Stored, such a count would make the sessions answer one the web app refuses whole."""
    body = changed(example("snapshot-sessions"), path, count)
    assert rejected(seeded, directory, SESSIONS, body) == 422


@pytest.mark.parametrize("path", [("data", "state_unknown"), (*SESSION, "pending_approvals")])
def test_a_count_at_its_bound_is_stored(
    client: TestClient, directory: Path, path: tuple[str | int, ...]
) -> None:
    body = changed(example("snapshot-sessions"), path, 1_000_000)
    assert client.put(SESSIONS, json=body).status_code == 200
    assert json.loads((directory / "sessions.json").read_text())["snapshot"] == body


def test_a_sessions_snapshot_whose_unknown_count_is_zero_is_stored(
    client: TestClient, directory: Path
) -> None:
    body = changed(example("snapshot-sessions"), ("data", "state_unknown"), 0)
    r = client.put(SESSIONS, json=body)
    # The receipt counts the lists; the count of what is in no list is not one of them.
    assert (r.status_code, r.json()["counts"]) == (200, SESSIONS_COUNTS)
    assert json.loads((directory / "sessions.json").read_text())["snapshot"] == body


def test_a_stored_sessions_snapshot_from_before_the_count_is_still_listed(
    client: TestClient, directory: Path
) -> None:
    """What ingest now refuses, the store still reads: the file was written before the field."""
    directory.mkdir(parents=True)
    old = {"received_at": RECEIVED, "snapshot": without_state_unknown()}
    (directory / "sessions.json").write_text(json.dumps(old))
    sessions = client.get(SNAPSHOTS).json()["sources"][1]
    assert (sessions["state"], sessions["counts"]) == (
        "reported",
        SESSIONS_COUNTS,
    )


# --- what a sessions tool prints is held to a shape, at ingest too


A_PATH = "/home/tester/work/rocket"
A_LINE = "please rewrite the guidance loop and tell nobody " * 6


@pytest.mark.parametrize(
    ("path", "value"),
    [
        *(
            (path, value)
            for path in [
                (*SESSION, "account"),
                (*ACCOUNT, "name"),
                (*SESSION, "session_id"),
                (*SESSION, "parent_session_id"),
                (*SESSION, "name"),
                (*SESSION, "branch"),
            ]
            for value in [A_PATH, A_LINE, "~/rocket", "C:\\rocket", "a\nb", ""]
        ),
        ((*SESSION, "account"), "an account with spaces"),
        ((*SESSION, "account"), "x" * 65),
        ((*SESSION, "account"), ".hidden"),
        ((*SESSION, "session_id"), "a session id"),
        ((*SESSION, "session_id"), "x" * 65),
        ((*SESSION, "parent_session_id"), "x" * 65),
        ((*SESSION, "name"), "x" * 81),
        ((*SESSION, "name"), "feat/x"),
        ((*SESSION, "branch"), "x" * 256),
        ((*SESSION, "branch"), "a branch"),
        ((*SESSION, "branch"), "/feat/x"),
    ],
)
def test_a_path_or_a_line_of_text_in_a_sessions_field_is_a_422(
    client: TestClient, path: tuple[str | int, ...], value: str
) -> None:
    body = changed(example("snapshot-sessions"), path, value)
    r = client.put(SESSIONS, json=body)
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["body", "sessions", *path]
    assert value == "" or value not in r.text
    assert states(client)["sessions"] == "absent"


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ((*SESSION, "account"), "work.2"),
        ((*SESSION, "account"), "A_b-c"),
        ((*SESSION, "account"), "x" * 64),
        ((*ACCOUNT, "name"), "default"),
        ((*SESSION, "session_id"), "0f1e2d3c-4b5a-4968-8777-0a1b2c3d4e5f"),
        ((*SESSION, "session_id"), "x" * 64),
        ((*SESSION, "parent_session_id"), "0f1e2d3c-4b5a-4968-8777-0a1b2c3d4e5f"),
        ((*SESSION, "name"), "guidance-lead.2"),
        ((*SESSION, "name"), "fix the fuel gauge"),
        ((*SESSION, "name"), "x" * 80),
        ((*SESSION, "branch"), "main"),
        ((*SESSION, "branch"), "feat/guidance-loop"),
        ((*SESSION, "branch"), "release/v1.2.3"),
        ((*SESSION, "branch"), "bot/npm_and_yarn/left-pad-1.3.0"),
        ((*SESSION, "branch"), "30-fix-the-thing"),
        ((*SESSION, "branch"), "user/@scope/pkg+build#7"),
        ((*SESSION, "branch"), "x" * 255),
    ],
)
def test_what_an_ordinary_session_has_is_stored(
    client: TestClient, path: tuple[str | int, ...], value: str
) -> None:
    body = changed(example("snapshot-sessions"), path, value)
    assert client.put(SESSIONS, json=body).status_code == 200
