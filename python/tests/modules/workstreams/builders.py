"""Invented snapshot data for the join's tests: one builder per item, defaults that say nothing.

Everything here is made up (design D9): the owner ``acme`` and its repos, people and sessions.
"""

from datetime import UTC, datetime, timedelta

from app_mission_control.modules.snapshots.ports.models import (
    GithubData,
    GithubIssue,
    GithubMilestone,
    GithubPull,
    SessionRecord,
    SessionsData,
    StoredSnapshot,
    SystemData,
)
from app_mission_control.modules.workstreams.domain.join import (
    ReadModel,
    join,
)
from app_mission_control.modules.workstreams.domain.models import (
    Freshness,
    SourceFreshness,
)

NOW = datetime(2026, 3, 1, 12, tzinfo=UTC)
"""When the join's tests answer."""
EARLIER = NOW - timedelta(days=30)


def at(hours_ago: float) -> datetime:
    """A time ``hours_ago`` before ``NOW``."""
    return NOW - timedelta(hours=hours_ago)


def number(ref: str) -> str:
    return ref.rsplit("#", 1)[1]


def issue(ref: str, **fields: object) -> GithubIssue:
    """An open issue with no parent, children, blockers or milestone, unless ``fields`` say."""
    state = fields.get("state", "open")
    return GithubIssue.model_validate(
        {
            "ref": ref,
            "title": f"Issue {ref}",
            "state": state,
            "state_reason": "completed" if state == "closed" else None,
            "url": f"https://github.com/{ref.replace('#', '/issues/')}",
            "labels": [],
            "milestone": None,
            "assignees": [],
            "parent": None,
            "sub_issues_total": 0,
            "sub_issues_completed": 0,
            "blocked_by": [],
            "created_at": EARLIER,
            "updated_at": EARLIER,
            "closed_at": EARLIER if state == "closed" else None,
            **fields,
        }
    )


def pull(ref: str, **fields: object) -> GithubPull:
    """An open, non-draft PR that closes nothing, with pending checks, unless ``fields`` say."""
    state = fields.get("state", "open")
    return GithubPull.model_validate(
        {
            "ref": ref,
            "title": f"Pull {ref}",
            "state": state,
            "draft": False,
            "url": f"https://github.com/{ref.replace('#', '/pull/')}",
            "head_ref": f"feat/{number(ref)}",
            "head_repo": ref.partition("#")[0],
            "base_ref": "main",
            "author": "ada-example",
            "closes": [],
            "review_decision": None,
            "checks": {"state": "pending", "failing": []},
            "merge_state": "blocked",
            "created_at": EARLIER,
            "updated_at": EARLIER,
            "merged_at": EARLIER if state == "merged" else None,
            **fields,
        }
    )


def milestone(repo: str, milestone_number: int, **fields: object) -> GithubMilestone:
    return GithubMilestone.model_validate(
        {
            "repo": repo,
            "number": milestone_number,
            "title": f"Milestone {milestone_number}",
            "state": "open",
            "due_on": None,
            "open_issues": 0,
            "closed_issues": 0,
            "url": f"https://github.com/{repo}/milestone/{milestone_number}",
            **fields,
        }
    )


def session(session_id: str, **fields: object) -> SessionRecord:
    """A busy session with no repo, branch, parent or attachment, unless ``fields`` say."""
    state = fields.get("state", "busy")
    return SessionRecord.model_validate(
        {
            "session_id": session_id,
            "name": None,
            "account": "a1",
            "kind": "background",
            "state": state,
            "backend": "bg",
            "repo": None,
            "repo_dir": "scratch",
            "branch": None,
            "worktree": False,
            "parent_session_id": None,
            "attached_to": None,
            "remote_control": "none",
            "pending_approvals": 0,
            "waiting": False,
            "started_at": EARLIER,
            "last_agent_at": None,
            "last_user_at": None,
            "ended_at": None if state in {"busy", "idle"} else EARLIER,
            **fields,
        }
    )


def fresh(*, age_s: int = 0, stale: bool = False, complete: bool = True) -> SourceFreshness:
    return SourceFreshness(
        collected_at=NOW - timedelta(seconds=age_s),
        age_s=age_s,
        stale=stale,
        stale_after_s=900,
        complete=complete,
        errors=[],
    )


FRESH = Freshness(github=fresh(), sessions=fresh(), system=None)


def joined(  # ruff: ignore[too-many-parameters] a test names only what it is about
    *,
    issues: list[GithubIssue] | None = None,
    pulls: list[GithubPull] | None = None,
    milestones: list[GithubMilestone] | None = None,
    sessions: list[SessionRecord] | None = None,
    freshness: Freshness = FRESH,
    now: datetime = NOW,
    system: SystemData | None = None,
) -> ReadModel:
    """The read model of these items, both sources fresh and complete unless said."""
    return join(
        GithubData(repos=[], milestones=milestones or [], issues=issues or [], pulls=pulls or []),
        SessionsData(accounts=[], sessions=sessions or []),
        freshness,
        now,
        system,
    )


def _stored(source: str, data: GithubData | SessionsData) -> StoredSnapshot:
    return StoredSnapshot.model_validate(
        {
            "received_at": NOW,
            "snapshot": {
                "schema": 1,
                "source": source,
                "collected_at": NOW,
                "collector": {"host": "example-mac", "version": "0.1.0"},
                "complete": True,
                "errors": [],
                "data": data,
            },
        }
    )


def stored_github(
    issues: list[GithubIssue],
    pulls: list[GithubPull] | None = None,
    milestones: list[GithubMilestone] | None = None,
) -> StoredSnapshot:
    """A complete GitHub snapshot of these items, as the store holds it."""
    data = GithubData(repos=[], milestones=milestones or [], issues=issues, pulls=pulls or [])
    return _stored("github", data)


def stored_sessions(sessions: list[SessionRecord]) -> StoredSnapshot:
    """A complete sessions snapshot of these sessions, as the store holds it."""
    return _stored("sessions", SessionsData(accounts=[], sessions=sessions))
