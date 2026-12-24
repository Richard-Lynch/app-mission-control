---
# Validated frontmatter (a flat YAML subset). Never edit `depends_on` by hand: `make deps-sync`
# writes it from the code's imports, so a new dependency shows up as a reviewed diff here.
name: workstreams
summary: "Workstreams, sessions, milestones and pull requests joined from the latest snapshots."
owner: project
status: active
depends_on: [snapshots]
interfaces: [rest, mcp, cli]
scaffold: python/feature@v2.1.0
---

# Workstreams

Workstreams, sessions, milestones and pull requests joined from the latest snapshots: the read API
of design section 5, as REST routes (`/api/workstreams/...`), MCP tools (`workstreams_*`) and
commands (`<app> workstreams ...`).

| ID  | Route                            | MCP tool                 | Response             |
| --- | -------------------------------- | ------------------------ | -------------------- |
| A1  | `/overview`                      | `workstreams_overview`   | `OverviewResponse`   |
| A2  | `/items/{owner}/{repo}/{number}` | `workstreams_get`        | `WorkstreamResponse` |
| A3  | `/sessions`                      | `workstreams_sessions`   | `SessionsResponse`   |
| A4  | `/milestones`                    | `workstreams_milestones` | `MilestonesResponse` |
| A5  | `/pulls`                         | `workstreams_pulls`      | `PullsResponse`      |

## The order of evidence (D6)

A session is attached to a workstream by the first of these that holds, and its `attach_reason`
says which (`domain/sessions.py`):

| Order | `attach_reason` | The evidence                                                                         |
| ----- | --------------- | ------------------------------------------------------------------------------------ |
| 1     | `explicit`      | The host's attach rules set `attached_to`, and it names an issue in a workstream     |
| 2     | `branch`        | It is on the head branch, in the head repo, of a PR that belongs to a workstream (G5) |
| 3     | `branch-ref`    | Its branch names an issue or PR of its own repo that is in a workstream (G12)        |
| 4     | `name-ref`      | Its name does (G12)                                                                  |
| 5     | `lineage`       | Its nearest ancestor attached by one of 1 to 4                                       |

With none of them the session is in no workstream. Its `repo`, when set, is then all that is
known: the views show it against that repo with the workstream unknown, and nothing attaches it
by guess. All of it is worked out from the two stored snapshots as they are: no evidence needs a
field the collector does not already send.

## The contract and the join

`domain/models.py` is the read API's contract: every shape of section 5. One invented example per
endpoint is in `contract/examples/`, and `tests/test_contract_examples.py` holds them to the models
and to the snapshot examples they were joined from.

Every query reads the latest snapshot of each source and the time, and answers one view of the
same join (`domain/join.py`, pure: data in, read model out). For the `snapshot-*` examples at the
time `contract/PURPOSE.md` names, each query answers its `read-*` example exactly.

- A source that never reported joins as empty; `freshness` says so with null, and rule R1 fires.
  A stale or partial source is joined as it is and flagged the same way. Nothing is dropped.
- What is not a workstream is a 404 that carries `freshness` beside `detail` (G11), the same
  document as a tool error's text over MCP, and exit 1 with both on stderr on the command line:
  with GitHub missing, stale or partial, "not a workstream" is only "not one the app holds".
- A stored snapshot that cannot be read (or that holds another source's snapshot) is a 503, a tool
  error over MCP and exit 1 on the command line: never empty data.

Where the design leaves a case open, this is what the join does:

| Case                                                                      | What the join does                                                              |
| ------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| Has sub-issues (D5)                                                       | `sub_issues_total` above 0, or an issue in the snapshot names it as its parent  |
| An epic whose children the snapshot lacks                                 | Still a workstream; progress counts what the snapshot has, and `missing` is the sub-issues GitHub counts that it lacks (G10), so 0 of 0 is flagged |
| `attached_to` names an issue inside a workstream's tree                   | Attached to that workstream, reason `explicit`                                  |
| `attached_to` names nothing in a workstream (or GitHub never reported)    | No evidence: the next kinds are tried in D6's order, then it is unattached      |
| A session's branch or name holds a number (G12)                           | Evidence only in a form a convention writes as a reference (a branch that starts with it, `#12`, the repo's name then the number), only in the session's own repo, and only when `repo#n` is an issue or a PR in a workstream. A bare number is none |
| The numbers in a branch, or in a name, name two workstreams               | No evidence: nothing is picked, and the next kind is tried                      |
| A session known only to be in a repo (its default branch, say)            | In no workstream, `attach_reason` null, also where the repo has one workstream: it keeps its `repo`, the views say "in this repo, workstream unknown", and a live one is counted in its repo's `unattached` row |
| An issue's milestone is not in the snapshot                               | The node's `milestone` is null (there is no title to show)                      |
| Two attention items with the same severity, title and ref                 | In the rules' order, R1 to R8                                                   |
| Sessions whose parents form a cycle                                       | The earliest is listed as a root, so every session appears exactly once         |
| A cycle of issue parents, or a parent not in the snapshot                 | Those issues are in no workstream (R8 for the open ones); the walk ends         |
| An item listed twice in a snapshot                                        | Joined once                                                                     |
| Sessions the tool lists in its state `unknown` (D16)                      | A3 answers the snapshot's count as `state_unknown`, beside `teams`; they are in no other count, card or rule. Null with no sessions snapshot, or one stored before the count existed: not known, never 0 |
| A same-repo PR whose head is the repo's default branch (G5)               | Every session on that branch in that repo that is not attached explicitly attaches to its workstream: the rule knows no default branch, and an explicit attachment still comes first (D6) |
| A ref whose number has thousands of digits                                | Ordered as a number by its digits, never parsed as an `int`                     |

### How deep a response nests

A snapshot does not bound how deep parents chain; a response does. An issue tree nests at most
**100 levels** below its epic, and a team at most 100 below its root (`MAX_DEPTH` in
`domain/order.py`): a serialiser refuses a document nested past a few hundred levels, and the
endpoint would fail. An issue or session that would sit deeper is answered as a child of its last
nested ancestor (the one at level 99), after that ancestor's own children and nearest first, with no
children of its own. Nothing is dropped: it is still counted in progress, ready, blocked and the
session counts, and a session still names its real `parent_session_id`.

## Shape

- `domain/`: `models.py`, the contract, which builds on the snapshot contract through the
  `snapshots` module's `ports/models.py`; and the join: `issues.py` (which issues are workstreams,
  and their trees), `sessions.py` (attaching by evidence, the forest by lineage), `attention.py`
  (rules R1 to R8), `order.py` (the ordering keys of G4), `join.py` (the read model from all four).
- `ports/`: `inbound.py`, the five queries. No driven port of its own: it reads the latest
  snapshots through the `snapshots` module's inbound port, and the time through `common`'s clock.
- `application/`: `service.py`, which reads, joins and answers one view.
- `adapters/`: `rest.py`, `mcp.py`, `cli.py`, one function per query, sharing its name.
- `module.py`: wires the service over the snapshots service `registry.py` hands it; `settings.py`
  reads `APP_MISSION_CONTROL_WORKSTREAMS_STALE_AFTER_S` (default 900) and, for the GitHub source,
  which the collector repeats every 900 s, `..._GITHUB_STALE_AFTER_S` (default 1800: twice that
  interval, a pair `python/tests/test_stale_limits.py` holds; design section 7 has the worked
  example). Each source's limit is answered in `freshness` as `stale_after_s`.

## Rules

`make lint` enforces them: domain < ports < application < adapters inside the module; no framework
in `domain` or `application`; other modules only through their `ports` and only as declared in
`depends_on`; `common` freely.
