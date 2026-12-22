# Mission control v1: design and delivery plan

Status: accepted for v1. Scope: from an empty template-core repo to merged on `main` and running in
local Docker. A hosted deployment comes later and is out of scope here (section 9).

## 1. What it is for

One screen that answers, without opening GitHub or a terminal:

| ID  | Question                                              | Answered by                                   |
| --- | ----------------------------------------------------- | --------------------------------------------- |
| U1  | Which workstreams are in flight and how far along?    | Overview: one card per epic, with progress    |
| U2  | What needs me, or is stuck, right now?                | Attention list at the top of the overview     |
| U3  | Which agent sessions and teams are running, on what?  | Sessions and teams: lineage tree, state, age  |
| U4  | Where is each milestone?                              | Milestones: open and closed counts, due date  |
| U5  | Which PRs are open, green, red or waiting on review?  | Pull requests: checks, review, linked issue   |
| U6  | Is what I am looking at current?                      | Freshness banner per source, never hidden     |

It is read-only in v1: it never changes an issue, a PR or a session. It is read mostly on a phone,
so every view is designed mobile-first and works at 360 px wide.

## 2. Shape

```
   host (the Mac)                                  Docker (loopback only)
 ┌──────────────────────────────┐   PUT snapshot  ┌───────────────────────────────┐
 │ collector (CLI)              │ ───────────────▶│ app: FastAPI                  │
 │  github   via the `gh` CLI   │                 │  snapshots   ingest + store   │
 │  sessions via the `ccs` CLI  │                 │  workstreams join + REST + MCP│
 └──────────────────────────────┘                 │  web (built React app)        │
                                                  └──────────┬────────────────────┘
                                                             │ volume: last snapshots
```

- **The collector runs on the host**, where `gh` and `ccs` are already signed in. It builds one
  snapshot per source and sends it to the app.
- **The app holds no credentials.** It validates and stores the latest snapshot per source, joins
  them into workstreams, and serves the read API, the MCP tools and the web app.
- The same split serves a hosted deployment later: the app moves, the sessions collector stays on
  the Mac, and a server-side GitHub source can replace the host one behind the same contract.

## 3. Decisions

| ID  | Decision                                                                                   | Why                                                                                         |
| --- | ------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------- |
| D1  | Push model: host collector sends snapshots; the app never calls GitHub or reads the host   | No secret in the container; sessions exist only on the host anyway                          |
| D2  | A snapshot replaces the previous one for its source, whole                                 | Simple, idempotent, no merge logic; history is out of scope for v1                          |
| D3  | A snapshot says whether it is `complete` and lists `errors`; the app shows partial as such | A failed query and an empty result look the same; never show a short list as the truth     |
| D4  | No database stack in v1: the store is validated JSON files on a volume behind a port       | Two small documents; a `db` stack can replace the adapter when history is wanted            |
| D5  | A workstream is an open epic: an issue with sub-issues and no parent                       | Matches how work is already tracked; needs no new bookkeeping                               |
| D6  | Sessions attach to work by evidence only: branch → PR → issue → epic, then crew lineage, then explicit rules in config; otherwise they are listed as unattached | Guessing from names misleads; unattached is honest and visible |
| D7  | The app publishes on `127.0.0.1` only, with no CORS and JSON-only writes                   | Local v1 has no login; auth in front of it is a precondition of any hosted deployment       |
| D8  | No transcript text, prompts or replies are collected in v1: only metadata                  | Keeps the data low-sensitivity until there is auth                                          |
| D9  | The repo is public: fixtures, examples, screenshots and tests use invented data only       | Real repo, issue and session names never enter git; real data lives in the volume and `data/` |
| D10 | Which owners, repos and attach rules to collect is collector config on the host, outside git | Same reason as D9                                                                         |
| D11 | The web app polls the read API (default every 30 s) and shows data age                     | No websockets needed at a collection interval of minutes                                    |

## 4. Snapshot contract (schema 1)

`PUT /api/snapshots/{source}` with `source` one of `github`, `sessions`. The body is JSON:

```json
{
  "schema": 1,
  "source": "github",
  "collected_at": "2026-01-01T12:00:00Z",
  "collector": { "host": "example-mac", "version": "0.1.0" },
  "complete": true,
  "errors": [],
  "data": {}
}
```

The app rejects an unknown `schema`, a `source` that differs from the path, and a body that fails
validation (422, nothing stored). `GET /api/snapshots` lists each source with `collected_at`,
`received_at`, `complete`, `errors` and item counts. References are strings: a repo is
`owner/name`, an issue or PR is `owner/name#number`.

### 4.1 `github` data

```json
{
  "repos": [{ "repo": "o/r", "url": "…", "private": false, "default_branch": "main" }],
  "milestones": [{ "repo": "o/r", "number": 1, "title": "…", "state": "open", "due_on": null,
                   "open_issues": 3, "closed_issues": 1, "url": "…" }],
  "issues": [{ "ref": "o/r#12", "title": "…", "state": "open", "state_reason": null, "url": "…",
               "labels": ["kind:build"], "milestone": 1, "assignees": [], "parent": "o/r#3",
               "sub_issues_total": 0, "sub_issues_completed": 0, "blocked_by": ["o/r#11"],
               "created_at": "…", "updated_at": "…", "closed_at": null }],
  "pulls": [{ "ref": "o/r#15", "title": "…", "state": "open", "draft": false, "url": "…",
              "head_ref": "feat/x", "base_ref": "main", "author": "…", "closes": ["o/r#12"],
              "review_decision": "approved", "checks": { "state": "passing", "failing": [] },
              "mergeable": true, "created_at": "…", "updated_at": "…", "merged_at": null }]
}
```

`state` for a PR is `open`, `merged` or `closed`. `checks.state` is `passing`, `failing`, `pending`
or `none`. `review_decision` is `approved`, `changes_requested`, `review_required` or null. Issues:
every open issue, and closed ones that are a child of an open epic or closed in the last 14 days.
PRs: every open one, and those merged or closed in the last 14 days.

### 4.2 `sessions` data

```json
{
  "accounts": [{ "name": "a1" }],
  "sessions": [{ "session_id": "uuid", "name": "…", "account": "a1", "kind": "background",
                 "state": "busy", "backend": "bg", "repo": "o/r", "repo_dir": "r", "branch": "feat/x",
                 "worktree": true, "parent_session_id": null, "remote_control": true,
                 "pending_approvals": 0, "started_at": "…", "last_agent_at": "…",
                 "last_user_at": null }]
}
```

`state` is `busy`, `idle`, `stopped`, `failed` or `dead`. `repo` is the GitHub repo of the session's
working directory when it has one, else null. `parent_session_id` carries crew lineage. Live
sessions are always sent; ended ones only when they ended in the last 7 days.

## 5. Read API (module `workstreams`)

All under `/api/workstreams`, all `GET`, all returning a `freshness` object beside the payload:
`{ "github": { "collected_at": "…", "age_s": 42, "complete": true, "errors": [] }, "sessions": {…} }`
with a source that has never reported shown as `null`.

| ID  | Path             | Returns                                                                                     |
| --- | ---------------- | ------------------------------------------------------------------------------------------- |
| A1  | `/overview`      | `counts`, `attention[]`, `workstreams[]` (summary cards), `unattached` (counts per repo)    |
| A2  | `/items/{id}`    | One workstream: the epic, its issue tree (nested children), PRs, sessions, milestones       |
| A3  | `/sessions`      | Teams: a forest of sessions by lineage, each with state, account, repo, branch and its workstream id |
| A4  | `/milestones`    | Milestones per repo with open and closed counts, due date and the workstreams they touch    |
| A5  | `/pulls`         | PRs with checks, review, linked issues, workstream id and the session on the branch, if any |

A workstream `id` is the epic's ref, URL-encoded in paths. A summary card carries: `id`, `title`,
`url`, `repo`, `progress` (`total`, `completed` over the whole tree), `open_pulls`, `failing_pulls`,
`sessions` (`busy`, `idle`, `ended`), `blocked` (count of open children with an open blocker),
`last_activity_at` and `attention` (count).

An `attention` item is `{ "rule": "…", "severity": "act" | "watch", "title": "…", "ref": "…",
"url": "…", "workstream": "…" | null }`. Rules in v1:

| ID  | Rule                  | Fires when                                                              | Severity |
| --- | --------------------- | ----------------------------------------------------------------------- | -------- |
| R1  | `stale-source`        | A source is older than its limit (default 15 min) or has never reported | act      |
| R2  | `partial-source`      | The last snapshot of a source is not `complete`                         | watch    |
| R3  | `pr-failing`          | An open, non-draft PR has failing checks                                | act      |
| R4  | `pr-ready`            | An open PR is approved (or needs no review), green and mergeable        | act      |
| R5  | `approval-pending`    | A session has pending approvals                                         | act      |
| R6  | `session-failed`      | A session failed or died in the last 24 h                               | watch    |
| R7  | `issue-ready`         | An open child issue has no open blocker, no open PR and no live session | watch    |
| R8  | `issue-orphan`        | An open issue is neither an epic nor a child of one                     | watch    |

The same queries are MCP tools (`workstreams_overview`, `workstreams_get`, `workstreams_sessions`,
`workstreams_milestones`, `workstreams_pulls`) so an agent can ask what a person sees.

## 6. Web

One React app (template web stack), one web module `workstreams`, hex as the template lays out:
zod schemas for section 5, a port, an HTTP adapter and a fake for tests.

| ID  | View              | Content                                                                                       |
| --- | ----------------- | --------------------------------------------------------------------------------------------- |
| V1  | Overview          | Freshness banner; attention list; workstream cards (progress bar, PR and session chips)       |
| V2  | Workstream        | Epic header; issue tree with state, blockers, linked PR and session; PRs; sessions            |
| V3  | Sessions & teams  | Lineage tree, filter by state and account, age since last activity                            |
| V4  | Milestones        | Per repo, progress bars, due dates                                                            |
| V5  | Pull requests     | Grouped by state of checks and review                                                         |

Every row links out to GitHub. Empty, loading, partial and stale states are designed, not left to
defaults. No write actions.

## 7. Running locally

- `make local-up` builds the production image (the API serving the built web app) and starts it with
  a named volume, published on loopback at a stable, configurable port. `make local-down` stops it;
  the volume and so the last snapshots survive.
- `make collect` runs the collector once on the host; `make collect-watch` repeats it on an
  interval. Scheduling it permanently is a Mac configuration change and is tracked separately.
- The collector reads its config (owners or repos to scan, the app's URL, attach rules) from a file
  on the host outside git; the repo ships an invented example.

## 8. Delivery plan

Each stream is one issue, one branch and worktree, one PR, one implementer and one independent
reviewer. A PR merges on green required checks and a review with no open P0 or P1.

| ID  | Stream                                             | Depends on | Runs                  |
| --- | -------------------------------------------------- | ---------- | --------------------- |
| S1  | Snapshot contract, store and ingest API            | this doc   | first, alone          |
| S2  | GitHub collector                                   | S1         | wave 2, in parallel   |
| S3  | Sessions collector                                 | S1         | wave 2, in parallel   |
| S4  | Workstreams read model, REST and MCP               | S1         | wave 2, in parallel   |
| S5  | Web app, built against section 5 with a fake       | this doc   | wave 2, in parallel   |
| S6  | Local Docker run, end-to-end proof, examples removed | S2–S5    | wave 3                |
| S7  | Keep the collector running on the Mac (scheduled)  | S6         | after v1, other repo  |

Wave 2 streams touch different modules, so they do not conflict; S5 depends on section 5, not on
S4's code, and S6 is where the two meet. v1 is done when, from a clean checkout of `main`,
`make local-up` then `make collect` shows real workstreams, sessions, milestones and PRs in a
browser, and the same on a phone-sized viewport.

## 9. Later, not v1

Hosted deployment with authentication in front; history and trends (a `db` stack); write actions
(merge, nudge or stop a session); notifications; more sources (CI runs, project boards, other
agents' sessions); server-side GitHub source using an app installation.
