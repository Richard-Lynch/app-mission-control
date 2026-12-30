"""The read API's five routes: registered, answering the examples, honest about a missing source."""

import pytest
from fastapi.testclient import TestClient

from app_mission_control.modules.snapshots.ports.models import (
    StoredSnapshot,
)
from app_mission_control.modules.workstreams.domain.models import (
    RESPONSE_MODELS,
    SHAPES,
    MilestonesResponse,
    NotFoundResponse,
    OverviewResponse,
    PullsResponse,
    Response,
    SessionsResponse,
    SystemResponse,
)
from tests.conftest import changed, example
from tests.modules.workstreams.fakes import RECEIVED, ExampleUseCases, FakeSnapshots, stored

BASE = "/api/workstreams"
NEVER = {"github": None, "sessions": None, "system": None}
EMPTY: list[tuple[str, type[Response], dict[str, object]]] = [
    (
        "/overview",
        OverviewResponse,
        {
            "counts": {
                "workstreams": 0,
                "open_issues": 0,
                "open_pulls": 0,
                "live_sessions": 0,
                "attention_act": 2,
                "attention_watch": 0,
            },
            # neither source has reported: rule R1 says so, the zeros alone never do
            "attention": [
                {
                    "rule": "stale-source",
                    "severity": "act",
                    "title": source,
                    "ref": f"source:{source}",
                    "url": None,
                    "workstream": None,
                }
                for source in ("github", "sessions")
            ],
            "workstreams": [],
            "unattached": [],
        },
    ),
    ("/sessions", SessionsResponse, {"teams": [], "state_unknown": None}),
    ("/milestones", MilestonesResponse, {"milestones": []}),
    ("/pulls", PullsResponse, {"pulls": []}),
    ("/system", SystemResponse, {"system": None}),
]


@pytest.mark.parametrize(("path", "model", "payload"), EMPTY)
def test_each_list_route_answers_a_valid_empty_response(
    client: TestClient, path: str, model: type[Response], payload: dict[str, object]
) -> None:
    r = client.get(f"{BASE}{path}")
    assert (r.status_code, r.json()) == (200, {"freshness": NEVER, **payload})
    model.model_validate(r.json())


EXAMPLES = [
    ("/overview", "read-overview"),
    ("/items/acme/rocket/1", "read-workstream"),
    ("/sessions", "read-sessions"),
    ("/milestones", "read-milestones"),
    ("/pulls", "read-pulls"),
    ("/system", "read-system"),
]


@pytest.mark.parametrize(("path", "name"), EXAMPLES)
@pytest.mark.usefixtures("stocked")
def test_each_route_answers_its_example_for_the_snapshot_examples(
    client: TestClient, path: str, name: str
) -> None:
    """The real service behind the real routes: the whole committed document, freshness and all."""
    r = client.get(f"{BASE}{path}")
    assert (r.status_code, r.json()) == (200, example(name))


def test_every_route_says_which_source_it_lacks(
    client: TestClient, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = {"github": stored("snapshot-github")}
    freshness = {
        "github": {
            "collected_at": "2026-01-01T12:00:00Z",
            "age_s": 60,
            "stale": False,
            "stale_after_s": 1800,
            "complete": True,
            "errors": [],
        },
        "sessions": None,
        "system": None,
    }
    for path, _ in EXAMPLES:
        r = client.get(f"{BASE}{path}")
        assert (r.status_code, r.json()["freshness"]) == (200, freshness)


def test_an_item_that_is_not_a_workstream_is_a_404_that_says_no_source_reported(
    client: TestClient,
) -> None:
    """Nothing is stored: the 404 is "GitHub data is missing", and its freshness says so."""
    r = client.get(f"{BASE}/items/acme/rocket/1")
    assert (r.status_code, r.json()) == (
        404,
        {"detail": "acme/rocket#1 is not a workstream", "freshness": NEVER},
    )
    NotFoundResponse.model_validate(r.json())


@pytest.mark.usefixtures("stocked")
def test_a_404_over_current_complete_github_data_says_it_is_not_a_workstream(
    client: TestClient,
) -> None:
    """The same status with GitHub there, current and complete: it really is not a workstream."""
    r = client.get(f"{BASE}/items/acme/rocket/999")
    assert r.status_code == 404
    assert r.headers["content-type"] == "application/json"
    assert r.json() == {
        "detail": "acme/rocket#999 is not a workstream",
        "freshness": example("read-overview")["freshness"],
    }
    github = r.json()["freshness"]["github"]
    assert (github["stale"], github["complete"], github["errors"]) == (False, True, [])


def test_a_404_over_partial_github_data_says_so(
    client: TestClient, snapshots: FakeSnapshots
) -> None:
    """The epic's repo could not be read: the 404 carries that, so it is not read as "gone"."""
    partial = changed(example("snapshot-github"), ("complete",), False)
    partial = changed(partial, ("errors",), [{"target": "acme/rocket", "message": "timed out"}])
    partial = changed(partial, ("data", "issues"), [])
    snapshots.stored = {
        "github": StoredSnapshot.model_validate({"received_at": RECEIVED, "snapshot": partial})
    }
    r = client.get(f"{BASE}/items/acme/rocket/1")
    assert r.status_code == 404
    github = r.json()["freshness"]["github"]
    assert (github["complete"], github["errors"]) == (
        False,
        [{"target": "acme/rocket", "message": "timed out"}],
    )
    assert r.json()["freshness"]["sessions"] is None


@pytest.mark.parametrize(
    "path", ["/items/acme/rocket/0", "/items/acme/rocket/one", "/items/a b/c/1"]
)
def test_a_malformed_item_is_a_422(client: TestClient, path: str) -> None:
    assert client.get(f"{BASE}{path}").status_code == 422


@pytest.mark.parametrize(
    "path",
    ["/overview", "/sessions", "/milestones", "/pulls", "/system", "/items/acme/rocket/1"],
)
def test_an_unreadable_snapshot_is_a_503_never_empty_data(
    client: TestClient, snapshots: FakeSnapshots, path: str
) -> None:
    snapshots.unreadable = {"github"}
    r = client.get(f"{BASE}{path}")
    assert r.status_code == 503
    assert r.json() == {
        "detail": "the stored github snapshot is unreadable: github.json is not JSON"
    }


@pytest.mark.parametrize(
    ("path", "name"),
    [
        ("/overview", "read-overview"),
        ("/items/acme/rocket/1", "read-workstream"),
        ("/sessions", "read-sessions"),
        ("/milestones", "read-milestones"),
        ("/pulls", "read-pulls"),
        ("/system", "read-system"),
    ],
)
def test_each_route_serves_its_example_unchanged(
    example_client: TestClient, path: str, name: str
) -> None:
    """What the use-case port returns reaches the client exactly: nulls, order and all."""
    r = example_client.get(f"{BASE}{path}")
    assert (r.status_code, r.json()) == (200, example(name))


def test_routes_delegate_to_the_use_case_port(
    example_client: TestClient, examples: ExampleUseCases
) -> None:
    for path in (
        "/overview",
        "/items/acme/rocket/1",
        "/sessions",
        "/milestones",
        "/pulls",
        "/system",
    ):
        example_client.get(f"{BASE}{path}")
    missing = example_client.get(f"{BASE}/items/acme/launchpad/7")
    assert (missing.status_code, missing.json()) == (
        404,
        {
            "detail": "acme/launchpad#7 is not a workstream",
            "freshness": example("read-overview")["freshness"],
        },
    )
    assert examples.asked == [
        "overview",
        "get acme/rocket#1",
        "sessions",
        "milestones",
        "pulls",
        "system",
        "get acme/launchpad#7",
    ]


def test_the_six_routes_are_registered_and_only_get(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    assert {path: set(methods) for path, methods in paths.items() if path.startswith(BASE)} == {
        f"{BASE}/overview": {"get"},
        f"{BASE}/items/{{owner}}/{{repo}}/{{number}}": {"get"},
        f"{BASE}/sessions": {"get"},
        f"{BASE}/milestones": {"get"},
        f"{BASE}/pulls": {"get"},
        f"{BASE}/system": {"get"},
    }


def test_the_openapi_document_names_every_model(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    schemas = spec["components"]["schemas"]
    assert {shape.__name__ for shape in SHAPES} <= set(schemas)
    assert {
        "OverviewResponse",
        "WorkstreamResponse",
        "SessionsResponse",
        "MilestonesResponse",
        "PullsResponse",
        "Freshness",
        "SourceFreshness",
        "AttentionItem",
        "Card",
        "Counts",
        "Unattached",
        "IssueNode",
        "Pull",
        "Session",
        "SessionNode",
        "Milestone",
    } <= set(schemas)
    answers = {
        spec["paths"][path]["get"]["responses"]["200"]["content"]["application/json"]["schema"][
            "$ref"
        ].rsplit("/", 1)[1]
        for path in spec["paths"]
        if path.startswith(BASE)
    }
    assert answers == {model.__name__ for model in RESPONSE_MODELS}
    not_found = spec["paths"][f"{BASE}/items/{{owner}}/{{repo}}/{{number}}"]["get"]["responses"]
    assert not_found["404"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/NotFoundResponse"
    )
    assert set(schemas["NotFoundResponse"]["required"]) == {"freshness", "detail"}
    assert "stale_after_s" in schemas["SourceFreshness"]["required"]
    assert "missing" in schemas["Progress"]["required"]
    # the section 4 fields a read shape repeats are there, and attached_to is not
    assert "attached_to" not in schemas["Session"]["properties"]
    assert {"merge_state", "workstream", "sessions"} <= set(schemas["Pull"]["properties"])
