"""The attention rules R1 to R8 (design section 5), each a pure function of what was joined."""

from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta

from app_mission_control.modules.snapshots.ports.models import (
    LIVE_STATES,
    OPTIONAL_SOURCES,
    SOURCES,
    GithubIssue,
)
from app_mission_control.modules.workstreams.domain.models import (
    AttentionCounts,
    AttentionItem,
    AttentionRule,
    Freshness,
    Pull,
    Session,
)
from app_mission_control.modules.workstreams.domain.order import (
    NO_NUMBER,
    Number,
    ref_key,
)

FAILED_WINDOW = timedelta(hours=24)
"""R6: how long a failed or dead session stays on the list after it ended."""

RULES: tuple[AttentionRule, ...] = (
    "stale-source",
    "partial-source",
    "pr-failing",
    "pr-ready",
    "session-waiting",
    "session-failed",
    "issue-ready",
    "issue-orphan",
)
"""R1 to R8, in the design's order: the last tie-break of the attention list."""


def source_items(freshness: Freshness) -> list[AttentionItem]:
    """R1 (stale or never reported, act) and R2 (not complete, watch), per source.

    An optional source that never reported is not set up, which is no fault: no item (D21).
    """
    items: list[AttentionItem] = []
    for source in SOURCES:
        fresh = {
            "github": freshness.github,
            "sessions": freshness.sessions,
            "system": freshness.system,
        }[source]
        if fresh is None and source in OPTIONAL_SOURCES:
            continue
        if fresh is None or fresh.stale:
            items.append(_item("stale-source", source, f"source:{source}", None, None))
        if fresh is not None and not fresh.complete:
            items.append(_item("partial-source", source, f"source:{source}", None, None))
    return items


def pull_items(pulls: Iterable[Pull]) -> list[AttentionItem]:
    """R3 (failing checks) and R4 (can merge now), for open PRs that are not drafts."""
    items: list[AttentionItem] = []
    for pull in pulls:
        if pull.state != "open" or pull.draft:
            continue
        if pull.checks.state == "failing":
            items.append(_item("pr-failing", pull.title, pull.ref, pull.url, pull.workstream))
        if pull.merge_state == "clean":
            items.append(_item("pr-ready", pull.title, pull.ref, pull.url, pull.workstream))
    return items


def session_items(sessions: Iterable[Session], now: datetime) -> list[AttentionItem]:
    """R5 (a live session waits on the reader) and R6 (failed or dead in the last 24 hours)."""
    items: list[AttentionItem] = []
    for session in sessions:
        title = session.name if session.name is not None else session.session_id
        ref = f"session:{session.session_id}"
        if session.state in LIVE_STATES:
            if session.waiting or (session.pending_approvals or 0) > 0:
                items.append(_item("session-waiting", title, ref, None, session.workstream))
        elif (
            session.state in {"failed", "dead"}
            and session.ended_at is not None
            and session.ended_at >= now - FAILED_WINDOW
        ):
            items.append(_item("session-failed", title, ref, None, session.workstream))
    return items


def ready_items(issues: Iterable[GithubIssue], workstream: str) -> list[AttentionItem]:
    """R7, for the ready issues (G1) of ``workstream``."""
    return [_item("issue-ready", i.title, i.ref, i.url, workstream) for i in issues]


def orphan_items(issues: Iterable[GithubIssue]) -> list[AttentionItem]:
    """R8, for the open issues that are in no workstream (G7)."""
    return [_item("issue-orphan", i.title, i.ref, i.url, None) for i in issues]


def ordered(items: Iterable[AttentionItem]) -> list[AttentionItem]:
    """``act`` first, then by ``title``, then ``ref`` (G4), then the rule's number.

    Returns:
        The items in the one order the same data always answers in.
    """
    return sorted(items, key=_order)


def count(items: Sequence[AttentionItem]) -> AttentionCounts:
    """How many of ``items`` are ``act`` and how many ``watch``."""
    act = sum(item.severity == "act" for item in items)
    return AttentionCounts(act=act, watch=len(items) - act)


def _order(item: AttentionItem) -> tuple[bool, str, tuple[str, Number], int]:
    is_item = not item.ref.startswith(("session:", "source:"))
    return (
        item.severity != "act",
        item.title,
        ref_key(item.ref) if is_item else (item.ref, NO_NUMBER),
        RULES.index(item.rule),
    )


_ACT: frozenset[AttentionRule] = frozenset(
    {
        "stale-source",
        "pr-failing",
        "pr-ready",
        "session-waiting",
    }
)


def _item(
    rule: AttentionRule, title: str, ref: str, url: str | None, workstream: str | None
) -> AttentionItem:
    return AttentionItem(
        rule=rule,
        severity="act" if rule in _ACT else "watch",
        title=title,
        ref=ref,
        url=url,
        workstream=workstream,
    )
