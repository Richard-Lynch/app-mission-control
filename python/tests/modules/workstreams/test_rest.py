"""The read API's five routes: registered, valid when empty, and serving the contract's shapes."""

import pytest
from fastapi.testclient import TestClient

from app_mission_control.modules.workstreams.domain.models import (
    RESPONSE_MODELS,
    SHAPES,
    MilestonesResponse,
    OverviewResponse,
    PullsResponse,
    Response,
    SessionsResponse,
)
from tests.conftest import example
from tests.modules.workstreams.fakes import ExampleUseCases, FakeSnapshots, stored

BASE = "/api/workstreams"
NEVER = {"github": None, "sessions": None}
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
                "attention_act": 0,
                "attention_watch": 0,
            },
            "attention": [],
            "workstreams": [],
            "unattached": [],
        },
    ),
    ("/sessions", SessionsResponse, {"teams": []}),
    ("/milestones", MilestonesResponse, {"milestones": []}),
    ("/pulls", PullsResponse, {"pulls": []}),
]


@pytest.mark.parametrize(("path", "model", "payload"), EMPTY)
def test_each_list_route_answers_a_valid_empty_response(
    client: TestClient, path: str, model: type[Response], payload: dict[str, object]
) -> None:
    r = client.get(f"{BASE}{path}")
    assert (r.status_code, r.json()) == (200, {"freshness": NEVER, **payload})
    model.model_validate(r.json())


def test_the_empty_responses_carry_the_real_freshness(
    client: TestClient, snapshots: FakeSnapshots
) -> None:
    snapshots.stored = {
        "github": stored("snapshot-github"),
        "sessions": stored("snapshot-sessions"),
    }
    for path, _, _ in EMPTY:
        assert (
            client.get(f"{BASE}{path}").json()["freshness"] == example("read-overview")["freshness"]
        )


def test_an_item_that_is_not_a_workstream_is_a_404(client: TestClient) -> None:
    r = client.get(f"{BASE}/items/acme/rocket/1")
    assert (r.status_code, r.json()) == (404, {"detail": "acme/rocket#1 is not a workstream"})


@pytest.mark.parametrize(
    "path", ["/items/acme/rocket/0", "/items/acme/rocket/one", "/items/a b/c/1"]
)
def test_a_malformed_item_is_a_422(client: TestClient, path: str) -> None:
    assert client.get(f"{BASE}{path}").status_code == 422


@pytest.mark.parametrize(
    "path", ["/overview", "/sessions", "/milestones", "/pulls", "/items/acme/rocket/1"]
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
    for path in ("/overview", "/items/acme/rocket/1", "/sessions", "/milestones", "/pulls"):
        example_client.get(f"{BASE}{path}")
    assert example_client.get(f"{BASE}/items/acme/launchpad/7").status_code == 404
    assert examples.asked == [
        "overview",
        "get acme/rocket#1",
        "sessions",
        "milestones",
        "pulls",
        "get acme/launchpad#7",
    ]


def test_the_five_routes_are_registered_and_only_get(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    assert {path: set(methods) for path, methods in paths.items() if path.startswith(BASE)} == {
        f"{BASE}/overview": {"get"},
        f"{BASE}/items/{{owner}}/{{repo}}/{{number}}": {"get"},
        f"{BASE}/sessions": {"get"},
        f"{BASE}/milestones": {"get"},
        f"{BASE}/pulls": {"get"},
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
    # the section 4 fields a read shape repeats are there, and attached_to is not
    assert "attached_to" not in schemas["Session"]["properties"]
    assert {"merge_state", "workstream", "sessions"} <= set(schemas["Pull"]["properties"])
