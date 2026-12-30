"""The ``github`` source: repos, milestones, issues and PRs through the host's ``gh`` CLI.

It only reads: every command is ``gh api`` with a GraphQL ``query`` (``github_queries.py``) or a
REST ``GET``, on the host's existing sign-in. No token is read, passed or logged here. In the
local run's collector service the same commands are answered from GitHub's API by another
runner, with a token per owner (``github_api.py``, design D20): this file is the same in both.

One cycle follows design D14:

1. ``GET /rate_limit``, which costs nothing. Below the floor (``rate_limit_floor``, 1,000 points
   unless the config says otherwise) the cycle is skipped and nothing is sent; so is one that
   the cost of the last cycle this process ran to its end would take below the floor.
2. Counts first: every repo of each configured owner, and each configured repo, with its open
   counts and its latest activity.
3. Detail, one repo after another, only for a repo with open items or activity inside the 14-day
   window: its milestones, its open issues and those closed in the window, its open PRs and those
   merged or closed in the window. A list the first pass shows to be empty is not asked for.
4. The closed descendants of every open epic (D5), wherever they are: an epic's children are
   asked for only when the snapshot does not hold them all yet.

Every list is paged to its end and held against GitHub's own count, an item's nested lists
(labels, assignees, blocked-by, closing issues, check contexts) included: one longer than the page
that came with its item is asked for again on its own. A query that fails (after one more try
when GitHub answered a server error), a count that does not match, paging that does not advance,
a list still not at its end after ``MAX_PAGES`` pages and an item the contract refuses each become
an entry in ``errors``: the snapshot is then sent as partial (D3), never as a short list presented
as whole. A budget that reaches the floor mid-cycle is not one of those: the cycle stops and is
skipped, nothing is sent, and the app keeps its last snapshot (D14, D19). A PR whose checks could
not be read whole is not sent as ``passing`` (``github_wire.to_checks``). Neither what ``gh``
writes to stderr nor the message of a GraphQL error goes into an entry: both are named in fixed
words (``github_gh.py``).
"""

import dataclasses
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal

import structlog
from pydantic import ValidationError

from app_mission_control.modules.collector.adapters import (
    github_queries as queries,
)
from app_mission_control.modules.collector.adapters.github_gh import (
    RATE_LIMITED,
    failure,
    graphql_failure,
    rate_limited,
    server_error,
)
from app_mission_control.modules.collector.adapters.github_wire import (
    CheckContext,
    CheckRollup,
    Connection,
    GraphResponse,
    IssueNode,
    ItemNode,
    Login,
    MilestoneNode,
    Named,
    PullNode,
    QueryData,
    RepoNode,
    RestRateLimit,
    RestRepo,
    to_issue,
    to_milestone,
    to_pull,
    to_repo,
)
from app_mission_control.modules.collector.domain.github_config import (
    WINDOW_DAYS,
    GithubConfig,
)
from app_mission_control.modules.collector.domain.models import (
    Collection,
    CollectorConfig,
    CommandResult,
    Skipped,
    Usage,
)
from app_mission_control.modules.collector.ports.outbound import (
    CommandError,
    CommandRunner,
    SnapshotSource,
    SourceError,
)
from app_mission_control.modules.common.ports.outbound import (
    Clock,
)
from app_mission_control.modules.snapshots.ports.models import (
    GithubData,
    GithubIssue,
    GithubMilestone,
    GithubPull,
    GithubRepo,
    SnapshotError,
)

GH_API = ("gh", "api", "--hostname", "github.com")
"""Every command starts so: github.com whatever the host's default is (D12 allows no other)."""
REST_GET = (*GH_API, "--method", "GET")
MESSAGE_LIMIT = 300
MAX_PAGES = 100
"""The most pages read of one list: at 100 items a page, more than any list here should hold. A
list that goes on after them is an error, so answers that never end cannot hold a cycle for ever."""
SECONDS_PER_HOUR = 3600
"""GitHub counts its rate limit by the hour."""
RESET_SLACK_S = 300
"""How much later than an hour from now a reset is still believed (clocks differ): a cycle's
cost is never kept past now, plus the hour, plus this."""
REPO_NAME = re.compile(r"[\w.-]{1,100}/[\w.-]{1,100}")
"""What a repo's ``owner/name`` looks like: a name that is not so is not repeated in an error."""

KEPT = "the cycle is skipped and the app keeps its last snapshot"
"""How every reason for a skipped cycle ends: the same words in the log, a run and a dry run."""

type Variables = Mapping[str, str | int]


class GhQueryError(SourceError):
    """One ``gh`` query gave no usable answer: it failed, or what it printed is not the data."""


@dataclasses.dataclass
class _Cycle:
    """What one collection cycle has spent and could not read."""

    floor: int
    remaining: int
    spent: int = 0
    queries: int = 0
    halted: str | None = None
    errors: list[SnapshotError] = dataclasses.field(default_factory=list)

    def error(self, target: str, message: str) -> None:
        """Record what could not be read: the snapshot is then partial."""
        self.errors.append(SnapshotError(target=target, message=message))

    def charge(self, cost: int, remaining: int) -> None:
        """Count what a query cost; at the floor, no further query is sent this cycle.

        ``remaining`` is kept as the lowest any answer of the cycle gave, not the last one's.
        Measured against the live API, one sign-in's answers can come from more than one
        counter, a hundred points and more apart and with resets of their own, in no order: the
        last answer's number can be higher than the one before it. The lowest is the one the
        floor is held against, and the one the cycle reports.
        """
        self.spent += cost
        self.remaining = min(self.remaining, remaining)
        if remaining < self.floor:
            self.halt(f"{remaining} points are left, below the floor of {self.floor}")

    def halt(self, reason: str) -> None:
        """Stop the cycle at the rate limit: no further query is sent, and nothing of it is."""
        if self.halted is None:
            self.halted = f"rate limit: {reason}"


@dataclasses.dataclass
class _Read:
    """What a cycle has read so far; ``detailed`` counts the repos read in detail to their end."""

    repos: list[GithubRepo] = dataclasses.field(default_factory=list)
    milestones: list[GithubMilestone] = dataclasses.field(default_factory=list)
    issues: dict[str, GithubIssue] = dataclasses.field(default_factory=dict)
    pulls: dict[str, GithubPull] = dataclasses.field(default_factory=dict)
    detailed: int = 0
    every_repo: bool = False
    """Every repo was read to its end, so what was left to read is the sub-issues of epics."""


@dataclasses.dataclass(frozen=True)
class _Expected:
    """What a cycle is expected to cost under the watch: what the last completed one did."""

    cost: int
    reset: int
    """When the points it was spent from come back, as the look before that cycle said, and no
    later than an hour and ``RESET_SLACK_S`` after that look: GitHub's window is an hour, so a
    later time is not one to hold a cost to. From then on the cost says nothing about whether
    a cycle fits, and it is forgotten."""


@dataclasses.dataclass(frozen=True)
class _Ask:
    """One list to read: whose it is (the target of its errors), its name, and its query."""

    target: str
    what: str
    query: str
    variables: Variables


class GithubSource:
    """Implements ``SnapshotSource`` for ``github`` over the command runner."""

    name: Literal["github"] = "github"

    def __init__(self, *, clock: Clock, runner: CommandRunner) -> None:
        self._clock = clock
        self._runner = runner
        self._expected: _Expected | None = None
        """What the last cycle this source ran to its end cost: under the watch, the cost the
        next one is expected to have. None until a cycle has ended without being stopped, and
        again once the limit has reset since that cycle (``_current``)."""

    async def collect(self, config: CollectorConfig) -> Collection | Skipped:
        """One cycle: counts first, then the detail of each active repo, one after another.

        Returns:
            What was gathered, partial when ``errors`` is not empty; ``Skipped``, to send
            nothing, when the cycle cannot fit the rate limit (D14): the points left are below
            the floor before it starts, the cost of the last cycle completed since the limit
            last reset would take them below it, or an answer inside the cycle shows them
            below it.

        Raises:
            SourceError: Nothing is configured to scan, ``gh`` cannot be run or is not signed in,
                or no repo at all could be listed.
        """
        settings = config.github
        if not settings.owners and not settings.repos:
            msg = "nothing to scan: set owners or repos in the config's [github] section"
            raise SourceError(msg)
        budget = await self._budget()
        cycle = _Cycle(floor=settings.rate_limit_floor, remaining=budget.remaining)
        started = self._clock.now()
        self._expected = _current(self._expected, budget, started)
        unfit = _unfit(budget, settings.rate_limit_floor, self._expected)
        if unfit is not None:
            return self._skipped(cycle, budget, unfit)
        since = (started - timedelta(days=WINDOW_DAYS)).replace(microsecond=0)

        listed = await self._listed(cycle, settings)
        if cycle.halted is None and not listed and cycle.errors:
            raise SourceError("; ".join(f"{e.target}: {e.message}" for e in cycle.errors))
        read = await self._detailed(cycle, listed, since)
        if cycle.halted is not None:
            # Stopped at the rate limit, wherever it was: nothing of this cycle is sent (D14).
            # A snapshot replaces the last one whole (D2), so what was read would stand in
            # for everything that was not.
            active = sum(1 for node in listed.values() if node.active(since))
            if read.every_repo:
                progress = (
                    f"after all {active} repos had been read in detail, "
                    "while the sub-issues of open epics were being read"
                )
            elif read.detailed:
                progress = f"after {read.detailed} of {active} repos had been read in detail"
            else:
                progress = "before any repo had been read in detail"
            return self._skipped(cycle, budget, f"{cycle.halted}, {progress}", read.detailed)

        duration_s = max(0, round((self._clock.now() - started).total_seconds()))
        usage = _usage(cycle, budget, settings, duration_s)
        horizon = int(started.timestamp()) + SECONDS_PER_HOUR + RESET_SLACK_S
        self._expected = _Expected(cost=cycle.spent, reset=min(budget.reset, horizon))
        structlog.get_logger(__name__).info(
            "github_collected",
            source=self.name,
            repos=len(read.repos),
            repos_detailed=read.detailed,
            issues=len(read.issues),
            pulls=len(read.pulls),
            queries=cycle.queries,
            rate_limit_cost=cycle.spent,
            rate_limit_remaining=cycle.remaining,
            rate_limit_per_hour=usage.rate_limit_per_hour,
            errors=len(cycle.errors),
        )
        data = GithubData(
            repos=read.repos,
            milestones=read.milestones,
            issues=sorted(read.issues.values(), key=lambda issue: _order(issue.ref)),
            pulls=sorted(read.pulls.values(), key=lambda pull: _order(pull.ref)),
        )
        return Collection(
            data=data, complete=not cycle.errors, errors=tuple(cycle.errors), usage=usage
        )

    def _skipped(
        self,
        cycle: _Cycle,
        budget: RestRateLimit.Resources.Budget,
        why: str,
        detailed: int = 0,
    ) -> Skipped:
        """The cycle sends nothing: said in the log and handed back in the same fixed words."""
        reason = f"{why}; {KEPT}"
        structlog.get_logger(__name__).warning(
            "github_cycle_skipped",
            source=self.name,
            reason=reason,
            rate_limit_remaining=cycle.remaining,
            rate_limit_floor=cycle.floor,
            last_cycle_cost=None if self._expected is None else self._expected.cost,
            queries=cycle.queries,
            rate_limit_cost=cycle.spent,
            repos_detailed=detailed,
        )
        usage = Usage(
            queries=cycle.queries,
            rate_limit_cost=cycle.spent,
            rate_limit_remaining=cycle.remaining,
            rate_limit_limit=budget.limit,
            rate_limit_per_hour=0,  # a skipped cycle is not what the watch repeats
        )
        return Skipped(reason=reason, usage=usage)

    # --- D14, step by step

    async def _detailed(
        self, cycle: _Cycle, listed: Mapping[str, RepoNode], since: datetime
    ) -> _Read:
        """Every listed repo, and the detail of each active one, until the cycle is stopped.

        Once the cycle is halted nothing more is asked or built: none of it will be sent.
        """
        read = _Read()
        for repo in sorted(listed):
            if cycle.halted is not None:
                return read
            node = listed[repo]
            active = node.active(since)
            branch = await self._default_branch(cycle, node, look_up=active)
            if branch is None:
                continue  # an empty repo with nothing in it, or one whose look-up failed (told)
            try:
                read.repos.append(to_repo(node, branch))
            except ValidationError as error:
                cycle.error(repo, f"repo: {_problems(error)}")
                continue
            if not active:
                continue
            if node.milestones.total_count:
                read.milestones += await self._milestones(cycle, repo)
            read.issues.update({i.ref: i for i in await self._issues(cycle, node, since)})
            read.pulls.update({p.ref: p for p in await self._pulls(cycle, node, since)})
            if cycle.halted is None:
                read.detailed += 1
        if cycle.halted is None:
            read.every_repo = True
            await self._descendants(cycle, read.issues)
        return read

    async def _budget(self) -> RestRateLimit.Resources.Budget:
        """The GraphQL points left and allowed, from ``GET /rate_limit`` (which spends none).

        Raises:
            SourceError: ``gh`` cannot be run, is not signed in, or answered something else.
        """
        try:
            result = await self._run([*REST_GET, "rate_limit"])
        except GhQueryError as error:
            msg = f"gh cannot be run: {error}"
            raise SourceError(msg) from error
        if result.returncode != 0:
            msg = f"gh api rate_limit failed: {failure(result)}"
            raise SourceError(msg)
        try:
            return RestRateLimit.model_validate_json(result.stdout).resources.graphql
        except ValidationError as error:
            msg = f"gh api rate_limit answered something else: {_problems(error)}"
            raise SourceError(msg) from error

    async def _listed(self, cycle: _Cycle, settings: GithubConfig) -> dict[str, RepoNode]:
        """Every repo to consider, by ``owner/name``, with its counts (the cheap first pass)."""
        listed: dict[str, RepoNode] = {}
        for owner in settings.owners:
            ask = _Ask(owner, "repos", queries.OWNER_REPOS, {"owner": owner})
            for raw in await self._pages(cycle, ask, _owner_repos):
                # One by one: a repo that is not what was asked for is left out alone.
                try:
                    node = RepoNode.model_validate(raw)
                except ValidationError as error:
                    cycle.error(owner, f"repo {_repo_name(raw)}: {_problems(error)}")
                    continue
                listed[node.name_with_owner] = node
        known = {repo.lower() for repo in listed}
        for repo in settings.repos:
            if repo.lower() in known:
                continue
            try:
                data = await self._graphql(cycle, queries.REPO_COUNTS, _repo_variables(repo))
            except GhQueryError as error:
                cycle.error(repo, f"repo: {error}")
                continue
            if data.repo is None:
                cycle.error(repo, "repo: not found")
                continue
            listed[data.repo.name_with_owner] = data.repo
            known.add(data.repo.name_with_owner.lower())
        return listed

    async def _default_branch(self, cycle: _Cycle, node: RepoNode, *, look_up: bool) -> str | None:
        """The repo's default branch; None leaves the repo out.

        GraphQL names no default branch for an empty repo. One with open items or activity is
        asked for over REST, which does; an idle one is left out, as there is nothing to show.
        """
        if node.default_branch_ref is not None:
            return node.default_branch_ref.name
        if not look_up:
            return None
        repo = node.name_with_owner
        try:
            result = await self._run([*REST_GET, f"repos/{repo}"])
        except GhQueryError as error:
            cycle.error(repo, f"default branch: {error}")
            return None
        if result.returncode != 0:
            cycle.error(repo, f"default branch: {failure(result)}")
            return None
        try:
            return RestRepo.model_validate_json(result.stdout).default_branch
        except ValidationError as error:
            cycle.error(repo, f"default branch: {_problems(error)}")
            return None

    async def _milestones(self, cycle: _Cycle, repo: str) -> list[GithubMilestone]:
        ask = _Ask(repo, "milestones", queries.MILESTONES, _repo_variables(repo))
        nodes = await self._pages(cycle, ask, _milestones)
        built: list[GithubMilestone] = []
        for node in nodes:
            try:
                built.append(to_milestone(repo, node))
            except ValidationError as error:
                cycle.error(repo, f"milestone {node.number}: {_problems(error)}")
        return built

    async def _issues(self, cycle: _Cycle, node: RepoNode, since: datetime) -> list[GithubIssue]:
        """Every open issue of the repo, and those closed inside the window.

        The listing already says whether there is anything to ask for: no open issue, or no issue
        touched inside the window (closing one touches it), and that query is not sent.
        """
        repo = node.name_with_owner
        variables = _repo_variables(repo)
        opened: list[IssueNode] = []
        closed: list[IssueNode] = []
        if node.open_issues.total_count:
            ask = _Ask(repo, "open issues", queries.OPEN_ISSUES, variables)
            opened = await self._pages(cycle, ask, _issues)
        if node.latest_issue.since(since):
            window = {**variables, "since": since.strftime("%Y-%m-%dT%H:%M:%SZ")}
            ask = _Ask(repo, "closed issues", queries.CLOSED_ISSUES, window)
            closed = await self._pages(cycle, ask, _issues)
        recent = [
            issue for issue in closed if issue.closed_at is not None and issue.closed_at >= since
        ]
        return await self._built_issues(cycle, repo, [*opened, *recent])

    async def _pulls(self, cycle: _Cycle, node: RepoNode, since: datetime) -> list[GithubPull]:
        """Every open PR of the repo, and those merged or closed inside the window.

        As for issues, a query the listing shows to be empty is not sent.
        """
        repo = node.name_with_owner
        variables = _repo_variables(repo)
        opened: list[PullNode] = []
        ended: list[PullNode] = []
        if node.open_pulls.total_count:
            ask = _Ask(repo, "open PRs", queries.OPEN_PULLS, variables)
            opened = await self._pages(cycle, ask, _pulls)
        if node.latest_pull.since(since):
            ended = await self._pages(
                cycle,
                _Ask(repo, "merged and closed PRs", queries.RECENT_PULLS, variables),
                _pulls,
                # Latest update first: nothing after the first one updated before the window
                # can have been merged or closed inside it.
                go_on=lambda pull: pull.updated_at >= since,
            )
        recent = [pull for pull in ended if pull.ended_at is not None and pull.ended_at >= since]
        built: list[GithubPull] = []
        for pull in [*opened, *recent]:
            try:
                built.append(to_pull(await self._whole_pull(cycle, repo, pull)))
            except ValidationError as error:
                cycle.error(repo, f"PR #{pull.number}: {_problems(error)}")
        return built

    async def _descendants(self, cycle: _Cycle, issues: dict[str, GithubIssue]) -> None:
        """Add the descendants of every open epic that the repo scans did not bring (D5).

        An epic is an open issue with sub-issues and no parent; its tree is walked from the top.
        A node's children are asked for only when fewer of them are in the snapshot than GitHub
        counts: those missing are the ones closed before the window, or in a repo not scanned.
        """
        queue = sorted(
            (
                ref
                for ref, issue in issues.items()
                if issue.state == "open" and issue.parent is None and issue.sub_issues_total
            ),
            key=_order,
        )
        # The walk ends: a node is queued only by its one parent, and an epic has none.
        while queue:
            ref = queue.pop(0)
            held = sum(1 for issue in issues.values() if issue.parent == ref)
            if held < issues[ref].sub_issues_total:
                repo, _, number = ref.partition("#")
                ask = _Ask(
                    repo,
                    f"sub-issues of #{number}",
                    queries.SUB_ISSUES,
                    {**_repo_variables(repo), "number": int(number)},
                )
                nodes = await self._pages(cycle, ask, _sub_issues)
                for child in await self._built_issues(cycle, repo, nodes):
                    issues.setdefault(child.ref, child)
            queue += sorted(
                (
                    child.ref
                    for child in issues.values()
                    if child.parent == ref and child.sub_issues_total
                ),
                key=_order,
            )

    # --- an item's nested lists

    async def _built_issues(
        self, cycle: _Cycle, target: str, nodes: Sequence[IssueNode]
    ) -> list[GithubIssue]:
        """The contract's issues, each with its nested lists whole; one it refuses is an error."""
        built: list[GithubIssue] = []
        for node in nodes:
            try:
                built.append(to_issue(await self._whole_issue(cycle, target, node)))
            except ValidationError as error:
                cycle.error(target, f"issue {node.ref}: {_problems(error)}")
        return built

    async def _whole_issue(self, cycle: _Cycle, target: str, node: IssueNode) -> IssueNode:
        """The issue with each nested list that came cut short read to its end."""
        if not node.cut_short:
            return node
        item = _Item(target, f"issue {node.ref}", node)
        return node.model_copy(
            update={
                "labels": await self._nested(
                    cycle, item, "labels", node.labels, queries.ISSUE_LABELS, _issue_labels
                ),
                "assignees": await self._nested(
                    cycle, item, "assignees", node.assignees, queries.ISSUE_ASSIGNEES, _assignees
                ),
                "blocked_by": await self._nested(
                    cycle, item, "blocked-by", node.blocked_by, queries.ISSUE_BLOCKED_BY, _blockers
                ),
            }
        )

    async def _whole_pull(self, cycle: _Cycle, target: str, node: PullNode) -> PullNode:
        """The PR with each nested list that came cut short read to its end.

        Its checks most of all: ``checks.state`` is only right over every check context, and a
        failing one may be the 101st.
        """
        if not node.cut_short:
            return node
        item = _Item(target, f"PR #{node.number}", node)
        update: dict[str, object] = {
            "closing_issues_references": await self._nested(
                cycle,
                item,
                "closing issues",
                node.closing_issues_references,
                queries.PULL_CLOSING_ISSUES,
                _closing_issues,
            )
        }
        rollup = node.status_check_rollup
        if rollup is not None and not rollup.refused:
            contexts = await self._nested(
                cycle,
                item,
                "checks",
                rollup.contexts,
                queries.PULL_CHECKS,
                _check_contexts,
            )
            update["status_check_rollup"] = CheckRollup(state=rollup.state, contexts=contexts)
        return node.model_copy(update=update)

    async def _nested[T](
        self,
        cycle: _Cycle,
        item: _Item,
        what: str,
        sent: Connection[T],
        query: str,
        pick: Callable[[QueryData], Connection[T] | None],
    ) -> Connection[T]:
        """One nested list of an item, whole: asked for on its own when ``sent`` is cut short.

        The list is read again from its start, so what is kept is one answer held against one
        count. When that fails the error is recorded, and the page that came with the item
        stays, still counted as longer than it is (``short``): the snapshot is partial, and
        checks read from such a page are never ``passing`` (``to_checks``).
        """
        if not sent.short:
            return sent
        node = item.node
        repo = node.repository.name_with_owner
        ask = _Ask(
            item.target,
            f"{item.name}: {what}",
            query,
            {**_repo_variables(repo), "number": node.number},
        )
        before = len(cycle.errors)
        found = await self._pages(cycle, ask, pick)
        if len(cycle.errors) != before:
            return sent
        return Connection[T](total_count=len(found), nodes=[*found])

    # --- gh

    async def _pages[T](
        self,
        cycle: _Cycle,
        ask: _Ask,
        pick: Callable[[QueryData], Connection[T] | None],
        *,
        go_on: Callable[[T], bool] | None = None,
    ) -> list[T]:
        """Every node of one list, page after page to its end.

        A page that fails, a list that is not there, a total that differs from GitHub's count,
        paging that does not advance (``_onward``) and a list that goes on after ``MAX_PAGES``
        pages each become an error against the list's target; what was read before it is still
        handed back. ``go_on`` ends an ordered list
        early, at the first node it refuses: a node GitHub would not show before that one (it
        arrives as null) is an error too, as no count is there to catch it.
        """
        target, what, variables = ask.target, ask.what, ask.variables
        found: list[T] = []
        received = 0
        withheld = 0
        asked: set[str] = set()
        after: str | None = None
        for _ in range(MAX_PAGES):
            try:
                data = await self._graphql(
                    cycle, ask.query, variables if after is None else {**variables, "after": after}
                )
            except GhQueryError as error:
                cycle.error(target, f"{what}: {error}")
                break
            connection = pick(data)
            if connection is None:
                cycle.error(target, f"{what}: not found")
                break
            taken, stopped = _taken(connection.nodes, go_on)
            received += len(connection.nodes)
            withheld += sum(1 for node in taken if node is None)
            found += [node for node in taken if node is not None]
            if stopped:
                problem = f"GitHub withheld {withheld} of the items listed" if withheld else None
                after = None
            else:
                problem, after = _onward(connection, received, len(found), asked)
            if problem is not None:
                cycle.error(target, f"{what}: {problem}")
            if after is None:
                break
        else:
            cycle.error(target, f"{what}: stopped after {MAX_PAGES} pages, with more to read")
        return found

    async def _graphql(self, cycle: _Cycle, query: str, variables: Variables) -> QueryData:
        """One GraphQL query through ``gh api graphql``; what it cost is counted.

        Raises:
            GhQueryError: The budget is at the floor, ``gh`` failed, or the answer carries
                ``errors`` or is not the data asked for. Its text never repeats ``gh``'s
                stderr or the message of a GraphQL error.
        """
        if cycle.halted is not None:
            raise GhQueryError(cycle.halted)
        argv = [*GH_API, "graphql", "-f", f"query={query}"]
        for key, value in variables.items():
            # -f sends a string as it is; -F is only for numbers (it would read "@x" as a file).
            argv += ["-F" if isinstance(value, int) else "-f", f"{key}={value}"]
        result = await self._run(argv)
        cycle.queries += 1
        try:
            response = GraphResponse.model_validate_json(result.stdout)
        except ValidationError as error:
            if result.returncode == 0:
                msg = f"an answer that is not the data asked for: {_problems(error)}"
                raise GhQueryError(msg) from error
            response = GraphResponse()
        data = response.data
        if data is not None and data.rate_limit is not None:
            cycle.charge(data.rate_limit.cost, data.rate_limit.remaining)
        if result.returncode == 0 and data is not None and not response.errors:
            return data
        if data is not None and response.errors and all(e.refuses_a_check for e in response.errors):
            # The rest of the answer is whole, and each PR still has the state of its checks
            # (``CheckRollup.refused``). `gh` exits 1 for any error, so its code says nothing.
            return data
        # Fixed words either way (github_gh.py): never GitHub's message, never gh's stderr.
        if response.errors:
            reason = graphql_failure(response.errors)
            limited = any(rate_limited(error) for error in response.errors)
        else:
            reason = failure(result)
            limited = reason == RATE_LIMITED
        if limited:
            cycle.halt("GitHub refused a query")
        raise GhQueryError(reason)

    async def _run(self, argv: Sequence[str]) -> CommandResult:
        """Run one ``gh`` command, once more when GitHub answers a server error (HTTP 5xx).

        One more try and no more: every command here only reads, so asking again is safe, and
        an error that lasts is told in the snapshot and tried again next cycle.

        Raises:
            GhQueryError: It could not be started, or did not finish in time.
        """
        try:
            result = await self._runner.run(argv)
            if server_error(result):
                result = await self._runner.run(argv)
        except CommandError as error:
            raise GhQueryError(str(error)) from error
        return result


@dataclasses.dataclass(frozen=True)
class _Item:
    """An issue or a PR whose nested lists are read: the target of its errors, and its name."""

    target: str
    name: str
    node: ItemNode


def _current(
    expected: _Expected | None, budget: RestRateLimit.Resources.Budget, now: datetime
) -> _Expected | None:
    """The cost to predict the next cycle from, or None when there is none to trust.

    A cost is forgotten once the limit has reset since the cycle that measured it: the look
    names a later reset than that cycle's look did, or the clock has passed that reset. What a
    cycle cost in an hour that is over does not show that one cannot fit now, and a cost that
    was true once (a first cycle that read every repo, a config since narrowed) would hold
    every later cycle back. So a prediction ends at the next reset at the latest.
    """
    if expected is None:
        return None
    if budget.reset > expected.reset or now.timestamp() >= expected.reset:
        return None
    return expected


def _unfit(
    budget: RestRateLimit.Resources.Budget, floor: int, expected: _Expected | None
) -> str | None:
    """Why a cycle cannot start on the points the look found, in fixed words; None when it can.

    Below the floor it cannot. Nor can it when the last cycle this process ran to its end cost
    more than the points above the floor: a cycle of that cost would be stopped part-way, its
    points spent for a snapshot that is not sent. That reason says what ends it: the points
    that are enough, or the reset, when the cost is forgotten (``_current``).

    With no such cycle (a single run, a dry run, the watch's first, the first after a reset)
    there is nothing to predict from, and the floor alone decides. So it does when that cycle
    cost more than the whole limit less the floor: it completed all the same (its points came
    from more than one counter, or from both sides of a reset), a cycle of that cost can never
    be predicted to fit, and holding to it would skip every cycle for ever. The cycle is run,
    and the floor stops it if it must.
    """
    remaining = budget.remaining
    if remaining < floor:
        return f"rate limit: {remaining} points are left, below the floor of {floor}"
    if expected is None or expected.cost > budget.limit - floor:
        return None
    if remaining - expected.cost < floor:
        # The time the cost is forgotten at the latest (``_current``): never later than the look
        # says, since a later reset in the look has already forgotten it.
        reset = datetime.fromtimestamp(expected.reset, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return (
            f"rate limit: {remaining} points are left and the last completed cycle cost "
            f"{expected.cost}, which would leave {remaining - expected.cost}, below the floor "
            f"of {floor}; a cycle is run again once {floor + expected.cost} points are left, "
            f"or once the limit has reset (by {reset}), whichever comes first"
        )
    return None


def _usage(
    cycle: _Cycle,
    budget: RestRateLimit.Resources.Budget,
    settings: GithubConfig,
    duration_s: int,
) -> Usage:
    """What the cycle spent, and what that comes to in an hour under the watch.

    The watch runs a cycle and then waits ``interval_s`` (``_watch_source`` in ``cli.py``), so
    one cycle starts every ``interval_s + duration_s`` seconds: the hour's spend is the cycle's
    cost times 3,600 over that period. A period the hour's budget cannot sustain (more than the
    limit less the floor) is said in the log, not acted on: this cycle is sent as it is, and
    a later one that cannot fit is skipped (``_unfit``). The interval is the reader's to raise.
    """
    period_s = settings.interval_s + duration_s
    usage = Usage(
        queries=cycle.queries,
        rate_limit_cost=cycle.spent,
        rate_limit_remaining=cycle.remaining,
        rate_limit_limit=budget.limit,
        rate_limit_per_hour=cycle.spent * SECONDS_PER_HOUR // period_s,
    )
    if usage.rate_limit_per_hour > budget.limit - settings.rate_limit_floor:
        structlog.get_logger(__name__).warning(
            "github_interval_over_budget",
            source="github",
            rate_limit_cost=cycle.spent,
            interval_s=settings.interval_s,
            duration_s=duration_s,
            rate_limit_per_hour=usage.rate_limit_per_hour,
            rate_limit_limit=budget.limit,
            rate_limit_floor=settings.rate_limit_floor,
        )
    return usage


def _taken[T](
    nodes: Sequence[T | None], go_on: Callable[[T], bool] | None
) -> tuple[Sequence[T | None], bool]:
    """The nodes of a page that count, and whether the list ends here.

    Without ``go_on`` that is all of them. With it, those up to the first one it refuses: what
    comes after that one in an ordered list is outside what was asked for.
    """
    if go_on is None:
        return nodes, False
    for position, node in enumerate(nodes):
        if node is not None and not go_on(node):
            return nodes[: position + 1], True
    return nodes, False


def _onward[T](
    connection: Connection[T], received: int, kept: int, asked: set[str]
) -> tuple[str | None, str | None]:
    """After a page: what is wrong with the list so far, if anything, and the next cursor.

    No cursor ends the list. It ends with a problem when GitHub counted another number of items
    than it sent, and when paging does not advance: more items than the count, a page with
    nothing in it, or a cursor that was already followed (``asked``, which this adds to).
    """
    total = connection.total_count
    if received > total:
        return f"GitHub counted {total}, sent more", None
    info = connection.page_info
    cursor = None if info is None or not info.has_next_page else info.end_cursor
    if cursor is None:
        return (None if kept == total else f"GitHub counted {total}, sent {kept}"), None
    if not connection.nodes:
        return "GitHub sent a page with nothing in it and said there is more", None
    if cursor in asked:
        return "GitHub sent the same cursor twice", None
    asked.add(cursor)
    return None, cursor


def _owner_repos(data: QueryData) -> Connection[dict[str, object]] | None:
    return None if data.repository_owner is None else data.repository_owner.repositories


def _repo_name(raw: Mapping[str, object]) -> str:
    """The name a repo node gives, when it is one; never some other text GitHub sent."""
    name = raw.get("nameWithOwner")
    return name if isinstance(name, str) and REPO_NAME.fullmatch(name) else "(unnamed)"


def _milestones(data: QueryData) -> Connection[MilestoneNode] | None:
    return None if data.repository is None else data.repository.milestones


def _issues(data: QueryData) -> Connection[IssueNode] | None:
    return None if data.repository is None else data.repository.issues


def _pulls(data: QueryData) -> Connection[PullNode] | None:
    return None if data.repository is None else data.repository.pull_requests


def _sub_issues(data: QueryData) -> Connection[IssueNode] | None:
    if data.repository is None or data.repository.issue is None:
        return None
    return data.repository.issue.sub_issues


def _issue_labels(data: QueryData) -> Connection[Named] | None:
    return (
        None
        if data.repository is None or data.repository.issue is None
        else (data.repository.issue.labels)
    )


def _assignees(data: QueryData) -> Connection[Login] | None:
    return (
        None
        if data.repository is None or data.repository.issue is None
        else (data.repository.issue.assignees)
    )


def _blockers(data: QueryData) -> Connection[ItemNode] | None:
    return (
        None
        if data.repository is None or data.repository.issue is None
        else (data.repository.issue.blocked_by)
    )


def _closing_issues(data: QueryData) -> Connection[ItemNode] | None:
    if data.repository is None or data.repository.pull_request is None:
        return None
    return data.repository.pull_request.closing_issues_references


def _check_contexts(data: QueryData) -> Connection[CheckContext] | None:
    if data.repository is None or data.repository.pull_request is None:
        return None
    rollup = data.repository.pull_request.status_check_rollup
    return None if rollup is None else rollup.contexts


def _repo_variables(repo: str) -> dict[str, str | int]:
    owner, _, name = repo.partition("/")
    return {"owner": owner, "name": name}


def _order(ref: str) -> tuple[str, int]:
    """Sort key of an item ref: by repo, then by number as a number."""
    repo, _, number = ref.partition("#")
    return repo, int(number)


def _problems(error: ValidationError) -> str:
    """What a model refused, by field, without the values it was given."""
    return "; ".join(
        f"{'.'.join(str(part) for part in problem['loc']) or 'value'}: {problem['msg']}"
        for problem in error.errors()
    )[:MESSAGE_LIMIT]


def build_source(*, clock: Clock, runner: CommandRunner) -> SnapshotSource:
    """The ``github`` source, as ``module.py`` builds it (``SourceBuilder``)."""
    return GithubSource(clock=clock, runner=runner)
