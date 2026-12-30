---
name: contract
purpose: Invented example documents of the snapshot contract and the read API, which the python and the web tests both read.
owner: project
committed: true
contents: [examples/ (one JSON per snapshot source and per read endpoint)]
---

# contract

The contract between the collector, the app and the web app is code: the pydantic models in
`python/src/app_mission_control/modules/snapshots/domain/models.py` (design section 4) and
`python/src/app_mission_control/modules/workstreams/domain/models.py` (design section 5). This
directory holds one example document per shape, so every stream builds against the same data.

Everything here is invented (design D9): no real repo, issue, session, account or host.

## examples/

| File                     | What it is                                             | Model                |
| ------------------------ | ------------------------------------------------------ | -------------------- |
| `snapshot-github.json`   | body of `PUT /api/snapshots/github`                    | `GithubSnapshot`     |
| `snapshot-sessions.json` | body of `PUT /api/snapshots/sessions`                  | `SessionsSnapshot`   |
| `snapshot-system.json`   | body of `PUT /api/snapshots/system`                    | `SystemSnapshot`     |
| `read-overview.json`     | A1, `GET /api/workstreams/overview`                    | `OverviewResponse`   |
| `read-workstream.json`   | A2, `GET /api/workstreams/items/acme/rocket/1`         | `WorkstreamResponse` |
| `read-sessions.json`     | A3, `GET /api/workstreams/sessions`                    | `SessionsResponse`   |
| `read-milestones.json`   | A4, `GET /api/workstreams/milestones`                  | `MilestonesResponse` |
| `read-pulls.json`        | A5, `GET /api/workstreams/pulls`                       | `PullsResponse`      |
| `read-system.json`       | A6, `GET /api/workstreams/system`                      | `SystemResponse`     |

The six `read-*` files are what the read API answers when the three `snapshot-*` files are the
stored snapshots and the time is `2026-01-01T12:01:00Z` (so the GitHub snapshot is 60 s old and the
sessions one 30 s and the system one 15 s), with each source's default stale limit (1800 s for
GitHub, 900 s for sessions, 300 s for system:
`stale_after_s` in every `freshness`). They were joined by hand from the design's
rules, and the tests hold them to the models and to each other
(`python/tests/test_contract_examples.py`). If an implementation of the design disagrees with an
example, the design text decides, and the example changes in a reviewed PR.

What the dataset shows: one workstream (`acme/rocket#1`) whose tree spans two repos, with a closed
child, a child with an open PR that is ready to merge, a blocked child and a ready one; an orphan
issue with a failing PR that comes from a fork (its `head_repo` is not its own repo); a session
attached by its branch, one by lineage, one explicitly and one unattached; a failed session; a
sessions snapshot that is partial; and two sessions the tool lists in its state `unknown`, which
are a count (`state_unknown`) and no rows (design D16).

The fork rule (design G5) is in it too: `acme/launchpad#10` is a merged PR from a fork's `main`
that closes an issue of the workstream, and the unattached session sits on `main` of
`acme/launchpad` itself. The branch name is the same and the repo is not, so the read examples
show the session unattached and the PR with no session.

## Reading an item in a test

A test reaches an item of an example by what names it, never by its place in a list, so that an
item added to an example moves no test off its own. For an example's JSON that is
`example_item(name, ref)` in `python/tests/conftest.py` (its `path` is for `changed` and for an
error's `loc`); a python test that holds an example as parsed models picks the item whose ref it
names from those. For the web tests it is `exampleItem(list, ref)` in
`web/src/modules/workstreams/test/fakeWorkstreamsApi.ts`. Both read a
name alike: an issue's, a PR's or an attention row's `ref`, a session's `session_id`, a card's
`id`, a milestone as its URL ends (`acme/rocket/milestone/1`), a repo's `repo`, an account's
`name`. How many items the two snapshots hold is said once, `GITHUB_COUNTS` and `SESSIONS_COUNTS`
in the same `conftest.py`.

Adding an item therefore changes: the examples it is in, those counts, a web test that counts
what a view shows, the collector's recorded answers when the item is GitHub's
(`python/tests/modules/collector/github_responses.json`, which builds `snapshot-github.json`),
and the screenshots when a page shows it (`make e2e` fails until `make screenshots` has
refreshed them: `local/PURPOSE.md`).

## Changing a shape

Change the model, then the examples, in one PR; say so in its description. `make check` fails while
an example does not validate. The web app's zod schemas (`web/src/modules/workstreams/domain/`) are
tested against the same files.
