"""What ``gh api graphql`` answers, as models, and how each node becomes the contract's shape.

The wire models read only the fields the queries ask for (``github_queries.py``) and ignore the
rest. The ``to_*`` functions build the snapshot contract's models (design section 4.1) and raise
pydantic's ``ValidationError`` when GitHub says something the contract does not allow: the source
reports that item and leaves it out, never the whole cycle.
"""

from datetime import UTC, datetime

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app_mission_control.modules.snapshots.ports.models import (
    GithubIssue,
    GithubMilestone,
    GithubPull,
    GithubRepo,
    PullChecks,
)

GHOST = "ghost"
"""The login sent for a PR whose author's account was deleted: GitHub's own name for it."""

FAILED_CONCLUSIONS = frozenset({"FAILURE", "TIMED_OUT", "STARTUP_FAILURE"})
"""A check run that ended so is failing; one that was cancelled or skipped alone is not (4.1)."""
FAILED_STATUSES = frozenset({"FAILURE", "ERROR"})
"""A commit status has no conclusion, only a state: these two are its failures."""
UNNAMED_CHECKS = "(names not readable with this token)"
"""Said in place of the failing checks' names when GitHub shows only the state of them all."""
PENDING_STATUSES = frozenset({"PENDING", "EXPECTED"})
MERGE_STATES = frozenset({"clean", "blocked", "behind", "dirty", "unstable", "has_hooks", "draft"})


class Wire(BaseModel):
    """Base of the wire models: GraphQL's camelCase names, unknown fields ignored.

    A timestamp must say its time zone (``AwareDatetime``): one that does not is refused as the
    answer is read, where comparing it with the window's start would raise instead.
    """

    model_config = ConfigDict(
        extra="ignore", frozen=True, alias_generator=to_camel, populate_by_name=True
    )


class PageInfo(Wire):
    has_next_page: bool
    end_cursor: str | None = None


class Connection[T](Wire):
    """A GraphQL connection: a page of nodes, and how many GitHub counted in all."""

    total_count: int = 0
    page_info: PageInfo | None = None
    nodes: list[T | None] = Field(default_factory=list)

    @property
    def found(self) -> list[T]:
        """The nodes GitHub handed over (one it may not show arrives as null)."""
        return [node for node in self.nodes if node is not None]

    @property
    def short(self) -> bool:
        """Whether GitHub counted more than this one page holds."""
        return self.total_count > len(self.found)


class Counted(Wire):
    total_count: int


class Named(Wire):
    name: str


class Login(Wire):
    login: str


class Numbered(Wire):
    number: int


class Updated(Wire):
    updated_at: AwareDatetime


class Latest(Wire):
    """The item of a list that was updated last, if the list has any."""

    nodes: list[Updated | None] = Field(default_factory=list)

    def since(self, moment: datetime) -> bool:
        """Whether anything in the list was updated at or after ``moment``.

        An item GitHub will not show arrives as null. When it was updated is then unknown, so it
        counts as activity: the list is asked for, and what is missing from it shows there.
        """
        return any(node is None or node.updated_at >= moment for node in self.nodes)


class RepoName(Wire):
    name_with_owner: str


class ItemNode(Wire):
    """A reference to an issue: its number and its repo."""

    number: int
    repository: RepoName

    @property
    def ref(self) -> str:
        """The contract's reference: ``owner/name#number``."""
        return f"{self.repository.name_with_owner}#{self.number}"


class RepoNode(Wire):
    name_with_owner: str
    url: str
    is_private: bool
    pushed_at: AwareDatetime | None = None
    default_branch_ref: Named | None = None
    open_issues: Counted
    open_pulls: Counted
    milestones: Counted
    latest_issue: Latest
    latest_pull: Latest

    def active(self, since: datetime) -> bool:
        """D14: whether the repo has open items, or activity inside the window."""
        if self.open_issues.total_count or self.open_pulls.total_count:
            return True
        pushed = self.pushed_at is not None and self.pushed_at >= since
        return pushed or self.latest_issue.since(since) or self.latest_pull.since(since)


class MilestoneNode(Wire):
    number: int
    title: str
    state: str
    due_on: AwareDatetime | None = None
    url: str
    open_issues: Counted
    closed_issues: Counted


class SubIssuesSummary(Wire):
    total: int
    completed: int


class IssueNode(ItemNode):
    title: str
    state: str
    state_reason: str | None = None
    url: str
    created_at: AwareDatetime
    updated_at: AwareDatetime
    closed_at: AwareDatetime | None = None
    labels: Connection[Named]
    milestone: Numbered | None = None
    assignees: Connection[Login]
    parent: ItemNode | None = None
    sub_issues_summary: SubIssuesSummary
    blocked_by: Connection[ItemNode]

    @property
    def cut_short(self) -> list[str]:
        """The lists of this issue GitHub counted more of than it sent."""
        lists = {
            "labels": self.labels.short,
            "assignees": self.assignees.short,
            "blocked-by": self.blocked_by.short,
        }
        return [name for name, short in lists.items() if short]


class CheckContext(Wire):
    """One entry of a PR's check rollup: a check run, or a commit status."""

    typename: str = Field(alias="__typename")
    name: str | None = None
    status: str | None = None
    conclusion: str | None = None
    context: str | None = None
    state: str | None = None


class CheckRollup(Wire):
    """A PR's checks, and the one state GitHub makes of them all."""

    state: str | None = None
    contexts: Connection[CheckContext]

    @property
    def refused(self) -> bool:
        """Whether GitHub gave the state and hid checks behind it.

        That is its answer, for a private repo, to a token without the Checks permission, which
        a fine-grained personal token cannot be given: every check run is null, and a commit
        status, which another permission covers, is still shown.
        """
        return self.state is not None and any(node is None for node in self.contexts.nodes)


class PullNode(ItemNode):
    title: str
    state: str
    is_draft: bool
    url: str
    head_ref_name: str
    head_repository: RepoName | None
    """Null when GitHub names none (a deleted fork). No default: an answer without the key is a
    query that stopped asking for it, and is refused, where a default would send every PR's
    ``head_repo`` as null and no session would attach by its branch any more."""
    base_ref_name: str
    author: Login | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime
    merged_at: AwareDatetime | None = None
    closed_at: AwareDatetime | None = None
    review_decision: str | None = None
    merge_state_status: str
    closing_issues_references: Connection[ItemNode]
    status_check_rollup: CheckRollup | None = None

    @property
    def ended_at(self) -> datetime | None:
        """When the PR was merged or closed; None while it is open."""
        return self.merged_at or self.closed_at

    @property
    def cut_short(self) -> list[str]:
        """The lists of this PR GitHub counted more of than it sent."""
        lists = {
            "closing issues": self.closing_issues_references.short,
            "checks": self.status_check_rollup is not None
            and not self.status_check_rollup.refused
            and self.status_check_rollup.contexts.short,
        }
        return [name for name, short in lists.items() if short]


class RateLimit(Wire):
    cost: int
    remaining: int


class OwnerNode(Wire):
    repositories: Connection[dict[str, object]]
    """Each repo as GitHub sent it: the source reads them one by one (``RepoNode``), so one that
    is not what was asked for is left out alone, not the owner's whole listing with it."""


class IssueLists(Wire):
    """One issue's lists, each asked for by a query of its own: its children, or a nested list."""

    sub_issues: Connection[IssueNode] | None = None
    labels: Connection[Named] | None = None
    assignees: Connection[Login] | None = None
    blocked_by: Connection[ItemNode] | None = None


class PullLists(Wire):
    """One PR's nested lists, each asked for by a query of its own."""

    closing_issues_references: Connection[ItemNode] | None = None
    status_check_rollup: CheckRollup | None = None


class RepositoryNode(Wire):
    """What the per-repo queries ask of a repository: each asks for one of these."""

    milestones: Connection[MilestoneNode] | None = None
    issues: Connection[IssueNode] | None = None
    pull_requests: Connection[PullNode] | None = None
    issue: IssueLists | None = None
    pull_request: PullLists | None = None


class QueryData(Wire):
    rate_limit: RateLimit | None = None
    repository_owner: OwnerNode | None = None
    repository: RepositoryNode | None = None
    repo: RepoNode | None = None


class GraphError(Wire):
    message: str = "unknown error"
    type: str | None = None
    path: list[str | int] = Field(default_factory=list)

    @property
    def refuses_a_check(self) -> bool:
        """Whether all it says is that one check of a PR may not be read (``refused``, above)."""
        keys = [key for key in self.path if isinstance(key, str)]
        return self.type == "FORBIDDEN" and keys[-3:] == ["statusCheckRollup", "contexts", "nodes"]


class GraphResponse(Wire):
    """The body of a GraphQL answer: ``errors`` beside ``data`` means the data is not whole."""

    data: QueryData | None = None
    errors: list[GraphError] = Field(default_factory=list)


MAX_RESET = 32_503_680_000
"""3000-01-01T00:00:00Z in seconds since 1970: no reset is later, and every time up to it can
be written as a date."""


class RestRateLimit(Wire):
    """``GET /rate_limit``, which costs nothing: the GraphQL budget is what the source spends."""

    class Resources(Wire):
        class Budget(Wire):
            limit: int
            remaining: int
            reset: int = Field(ge=0, le=MAX_RESET)
            """When the points come back, in seconds since 1970 (UTC). A number outside what a
            time can be is not an answer of ``rate_limit``: the source fails, in fixed words."""

        graphql: Budget

    resources: Resources


class RestRepo(BaseModel):
    """``GET /repos/{owner}/{name}``: an empty repo's default branch is only named here."""

    model_config = ConfigDict(extra="ignore", frozen=True)  # REST's names are snake_case

    default_branch: str


def _utc(moment: datetime) -> datetime:
    """The contract's timestamp: UTC, to the second."""
    return moment.astimezone(UTC).replace(microsecond=0)


def _utc_or_none(moment: datetime | None) -> datetime | None:
    return None if moment is None else _utc(moment)


def to_repo(node: RepoNode, default_branch: str) -> GithubRepo:
    """The contract's repo."""
    return GithubRepo(
        repo=node.name_with_owner,
        url=node.url,
        private=node.is_private,
        default_branch=default_branch,
    )


def to_milestone(repo: str, node: MilestoneNode) -> GithubMilestone:
    """The contract's milestone, of ``repo``."""
    return GithubMilestone.model_validate(
        {
            "repo": repo,
            "number": node.number,
            "title": node.title,
            "state": node.state.lower(),
            "due_on": _utc_or_none(node.due_on),
            "open_issues": node.open_issues.total_count,
            "closed_issues": node.closed_issues.total_count,
            "url": node.url,
        }
    )


def to_issue(node: IssueNode) -> GithubIssue:
    """The contract's issue; ``sub_issues_*`` count its direct children (D5)."""
    return GithubIssue.model_validate(
        {
            "ref": node.ref,
            "title": node.title,
            "state": node.state.lower(),
            "state_reason": None if node.state_reason is None else node.state_reason.lower(),
            "url": node.url,
            "labels": [label.name for label in node.labels.found],
            "milestone": None if node.milestone is None else node.milestone.number,
            "assignees": [assignee.login for assignee in node.assignees.found],
            "parent": None if node.parent is None else node.parent.ref,
            "sub_issues_total": node.sub_issues_summary.total,
            "sub_issues_completed": node.sub_issues_summary.completed,
            "blocked_by": [blocker.ref for blocker in node.blocked_by.found],
            "created_at": _utc(node.created_at),
            "updated_at": _utc(node.updated_at),
            "closed_at": _utc_or_none(node.closed_at),
        }
    )


def to_checks(rollup: CheckRollup | None) -> PullChecks:
    """A PR's checks as section 4.1 defines them.

    Failing only when a check ended in failure, timed out or failed to start (or a commit status
    reports failure or error); then pending while any check has not finished; passing otherwise,
    so a cancelled, skipped or neutral check alone fails nothing. No check at all is ``none``.

    A list GitHub counted more of than is held here (``short``: it could not be read whole, and
    the snapshot says so in ``errors``) is never ``passing`` and never ``none``: a failure seen
    in it is still ``failing``, and otherwise it is ``pending``, as the checks not seen may be
    failing.

    A list with checks GitHub refuses to show (``refused``) leaves GitHub's own state of them
    all, which is taken as it is: right about passing and pending, but it also calls a cancelled
    check a failure, and a failing check that is hidden cannot be named.
    """
    contexts = [] if rollup is None else rollup.contexts.found
    unseen = rollup is not None and rollup.contexts.short
    if not contexts and not unseen:
        return PullChecks(state="none", failing=[])
    failing: list[str] = []
    pending = False
    for context in contexts:
        if context.typename == "StatusContext":
            failed = context.state in FAILED_STATUSES
            pending = pending or context.state in PENDING_STATUSES
            name = context.context
        else:
            failed = context.conclusion in FAILED_CONCLUSIONS
            pending = pending or context.status != "COMPLETED"
            name = context.name
        if failed and (name or "(unnamed)") not in failing:
            failing.append(name or "(unnamed)")
    if rollup is not None and rollup.refused:
        if failing or rollup.state in FAILED_STATUSES:
            return PullChecks(state="failing", failing=failing or [UNNAMED_CHECKS])
        return PullChecks(state="passing" if rollup.state == "SUCCESS" else "pending", failing=[])
    if failing:
        return PullChecks(state="failing", failing=failing)
    return PullChecks(state="pending" if pending or unseen else "passing", failing=[])


def to_pull(node: PullNode) -> GithubPull:
    """The contract's PR; a deleted author is ``ghost``, an unheard-of merge state ``unknown``.

    ``head_repo`` is null when GitHub names no head repository (a fork that was deleted).
    """
    merge_state = node.merge_state_status.lower()
    return GithubPull.model_validate(
        {
            "ref": node.ref,
            "title": node.title,
            "state": node.state.lower(),
            "draft": node.is_draft,
            "url": node.url,
            "head_ref": node.head_ref_name,
            "head_repo": (
                None if node.head_repository is None else node.head_repository.name_with_owner
            ),
            "base_ref": node.base_ref_name,
            "author": GHOST if node.author is None else node.author.login,
            "closes": [issue.ref for issue in node.closing_issues_references.found],
            "review_decision": (
                None if node.review_decision is None else node.review_decision.lower()
            ),
            "checks": to_checks(node.status_check_rollup),
            "merge_state": merge_state if merge_state in MERGE_STATES else "unknown",
            "created_at": _utc(node.created_at),
            "updated_at": _utc(node.updated_at),
            "merged_at": _utc_or_none(node.merged_at),
        }
    )
