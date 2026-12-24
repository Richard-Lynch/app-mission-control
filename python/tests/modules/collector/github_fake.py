"""A ``gh`` double for the ``github`` source's tests, and builders of what ``gh`` answers.

``FakeGh`` is a ``CommandRunner`` that answers each ``gh api`` command by what it asks for, not by
its turn: the key of a GraphQL query is its name, the repo (or owner, or issue) it is about and its
cursor, as in ``OpenIssues acme/rocket after=cursor-1``; a REST call's is ``GET <path>``. One
answer serves every time its key is asked, unless it is ``InTurn``: one answer per time. The
builders make answers in the shape the live API gives, with invented names only (design D9).
"""

import dataclasses
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from app_mission_control.modules.collector.domain.models import (
    CommandResult,
)
from tests.conftest import Json

RECORDED = Path(__file__).with_name("github_responses.json")
"""Answers in the live API's shape, with every name invented: the contract example's dataset."""

type One = Json | CommandResult | Exception


@dataclasses.dataclass
class InTurn:
    """Answers to one key in the order it is asked; the last one serves from then on."""

    answers: list[One]

    def next(self) -> One:
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


type Answer = One | InTurn

EMPTY_BY_DEFAULT = {
    "Milestones": "milestones",
    "OpenIssues": "issues",
    "ClosedIssues": "issues",
    "OpenPulls": "pullRequests",
    "RecentPulls": "pullRequests",
}
"""A per-repo list a test does not answer is empty; any other unanswered command fails the test."""


def recorded() -> dict[str, Answer]:
    """The recorded answers, by key."""
    document: object = json.loads(RECORDED.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return dict(document)


def ok(body: Json) -> CommandResult:
    return CommandResult(returncode=0, stdout=json.dumps(body), stderr="")


def failed(stderr: str, body: Json | None = None) -> CommandResult:
    """``gh`` exiting 1, as it does for an HTTP error and for a GraphQL answer with errors."""
    return CommandResult(
        returncode=1, stdout="" if body is None else json.dumps(body), stderr=stderr
    )


class FakeGh:
    """A ``CommandRunner`` over ``answers``; it records every command and its key."""

    def __init__(self, answers: Mapping[str, Answer], *, remaining: int = 4760) -> None:
        self.answers = {"GET rate_limit": rate_limit(remaining), **answers}
        self.commands: list[tuple[str, ...]] = []
        self.keys: list[str] = []
        self.variables: list[dict[str, str]] = []

    async def run(self, argv: Sequence[str], *, timeout_s: float = 60.0) -> CommandResult:
        del timeout_s
        self.commands.append(tuple(argv))
        key, variables = _key(argv)
        self.keys.append(key)
        self.variables.append(variables)
        answer = self.answers.get(key)
        if isinstance(answer, InTurn):
            answer = answer.next()
        if answer is None:
            operation = key.split(" ", maxsplit=1)[0]
            assert operation in EMPTY_BY_DEFAULT, f"unexpected command: {key}"
            answer = body(repository={EMPTY_BY_DEFAULT[operation]: page([])})
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, CommandResult) else ok(answer)


def _key(argv: Sequence[str]) -> tuple[str, dict[str, str]]:
    """What a ``gh api`` command asks for, and the GraphQL variables it carries."""
    assert tuple(argv[:4]) == ("gh", "api", "--hostname", "github.com"), argv
    rest = list(argv[4:])
    if rest[:2] == ["--method", "GET"]:
        assert len(rest) == 3, argv
        return f"GET {rest[2]}", {}
    assert rest[0] == "graphql", argv
    assert len(rest) % 2 == 1, argv
    fields: dict[str, str] = {}
    for flag, pair in zip(rest[1::2], rest[2::2], strict=True):
        name, _, value = pair.partition("=")
        assert flag == ("-F" if name == "number" else "-f"), argv
        fields[name] = value
    query = fields.pop("query")
    named = re.match(r"\s*query (\w+)", query)
    assert named is not None, "every GraphQL document is a named query"
    about = fields.get("owner", "")
    if "name" in fields:
        about += f"/{fields['name']}"
    if "number" in fields:
        about += f"#{fields['number']}"
    after = f" after={fields['after']}" if "after" in fields else ""
    return f"{named.group(1)} {about}{after}", fields


# --- builders: what gh answers


RESET = 1767326400
"""When the fake's points come back: 2026-01-02T04:00:00Z, the hour after the tests' clock."""


def rate_limit(remaining: int, *, reset: int = RESET) -> Json:
    """``GET /rate_limit``."""
    budget = {"limit": 5000, "used": 5000 - remaining, "remaining": remaining, "reset": reset}
    return {"resources": {"core": budget, "graphql": budget}}


def body(*, remaining: int = 4700, cost: int = 1, **data: object) -> Json:
    """A GraphQL answer: ``data`` with the rate limit every query asks for."""
    return {"data": {"rateLimit": {"cost": cost, "remaining": remaining}, **data}}


def page(nodes: Sequence[object], *, total: int | None = None, cursor: str | None = None) -> Json:
    """A connection: ``cursor`` set means there is a next page."""
    return {
        "totalCount": len(nodes) if total is None else total,
        "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor},
        "nodes": list(nodes),
    }


def repo_node(  # ruff: ignore[too-many-parameters] a builder: each is one field of the answer
    repo: str,
    *,
    open_issues: int = 0,
    open_pulls: int = 0,
    pushed_at: str | None = "2025-06-01T00:00:00Z",
    issue_updated_at: str | None = None,
    pull_updated_at: str | None = None,
    branch: str | None = "main",
    private: bool = False,
    milestones: int = 0,
) -> Json:
    return {
        "milestones": {"totalCount": milestones},
        "nameWithOwner": repo,
        "url": f"https://github.com/{repo}",
        "isPrivate": private,
        "pushedAt": pushed_at,
        "defaultBranchRef": None if branch is None else {"name": branch},
        "openIssues": {"totalCount": open_issues},
        "openPulls": {"totalCount": open_pulls},
        "latestIssue": {"nodes": [] if issue_updated_at is None else [_updated(issue_updated_at)]},
        "latestPull": {"nodes": [] if pull_updated_at is None else [_updated(pull_updated_at)]},
    }


def busy_repo(repo: str, *, branch: str | None = "main") -> Json:
    """A repo with something of everything, so the source asks it every per-repo query."""
    return repo_node(
        repo,
        open_issues=1,
        open_pulls=1,
        milestones=1,
        issue_updated_at="2025-12-31T09:00:00Z",
        pull_updated_at="2025-12-31T09:00:00Z",
        branch=branch,
    )


def _updated(at: str) -> Json:
    return {"updatedAt": at}


def item(ref: str) -> Json:
    """A reference to an issue, as a PR's closing issues and an issue's parent carry it."""
    repo, _, number = ref.partition("#")
    return {"number": int(number), "repository": {"nameWithOwner": repo}}


def issue_node(  # ruff: ignore[too-many-parameters] a builder: each is one field of the answer
    ref: str,
    *,
    closed_at: str | None = None,
    parent: str | None = None,
    total: int = 0,
    completed: int = 0,
    blocked_by: Sequence[str] = (),
    labels: Json | None = None,
    updated_at: str = "2025-12-30T10:00:00Z",
) -> Json:
    repo, _, number = ref.partition("#")
    return {
        **item(ref),
        "title": f"Issue {number}",
        "state": "OPEN" if closed_at is None else "CLOSED",
        "stateReason": None if closed_at is None else "COMPLETED",
        "url": f"https://github.com/{repo}/issues/{number}",
        "createdAt": "2025-10-01T09:00:00Z",
        "updatedAt": updated_at,
        "closedAt": closed_at,
        "labels": page([]) if labels is None else labels,
        "milestone": None,
        "assignees": page([]),
        "parent": None if parent is None else item(parent),
        "subIssuesSummary": {"total": total, "completed": completed},
        "blockedBy": page([item(blocker) for blocker in blocked_by]),
    }


def check_run(name: str, conclusion: str | None, status: str = "COMPLETED") -> Json:
    return {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion}


def status_context(context: str, state: str) -> Json:
    return {"__typename": "StatusContext", "context": context, "state": state}


def pull_node(  # ruff: ignore[too-many-parameters] a builder: each is one field of the answer
    ref: str,
    *,
    state: str = "OPEN",
    ended_at: str | None = None,
    updated_at: str = "2025-12-30T10:00:00Z",
    author: str | None = "ada-example",
    checks: Sequence[Json | None] | None = None,
    checks_total: int | None = None,
    merge_state: str = "BLOCKED",
    review: str | None = None,
    closes: Sequence[str] = (),
    url: str | None = None,
    head_repo: str | None = "",
) -> Json:
    """A PR as GitHub answers it. ``head_repo``: empty for its own repo, None for a deleted fork."""
    repo, _, number = ref.partition("#")
    return {
        **item(ref),
        "title": f"Pull {number}",
        "state": state,
        "isDraft": False,
        "url": f"https://github.com/{repo}/pull/{number}" if url is None else url,
        "headRefName": f"feat/pull-{number}",
        "headRepository": None if head_repo is None else {"nameWithOwner": head_repo or repo},
        "baseRefName": "main",
        "author": None if author is None else {"login": author},
        "createdAt": "2025-10-01T09:00:00Z",
        "updatedAt": updated_at,
        "mergedAt": ended_at if state == "MERGED" else None,
        "closedAt": ended_at,
        "reviewDecision": review,
        "mergeStateStatus": merge_state,
        "closingIssuesReferences": page([item(issue) for issue in closes]),
        "statusCheckRollup": (
            None if checks is None else {"contexts": page(checks, total=checks_total)}
        ),
    }


def owner_repos(*nodes: Json, total: int | None = None, cursor: str | None = None) -> Json:
    return body(repositoryOwner={"repositories": page(nodes, total=total, cursor=cursor)})


def issues(*nodes: Json, total: int | None = None, cursor: str | None = None, **kw: int) -> Json:
    return body(repository={"issues": page(nodes, total=total, cursor=cursor)}, **kw)


def pulls(*nodes: Json, total: int | None = None, cursor: str | None = None) -> Json:
    return body(repository={"pullRequests": page(nodes, total=total, cursor=cursor)})


def sub_issues(*nodes: Json, total: int | None = None, cursor: str | None = None) -> Json:
    return body(repository={"issue": {"subIssues": page(nodes, total=total, cursor=cursor)}})


def issue_list(field: str, connection: Json) -> Json:
    """One nested list of one issue, as the query that asks for it alone answers."""
    return body(repository={"issue": {field: connection}})


def pull_list(field: str, connection: Json) -> Json:
    """One nested list of one PR; its check contexts are inside ``statusCheckRollup``."""
    if field == "contexts":
        return body(repository={"pullRequest": {"statusCheckRollup": {field: connection}}})
    return body(repository={"pullRequest": {field: connection}})
