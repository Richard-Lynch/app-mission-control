"""The schema-1 contract: each example round-trips, and each violation is rejected."""

import json
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import TypeAdapter, ValidationError

from app_mission_control.modules.snapshots.domain.models import (
    TIMESTAMP_PATTERN,
    GithubSnapshot,
    SessionsSnapshot,
    Snapshot,
    StoredSnapshot,
    Timestamp,
)
from tests.conftest import Json, changed, example

SNAPSHOT: TypeAdapter[GithubSnapshot | SessionsSnapshot] = TypeAdapter(Snapshot)
TIMESTAMP: TypeAdapter[datetime] = TypeAdapter(Timestamp)
type Path = tuple[str | int, ...]

ISSUE: Path = ("data", "issues", 0)
CLOSED_ISSUE: Path = ("data", "issues", 3)
PULL: Path = ("data", "pulls", 0)  # open, with a failing check
MERGED_PULL: Path = ("data", "pulls", 2)
MILESTONE: Path = ("data", "milestones", 0)
REPO: Path = ("data", "repos", 0)
LIVE: Path = ("data", "sessions", 0)  # a busy session
ENDED: Path = ("data", "sessions", 3)  # a failed one
OPTIONAL: dict[str, set[str]] = {"pulls": {"head_repo"}}
"""Per list of ``data``, the fields a snapshot may leave out: those added after schema 1 shipped."""


@pytest.mark.parametrize(
    ("name", "model"),
    [("snapshot-github", GithubSnapshot), ("snapshot-sessions", SessionsSnapshot)],
)
def test_each_example_round_trips_exactly(
    name: str, model: type[GithubSnapshot | SessionsSnapshot]
) -> None:
    document = example(name)
    snapshot = SNAPSHOT.validate_python(document)
    assert isinstance(snapshot, model)
    assert json.loads(snapshot.model_dump_json()) == document
    assert snapshot.model_dump(mode="json") == document
    assert SNAPSHOT.validate_json(snapshot.model_dump_json()) == snapshot


def test_a_stored_snapshot_round_trips() -> None:
    stored = StoredSnapshot.model_validate(
        {"received_at": "2026-01-01T12:00:05Z", "snapshot": example("snapshot-sessions")}
    )
    assert StoredSnapshot.model_validate_json(stored.model_dump_json()) == stored
    assert json.loads(stored.model_dump_json())["snapshot"]["schema"] == 1


GITHUB_VIOLATIONS: list[tuple[Path, object]] = [
    # the envelope
    (("schema",), 2),
    (("schema",), "1"),
    (("source",), "gitlab"),
    (("source",), "sessions"),  # the data is GitHub's
    (("collected_at",), "2026-01-01T12:00:00+00:00"),
    (("collected_at",), "2026-01-01T12:00:00.000Z"),
    (("collected_at",), "2026-01-01T13:00:00+01:00"),
    (("collected_at",), "2026-01-01T12:00:00"),
    (("collected_at",), "2026-01-01 12:00:00Z"),
    (("collected_at",), "2026-01-01"),
    (("collected_at",), 1767268800),
    (("collected_at",), None),
    (("collector",), {"host": "example-mac"}),
    (("collector", "host"), ""),
    (("complete",), None),
    (("errors",), None),
    (("errors",), ["acme/rocket failed"]),
    (("errors",), [{"target": "acme/rocket"}]),
    (("unknown",), 1),
    (("data", "unknown"), []),
    (("data", "repos"), None),
    # repos
    ((*REPO, "repo"), "rocket"),
    ((*REPO, "repo"), "acme/rocket/extra"),
    ((*REPO, "url"), "http://github.com/acme/rocket"),
    ((*REPO, "url"), "https://example.com/acme/rocket"),
    ((*REPO, "url"), "https://github.com.example.com/acme/rocket"),
    ((*REPO, "url"), "https://github.com"),
    ((*REPO, "url"), "https://github.com/acme/rocket with a space"),
    ((*REPO, "url"), "javascript:alert(1)"),
    ((*REPO, "private"), None),
    ((*REPO, "default_branch"), None),
    ((*REPO, "extra"), 1),
    # milestones
    ((*MILESTONE, "state"), "merged"),
    ((*MILESTONE, "number"), 0),
    ((*MILESTONE, "due_on"), "2026-02-01"),
    ((*MILESTONE, "open_issues"), -1),
    ((*MILESTONE, "closed_issues"), None),
    ((*MILESTONE, "url"), "https://example.com/m/1"),
    # issues
    ((*ISSUE, "ref"), "acme/launchpad#0"),
    ((*ISSUE, "ref"), "acme/launchpad"),
    ((*ISSUE, "ref"), "launchpad#7"),
    ((*ISSUE, "title"), None),
    ((*ISSUE, "state"), "merged"),
    ((*ISSUE, "state_reason"), "wontfix"),
    ((*ISSUE, "url"), "https://gitlab.com/acme/launchpad/issues/7"),
    ((*ISSUE, "labels"), None),
    ((*ISSUE, "milestone"), "Pad refit"),
    ((*ISSUE, "assignees"), None),
    ((*ISSUE, "parent"), "acme/rocket"),
    ((*ISSUE, "sub_issues_total"), -1),
    ((*ISSUE, "sub_issues_completed"), None),
    ((*ISSUE, "blocked_by"), ["rocket#3"]),
    ((*ISSUE, "blocked_by"), None),
    ((*ISSUE, "created_at"), None),
    ((*ISSUE, "updated_at"), "2026-01-01T12:00:00.5Z"),
    ((*ISSUE, "closed_at"), "yesterday"),
    ((*ISSUE, "body"), "text the contract never carries"),
    # pulls
    ((*PULL, "state"), "draft"),
    ((*PULL, "draft"), None),
    ((*PULL, "url"), "https://example.com/pull/9"),
    ((*PULL, "head_ref"), None),
    ((*PULL, "head_repo"), "launchpad"),
    ((*PULL, "head_repo"), "/home/tester/launchpad"),
    ((*PULL, "head_repo"), ""),
    ((*PULL, "base_ref"), ""),
    ((*PULL, "author"), None),
    ((*PULL, "closes"), ["#7"]),
    ((*PULL, "review_decision"), "commented"),
    ((*PULL, "review_decision"), "APPROVED"),
    ((*PULL, "checks"), None),
    ((*PULL, "checks", "state"), "cancelled"),
    ((*PULL, "checks", "state"), None),
    ((*PULL, "checks", "failing"), None),
    ((*PULL, "merge_state"), "CLEAN"),
    ((*PULL, "merge_state"), "mergeable"),
    ((*PULL, "merge_state"), None),
    ((*PULL, "merged_at"), "2026-01-01T12:00:00+00:00"),
    # what the design states of one field against another
    ((*ISSUE, "closed_at"), "2026-01-01T12:00:00Z"),  # open, so not closed
    ((*CLOSED_ISSUE, "closed_at"), None),
    ((*PULL, "checks", "failing"), []),  # failing, so a check is named
    ((*PULL, "checks"), {"state": "passing", "failing": ["lint"]}),
    ((*PULL, "checks"), {"state": "pending", "failing": ["lint"]}),
    ((*PULL, "checks"), {"state": "none", "failing": ["lint"]}),
    ((*PULL, "merged_at"), "2026-01-01T12:00:00Z"),  # open, so not merged
    ((*MERGED_PULL, "merged_at"), None),
    ((*MERGED_PULL, "state"), "closed"),  # closed without merging has no merged_at
    # an empty string is never a value
    ((*ISSUE, "labels"), [""]),
    ((*ISSUE, "assignees"), [""]),
    ((*PULL, "checks", "failing"), [""]),
]

SESSIONS_VIOLATIONS: list[tuple[Path, object]] = [
    (("schema",), 0),
    (("source",), "github"),  # the data is the sessions'
    (("data", "accounts"), ["a1"]),
    (("data", "accounts", 0, "name"), ""),
    (("data", "transcripts"), []),
    ((*LIVE, "session_id"), ""),
    ((*LIVE, "name"), ""),
    ((*LIVE, "branch"), ""),
    ((*LIVE, "parent_session_id"), ""),
    ((*LIVE, "session_id"), None),
    ((*LIVE, "account"), None),
    ((*LIVE, "kind"), "daemon"),
    ((*LIVE, "state"), "running"),
    ((*LIVE, "state"), None),
    ((*LIVE, "backend"), "screen"),
    ((*LIVE, "repo"), "rocket"),
    ((*LIVE, "repo_dir"), "/home/someone/rocket"),
    ((*LIVE, "repo_dir"), "code/rocket"),
    ((*LIVE, "repo_dir"), "code\\rocket"),
    ((*LIVE, "repo_dir"), ""),
    ((*LIVE, "repo_dir"), None),
    ((*LIVE, "repo_dir"), "."),
    ((*LIVE, "repo_dir"), ".."),
    ((*LIVE, "repo_dir"), "rocket\n"),
    ((*LIVE, "repo_dir"), "rocket\r\n"),
    ((*LIVE, "repo_dir"), "\nrocket"),
    ((*LIVE, "repo_dir"), "roc\nket"),
    ((*LIVE, "repo_dir"), ".\n"),
    ((*LIVE, "repo_dir"), "..\n"),
    ((*LIVE, "repo_dir"), ".rocket\n"),
    ((*LIVE, "repo_dir"), "rocket\x00"),
    ((*LIVE, "repo_dir"), "rocket\u2028"),
    ((*LIVE, "worktree"), None),
    ((*LIVE, "attached_to"), "acme/rocket"),
    ((*LIVE, "remote_control"), "up"),
    ((*LIVE, "remote_control"), None),
    ((*LIVE, "pending_approvals"), -1),
    ((*LIVE, "waiting"), None),
    ((*LIVE, "started_at"), None),
    ((*LIVE, "started_at"), "2026-01-01T08:00:00+00:00"),
    ((*LIVE, "last_agent_at"), "2026-01-01T11:58:00.123Z"),
    ((*LIVE, "ended_at"), "2026-01-01T11:59:00Z"),  # live, so not ended
    ((*ENDED, "ended_at"), None),  # failed, so ended
    ((*LIVE, "prompt"), "text the contract never carries"),
    ((*LIVE, "last_reply"), "text the contract never carries"),
]


@pytest.mark.parametrize(("path", "value"), GITHUB_VIOLATIONS)
def test_each_github_violation_is_rejected(path: Path, value: object) -> None:
    with pytest.raises(ValidationError):
        SNAPSHOT.validate_python(changed(example("snapshot-github"), path, value))


@pytest.mark.parametrize(("path", "value"), SESSIONS_VIOLATIONS)
def test_each_sessions_violation_is_rejected(path: Path, value: object) -> None:
    with pytest.raises(ValidationError):
        SNAPSHOT.validate_python(changed(example("snapshot-sessions"), path, value))


@pytest.mark.parametrize(
    "path",
    [
        (*MILESTONE, "due_on"),
        (*ISSUE, "state_reason"),
        (*ISSUE, "milestone"),
        (*ISSUE, "parent"),
        (*ISSUE, "closed_at"),
        (*PULL, "review_decision"),
        (*PULL, "merged_at"),
    ],
)
def test_the_nullable_github_fields_accept_null(path: Path) -> None:
    SNAPSHOT.validate_python(changed(example("snapshot-github"), path, None))


@pytest.mark.parametrize(
    "field",
    [
        "name",
        "backend",
        "repo",
        "branch",
        "parent_session_id",
        "attached_to",
        "pending_approvals",
        "last_agent_at",
        "last_user_at",
    ],
)
def test_the_nullable_session_fields_accept_null(field: str) -> None:
    SNAPSHOT.validate_python(changed(example("snapshot-sessions"), (*LIVE, field), None))


@pytest.mark.parametrize("name", ["snapshot-github", "snapshot-sessions"])
def test_every_field_is_required(name: str) -> None:
    """No field has a default: a collector that leaves one out is told, not guessed for.

    But for the fields added to schema 1 after it shipped (``OPTIONAL``), which a snapshot stored
    before them does not have: ``test_a_pull_without_a_head_repo_reads_as_null``.
    """
    document = example(name)
    for key in document:
        without: Json = {k: v for k, v in document.items() if k != key}
        with pytest.raises(ValidationError):
            SNAPSHOT.validate_python(without)
    data = document["data"]
    assert isinstance(data, dict)
    for collection, items in data.items():
        assert isinstance(items, list)
        first = items[0]
        assert isinstance(first, dict)
        for key in first.keys() - OPTIONAL.get(collection, set()):
            without_field = {k: v for k, v in first.items() if k != key}
            with pytest.raises(ValidationError):
                SNAPSHOT.validate_python(changed(document, ("data", collection, 0), without_field))


def test_a_pull_without_a_head_repo_reads_as_null() -> None:
    """Section 4.1: a snapshot from before the field is still readable, and says "not known"."""
    document = example("snapshot-github")
    data = document["data"]
    assert isinstance(data, dict)
    pulls = data["pulls"]
    assert isinstance(pulls, list)
    first = pulls[0]
    assert isinstance(first, dict)
    assert first["head_repo"] == "grace-example/launchpad"
    without = {k: v for k, v in first.items() if k != "head_repo"}
    for pull in (without, {**without, "head_repo": None}):
        snapshot = SNAPSHOT.validate_python(changed(document, PULL, pull))
        assert isinstance(snapshot, GithubSnapshot)
        assert snapshot.data.pulls[0].head_repo is None
        assert json.loads(snapshot.model_dump_json())["data"]["pulls"][0]["head_repo"] is None


def test_timestamps_parse_to_utc_and_print_to_the_second() -> None:
    at = TIMESTAMP.validate_python("2026-01-01T12:00:00Z")
    assert at == datetime(2026, 1, 1, 12, tzinfo=UTC)
    assert TIMESTAMP.dump_json(at) == b'"2026-01-01T12:00:00Z"'


@pytest.mark.parametrize(
    "value",
    [
        "٢٠٢٦-01-01T12:00:00Z",  # Arabic-Indic digits
        f"2026-01-01T12:00:0{chr(0xFF10)}Z",  # a fullwidth zero
        "2026-01-0¹T12:00:00Z",  # a superscript one is not matched by \d either way
    ],
)
def test_a_timestamp_is_ascii_digits(value: str) -> None:
    assert TIMESTAMP_PATTERN.fullmatch(value) is None
    with pytest.raises(ValidationError):
        TIMESTAMP.validate_python(value)


def test_a_pr_closed_without_merging_has_no_merged_at() -> None:
    SNAPSHOT.validate_python(changed(example("snapshot-github"), (*PULL, "state"), "closed"))


def test_a_repo_dir_names_a_directory() -> None:
    """Not a path, and not ``.`` or ``..``, which name one relative to somewhere."""
    for name in ("rocket", "rocket.git", ".dotfiles", "..rocket", "a..b", "..."):
        SNAPSHOT.validate_python(changed(example("snapshot-sessions"), (*LIVE, "repo_dir"), name))


def test_a_datetime_must_be_utc_to_the_second_too() -> None:
    whole = datetime(2026, 1, 1, 12, tzinfo=UTC)
    assert TIMESTAMP.validate_python(whole) == whole
    for wrong in (
        whole.replace(microsecond=1),
        whole.astimezone(timezone(timedelta(hours=1))),
        whole.replace(tzinfo=None),
    ):
        with pytest.raises(ValidationError):
            TIMESTAMP.validate_python(wrong)
