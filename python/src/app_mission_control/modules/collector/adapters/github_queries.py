"""The GraphQL documents the ``github`` source sends through ``gh api graphql``.

Every document is a ``query``: the source reads and never writes (v1 is read-only). Each asks for
``rateLimit`` beside its data, so the source knows what a cycle cost and what is left (D14). The
field names were confirmed against the live API: an issue's ``parent``, ``subIssuesSummary`` and
``blockedBy``; a PR's ``closingIssuesReferences``, ``reviewDecision``, ``mergeStateStatus`` and
``statusCheckRollup``.

Page sizes keep one request far below GitHub's node limit: the widest, a page of PRs with their
checks, asks for at most 50 x (100 + 20) nodes.

An item's nested lists (labels, assignees, blocked-by, closing issues, check contexts) come with
the item, one page of each. That page holds them all for nearly every item; for the one whose
list is longer, the list alone is asked for again, by the item's number, and paged to its end
(the ``ISSUE_*`` and ``PULL_*`` documents). A cycle in which no list overflows sends none of them.
"""

_RATE_LIMIT = "rateLimit { cost remaining }"
_PAGE = "totalCount pageInfo { hasNextPage endCursor }"

_CHECK_CONTEXT = """__typename
        ... on CheckRun { name status conclusion }
        ... on StatusContext { context state }"""
_ITEM_REF = "number repository { nameWithOwner }"

_REPO_FIELDS = """
fragment RepoFields on Repository {
  nameWithOwner url isPrivate pushedAt
  defaultBranchRef { name }
  openIssues: issues(states: OPEN) { totalCount }
  openPulls: pullRequests(states: OPEN) { totalCount }
  milestones { totalCount }
  latestIssue: issues(first: 1, orderBy: {field: UPDATED_AT, direction: DESC}) {
    nodes { updatedAt }
  }
  latestPull: pullRequests(first: 1, orderBy: {field: UPDATED_AT, direction: DESC}) {
    nodes { updatedAt }
  }
}
"""

_ISSUE_FIELDS = """
fragment IssueFields on Issue {
  number title state stateReason url createdAt updatedAt closedAt
  repository { nameWithOwner }
  labels(first: 50) { totalCount nodes { name } }
  milestone { number }
  assignees(first: 20) { totalCount nodes { login } }
  parent { number repository { nameWithOwner } }
  subIssuesSummary { total completed }
  blockedBy(first: 20) { totalCount nodes { number repository { nameWithOwner } } }
}
"""

_PULL_FIELDS = f"""
fragment PullFields on PullRequest {{
  number title state isDraft url headRefName baseRefName createdAt updatedAt mergedAt closedAt
  repository {{ nameWithOwner }}
  headRepository {{ nameWithOwner }}
  author {{ login }}
  reviewDecision mergeStateStatus
  closingIssuesReferences(first: 20) {{ totalCount nodes {{ {_ITEM_REF} }} }}
  statusCheckRollup {{
    state
    contexts(first: 100) {{
      totalCount
      nodes {{
        {_CHECK_CONTEXT}
      }}
    }}
  }}
}}
"""

OWNER_REPOS = f"""
query OwnerRepos($owner: String!, $after: String) {{
  {_RATE_LIMIT}
  repositoryOwner(login: $owner) {{
    repositories(first: 25, after: $after, ownerAffiliations: OWNER,
                 orderBy: {{field: NAME, direction: ASC}}) {{
      {_PAGE}
      nodes {{ ...RepoFields }}
    }}
  }}
}}
{_REPO_FIELDS}"""
"""D14's first step: every repo of an owner, with its open counts and its latest activity.

25 repos a page: measured against the live API, a page of 100 with each repo's latest issue and PR
runs into GitHub's time limit (HTTP 502), and a page of 25 answers in about two seconds."""

REPO_COUNTS = f"""
query RepoCounts($owner: String!, $name: String!) {{
  {_RATE_LIMIT}
  repo: repository(owner: $owner, name: $name) {{ ...RepoFields }}
}}
{_REPO_FIELDS}"""
"""The same for one repo the config names."""

MILESTONES = f"""
query Milestones($owner: String!, $name: String!, $after: String) {{
  {_RATE_LIMIT}
  repository(owner: $owner, name: $name) {{
    milestones(first: 100, after: $after, orderBy: {{field: NUMBER, direction: ASC}}) {{
      {_PAGE}
      nodes {{
        number title state dueOn url
        openIssues: issues(states: OPEN) {{ totalCount }}
        closedIssues: issues(states: CLOSED) {{ totalCount }}
      }}
    }}
  }}
}}
"""

OPEN_ISSUES = f"""
query OpenIssues($owner: String!, $name: String!, $after: String) {{
  {_RATE_LIMIT}
  repository(owner: $owner, name: $name) {{
    issues(first: 100, after: $after, states: OPEN,
           orderBy: {{field: CREATED_AT, direction: ASC}}) {{
      {_PAGE}
      nodes {{ ...IssueFields }}
    }}
  }}
}}
{_ISSUE_FIELDS}"""

CLOSED_ISSUES = f"""
query ClosedIssues($owner: String!, $name: String!, $since: DateTime!, $after: String) {{
  {_RATE_LIMIT}
  repository(owner: $owner, name: $name) {{
    issues(first: 25, after: $after, states: CLOSED, filterBy: {{since: $since}},
           orderBy: {{field: CREATED_AT, direction: ASC}}) {{
      {_PAGE}
      nodes {{ ...IssueFields }}
    }}
  }}
}}
{_ISSUE_FIELDS}"""
"""Closed issues updated since the window opened: one closed inside it is among them."""

SUB_ISSUES = f"""
query SubIssues($owner: String!, $name: String!, $number: Int!, $after: String) {{
  {_RATE_LIMIT}
  repository(owner: $owner, name: $name) {{
    issue(number: $number) {{
      subIssues(first: 100, after: $after) {{
        {_PAGE}
        nodes {{ ...IssueFields }}
      }}
    }}
  }}
}}
{_ISSUE_FIELDS}"""
"""The direct children of one issue, in whatever repo they are (D5)."""

OPEN_PULLS = f"""
query OpenPulls($owner: String!, $name: String!, $after: String) {{
  {_RATE_LIMIT}
  repository(owner: $owner, name: $name) {{
    pullRequests(first: 50, after: $after, states: OPEN,
                 orderBy: {{field: CREATED_AT, direction: ASC}}) {{
      {_PAGE}
      nodes {{ ...PullFields }}
    }}
  }}
}}
{_PULL_FIELDS}"""

RECENT_PULLS = f"""
query RecentPulls($owner: String!, $name: String!, $after: String) {{
  {_RATE_LIMIT}
  repository(owner: $owner, name: $name) {{
    pullRequests(first: 25, after: $after, states: [MERGED, CLOSED],
                 orderBy: {{field: UPDATED_AT, direction: DESC}}) {{
      {_PAGE}
      nodes {{ ...PullFields }}
    }}
  }}
}}
{_PULL_FIELDS}"""
"""Merged and closed PRs, latest update first: the source stops at the first one last updated
before the window (GitHub has no ``since`` filter for PRs)."""


def _nested(name: str, item: str, selection: str) -> str:
    """The document that pages one nested list of one item, by the item's number."""
    return f"""
query {name}($owner: String!, $name: String!, $number: Int!, $after: String) {{
  {_RATE_LIMIT}
  repository(owner: $owner, name: $name) {{
    {item}(number: $number) {{
      {selection}
    }}
  }}
}}
"""


ISSUE_LABELS = _nested(
    "IssueLabels", "issue", f"labels(first: 100, after: $after) {{ {_PAGE} nodes {{ name }} }}"
)
ISSUE_ASSIGNEES = _nested(
    "IssueAssignees",
    "issue",
    f"assignees(first: 100, after: $after) {{ {_PAGE} nodes {{ login }} }}",
)
ISSUE_BLOCKED_BY = _nested(
    "IssueBlockedBy",
    "issue",
    f"blockedBy(first: 100, after: $after) {{ {_PAGE} nodes {{ {_ITEM_REF} }} }}",
)
PULL_CLOSING_ISSUES = _nested(
    "PullClosingIssues",
    "pullRequest",
    f"closingIssuesReferences(first: 100, after: $after) {{ {_PAGE} nodes {{ {_ITEM_REF} }} }}",
)
PULL_CHECKS = _nested(
    "PullChecks",
    "pullRequest",
    f"""statusCheckRollup {{
        state
        contexts(first: 100, after: $after) {{
          {_PAGE}
          nodes {{
            {_CHECK_CONTEXT}
          }}
        }}
      }}""",
)
"""The check contexts of a PR's head commit: a PR with more than 100 is rare, and its
``checks.state`` is only right once every one of them is read."""
