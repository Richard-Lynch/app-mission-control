"""The schema-1 contract: each example round-trips, and each violation is rejected."""

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import TypeAdapter, ValidationError

from app_mission_control.modules.snapshots.domain.models import (
    BRANCH_PATTERN,
    DIRECTORY_NAME_PATTERN,
    MAX_SESSION_COUNT,
    SAFE_NAME_PATTERN,
    SESSION_NAME_PATTERN,
    TIMESTAMP_PATTERN,
    BranchName,
    GithubSnapshot,
    SafeName,
    SessionName,
    SessionsSnapshot,
    Snapshot,
    StoredSnapshot,
    SystemSnapshot,
    Timestamp,
)
from tests.conftest import Json, changed, example, example_item, value_at

SNAPSHOT: TypeAdapter[GithubSnapshot | SessionsSnapshot | SystemSnapshot] = TypeAdapter(Snapshot)
TIMESTAMP: TypeAdapter[datetime] = TypeAdapter(Timestamp)
type Path = tuple[str | int, ...]

# Each example item by what names it (``example_item``), never by its place in a list.
ISSUE: Path = example_item("snapshot-github", "acme/launchpad#7").path  # open
CLOSED_ISSUE: Path = example_item("snapshot-github", "acme/rocket#2").path
PULL: Path = example_item("snapshot-github", "acme/launchpad#9").path  # open, a failing check
MERGED_PULL: Path = example_item("snapshot-github", "acme/rocket#6").path
MILESTONE: Path = example_item("snapshot-github", "acme/launchpad/milestone/1").path
REPO: Path = example_item("snapshot-github", "acme/launchpad").path
ACCOUNT: Path = example_item("snapshot-sessions", "a1").path
LIVE: Path = example_item(  # a busy session
    "snapshot-sessions", "11111111-1111-4111-8111-111111111111"
).path
ENDED: Path = example_item(  # a failed one
    "snapshot-sessions", "44444444-4444-4444-8444-444444444444"
).path
UNKNOWN: Path = ("data", "state_unknown")
OPTIONAL: dict[str, set[str]] = {"pulls": {"head_repo"}}
"""Per list of ``data``, the fields a snapshot may leave out: those added after schema 1 shipped."""
OPTIONAL_DATA = {"state_unknown"}
"""The keys of ``data`` itself that a stored snapshot may lack, for the same reason: ingest
refuses a snapshot without them (``limits.py``), and the store still reads one."""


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
    ((*ACCOUNT, "name"), ""),
    (("data", "transcripts"), []),
    # an account, a session's id and its parent are plain short names
    ((*ACCOUNT, "name"), "/home/tester/.claude-x"),
    ((*ACCOUNT, "name"), "an account with spaces"),
    ((*ACCOUNT, "name"), "x" * 65),
    ((*ACCOUNT, "name"), "a1\n"),
    ((*LIVE, "account"), "/home/tester/.claude-x"),
    ((*LIVE, "account"), "an account with spaces"),
    ((*LIVE, "account"), ".hidden"),
    ((*LIVE, "account"), "x" * 65),
    ((*LIVE, "account"), "a1\n"),
    ((*LIVE, "session_id"), "/home/tester/sessions/1"),
    ((*LIVE, "session_id"), "the session that fixes the gauge"),
    ((*LIVE, "session_id"), "x" * 65),
    ((*LIVE, "session_id"), "s1\n"),
    ((*LIVE, "parent_session_id"), "/home/tester/sessions/1"),
    ((*LIVE, "parent_session_id"), "the session that started this one"),
    ((*LIVE, "parent_session_id"), "x" * 65),
    # a name is one short line that is not a path
    ((*LIVE, "name"), "/home/tester/work/rocket"),
    ((*LIVE, "name"), "work/rocket"),
    ((*LIVE, "name"), "C:\\work"),
    ((*LIVE, "name"), "x" * 81),
    ((*LIVE, "name"), "two\nlines"),
    ((*LIVE, "name"), "guidance-lead\n"),
    ((*LIVE, "name"), "a\x00b"),
    # a branch is one git would take
    ((*LIVE, "branch"), "/home/tester/work/rocket"),
    ((*LIVE, "branch"), "~/work/rocket"),
    ((*LIVE, "branch"), "C:\\work"),
    ((*LIVE, "branch"), "please rewrite the guidance loop"),
    ((*LIVE, "branch"), "x" * 256),
    ((*LIVE, "branch"), "feat/x\n"),
    ((*LIVE, "branch"), "feat\tx"),
    ((*LIVE, "branch"), "feat/x\u2028"),
    ((*LIVE, "branch"), "a:b"),
    ((*LIVE, "branch"), "a?b"),
    ((*LIVE, "branch"), "a*b"),
    ((*LIVE, "branch"), "a[b"),
    ((*LIVE, "branch"), "a^b"),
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

    But for the fields added to schema 1 after it shipped (``OPTIONAL``, ``OPTIONAL_DATA``), which
    a snapshot stored before them does not have: ``test_a_pull_without_a_head_repo_reads_as_null``
    and ``test_sessions_data_without_its_unknown_count_reads_as_null``.
    """
    document = example(name)
    for key in document:
        without: Json = {k: v for k, v in document.items() if k != key}
        with pytest.raises(ValidationError):
            SNAPSHOT.validate_python(without)
    data = document["data"]
    assert isinstance(data, dict)
    assert {key for key, value in data.items() if not isinstance(value, list)} <= OPTIONAL_DATA
    for collection, items in data.items():
        if not isinstance(items, list):
            continue
        without_list = {k: v for k, v in data.items() if k != collection}
        with pytest.raises(ValidationError):
            SNAPSHOT.validate_python(changed(document, ("data",), without_list))
        for place, item in enumerate(items):  # every item, wherever it is in its list
            assert isinstance(item, dict)
            for key in item.keys() - OPTIONAL.get(collection, set()):
                without_field = {k: v for k, v in item.items() if k != key}
                with pytest.raises(ValidationError):
                    SNAPSHOT.validate_python(
                        changed(document, ("data", collection, place), without_field)
                    )


def test_sessions_data_without_its_unknown_count_reads_as_null() -> None:
    """Section 4.2: a snapshot from before the count is still readable, and says "not known"."""
    document = example("snapshot-sessions")
    data = document["data"]
    assert isinstance(data, dict)
    assert data["state_unknown"] == 2
    before = {k: v for k, v in data.items() if k != "state_unknown"}
    for old in (before, {**before, "state_unknown": None}):
        snapshot = SNAPSHOT.validate_python(changed(document, ("data",), old))
        assert isinstance(snapshot, SessionsSnapshot)
        assert snapshot.data.state_unknown is None  # never 0: that would be a count
        assert json.loads(snapshot.model_dump_json())["data"]["state_unknown"] is None


NOT_A_COUNT: list[object] = [
    -1,
    1.5,
    2.0,  # a number with a fraction part, even a zero one
    True,  # never read as 1
    "2",  # never read as 2
    "two",
    [2],
    MAX_SESSION_COUNT + 1,
    2**53,  # past what a reader's integers hold exactly
    10**30,
    10**400,
]


@pytest.mark.parametrize("path", [UNKNOWN, (*LIVE, "pending_approvals")])
@pytest.mark.parametrize("count", NOT_A_COUNT)
def test_a_count_about_sessions_is_a_json_integer_within_its_bound(
    path: Path, count: object
) -> None:
    """Section 4.2: strict, and bounded, so nothing is stored that a reader then refuses."""
    document = changed(example("snapshot-sessions"), path, count)
    with pytest.raises(ValidationError):
        SNAPSHOT.validate_python(document)
    with pytest.raises(ValidationError):
        SNAPSHOT.validate_json(json.dumps(document))


@pytest.mark.parametrize("path", [UNKNOWN, (*LIVE, "pending_approvals")])
@pytest.mark.parametrize("count", [0, 1, MAX_SESSION_COUNT])
def test_a_count_about_sessions_up_to_its_bound_is_accepted(path: Path, count: int) -> None:
    document = changed(example("snapshot-sessions"), path, count)
    for snapshot in (
        SNAPSHOT.validate_python(document),
        SNAPSHOT.validate_json(json.dumps(document)),
    ):
        assert json.loads(snapshot.model_dump_json()) == document


def test_a_pull_without_a_head_repo_reads_as_null() -> None:
    """Section 4.1: a snapshot from before the field is still readable, and says "not known"."""
    document = example("snapshot-github")
    from_a_fork = example_item("snapshot-github", "acme/launchpad#9").value
    assert from_a_fork["head_repo"] == "grace-example/launchpad"
    without = {k: v for k, v in from_a_fork.items() if k != "head_repo"}
    for pull in (without, {**without, "head_repo": None}):
        snapshot = SNAPSHOT.validate_python(changed(document, PULL, pull))
        assert isinstance(snapshot, GithubSnapshot)
        (read,) = [sent for sent in snapshot.data.pulls if sent.ref == from_a_fork["ref"]]
        assert read.head_repo is None
        assert value_at(json.loads(snapshot.model_dump_json()), (*PULL, "head_repo")) is None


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


# --- what a sessions tool prints is held to a shape (section 4.2)


ORDINARY: list[tuple[str, str]] = [
    ("account", "a1"),
    ("account", "default"),
    ("account", "work.2"),
    ("account", "A_b-c"),
    ("account", "x" * 64),
    ("session_id", "0f1e2d3c-4b5a-4968-8777-0a1b2c3d4e5f"),
    ("session_id", "abcd1234"),
    ("session_id", "x" * 64),
    ("parent_session_id", "0f1e2d3c-4b5a-4968-8777-0a1b2c3d4e5f"),
    ("name", "guidance-lead"),
    ("name", "guidance-lead.2"),
    ("name", "s30"),
    ("name", "fix the fuel gauge"),
    ("name", "Überprüfung"),
    ("name", "x" * 80),
    ("branch", "main"),
    ("branch", "feat/guidance-loop"),
    ("branch", "release/v1.2.3"),
    ("branch", "30-fix-the-thing"),
    ("branch", "worktree-agent-0f1e2d3c4b5a"),
    ("branch", "bot/npm_and_yarn/left-pad-1.3.0"),
    ("branch", "user/@scope/pkg+build#7"),
    ("branch", "überprüfung"),
    ("branch", "x" * 255),
]


@pytest.mark.parametrize(("field", "value"), ORDINARY)
def test_what_an_ordinary_session_has_is_accepted(field: str, value: str) -> None:
    """Ids, names and branches as the tools give them: slashes, dots and dashes included."""
    document = changed(example("snapshot-sessions"), (*LIVE, field), value)
    snapshot = SNAPSHOT.validate_python(document)
    assert json.loads(snapshot.model_dump_json()) == document


def patterns(node: object) -> Iterator[str]:
    """Every ``pattern`` a JSON schema holds."""
    if isinstance(node, dict):
        pattern = node.get("pattern")
        if isinstance(pattern, str):
            yield pattern
        for value in node.values():
            yield from patterns(value)
    elif isinstance(node, list):
        for value in node:
            yield from patterns(value)


def test_every_published_pattern_is_one_python_reads_too() -> None:
    """The API's and the tools' schemas publish them: a reader with another engine checks alike."""
    published = set(patterns(SNAPSHOT.json_schema()))
    assert published >= {
        SAFE_NAME_PATTERN,
        SESSION_NAME_PATTERN,
        BRANCH_PATTERN,
        DIRECTORY_NAME_PATTERN,
    }
    for pattern in published:
        re.compile(pattern)


SAFE_NAME: TypeAdapter[str] = TypeAdapter(SafeName)
SESSION_NAME: TypeAdapter[str] = TypeAdapter(SessionName)
BRANCH_NAME: TypeAdapter[str] = TypeAdapter(BranchName)
PROBES = [
    *(value for _, value in ORDINARY),
    *(value for _, value in SESSIONS_VIOLATIONS if isinstance(value, str)),
    *("a", "a b", "a/b", "/a", "a/", "a\\b", "~a", "a~", ".a", "a.", "-a", "a-", "_a", "a\r"),
    *("a\x7f", "a\x85", "a\u2029", "a\u00a0b", "a\tb", " a", "a ", "..", ".", "a\n", "\na"),
]


@pytest.mark.parametrize(
    ("pattern", "adapter", "longest"),
    [
        (SAFE_NAME_PATTERN, SAFE_NAME, 64),
        (SESSION_NAME_PATTERN, SESSION_NAME, 80),
        (BRANCH_PATTERN, BRANCH_NAME, 255),
    ],
)
def test_pydantic_and_python_read_a_pattern_alike(
    pattern: str, adapter: TypeAdapter[str], longest: int
) -> None:
    """Python's ``$`` also matches before a last line break, so it is asked for a full match."""
    compiled = re.compile(pattern)
    for probe in PROBES:
        try:
            adapter.validate_python(probe)
            accepted = True
        except ValidationError:
            accepted = False
        by_python = compiled.fullmatch(probe) is not None and 0 < len(probe) <= longest
        assert accepted == by_python, (pattern, probe)


@pytest.mark.parametrize(
    ("pattern", "adapter", "value"),
    [
        (SAFE_NAME_PATTERN, SAFE_NAME, "a1\n"),
        (SESSION_NAME_PATTERN, SESSION_NAME, "guidance-lead\n"),
        (BRANCH_PATTERN, BRANCH_NAME, "feat/x\n"),
    ],
)
def test_a_search_in_python_takes_a_final_line_break_that_a_full_match_does_not(
    pattern: str, adapter: TypeAdapter[str], value: str
) -> None:
    """Why "alike" is said of a full match only: a reader that searches is more lenient."""
    assert re.search(pattern, value) is not None
    assert re.fullmatch(pattern, value) is None
    with pytest.raises(ValidationError):
        adapter.validate_python(value)
