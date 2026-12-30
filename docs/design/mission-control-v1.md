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
| U7  | What is this Mac busy with, and which session?        | System: CPU, memory, swap, load, disk, by session (D21) |

It is read-only in v1: it never changes an issue, a PR or a session. It is read mostly on a phone,
so every view is designed mobile-first and works at 360 px wide: the end-to-end test lays every
view out in a browser at that width and fails if anything reaches outside the screen (section 7).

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
  snapshot per source and sends it to the app. The GitHub source can run in the local run
  instead, as a service of its own beside the app with a read-only token per owner (D20); the
  app is the same either way. This Mac's resources are the one source that never runs on the
  host's side: a service of the local run measures the Mac over SSH (D21).
- **The app holds no credentials.** It validates and stores the latest snapshot per source, joins
  them into workstreams, and serves the read API, the MCP tools and the web app.
- **How the collector runs on the host.** It is part of the Python package (a module with CLI
  commands) and runs on the host through `uv run` from `python/`: `uv` is already a host requirement
  of every template-core repo, and it gives the collector the same validated models the app uses.
  `make collect` and `make collect-watch` are host targets (`HOST_TARGETS` in `project.mk`). They
  give `uv` an environment of its own outside the checkout, so the devcontainer's is never touched.
  Nothing else is installed on the host. The collector finds the app at the URL in its config
  file, and when the file names none, at the local run's address, which `make collect` hands it
  from the one definition of that port (`LOCAL_PORT` in `project.mk`, D13).
- The same split serves a hosted deployment later: the app moves, the sessions collector stays on
  the Mac, and a server-side GitHub source can replace the host one behind the same contract.

## 3. Decisions

| ID  | Decision                                                                                   | Why                                                                                         |
| --- | ------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------- |
| D1  | Push model: host collector sends snapshots; the app never calls GitHub or reads the host   | No secret in the container; sessions exist only on the host anyway                          |
| D2  | A snapshot replaces the previous one for its source, whole, including when the new one is partial: the old data is not kept or merged, and the view is flagged partial until a complete one arrives | Simple, idempotent, no merge logic; mixing ages would hide what is current. History is out of scope for v1 |
| D3  | A snapshot says whether it is `complete` and lists `errors`; the app shows partial as such. A source that cannot be read at all sends nothing (the last snapshot stays and goes stale); a partly read one sends a partial snapshot | A failed query and an empty result look the same; never show a short list as the truth     |
| D4  | No database stack in v1: the store is validated JSON files on a volume behind a port       | Two small documents; a `db` stack can replace the adapter when history is wanted            |
| D5  | A workstream is an open issue with sub-issues and no parent. Its tree is every descendant, in any repo; a child with children of its own is a sub-tree, never a second workstream. `sub_issues_*` in a snapshot count direct children; the app computes whole-tree progress | Matches how work is already tracked; needs no new bookkeeping |
| D6  | Sessions attach to work by evidence only, first match wins, strongest first: (1) `explicit`: an `attached_to` set by the collector from the host's attach rules; (2) `branch`: branch → PR → issue → epic, the session being on the head branch of a PR that belongs to a workstream (G5); (3) `branch-ref`: its branch names an issue or PR of its own repo that is in a workstream (G12); (4) `name-ref`: its name does (G12); (5) `lineage`: the nearest ancestor attached by one of those four. Every attached session carries which of the five attached it (`attach_reason`), and the views say it in words. A session with none of them is in no workstream. When its repo is known it is shown against that repo as "in this repo, workstream unknown", per repo in the sessions view and in the overview's table; it is never attached on that alone, also where the repo has a single workstream. The app works all of this out from what the two snapshots already hold: nothing new is collected or sent for it | Guessing from names misleads; unattached is honest and visible. The rules stay on the host (D10); only their result travels. The order is from what a person decided (a rule), through what GitHub records (a PR's head branch and the issues it closes), to what a convention writes down (a number in a branch, then in a name, which is only a label), and last what is inherited. Measured on a whole personal owner (https://github.com/Richard-Lynch/app-mission-control/issues/48): of 174 sessions none sat on the head branch of a PR in the snapshot, 9 were on a branch other than their repo's default, 62 were in a repo at all, and 112 ran in scratch or job directories that are no checkout. So most real sessions carry only weak evidence, and the honest gain is to say which repo a session is in and that its workstream is not known, not to attach more by a rule that guesses |
| D7  | The app publishes on `127.0.0.1` only. Every request (REST, MCP over HTTP, static) is refused (403) unless its `Host` is in an allowlist from settings and it carries no `Origin` outside that allowlist (an `Origin` is exactly `scheme://host[:port]`, lower-case `http` or `https`: one with a path, a query, a fragment, a user, a space or a tab is refused, never tidied up and matched); no CORS headers are ever sent; writes, and any request of any method that carries a body, require `Content-Type: application/json` (415 otherwise) and a body within the size cap (413); a repeated `Host`, `Origin` or `Content-Length`, or a `Content-Length` that is not ASCII digits, is refused (400). An allowlist entry is a host with or without a port, and without one it allows any port: the default is `127.0.0.1` and `localhost` on any port, because Docker assigns the dev servers' host ports, and the local run (D13) pins its own (`127.0.0.1:<port>`, `localhost:<port>`) | Local v1 has no login. The Host check is what stops a web page that rebinds its DNS name to loopback from reading the data or forging snapshots; auth in front is a precondition of any hosted deployment |
| D8  | No transcript text, prompts or replies are collected in v1: only metadata                  | Keeps the data low-sensitivity until there is auth                                          |
| D9  | The repo is public: fixtures, examples, screenshots and tests use invented data only       | Real repo, issue and session names never enter git; real data lives in the volume and `data/` |
| D10 | Which owners, repos and attach rules to collect is collector config on the host, outside git | Same reason as D9                                                                         |
| D11 | The web app polls the read API (default every 30 s) and shows data age                     | No websockets needed at a collection interval of minutes                                    |
| D12 | Every `url` in a snapshot must be an `https://github.com/` URL or the snapshot is rejected | The web app renders them as links                                                           |
| D13 | The local run is its own Compose project with a stable, configurable loopback port; the template's "never hardcode a host port" rule is about the devcontainer's dev servers and still holds there | The collector and a bookmark need one address |
| D14 | The GitHub collector lists repos with their open counts first, then details only repos with open items or activity inside the 14-day window, sequentially; it records the remaining rate limit and skips a cycle that cannot fit it, sending nothing, so the app keeps its last snapshot, which ages and is flagged stale (R1). A cycle cannot fit when (a) the look before it (`GET rate_limit`, free) shows fewer points left than the floor of 1,000; (b) under the watch, the points left less the cost of the last cycle that process ran to its end would be below the floor. That cost is held only until the limit next resets: it is forgotten once the look names a later reset than the look before the measured cycle did, or the clock passes that reset; a reset is kept no later than an hour and five minutes after the look, GitHub's window being an hour, and a `reset` that is no time (negative, or past the year 3000) fails the source like any other wrong answer of `rate_limit`. With no such cost (a single run, a dry run, the watch's first cycle, the first after a reset) there is nothing to predict from and (a) alone decides; so it does when the cost is more than the limit less the floor, which no points left could fit: the cycle is run and (c) stops it if it must. Every skip under (b) says the points and the time that end it; (c) an answer inside the cycle shows the points below the floor, or GitHub refuses a query for the rate limit: the cycle stops there and nothing of it is sent, whether no repo had been read in detail yet, some had, or all had and the sub-issues of open epics were being read (the reason says which). A skipped cycle is reported as `skipped`, never as failed, with its reason in fixed words and numbers: the same words in the host's log (`github_cycle_skipped`), in a run's report and in a dry run's, which says what would be skipped. The floor itself and what is collected are unchanged | The token's budget is shared with every agent's `gh`; an owner-wide nested query exceeds GitHub's node limit. Skipping, and not a partial snapshot, when the budget runs out part-way (the owner's decision of 2026-12-24, https://github.com/Richard-Lynch/app-mission-control/issues/47): a snapshot replaces the last one whole (D2), so the repos a stopped cycle did read would stand in for all it did not, and a complete snapshot some minutes old says more than a fresh one that is mostly missing; the reader is told by the stale marking, which is about time and is true, where `partial` would name dozens of repos as unread every cycle until the limit resets. What it hides: the newer state of the repos that were read, and, for a config whose cycle can never fit the hour's points, everything, since each cycle of it is stopped at the floor and none is sent (the skip is logged each time with its numbers, and `github_interval_over_budget` warns of such a config after any cycle that does end). The prediction (b) is what keeps a cycle from spending points on a snapshot that would not be sent. It must also have a way out, or one high cost would hold back every later cycle: a cost above the limit less the floor (a cycle whose points came from two counters, or from both sides of a reset) would skip with every point left, for ever, and a cost that was true once (a first cycle that read more than later ones do) would skip while other use of the sign-in kept the points under it. So a prediction is made only from a cost a window can hold, and only until the next reset: at most an hour, said in every skip. Errors that are not the rate limit's (a failed query, a count that differs) still make a partial snapshot that is sent (D3) |
| D15 | The GitHub collector reads an item's nested lists (labels, assignees, blocked-by, closing issues, check contexts) one page each with the item, and asks again, for that list of that item alone, only when it is longer than the page; it reads the list again from its start. A failed `gh` command is named in fixed words, never by its stderr, and one that fails on an HTTP 5xx is run once more, at once. A GraphQL error is named by its type, in fixed words, never by its message; a type not known to the collector is repeated only when it matches `[A-Z_]{1,40}`. A list is read for at most 100 pages, and one that goes on is an entry in `errors`. A PR whose check contexts could not be read whole is sent as `failing` when a failure is among those read and as `pending` otherwise, never as `passing` or `none`. When GitHub refuses the list and gives only the state of all the checks (a private repo, read with a personal token), that state is sent, the failing checks are not named, and the snapshot is not partial for it | A PR with more than 100 checks would otherwise make every cycle partial, or show a wrong `checks.state`; a normal cycle, where nothing overflows, costs no more points. Reading from the start keeps one list against one count. stderr can hold a host path, and GitHub writes a GraphQL error's message (it can name a repo outside the scan), and the app stores and shows `errors`. An answer stream that never ends must not hold a cycle for ever. `pending` rather than a fifth state for checks read in part: the contract and every view keep their four states, nothing reads `pending` as ready to merge, and the snapshot is already partial with an entry that names the PR; leaving the PR out would take its sessions and its closed issues' link with it |
| D16 | A session the sessions tool lists in its state `unknown` is not sent as a session and does not make the snapshot partial: the collector sets it aside and sends how many there are (`state_unknown`, section 4.2; when there are any it logs the count on the host too). The read API answers that number beside the sessions (A3) and the sessions view shows it above its list, under the tally, as a count and never as rows; it is in no other count, card or attention rule. Every such row is counted, whatever else it holds and however old it is: the 7-day window of section 4.2 is for ended sessions, and nothing says this one ended. With more of them than the contract counts (1,000,000, section 4.2) the collector sends nothing and the source fails, in fixed words: a smaller number would be a guess. A row that cannot be read for any other reason (a new state or kind, a bad timestamp, an account that is not a plain short name) is still left out and still makes the snapshot partial | `unknown` is a session that may be live but whose status word the tool does not recognise. It is not a failed read, and it can last for as long as the session exists: a snapshot that is partial for days hides the partial ones that matter (R2). The contract's states are never guessed (D6), and a sixth state would be neither live nor ended, which every count and rule in section 5 assumes a session is. A session that may be live must not vanish without a word either, so it is counted where the reader looks for sessions; the owner chose a count over rows of their own (https://github.com/Richard-Lynch/app-mission-control/issues/31): nothing but their number is sent, so there is nothing a row could truthfully show. The count is required at ingest and tolerated in the store, as a PR's `head_repo` is (section 4): a collector that leaves it out has stopped counting and is told (422), while a snapshot stored before the count existed is still read, and its count is answered as null, not known, never as 0 |
| D17 | What the sessions tool and git print is held to a shape before it is sent, and again at ingest (section 4.2): a session's id, its crew parent and an account are plain short names (a letter or digit, then up to 63 letters, digits, `_`, `.` or `-`), a session's name is one line of at most 80 characters with no path separator or control character, and a branch is at most 255 characters, none of them a space, a control character or one of `~ ^ : ? * [ \`, and does not start with `/`. A row whose id, parent or account is anything else is unreadable: left out, counted in `errors`, and the snapshot is partial. A name that is anything else is not sent, and its session is, unnamed; a branch that is anything else is sent as null. Neither makes the snapshot partial, and the collector counts each in its own log on the host (`session_names_not_sent`, `session_branches_not_sent`). The host's attach rules still see the name the tool gives | The app stores and shows these, and a tool's output can hold a host path or a line of a prompt (D8). The shapes are what the tools emit: ccs 0.40.0 gives every session a UUID (36 characters) as its id and its parent, its accounts are short names, and the names it lists are short labels of letters, digits, `-` and `.`; git refuses a space, an ASCII control character and `~ ^ : ? * [ \` in a branch. The 255-character cap, and refusing the other control characters and line separators (U+0080 to U+009F, U+2028, U+2029), are the contract's own and not git's: a branch git accepts can be longer or hold one of those, and it is then sent as null and counted. So an id or a name with dots and dashes, and a branch with slashes too, that the collector sends today is still accepted. Without its id or its lineage a session cannot be placed, so the row is unreadable, as for an account; a name is only a label, and the session is still shown by its id, so losing the name must not hide the session or keep the snapshot partial for as long as the session lives (D16). A stored sessions snapshot that holds a value outside these shapes is unreadable (section 4) until the next one replaces it, a minute later at the default interval |
| D18 | The store tells a write in progress from one that never finished by a lock, never by a file's age: a write holds an advisory lock (`flock`) on the snapshots directory, shared, from before it makes its temporary file until it has renamed it, and a start removes temporary files only while it holds that lock alone. A start that finds the lock held, or cannot take it, removes nothing; a write that cannot take it fails | The kernel releases the lock when its holder ends, however it ends, so no clock is read: the container's clock and the file system's can disagree by any amount, where an age rule would remove a write in progress whose file looked old. The lock is on the directory, so it adds no file. A write on a file system with no `flock` fails loudly rather than run unprotected |
| D19 | The GitHub collector has a stated budget, measured and not assumed (section 7 has the table): a cycle over a whole personal owner costs about 390 of the 5,000 points an hour and takes 262 s. The watch waits `interval_s` after a cycle ends, so a cycle starts every `interval_s` plus its own duration, and the hour's spend is `cost * 3600 / (interval_s + duration)`: about 1,200 points at the default 900 s. A wider config is tried with `collector run --dry-run`, which collects as a real run does, sends nothing and prints numbers and the snapshot's own errors, with no item's text. Inside a cycle the points left are the lowest number any answer gave, never the last one's. A cycle whose hourly spend, worked out so, is more than GitHub's limit less the floor is logged as a warning and still sent: what the collector does when the budget is spent is D14's (a cycle that cannot fit is skipped and nothing is sent). The look before a cycle sees one counter only: when another is below the floor the cycle starts, the first answer from the lower counter stops it, and it is skipped like any cycle stopped at the floor (D14, c): nothing is sent, the source is not reported as failed, and the last whole snapshot stays, each cycle until that counter resets. The app is not told that a cycle was skipped or why: the collector says it in its log and its report, and the dashboard shows the source ageing and then stale; telling the app would be a new message in the contract, which is the owner's to decide | Nothing was known about cost at the size the owner's real work has; a default that suits two repos must be shown to suit two hundred. A dry run that spends real points is the only honest measure, and it must not need the user's config or a running app. One sign-in's answers were seen to come from two counters, over a hundred points apart and each with its own reset, in no order: holding the floor to the last one would let a cycle run on a number another answer already contradicted. A warning and not a refusal for the hourly figure: the collector cannot know what else will spend the hour's points, and the floor already protects them. The one projection it does act on is D14's (b), the last completed cycle's cost against the points left now, which is a measurement of this config on this host and not an estimate of an hour; it is trusted for the hour it was measured in and no longer, and not at all when it is more than the limit less the floor (D14). The gap between the counters was closed on the owner's decision (https://github.com/Richard-Lynch/app-mission-control/issues/47): before it, such a cycle failed the source or replaced the last whole snapshot with a near-empty partial one |
| D20 | The GitHub source can run in the local run itself, as a `collector` service beside the app (https://github.com/Richard-Lynch/app-mission-control/issues/49); the host's `make collect` is unchanged and stays for anyone who prefers it, and for sessions, which exist only on the host. **The image and the code** are the app's own: the service runs `collector run --watch --source github` from the image the `app` service builds (one image for `app`, `collector` and `egress`, never pulled), so the source, its queries and its budget rules (D14, D15, D19) are one code path in both places. **GitHub access is the API called directly** (`adapters/github_api.py`), not a `gh` in the image: the source still asks for everything as a `gh api` command through its command runner, and in the service a runner answers those three commands over HTTPS (`POST /graphql`, `GET /rate_limit`, `GET /repos/<owner>/<name>`) and refuses any other; on the host the runner is the one that starts the host's `gh`, as before. **The credential** is one fine-grained, read-only personal token per owner the collector reads (a fine-grained token reaches one owner), made by hand and kept in the password manager (the owner's decision of 2026-12-24); it moves to short-lived tokens from the organisation's own App in https://github.com/Richard-Lynch/app-mission-control/issues/52, with no change in the container. Each request carries the token of the owner it asks about: the `owner` variable of a query, the owner in a REST path; the look before a cycle asks with every token and holds the floor against the fewest points any of them has left. **How a token gets there**: the tokens are the variables of one 1Password Environment (the owner's direction on https://github.com/Richard-Lynch/app-mission-control/issues/49), and the host's own config (`[github.tokens]`, D10) names that Environment, by id or by a name that must be exactly one Environment's, and each owner's variable in it. `make collector-tokens` on the host runs one writer process inside `op run --environment <id>` (`op` 2.41.0 or later), so each token is an environment variable of that process alone, and the writer puts it 0600 into a directory outside the repo (`${XDG_STATE_HOME:-~/.local/state}/app-mission-control/github-tokens`), one file per owner named in lower case, each replaced by a rename. Nothing `op` or the writer prints is shown but the writer's own lines, which name owners and never a token. The directory is the command's own: it lists the files it wrote there, removes only those (an owner the config no longer names), and refuses a directory that holds anything else or that is the config's. The service mounts that directory, and the config file's directory, read-only; it reads a token's file again at the start of every cycle and after any HTTP 401. A token is in that directory, in the collector's memory and in the `Authorization` header, and nowhere else: not the image, the Compose file, an environment variable of any container, a log, an error or a snapshot. The service refuses to start with an API address that is not `https` (a switch that only the tests set allows their invented GitHub). **Failures are fixed words**: an owner with no file, a file that holds no token, and a token GitHub refuses (HTTP 401: expired, revoked or not a token) and an answer the client cannot read each make that owner's part an entry in `errors` and the snapshot partial (D3), while the other owners are still collected; with no token GitHub accepts the source fails and nothing is sent. When each token expires is logged once a cycle from GitHub's own header (`github_token_expires`), and a refusal is logged as `github_token_refused`. **Without a token directory** `make local-up` starts the app alone and says the collector is off. **The app stays as it was**: no credential, no mount but its volume, one loopback port. The service reaches it over the Compose network (`http://app:8000`) and names the app's one origin as its `Host`, so the request guard's allowlist (D7) gains no entry. **Egress**: the collector is on a Compose network that is `internal` (no route off the machine) with the app and an `egress` service, a proxy from the same image that answers `CONNECT api.github.com:443` and refuses every other target and method; it carries the TLS between the collector and GitHub and can read none of it. The proxy asks no one who they are: anything on either of its networks (the app's container, and the end-to-end test's browser, as well as the collector) can open a tunnel through it, to that one target alone; it holds at most 32 connections at once, each counted until it is really closed (a close the other side holds up is cut short after 5 s), and closes a tunnel that carries nothing for two minutes. **The budget with two users' tokens**: the look before a cycle answers the lowest counter any token has, while the last cycle's cost that D14's prediction sets against it is the sum over every owner; tokens of one user share one counter and the two agree, but with tokens of two different users the prediction compares a summed cost with the lower of two counters and may skip a cycle that would have fit. The floor itself is still never crossed. How long a cycle takes in the container is not measured yet: D19's figure was taken with `gh` on the host, and the service opens a new client and TLS handshake for each request. | A container holding a read-only token collects with no host process and no schedule on the Mac, which was the owner's choice over a LaunchAgent. The API directly and not `gh`: the image gains no binary to pin and patch, `gh` would want the token in its environment or a file of its own where the client keeps it in one header, and choosing a token per owner means reading each command anyway; the cost is a second client for three requests, held to the first by running the source's whole recorded cycle through both (`test_github_api.py`). A directory and not a single mounted file, because a file replaced by a rename is a new file, which a file mount never sees; and files, not environment variables, because those are fixed at start and show in `docker inspect`. Partial, and not failed, when one owner's token is bad: that is what any owner that cannot be listed already is (D3), and the dashboard names the owner and the reason. **What the egress limit does and does not enforce.** Enforced by Docker, not by the collector's good behaviour: the collector's container is on an `internal` network alone, with the app, the proxy and Docker's resolver, and the proxy opens a tunnel only to the name `api.github.com` on port 443. What the end-to-end test proves of that is that the collector cannot connect to a container's address on the project's other network; whether the host's own address on the internal network's bridge can be reached from it differs by Docker version and platform and is not checked. Not enforced: the proxy matches the name it is asked for and connects to whatever that name resolves to, so it trusts the machine's DNS; Docker's embedded resolver still answers the collector's lookups of outside names, so a name lookup is a channel out that this does not close; the `egress` container itself can reach anything (it holds no credential); and the limit is this Compose project's, not a firewall rule on the host. The client adds what a network cannot: it follows no redirect, reads no proxy from the environment, sends a `POST` to `/graphql` alone, and checks GitHub's certificate against the CA bundle the package is locked to (`certifi`: the production image has no CA store of its own, which a run against the real GitHub with an invented token showed, and which the test's invented GitHub, speaking plain HTTP, could not; a unit test now runs the real client through the real proxy to a TLS server of its own, and only a certificate the bundle trusts is talked to). The end-to-end test starts the service against an invented GitHub and checks the mounts, networks, variables and refusals on the running containers (section 7); it connects to nothing outside the machine |
| D21 | This Mac's resources are a third, **optional** source, `system`, collected by a service of the local run over SSH. A container on Docker Desktop sees only Docker's Linux VM, whatever is mounted, so something has to run on the Mac: the service sends a probe over SSH's stdin on every run, and **no script and no process stays there**. What does stay is one line in `authorized_keys`: `restrict` and a forced command that runs what arrives only if its sha256 is that of the probe the line was made for, so the key can run that probe and nothing else, and changing the probe means replacing the line (`make system-authorized-key` prints it). The key and the pinned host key are mounted into that one service, and its only way to the Mac is an egress proxy of its own that opens `host.docker.internal:22` alone, on a network neither the app nor the GitHub collector is on. It sends numbers, times and session ids: never a command line, a process's name, a path, a user or a session's name. A session's share is its process tree's, each process counted once for its nearest session. Never reported is no alarm (R1); once reported, it goes stale like the others |

## 4. Snapshot contract (schema 1)

`PUT /api/snapshots/{source}` with `source` one of `github`, `sessions`, `system`. The body is JSON:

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
validation (422, nothing stored), a content type that is not JSON (415) and a body over 20 MB (413).
A 422 says what is wrong and where, and carries no text taken from the request: `{ "detail":
[{ "type", "loc", "msg" }], "error_count" }` with the first 20 errors and no value from the
request. Each `msg` is the validator's own only for the kinds of error whose message cannot quote
what was sent (a missing field, a wrong type, a pattern, a length, a list of allowed values, the
app's own rules); every other is fixed words, among them the one for a `source` that is not a
source, whose usual message repeats the tag sent. Each step of a `loc` is a list index or a name
from the app's own API document (a field, a parameter, a source); a field that is not in the
contract is named by where it is, with `(not in the contract)` in place of the name its sender
gave it. Messages and steps are also cut to a fixed length.
A stored snapshot is answered with `{ "source", "received_at", "counts" }`. Every field is required
and an unknown field is a validation failure, so nothing outside this contract is ever stored (D8).
Timestamps are RFC 3339 in UTC to the second (`2026-01-01T12:00:00Z`); the collector converts
whatever its tools emit. Each entry in `errors` is `{ "target": "…", "message": "…" }`: what failed
(the repo or the account) and why. References are strings: a repo is `owner/name`, an issue or PR
is `owner/name#number`.

`GET /api/snapshots` answers `{ "sources": [...] }`, one entry per source in the order above, each
`{ "source", "state", "detail", "collected_at", "received_at", "collector", "complete", "errors",
"counts" }`. `state` is `reported`, `absent` (the source never reported) or `unreadable` (what the
store holds is corrupt or of another schema; `detail` says what, and it is never shown as absent).
`counts` is the number of items per list of `data` (so not a sessions snapshot's `state_unknown`,
which is no list); unless `reported` it is empty, `errors` is empty and the other fields are null.

The models are `python/src/app_mission_control/modules/snapshots/domain/models.py`; an invented
example of each source's snapshot is in `contract/examples/`.

Ingest also holds two limits (422 with the limit in fixed words, nothing stored), so the read side
never has to survive what no real source sends: the number in a ref (an issue's `ref`, `parent` and
`blocked_by`, a PR's `ref` and `closes`, a session's `attached_to`) has 10 digits at most, and an
issue or a session has at most 100 ancestors in its snapshot, following `parent` or
`parent_session_id`; a chain that loops is refused the same way, and a parent outside the snapshot
ends a chain. These are ingest's (`domain/limits.py`), not the models': a file already in the store
is still read, and the read model keeps its own defences for it (section 5 nests a tree 100 deep at
most). The same holds for a PR's `head_repo` key (section 4.1): ingest refuses a snapshot in which a
PR leaves it out (422, `a pull has no head_repo: send it, null when GitHub names none`), and the
store still reads one written before the field existed. And for a sessions snapshot's
`state_unknown` (section 4.2, D16): ingest refuses one that leaves it out or sends null (422,
`sessions has no state_unknown: send how many sessions the tool lists in a state it does not
know, 0 when none`), and the store still reads one written before the count existed, as null.
So a collector older than the count is refused until it is updated, and its source goes stale
meanwhile (R1); the collector is the same checkout's `make collect` as the app.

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
              "head_ref": "feat/x", "head_repo": "o/r", "base_ref": "main", "author": "…",
              "closes": ["o/r#12"],
              "review_decision": "approved", "checks": { "state": "passing", "failing": [] },
              "merge_state": "clean", "created_at": "…", "updated_at": "…", "merged_at": null }]
}
```

`state` for an issue or a milestone is `open` or `closed`; an issue's `state_reason` is `completed`,
`not_planned`, `duplicate`, `reopened` or null, and its `milestone` is a milestone number in its own
repo or null. `state` for a PR is `open`, `merged` or `closed`. `checks.state` is `passing`, `failing`, `pending`
or `none`: it is `failing` only when a check ended in failure, timed out or failed to start (a
cancelled or skipped check alone is not a failure), and `failing` names those checks. It is
`pending` while a check has not finished, and also when the collector could not read every check
of the PR and saw no failure among those it read (D15): the snapshot is then partial.
`review_decision` is `approved`, `changes_requested`, `review_required` or null. `merge_state` is
GitHub's merge state, lower-cased: `clean`, `blocked`, `behind`, `dirty`, `unstable`, `has_hooks`,
`draft` or `unknown`; it is what says a PR can merge now, whatever the review rules are.
`blocked_by` lists refs; a blocker outside the snapshot counts as open. A PR's `author` is a login
and never empty: when GitHub reports no author (the account was deleted), the collector sends the
placeholder `ghost`, the name GitHub itself shows for it. A PR's `head_repo` is the repo its head
branch is in: the PR's own repo, or a fork (`someone/r`). It is null when GitHub names none (the
fork was deleted), and a PR with a null `head_repo` takes no session by its branch (G5). The key
itself must be sent: a PUT in which a PR has none is refused, because a collector that leaves it
out has stopped asking GitHub for it, and every PR would lose its sessions without a word. For
the same reason the collector's model of GitHub's answer has no default for it: an answer without
`headRepository` is not the data asked for, and that query fails (`errors`, a partial snapshot).
Only a snapshot stored before the field existed has no key; the store still reads it, as null. The models hold a snapshot to what one
field says of another, and reject it otherwise: `closed_at` is set exactly when an issue is `closed`,
`merged_at` exactly when a PR is `merged`, and `checks.failing` is non-empty exactly when
`checks.state` is `failing`. A value that is absent is null, never an empty string: a label, an
assignee, a check's name, and in section 4.2 a session's `name`, `branch` and `parent_session_id`,
are non-empty when given. Issues:
every open issue, and closed ones that are a descendant of an open workstream's epic or closed in the last 14 days.
PRs: every open one, and those merged or closed in the last 14 days.

### 4.2 `sessions` data

```json
{
  "accounts": [{ "name": "a1" }],
  "sessions": [{ "session_id": "uuid", "name": "…", "account": "a1", "kind": "background",
                 "state": "busy", "backend": "bg", "repo": "o/r", "repo_dir": "r", "branch": "feat/x",
                 "worktree": true, "parent_session_id": null, "attached_to": null,
                 "remote_control": "ok", "pending_approvals": 0, "waiting": false,
                 "started_at": "…", "last_agent_at": "…", "last_user_at": null, "ended_at": null }],
  "state_unknown": 0
}
```

`state_unknown` is how many sessions the tool lists in its state `unknown` (D16): always sent,
and none of them is in `sessions`. It and a session's `pending_approvals` are counts about
sessions, held to one shape in the models, so at ingest and when a stored snapshot is read: a JSON
integer from 0 to 1,000,000. A boolean, a string (`"2"`) or a number with a fraction part (`2.0`)
is refused, never read as a count, and so is a larger number. The bound is far above what a host
holds and far below where a reader's integers stop being exact, so nothing is stored that a
reader of the answer then refuses whole.

| Field               | Values and rules                                                                                   |
| ------------------- | -------------------------------------------------------------------------------------------------- |
| `state`             | `busy`, `idle`, `stopped`, `failed`, `dead`. Live means `busy` or `idle`. A session the tool lists in its state `unknown` is not in `sessions`: it is counted in `state_unknown` (D16) |
| `session_id`        | a plain short name, as `account` (the tool's are UUIDs). A row whose id is anything else is unreadable (D17) |
| `account`           | a plain short name: a letter or digit, then up to 63 letters, digits, `_`, `.` or `-`. So is an account's `name` in `accounts`. Ingest refuses any other, and the collector treats a row whose account is anything else (a path, a sentence, a token) as unreadable and sends neither the row nor the name; a host with one unnamed account sends `default` |
| `kind`              | `background`, `interactive`, `transcript`, `record`; all are sent                                  |
| `backend`           | `bg`, `tmux`, `ext` or null                                                                        |
| `name`              | one line of 1 to 80 characters with no `/`, `\`, control character or line break; null for an unnamed session, and for one whose name is anything else (a path, a long line): the collector does not send such a name (D17) |
| `repo`, `branch`    | from git in the session's working directory; null when it is gone, not a checkout, has no GitHub remote, or the head is detached. `branch` is 1 to 255 characters with no space, control character or line break, none of `~ ^ : ? * [ \`, and no leading `/`; what git prints that is anything else is sent as null (D17). `repo_dir` is the directory's name, never a path: a value with a path separator, a control character or a line break (a trailing newline included), or `.` or `..`, is rejected |
| `parent_session_id` | crew lineage; null for a root. A plain short name, as `session_id`; a row whose parent is anything else is unreadable (D17) |
| `attached_to`       | an epic ref set by the host's attach rules (D6), else null                                         |
| `remote_control`    | `ok`, `down` or `none`                                                                             |
| `pending_approvals` | open crew approvals for the session, a JSON integer from 0 to 1,000,000 (as `state_unknown`, above); null when they cannot be read |
| `waiting`           | true when the session is blocked on a permission prompt or a question                              |
| `last_agent_at`, `last_user_at` | when the agent last answered and the user last wrote; each null when that has not happened |
| `ended_at`          | for a session that is not live, when it was last updated; null while live. A snapshot that breaks either half is rejected |

Live sessions are always sent; ended ones only when `ended_at` is in the last 7 days. The collector
builds each session from an allowlist of fields: anything else the tool reports, including any field
carrying prompt or reply text, is never sent (D8).

### 4.3 `system` data

One measurement of the Mac (D21): `{ "machine": {…}, "sessions": [{…}], "other": {…} }`. Numbers
and session ids only; every number is bounded, and a `machine` whose part is more than its whole
(`memory_used_bytes` above `memory_total_bytes`, say) is rejected.

| Field      | Values and rules                                                                              |
| ---------- | --------------------------------------------------------------------------------------------- |
| `machine`  | `cpu_percent` (busy, 0 to 100 over all cores), `cpu_count`, `load_1m`, `load_5m`, `load_15m`, `memory_total_bytes`, `memory_used_bytes` (app, wired and compressed, as Activity Monitor counts it), `memory_compressed_bytes` (within used), `swap_total_bytes`, `swap_used_bytes`, `disk_total_bytes`, `disk_free_bytes` (the home folder's volume) |
| `sessions` | one row per live session whose process was found: `session_id`, `cpu_percent`, `memory_bytes`, `processes`, over the session's process tree. A process belongs to its nearest session ancestor, so a session started by another is not counted twice. A session named twice is refused at ingest (422) |
| `other`    | the same three numbers over every process in no session's tree                                |

`cpu_percent` is a share of the whole Mac everywhere, never of one core. `memory_bytes` is each
process's footprint, what it has compressed or swapped out included, so the sum over processes is
not `memory_used_bytes` and can pass the Mac's own memory. The snapshot is not `complete` when the
sessions tool could not list every session: what the missing ones use is then in `other`.

## 5. Read API (module `workstreams`)

All under `/api/workstreams`, all `GET`. Every response is an object with `freshness` beside its
payload: `{ "github": { "collected_at": "…", "age_s": 42, "stale": false, "stale_after_s": 1800,
"complete": true, "errors": [] }, "sessions": {…}, "system": {…} }`, with a source that has never reported as
`null`. `stale_after_s` is the source's stale limit when the app answered, the one `stale` was
judged against (G9), so a reader can work out when what it holds goes stale without a number of
its own (W4).

| ID  | Path                             | Payload keys                                                              |
| --- | -------------------------------- | ------------------------------------------------------------------------- |
| A1  | `/overview`                      | `counts`, `attention[]`, `workstreams[]` (Card), `unattached[]`           |
| A2  | `/items/{owner}/{repo}/{number}` | `workstream` (Card), `tree` (IssueNode, the epic), `pulls[]` (Pull), `sessions[]` (Session), `milestones[]` (Milestone), `attention[]`; 404 when it is not a workstream, with `detail` and `freshness` (G11) |
| A3  | `/sessions`                      | `teams[]` (SessionNode): a forest by lineage; a root is a session whose parent is null or not in the snapshot. `state_unknown`: the sessions snapshot's count of sessions in the tool's state `unknown` (D16), which are in no list or count but this; null when it is not known (the source never reported, or its snapshot was stored before the count existed) |
| A4  | `/milestones`                    | `milestones[]` (Milestone)                                                |
| A5  | `/pulls`                         | `pulls[]` (Pull)                                                          |
| A6  | `/system`                        | `system`: `machine` and `other` (section 4.3), `attributed` (the sessions' sum), `untraced_cpu_percent` (the Mac's CPU beyond both: processes that ended while it was measured) and `sessions[]` (section 4.3, plus `name`, `account` and `workstream`, null when the sessions source has no such session; the largest memory first). Null when the source never reported; a stale one is still answered, and `freshness` says so |

A workstream `id` is its epic's ref (`o/r#n`). Shapes, with types as in section 4 unless said:

| Shape       | Fields                                                                                                   |
| ----------- | -------------------------------------------------------------------------------------------------------- |
| Card        | `id`, `title`, `url`, `repo`, `progress` {`total`, `completed`, `missing`} over the whole tree below the epic (G10), `open_pulls`, `failing_pulls`, `sessions` {`busy`, `idle`, `ended`}, `ready` (open issues in the tree with no open child, blocker, PR or live session: G1), `blocked` (open issues in the tree with an open blocker: G2), `last_activity_at` (the latest `updated_at` of the epic, its tree and its PRs, and `last_activity_at` of its sessions), `attention` {`act`, `watch`} (its attention items, counted) |
| `counts`    | `workstreams`, `open_issues`, `open_pulls`, `live_sessions`, `attention_act`, `attention_watch`          |
| `unattached`| per repo: `repo` (or null), `open_issues`, `open_pulls`, `live_sessions` (items in no workstream); rows with all zeros are omitted. Rows are by `repo`; the row with `repo` null comes last (G8) |
| IssueNode   | `ref`, `title`, `state`, `state_reason`, `url`, `labels[]`, `milestone` {`repo`, `number`, `title`} or null, `blocked_by[]` {`ref`, `open`}, `pulls[]` (refs), `sessions[]` (session ids), `children[]` (IssueNode, in issue-number order) |
| Pull        | the section 4.1 fields, plus `workstream` (id or null) and `sessions[]` (ids of sessions on its head branch, in its `head_repo`: G5) |
| Session     | the section 4.2 fields except `attached_to`, plus `last_activity_at` (the later of agent and user; `started_at` when both are null), `workstream` (id or null) and `attach_reason` (`explicit`, `branch`, `branch-ref`, `name-ref`, `lineage`, in D6's order, or null). With `workstream` null, `repo` is all that is known of where it works: "in this repo, workstream unknown" when it is set. `resources`: `cpu_percent`, `memory_bytes`, `processes` and `measured_at` from the system source, or null when not known (never measured, not live, or a measurement that is stale) |
| SessionNode | Session plus `children[]` (SessionNode, by `started_at`)                                                 |
| Milestone   | the section 4.1 fields, plus `workstreams[]` (ids with an issue in it)                                   |

A PR belongs to the workstream of the first issue it closes that is in one. An issue's `sessions`
are those on the head branch of a PR that closes it. Lists are ordered: attention `act` first then
by `title`; workstreams by `last_activity_at`, newest first; pulls and milestones by repo then number;
sessions, and the roots of `teams`, by `started_at`. When a stored snapshot is unreadable (section
4) every endpoint answers 503 with the reason, never empty data.

Where the rules above allow two readings, this is the one that holds:

| ID  | Point                | Reading                                                                                                  |
| --- | -------------------- | -------------------------------------------------------------------------------------------------------- |
| G1  | The ready set        | `ready` and R7 count the same issues: every open issue anywhere in the tree below the epic (not only direct children, never the epic) that has no open child, no open blocker (G2), no open PR (G3) and no live session in its `sessions` |
| G2  | The blocked set      | `blocked` counts every open issue anywhere in the tree below the epic with at least one open blocker, whether or not it has children. A blocker is open when it is an open issue in the snapshot, or is not in the snapshot at all (section 4.1); a closed one in the snapshot is not. No issue is both ready and blocked |
| G3  | An open PR           | An issue "has an open PR" when a PR whose `state` is `open`, draft or not, lists it in `closes`. `open_pulls` counts open PRs, drafts included; `failing_pulls` counts open PRs, drafts included, whose `checks.state` is `failing`. Only the attention rules R3 and R4 leave drafts out |
| G4  | Ordering ties        | Every ordering ends in a unique key, so the same data always answers in the same order: attention by severity, `title`, then `ref`; workstreams by `last_activity_at` then `id`; pulls and milestones by repo then number; sessions, `teams` roots and a SessionNode's `children` by `started_at` then `session_id`. Strings compare by code point, with no locale and no case folding; a number in a ref compares as a number |
| G5  | Attaching by branch  | A session attaches by branch when its `repo` and `branch` are both set and equal the `head_repo` and `head_ref` of a PR in the snapshot that belongs to a workstream; it takes that PR's workstream. The repo compared is the one the head branch is in, not the PR's own: a session in a repo on `main` is not on the head branch of a fork's PR from the fork's `main`, and a session in the fork is. A PR whose `head_repo` is null matches no session. The rule knows no default branch: a PR in its own repo whose head is that repo's default branch (a PR from `main` into a release branch) takes every session on that branch there that is not attached explicitly (D6), as any head branch does; such a PR is rare and its owner's own, and telling it apart would need the repo's `default_branch`, which a partial snapshot may not hold. Of several such PRs an open one wins over a merged or closed one, then the latest `updated_at`, then the lowest number. A PR's `sessions[]` are the sessions whose `repo` and `branch` equal its `head_repo` and `head_ref`, attached to it or not |
| G6  | Which PRs are listed | A5 lists every PR in the GitHub snapshot, whatever its state (the snapshot already holds only the open ones and those merged or closed in the last 14 days). A2's `pulls[]` are those of them that belong to the workstream, whatever their state |
| G7  | The orphan rule      | R8 fires for an open issue that is in no workstream: it is not a workstream's epic and not in any workstream's tree. That includes an open issue under a closed root, and one whose parent is not in the snapshot |
| G8  | Unattached, no repo  | A live session in no workstream whose `repo` is null is counted in one `unattached` row whose `repo` is null, with `open_issues` and `open_pulls` 0. That row comes last, after the rows by `repo` |
| G9  | What age is measured from | `age_s` is the app's clock when it answers minus the snapshot's `collected_at` (not `received_at`), in whole seconds and never below 0; a source is `stale` when `age_s` is greater than its limit. R6's 24 hours are measured from the same clock. The 14-day and 7-day windows of section 4 are the collector's, measured from its `collected_at` |
| G10 | Progress with a gap  | `progress.total` and `progress.completed` count the issues the snapshot holds below the epic. `progress.missing` is the gap: over the epic and every issue below it that the snapshot holds, its `sub_issues_total` minus its children in the snapshot, never below 0, summed. It is 0 for a tree the snapshot holds whole. An epic whose children are not in the snapshot (a partial snapshot, or a child in a repo that is not collected) is `total` 0, `completed` 0 and `missing` its sub-issue count: the gap is flagged, and `total` is not filled in from GitHub's count, because what is below a missing issue, and how much of it is done across the tree, is not known. The views never show such a tree as "0 of 0": they say progress is not known and how many sub-issues are not collected, and for a tree held in part they show the count with the gap beside it |
| G12 | A number that names an issue | A session's branch or name is evidence (D6, `branch-ref` and `name-ref`) only in a form that is a reference without doubt, and only in the session's own `repo`, which must be set. The forms, and what is not one, are the two tables under this one, and they are the whole rule: in short, a branch that is the number and then words as GitHub names a branch made from an issue (`12-fix-the-loop`), `issue-12`, `gh-12` or `#12`, each alone or with words after it and each also after one prefix (`feat/`), or the repo's own name and the number (`rocket-12`, `acme/rocket#12`); a name that is `#12`, or that has `issue-12`, `gh-12` or the repo's name and the number as a word. Nothing is found inside a longer word, so another repo's item (`launchpad#12`), a version (`release/2-0`, `rocket-2-0`), a date and a count in prose (`attempt #2`) are not references. The number `n` names `repo#n` when that is an issue in a workstream's tree, or a PR that belongs to a workstream (they share one numbering): then the session takes that workstream. A number that names nothing the snapshot holds in a workstream (an issue closed before the 14-day window and under no open epic, say) is no evidence. Numbers that name two workstreams are no evidence either: nothing is picked. The name used is the one in the snapshot, so a name the collector did not send (D17) names nothing |
| G11 | A 404 says what it knows | "Not a workstream" is read from the latest GitHub snapshot, so A2's 404 is `{ "detail": "o/r#n is not a workstream", "freshness": {…} }`: the same `freshness` every answer carries, beside `detail`. With `freshness.github` current and complete, it is not a workstream (closed, or with no sub-issues any more). With it null, stale or not `complete`, the app only does not hold it, and the views and tools say that instead. `workstreams_get` fails with the same document as its error text, and the CLI prints `detail` and the freshness on stderr |

**G12's forms.** A number is 1 to 10 digits with no leading zero, written `N` here. A form is matched against
the whole branch, or a whole word of the name (words are split at spaces): one found inside a
longer branch or word is none. Letters in `issue`, `gh` and the repo's name are taken in any
case. These are a reference, for a session in `acme/rocket`:

| In       | Form                                                                                                         | Examples                              |
| -------- | ------------------------------------------------------------------------------------------------------------ | ------------------------------------- |
| A branch | `N`, then `-` or `_`, then two letters at least, then anything but `/` (as GitHub names an issue's branch)   | `12-fix-the-loop`, `12_fix`           |
| A branch | `issue-N`, `issue_N`, `gh-N` or `gh_N`, which ends there or goes on with `-` or `_` and a letter             | `issue-12`, `GH-12-loop`              |
| A branch | `#N`, which ends there or goes on with `-` or `_` and a letter                                                | `#12`, `#12-fix`                      |
| A branch | Any of those three after one prefix that ends in `/` and is not another repo's owner or name (below)          | `feat/12-fix-the-loop`, `fix/#12`     |
| A branch | The whole branch is the repo's name, or its `owner/name`, then `-`, `_` or `#`, then `N`                      | `rocket-12`, `acme/rocket#12`         |
| A name   | The whole name is `#N`                                                                                        | `#12`                                 |
| A name   | A word of it is `issue-N`, `issue_N`, `gh-N` or `gh_N`                                                        | `issue-12`, `fix Issue-12 again`      |
| A name   | A word of it is the repo's name, then `-`, `_` or `#`, then `N`                                               | `rocket-12`, `review Rocket#12 loop`  |

Everything else is not a reference, and these in particular:

| Not a reference                                   | Examples                                                                                                                                             |
| ------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| A number alone, or elsewhere in a word            | `12`, `fix-12`, `review-12`, `v2`, `2fast`, `02-fix`                                                                                                  |
| A version or a counter                            | `release/2`, `release/2-0`, `2-0-stable`, `renovate/2-x`, `hotfix/1-2`, `user/2`, `#2.5`, `#2-0`, `issue-2-0`, `rocket-2-0`, `rocket-2.1`             |
| The repo's name and a number, then more           | `rocket-2-upgrade` (and so `python-3-upgrade` in `acme/python`), `wip/rocket-12`                                                                      |
| A date                                            | `2026-12-24-notes`                                                                                                                                    |
| `#N` in a name that holds anything else           | `fix #12`, `attempt #2`, `take #2 of the fix`, `colour #2a2b2c`, `a#2b`                                                                               |
| A leading number in a name                        | `12-fix-the-loop` as a name: nothing makes a session's name from an issue                                                                             |
| Another repo's item                               | `launchpad#12`, `initech/api#12`, `initech/rocket#12`, `see api#12`, `sprocket#12`, `other-rocket-12`; `launchpad/#12` where a repo of that owner or name is held (below) |
| A form inside a longer branch, or a deeper one    | `fix-#12`, `fix-issue-12`, `feat/deep/12-fix`                                                                                                         |
| Other ways to write an issue                      | `issues/12`, `issue/12`, `issues-12`, `issue 12` (two words), `GH12`, an issue's URL                                                                  |

What is still taken on trust, because nothing in the text tells it from a reference:

- a branch such as `3-way-merge` or `2026-plans` has the form GitHub gives an issue's branch,
  and is read as issue 3 or 2026;
- a name such as `rocket-2` is read as issue 2 where it may be the second session of a crew;
- the repo's name and a number is a version where the repo is named after a product: in
  `acme/python`, the branch `python-3` and the names `python-3 upgrade` and `upgrade to python-3`
  are read as issue 3 (the table's `python-3-upgrade` is refused only because more follows the
  number in the same word);
- a prefix that is another repo's owner or name is refused when the snapshots hold that repo,
  whatever its case: `launchpad/#12` and `initech/issue-12` are then no reference. A repo is
  held when the GitHub snapshot lists it, when it is the repo of an issue that is in a
  workstream or of any pull request in the snapshot, or when a session is in it. A prefix of
  no held repo cannot be told from `feat/`, so `initech/issue-12` is read as issue 12 of the
  session's own repo when nothing of `initech` is held. The session's own owner or name as a
  prefix (`acme/issue-12`) is an ordinary prefix;
- that refusal also drops an ordinary prefix that happens to be a held repo's owner or name.
  With `acme/docs`, `acme/fix`, `acme/release`, `Initech/Feature` and `ada-example/notes` held,
  a session in `acme/rocket` on `docs/2-update-readme`, `fix/2-loop`, `feature/2-thing`,
  `release/issue-2` or `ada-example/2-fix-loop` (a login used as a prefix, where that login
  owns held repos) is not attached by its branch. It is left unattached, never attached to
  the wrong item.

Each attaches only when the number names an item in a workstream, and an attach rule (step 1)
comes first.

**The contract is code, landed once.** The first stream commits these response models
(`python/src/app_mission_control/modules/workstreams/domain/models.py`), and one invented example
JSON per endpoint (A1–A6) and per snapshot source in `contract/examples/`, a path both stacks' tests
read; the read examples are what the API answers for the snapshot examples (`contract/PURPOSE.md`). The read-model stream must return responses that validate against them; the web stream builds
its schemas and fake from them. A change to a shape is a change to those files, reviewed as such.

Compatibility of `attach_reason`'s two later values, `branch-ref` and `name-ref` (D6, G12): the
snapshot contract (section 4, schema 1) did not change for them, so nothing is refused at ingest
that was accepted before, and a snapshot already in the store is read as it was and joined under
the new order the next time a view is asked for. Only the read API's answers changed, by two
values of one field; the examples in `contract/examples/` hold none of them and are unchanged. A
reader of the read API must take the two values: the web app is built and served with the app
(section 7), so the two are never apart, and an MCP client reads the field as text.

An `attention` item is `{ "rule": "…", "severity": "act" | "watch", "title": "…", "ref": "…",
"url": "…" | null, "workstream": "…" | null }`. `ref` is an issue or PR ref, `session:<session_id>`
or `source:<name>`; `url` is null for sessions and sources. `title` is the issue's or PR's title,
the session's name (its `session_id` when it has none) or the source's name. Rules in v1:

| ID  | Rule                  | Fires when                                                              | Severity |
| --- | --------------------- | ----------------------------------------------------------------------- | -------- |
| R1  | `stale-source`        | A source is older than its limit (default 15 min; 30 min for GitHub, section 7; `stale_after_s` in `freshness`) or has never reported. The `system` source is optional (D21): it fires only once that has reported and is older than its own limit (5 min) | act |
| R2  | `partial-source`      | The last snapshot of a source is not `complete`                         | watch    |
| R3  | `pr-failing`          | An open, non-draft PR has failing checks                                | act      |
| R4  | `pr-ready`            | An open, non-draft PR has `merge_state` `clean`                         | act      |
| R5  | `session-waiting`     | A live session has pending approvals or is `waiting`                    | act      |
| R6  | `session-failed`      | A session is `failed` or `dead` with `ended_at` in the last 24 h        | watch    |
| R7  | `issue-ready`         | An open leaf issue in a workstream has no open blocker, PR or live session | watch |
| R8  | `issue-orphan`        | An open issue is neither an epic nor a child of one                     | watch    |

The same queries are MCP tools (`workstreams_overview`, `workstreams_get`, `workstreams_sessions`,
`workstreams_milestones`, `workstreams_pulls`, `workstreams_system`) so an agent can ask what a person sees;
`workstreams_get` takes the workstream's id as `ref`. They answer the same documents, so each
carries `freshness` with every source's `stale_after_s`, a card's `progress.missing` and, for
`workstreams_sessions`, `state_unknown`; the command line (`<app> workstreams sessions`) prints
the same document. What is
not a workstream is a tool error whose text is the 404's document (G11).

## 6. Web

One React app (template web stack), one web module `workstreams`, hex as the template lays out:
zod schemas for section 5, a port, an HTTP adapter and a fake for tests.

| ID  | View              | Content                                                                                       |
| --- | ----------------- | --------------------------------------------------------------------------------------------- |
| V1  | Overview          | Freshness banner; attention list; workstream cards (progress bar, PR and session chips)       |
| V2  | Workstream        | Epic header; issue tree with state, blockers, linked PR and session; PRs; sessions            |
| V3  | Sessions & teams  | Lineage tree, filter by state and account, age since last activity; under the tally, how many sessions are not shown because the tool lists them in a state it does not know (W8), and where the sessions shown are known to work (W10) |
| V4  | Milestones        | Per repo, progress bars, due dates; filter by repo and by open or closed (W12)                |
| V5  | Pull requests     | Grouped by state of checks and review, the groups listed first with their counts; a long group folded to its first rows, what is merged or closed always (W11); filter by repo, state, author, checks, review and free text (W12) |
| V6  | System            | This Mac's CPU, load, memory, swap and disk; live sessions against everything else; each live session's CPU and memory (D21). V2 and V3 show a session's own share on its row, with the age of the measurement |

Every row links out to GitHub. Empty, loading, partial and stale states are designed, not left to
defaults. No write actions.

How the views hold up with a real backlog and in the edge cases:

| ID  | Point                     | What holds                                                                                               |
| --- | ------------------------- | -------------------------------------------------------------------------------------------------------- |
| W1  | Attention, grouped        | The `act` items come first, then the `watch` items, each grouped per rule in the order R1 to R8. Each group, of either kind, is one line with its rule and its count that shows or hides its rows, so 136 items that need the reader are a line per rule and the workstream cards start within two screens on a phone (W11). A group that first appears with at most 5 items starts open and a longer one folded (the one group left by a filter to its rule starts open up to 50 items, `ASKED_OPEN_UP_TO`: its rows are what was asked for, W12; longer than that it starts folded behind its count like any other, one press from its rows, since 900 rows would put the workstream cards some 80,000 px down a phone), and from then on only the reader opens or closes it: a poll that takes an open group past 5 does not fold it under the reader, and one that shortens a folded group does not open it. What the reader pressed is in the address (W13), so it also holds over a reload; a group nobody pressed starts by its size again when the view is opened again. A group that empties and later has items again is a new group, and so is every group when the scope (W2) or the rule filter (W12) changes: under another scope it is another list, so a group left open under a narrow scope is not left open over hundreds of rows when everything is shown. A folded group's rows are not on the page at all, so 1,100 `watch` items are four lines under what needs the reader. The same list is on a workstream's page, without the scope and the rule filter |
| W2  | Attention, scoped         | On the overview the list can be scoped to chosen owners and repos. The scope is in the URL (`#/?owner=acme&repo=acme%2Frocket`, each repeated as needed), so it survives a reload and can be bookmarked; no scope leaves the URL bare. It is the list's filter by repo, and combines with its filter by rule (W12): a link that changes the scope keeps the rule, and whether the choices are open (`show=scope`). An item is shown when its repo is chosen or its repo's owner is. Its repo is its own for an issue or a PR, and its workstream's for a session in one. A source, and a session in no workstream, name no repo and are shown under every scope: a scope never hides what it cannot place. A name in the URL that is not shaped like an owner or a repo is dropped; one no item has is kept, shown with a count of 0, and can be taken off. Only the attention list is scoped: the counts, the cards and the unattached table are not. A scope never hides that something outside it needs the reader: when `act` items are in repos the scope leaves out, the line that names the scope says how many ("3 that need you are outside this scope"), beside the link that shows everything. `watch` items left out are not counted there: the line already says how many of the items are shown. Choosing is following a link, never a form |
| W3  | The only buttons          | The buttons that fold something (W11: a group of rows, the scope choices, a source's errors) are the only buttons in the app. They show or hide what is on the page and change no data (section 1: read-only). The only other controls are the lists' filters (W12): a select each and, on the pull requests view, a search box that is in no form. Buttons and filters write the URL and nothing else (W13). The tests hold every view to one rule: after each interaction, every link on the page. They click every button, and a second time if it is still on the page (so each fold is seen open and shut, whichever way it starts: a group of five or fewer starts open), choose the filters' options (every combination when a view has at most two selects; with more, every option of each select by itself and with every option of each select after it, since five filters of five options are thousands of combinations) and type into each search box (a letter, words no row holds, nothing), once with the selects as that left them and again under every option of each select by itself; before the first of those interactions and after each one they let the view follow the address and click every link not yet clicked, in-app or out to GitHub (most of what can be pressed is a link, and which links are on the page depends on the folds and the filters: "Show every session" is there only when the filters match nothing). A link is clicked and not followed, so what only following one shows (a chosen scope, the page for an address that is no view) is opened by a test at its own address, and what only other data or time shows is rendered by a test. Only clicks and a filter's change are tried, one button at a time. Not reached: a key, pointer or focus event; every set of folds open at once; with more than two selects, three or more selects set at once; a text typed with two or more selects set at once, a text that is none of those three, and two search boxes filled at once. The helper's own tests show it fail on a search box that sends what is typed, on a send behind a pair of choices among three selects and on one behind a text and a choice together, and show the send behind three choices that it does not reach. They fail if anything but the API's reads was called or anything was sent (`web/src/modules/workstreams/test/readOnly.ts`) |
| W4  | Empty and not refreshed   | A source the last answer called current or partial is shown as "Not refreshed" as soon as a refresh has failed, and otherwise once the snapshot that answer told of passes the source's own limit: when `age_s` plus the seconds since the answer arrived is above `stale_after_s` (section 5). The page holds no stale limit of its own: until that moment the app itself would call the source current, and after it, with no newer answer, the page cannot know whether a newer snapshot came. Each source has its own moment (sessions before GitHub, by default). The one number that is the page's is the age of its own answer (W5). A source that was stale or had never reported stays as it was. Once a refresh has failed, any source is "Not refreshed" or the answer is too old (W5), an empty list says "this page is not refreshed, so this may not be all" after its sentence, as it already does for a stale, partial or silent source (D3). "No session matches these filters" is such a sentence: the filters match none of the sessions the page holds, which is all it says when the sessions source is not current or the page is not refreshed |
| W5  | The tab shown again       | The page asks at once. If a request sent before the tab was hidden is still out, a second is not sent beside it: the ask is owed, and sent as soon as that request settles, unless the tab is hidden again first. The ages on screen are counted again at once, since a browser slows or stops a hidden tab's timers. Until the re-ask is answered, the rows on the page are from before the tab was hidden, however current their sources still are by their own limits, so a backstop applies: an answer older than two poll intervals (60 s) counts for no source. Every source it called current or partial is shown as "Not refreshed" and the empty sentences carry their doubt (W4), until an answer arrives. The rule is the answer's age alone, with no word from the poller on whether a request is out or owed: while the tab is shown a request goes out every interval and settles within its bound (W6), so an answer is at most 50 s old unless the asking stopped. When it stopped because the tab was hidden, the re-ask is out or owed from the moment the tab is shown. When the device slept with the tab showing, the browser tells the page nothing: nothing is asked at once, the ages are counted again at the clock's next tick (within 5 s), and the next ask is the poll's own next tick, up to one interval later. In both cases the answer's age alone marks the rows "Not refreshed" until an answer arrives. Two intervals is the shortest limit a healthy, visible page never reaches. The source's stale limit alone was not accepted: by default it lets rows up to 30 minutes old stand under "Current" |
| W6  | A request's bounds        | A request is aborted after 20 s (below the poll interval) and when its caller's own abort signal fires, whichever comes first |
| W7  | Favicon                   | `web/public/favicon.svg`, linked from `index.html` and served with the built app from `/`                |
| W8  | Sessions not classified   | The sessions view says, in one line under its tally, how many sessions the tool lists in a state it does not know and that each may be live (D16): "Not shown: 2 sessions that the sessions tool lists in a state it does not know. Each may be live." They are not rows, not in the tally, and no filter applies to them: nothing but their number is known. With none, the line is absent. With a count that is not known (`state_unknown` null while a sessions snapshot is held: one stored before the count existed), the line says so instead of saying nothing; with no sessions snapshot at all the banner already says it. An empty list says "No sessions: none is live" only when the snapshot counted none of them (`state_unknown` 0); with such sessions and no others, or with a count that is not known (null: a snapshot stored before the count, or no sessions snapshot), it says "No sessions to show: none is known to be live" |
| W10 | Where a session works     | Every session's row says where it works and on what evidence (D6). Attached: its workstream, linked, and the evidence in words ("in acme/rocket#1 by an attach rule", "by the pull request on its branch", "by the number in its branch", "by the number in its name", "through its parent"); on a workstream's own page the row says "attached by ..." the same way. In no workstream but in a repo: "acme/launchpad on main: in this repo, workstream unknown". In neither: "in no repo and no workstream". Under the tally the sessions view counts the sessions its filters show: how many are attached to a workstream by evidence, how many are in a repo with the workstream unknown, listed per repo with its count, and how many are in no repo. The list of repos is one line a repo (10 at the measured size) and is not folded |
| W9  | A repo's name in a table   | In the overview's table of what is in no workstream the three number columns are as narrow as their longest word, and the repo's name has the rest of the row. A name that does not fit breaks after its slash first (`owner/`, then the name), and inside a word only when a word alone is wider than its cell. The end-to-end test holds it at 360 px with the examples: no piece of a repo's name there is laid out over two lines |
| W11 | Folds                     | At a whole owner's volume (D19: about 1,100 pull requests, 130 items that need the reader, 80 repos a collection could not read) every view opens on a readable first screen, and nothing is hidden without its number. One fold serves all of it (`web/src/modules/workstreams/ui/Fold.tsx`): a button with `aria-expanded` that shows or hides part of what is on the page. **A group of attention items** folds behind its count (W1). **A group of pull requests** longer than 5 opens with its count in its heading and its first 3 rows, over one button that says how many more there are ("Show 157 more") and shows them; pressed, it reads "Show the first 3 only", and the same button is then above the rows as well as under them, since the one under them can be a hundred screens down. Opening a group moves focus from the button that was pressed, now under all the rows, to the same button above them, without moving the page, so the next Tab goes into the rows and not past the group. Folding a group back from either leaves focus on its one button with that button on the screen: when the group then starts above the screen its heading is first brought to the top, and where three rows are taller than a phone's screen the page then moves just far enough to show the button above the navigation. The reader who pressed at the end of 900 rows is not left looking at whatever is that far down a much shorter page, and focus is never left below the screen's foot. A group of 5 or fewer is whole and has no button, unless the address names it (W13): a group of 4 or 5 shut from the address or by a press keeps the button that opens it and folds it again. The group of pull requests merged or closed in the last 14 days always opens folded, however short (from 4 rows: with 3 there is nothing to put away): it is the record, not the work, and at a whole owner's volume it is 900 of 1,100 rows. A group nobody pressed keeps the way it started while the view is open, whatever a poll does to its size (W1). First rows were tried for the groups of `act` items too and not kept: with the end-to-end test's backlog, whose names have nowhere to break, three groups of three rows put the workstream cards 2,174 px down a 360 px screen, past the two screens (1,600 px) they must start within. **The pull requests view** lists its groups first, above its filters, one short entry each with its count, so the first screen of a phone says what there is before any row, also under a banner that lists a partial collection's errors: with 1,100 pull requests in three groups the page holds nine rows. **The banner** lists the first 5 errors of a source and folds the rest behind one button that says how many more ("Show 79 more"), on every view. The window (14 days) and what is collected are unchanged: folding is only what the page shows first. The end-to-end test holds all of it at 360 px with a whole owner's data (section 7) |
| W12 | Filters                   | Each list can be narrowed (`web/src/modules/workstreams/domain/filters.ts` describes every filter once; `ui/Filters.tsx` is the one control). **Pull requests**: repo, state (open and not a draft, draft, merged, closed and not merged), author, checks (passing, failing, running, none), review (approved, changes requested, review required, no decision), and free text over the title and the ref (every word, whatever its case). **Milestones**: repo, and open or closed. **The overview's attention list**: rule, and repo through the scope (W2). **Sessions**: state and account (V3). Filters combine: a row is shown when it passes every one in force. Under the filters one line says how many rows there are and, with a filter in force, how many of them match, how many the filters hide, and offers one link that takes them all off ("12 of 1090 pull requests match the filters, which hide 1078. Clear the filters"; it counts what matches, not what is on the page, since a long group shows its first rows, W11). The sessions view and the overview say it in their own older words ("Showing 1 of 4 sessions"; the scope's line and "Show everything"). On the overview a filter to one rule leaves one group, and that group starts open when it has at most 50 items (W1). A filter by name (repo, author, account) offers the names the rows have; a name from the address that no row has is in force, matches nothing, and is shown in its control as that ("initech/depot (no pull request has it)"). Filters that match nothing say so and say what is hidden, in the sessions view's words, with the way back: "No pull request matches these filters: they hide all 1090 pull requests. Show every pull request"; the sentence carries the same doubt as every empty one when a source is not current or the page is not refreshed (W4). With no rows at all a filter hides nothing, so the pull requests and milestones views say only that there is nothing, beside the link that clears the filters. Changing a filter is not a new page: focus stays on the control, and each choice is one step of history, so back undoes it. A link that takes the filters off leaves the page as it is followed ("Clear the filters", "Show every pull request"): on the pull requests and milestones views focus then goes to the first filter, not to the top of the document. The link says that it was pressed; the same change of address by the browser's back button moves focus nowhere. Typing in the search box replaces the address instead of adding a step of history at every key, and spaces alone are no search: they are not kept in the address |
| W13 | State in the address      | Filters and folds live in the hash address beside the view's path, so a filtered view with its folds as the reader left them can be linked, survives a reload and survives the 30 s refresh (`#/pulls?repo=acme%2Frocket&checks=failing&q=guidance&open=ready`). A filter is a parameter of its own name (`repo`, `state`, `author`, `checks`, `review`, `q`, `rule`; the scope's `owner` and `repo`; the sessions view's `state` and `account`). A fold of a group of rows is the group's id under `open` or `shut` (a pull request group: `failing`, `changes`, `ready`, `review`, `pending`, `draft`, `open`, `done`; an attention group: its rule), each press written down whichever way the group started, since how it starts depends on its size, and each press one step of history. A fold that is no group of rows always starts shut and is its id under `show` (`scope`, `github-errors`, `sessions-errors`). Changing a filter or the scope, on any view, forgets `open` and `shut` and keeps `show`: under another filter the groups are other lists, so one left open over three rows is not left open over three hundred, while the banner's errors stay as they were. The link that clears the filters goes to the bare view. A name or a value the view does not know is ignored without an error: an unknown parameter, a state that is none of the four, a repo not shaped like `owner/name`, a second value under one name, an id no group has; the defaults leave the address bare. Nothing here is sent anywhere: the address is the browser's own |

## 7. Running locally

- `make local-up` builds and starts the local run: the API and the built web app behind one URL, with
  a named volume, published on loopback at a stable, configurable port (D13: `LOCAL_PORT`, 8642
  unless set; `project.mk` refuses a value that is not digits alone, before any recipe runs). It is a project-owned Compose project (`local/`), separate from the devcontainer's;
  the template-managed files are not edited: its image is the production image `python/Dockerfile`
  builds, with the built web app added. `make local-down` stops it; the volume and so the last
  snapshots survive.
- **The collector service (D20).** `make collector-tokens` writes each owner's read-only GitHub
  token from a 1Password Environment into the token directory; from then on `make local-up` also
  starts the `collector` and `egress` services, and GitHub data refreshes on `[github]
  interval_s` with nothing running on the host. Without a token directory, a token in it or a
  config file, `make local-up` starts the app alone and prints `collector: off` with the reason;
  `make local-down` stops whichever were started. The service reads the host's own config file
  (its directory is mounted read-only at `/config`; nothing of it is copied into the image or
  the Compose file) and sends to the app over the Compose network. Sessions still come from the
  host (`make collect ARGS="--source sessions"`, or the watch) until they arrive by webhook
  (https://github.com/Richard-Lynch/app-mission-control/issues/49).
  The end-to-end test (`check_collector` in `local/e2e.py`) starts the service against an
  invented GitHub (`local/github_fake.py`, in the test's Compose project alone) with invented
  tokens written by the real `make collector-tokens` code over a fake `op` (its `environment
  list` and `run --environment`), and checks: a
  snapshot of both owners' repos arrives by itself and another after the interval; every query
  about an owner carried that owner's token; the app has no mount but its volume and no
  credential in its environment; the collector's two mounts are read-only binds; the
  variables the collector's and the proxy's containers are given are exactly the expected
  ones, by name; no token is
  in what Docker knows of any container, in any log, or in what the app stores; a token
  replaced on disk is the one sent from then on, with no restart; a token GitHub refuses and
  a token file that is gone each make that owner's part fail in fixed words while the other
  owner is still collected; the collector cannot connect to an address on the project's other
  network, and the proxy refuses any target but GitHub's API and any method but `CONNECT`. It
  connects to nothing outside the machine: that the proxy does open a tunnel, and that only a
  trusted certificate is talked to through it, is a unit test's (`test_github_api.py`).
- `make collect` runs the collector once on the host; `make collect-watch` repeats it, each source
  on an interval of its own from its section of the config (`interval_s`): 900 s for GitHub, whose
  cycle spends rate-limit points the host's other tools share (D14) and takes minutes, and 60 s
  for sessions, which are local and cheap. The two run side by side, so a slow or failed collection
  of one never delays the other. Within one run a source that fails, in whatever way, is reported
  as failed and the next still runs. An error that is not one of the collector's own is logged
  the same way by both handlers that can meet it, the one inside a cycle (`collection_crashed`)
  and, under the watch, the one around it (`watch_cycle_raised`): its type and where it was
  raised, never its message or a traceback, which can hold a tool's output. The collector's own
  errors are logged with their message (`collection_failed`, and the sessions source's
  `sessions_command_failed` and `sessions_command_exited`), which can hold the app's address, an
  HTTP client's error text, the operating system's reason a command did not start and up to 500
  characters of the sessions tool's stderr: that stays in the host's log and the report on
  stdout, and never goes into a snapshot. Under the watch a failed or raised round
  is retried after that source's interval: nothing a round does ends the watch.
  The collector writes its JSON report to stdout and its logs to stderr. An app address already
  in the environment (`APP_MISSION_CONTROL_COLLECTOR_APP_URL`) is not replaced by the local
  run's, and reaches the collector as it was exported: the recipe's shell hands it on, so make
  expands nothing in it. A host command runs with no shell, as the leader of a process group of
  its own: it is refused when an argument holds a NUL, and its whole group is killed (the command
  and whatever it started that stayed in the group) when it runs out of time, writes more than
  32 MiB to stdout or to stderr, or the run is cancelled, also when the command itself has
  exited and a member of the group still holds its pipes; the collector's ends of the pipes are
  closed then, whoever holds the others. SIGTERM and SIGHUP cancel the run as an interrupt does,
  so a collector that is stopped kills its command first and exits with 128 plus the signal's
  number. A second signal cancels every task of the run, so a stop that is still cleaning up
  ends too, under the watch as in one run. The command was killed before that clean-up began to
  wait, so what a second signal can cut short is only the wait to reap it: the collector then
  exits with its command dead and not yet reaped, left to the process that adopts it (the
  host's first) to reap.
  Scheduling it permanently is a Mac configuration change and is tracked separately.
- **The system service (D21).** `make local-up` starts it when the host has an SSH directory for
  it (`SYSTEM_SSH_DIR`, else `~/.local/state/app-mission-control/system-ssh`) with `id_ed25519`
  and `known_hosts`, and a `[system]` section in the collector's config; otherwise it says it is
  off and why. Two containers in the `system` profile, both read-only, with no capability and no
  port: `system` runs `collector run --watch --source system`, and `system-egress` is its one way
  out, to `host.docker.internal:22`. Each run is one `ssh` with one key, no agent, no forwarding,
  no prompt and a pinned host key, inside a time limit; a failure is one of the collector's own
  sentences, never what ssh wrote. It asks for `/usr/bin/false`, so a key whose line has lost its
  forced command runs nothing. What is and is not held: the route is Docker's networks, not a
  firewall on the Mac, and the app's own container has had a general outbound route since D13; it
  has neither the key nor a way to the proxy.
- **Stale limits and intervals are a pair.** A source is stale (R1) after its own limit: 15
  minutes (`APP_MISSION_CONTROL_WORKSTREAMS_STALE_AFTER_S`, 900), and 30 for GitHub
  (`..._GITHUB_STALE_AFTER_S`, 1800). The limits are the app's settings and the intervals are the
  collector's config on the host (`[github] interval_s`, `[sessions] interval_s`): two processes,
  so neither is derived from the other when they run. Each is documented where it is set, naming
  the other, and a test holds the defaults together (`python/tests/test_stale_limits.py`): the
  GitHub limit is twice the GitHub interval, the common limit 15 sessions intervals, and the
  system limit (`..._SYSTEM_STALE_AFTER_S`, 300) ten system intervals (`[system] interval_s`, 30). The limit
  travels with every answer (`stale_after_s`, section 5), so nothing else repeats it.
  Worked example, GitHub at its defaults, with a cycle that takes 4.5 minutes. A snapshot is
  stamped (`collected_at`) when its cycle ends, and the next cycle starts one interval after that
  end, whatever the cycle did:

  | Time (min) | What happens                                                    | Age of the newest snapshot |
  | ---------- | --------------------------------------------------------------- | -------------------------- |
  | 0          | cycle 1 ends, snapshot 1 is stamped and sent                    | 0                          |
  | 15         | cycle 2 starts                                                  | 15                         |
  | 19.5       | cycle 2 ends, snapshot 2 arrives                                | 19.5, then 0               |

  So healthy snapshots are an interval plus a cycle apart (19.5 minutes), inside the limit with
  room for a cycle of up to 15 minutes; under the common 15-minute limit a healthy GitHub source
  would be flagged before its next snapshot.

  One missed cycle is not tolerated. How long the source is stale depends on when cycle 2 ends,
  since the wait for cycle 3 starts there. A cycle skipped at the rate-limit floor before it
  starts (D14) returns at once; one that fails, or is stopped at the floor part-way and so
  skipped, can end as late as its last request:

  | Time (min) | Cycle 2 is skipped at the rate-limit floor      | Cycle 2 fails at its very end                   |
  | ---------- | ----------------------------------------------- | ----------------------------------------------- |
  | 15         | cycle 2 starts and returns at once: nothing sent | cycle 2 starts                                 |
  | 19.5       |                                                 | cycle 2 fails: nothing sent                     |
  | 30         | the limit: snapshot 1 is stale, R1 fires; cycle 3 starts | the limit: snapshot 1 is stale, R1 fires |
  | 34.5       | cycle 3 ends, snapshot 3 arrives: 34.5, then 0  | cycle 3 starts                                  |
  | 39         |                                                 | cycle 3 ends, snapshot 3 arrives: 39, then 0    |

  So after one miss the next snapshot arrives when snapshot 1 is between 34.5 minutes old (two
  intervals and a cycle: the cycle was skipped) and 39 (two intervals and two cycles: it failed
  at its end), and the source is shown stale for the last 4.5 to 9 of them, which is the point of
  the rule. A reader who raises `[github] interval_s` raises `..._GITHUB_STALE_AFTER_S` to twice
  it.
- The app serves the built web app itself, from the directory `APP_MISSION_CONTROL_WEB_DIR` names
  (the local run's image sets it), behind the same request guard as the API: one origin, no CORS.
  It serves the directory's own files only: a symbolic link in it, to a file or to a directory, is
  not followed.
- `make e2e` starts the local run's image under another name and port, sends the invented example
  snapshots and checks every view's route, the web app, the request guard, the loopback-only port
  and that the snapshots survive a restart. It runs with `make smoke`, which CI requires.
  The run's name is the checkout's own and its port is worked out from that name (18000 to
  18999), so two checkouts rarely want the same port; when they do, the second to start fails on
  a port in use. A stopped run leaves no container running: an interrupt or a termination signal
  removes what the run made; a run killed outright cannot, so the test's container has no restart
  policy and ends itself ten minutes after it started, and the checkout's next run removes it.
  The timer is set as soon as the container has started, before the wait for it to be healthy.
  The local run's own policy, `unless-stopped`, is written in `local/compose.yaml` and no
  environment variable changes it: the test takes its policy from a file of its own laid over
  that one (`local/compose.e2e.yaml`).
- `make e2e` also lays the built web app out in a browser on a 360 px screen (section 1): a
  headless Chromium in a container of the test's own (the `browser` service of
  `local/compose.e2e.yaml`, the file only the test lays over the local run's: a pinned image the
  local run never names), in the app's network, driven over the DevTools protocol by
  `local/browser.py` with the standard library. Nothing is installed on the host or in the
  devcontainer and no package is added. It opens the overview and a workstream with the
  examples, then the overview with an invented backlog added to them (hundreds of attention
  rows, with names that have nowhere to break), its groups folded and then all open, and with
  that backlog the sessions, pull requests and milestones views, a workstream and a scoped
  overview, each with one of those names on it (the sessions view also with its line about the
  sessions that are counted and not listed, W8, at the largest count the contract takes), and
  fails if a page is not 360 px wide, scrolls sideways, or any element reaches outside the
  screen; on the examples' overview it also fails when a repo's name in the table is broken
  inside a word (W9). Last it adds a whole owner's worth of invented data, about what the
  widest measured config sends (D19: some 2,000 issues, 1,100 pull requests, 120 sessions, 50
  milestones and 50 workstreams, the largest with a hundred issues nested five deep, over 70
  repos), and holds every view to it at 360 and at 1280 px: each shows that volume, nothing
  reaches outside the screen, and the overview's attention list still starts on the first
  screen with its long groups folded, with the workstream cards starting within two screens
  (W11). The pull requests view is held to its folds: the first screen holds the list of its
  groups, that list names the groups below one for one, the page holds three rows a group of
  the 1,100 the tally counts, each button says how many more it shows, and with every group
  shown in full the rows are all there and still fit. Then, on the phone, the address (W12,
  W13): filtered views of the pull requests, the milestones and the overview open from their
  addresses with a tally that says how many of how many, junk in an address is ignored,
  filters that match nothing say so and what they hide, and a fold opened by a press is in
  the address and open again after a reload; the view's first group is then opened by its
  one button, which leaves focus on the button above its rows, and folded back from there and
  from the button at its end: each time focus is on the group's button and the button is on
  the screen, above the navigation. Last it sends a partial collection that could
  not read 84 repos: the banner lists five and one button says "Show 79 more", on the
  overview and the pull requests view, where the first screen still holds the list of the
  groups under it, and with all 84 listed the page still fits. The image is pulled within a bound (180 s
  a try, two tries), and a pull that fails says it is the registry's, by name. The examples'
  pages are also written as screenshots to `logs/e2e/` (360 and 1280 px, light and dark).
  Each page is measured as the app serves it and then loaded once more for its screenshot alone,
  held still: its clock stands at the moment the read examples were answered, the times in the
  API's answers are moved back to the examples' own, and each source has the age the examples
  say. So the times in a screenshot are fixed for the shot (it shows what
  `contract/examples/read-*.json` say, laid out by the app's own code) and two runs write the
  same bytes. `docs/screenshots/` is the committed copy of those files: `make e2e` fails,
  naming the files, when it is not that run's screenshots byte for byte, and `make screenshots`
  refreshes it (the same run without that one check, then a copy that names each file that
  changed). `smoke` is required, so a PR that changes what those pages show must carry the
  refreshed screenshots, a Renovate bump of the browser image or of a web dependency included:
  someone checks the branch out, runs `make screenshots`, looks, commits and pushes. Both
  print a short hash of each screenshot's bytes, written and committed, so that CI's run and a
  local one can be told apart when they disagree about an unchanged tree; the one switch that
  then turns the check into a warning is `HOLD_COMMITTED_SCREENSHOTS` in `local/e2e.py`
  (`local/PURPOSE.md` has the steps for both).
- **What a cycle costs** (D19). Measured on one host with `make collect ARGS="--dry-run --source
  github --config <file>"`, which collects as a real run does and sends nothing. Three configs:
  the two small repos v1 was proved against; those with one large private repo added; those
  with a whole personal owner added. Every one was complete, with no error:

  | Per cycle                    | Two small repos | One large private repo added | A whole personal owner added |
  | ---------------------------- | --------------- | ---------------------------- | ---------------------------- |
  | Repos listed                 | 2               | 3                            | 176                          |
  | Repos detailed (active)      | 2               | 3                            | 84                           |
  | Milestones                   | 0               | 7                            | 50                           |
  | Issues in the snapshot       | 25              | 534                          | 1,840                        |
  | Pull requests in the snapshot | 18             | 181                          | 1,087                        |
  | Queries                      | 6               | 34                           | 276                          |
  | Rate-limit points            | 10              | 68                           | 386                          |
  | Duration                     | 7 s             | 39 s                         | 262 s                        |
  | Snapshot size                | 25 kB           | 360 kB                       | 1.5 MB                       |

  The watch runs a cycle and then waits `interval_s`, so a cycle starts every `interval_s`
  plus the cycle's own duration, and the hour's spend is `cost * 3600 / (interval_s +
  duration)`; the collector reports it as `rate_limit_per_hour`. At the widest and the
  default 900 s that is a cycle every 1,162 s, about 3.1 an hour and about 1,200 of the
  hour's 5,000 points, which with the floor of 1,000 leaves about 2,800 for everything else
  on the host's `gh` sign-in; the cycle's four and a half minutes are the cycle of the worked
  example above, so the stale limit of twice the interval still holds. The hour sustains a
  spend of at most `5000 - floor`, 10 cycles at that size (one every 348 s or more, so an
  `interval_s` of 86 or more): the collector logs `github_interval_over_budget` after a cycle
  whose `rate_limit_per_hour` is more, and sends the cycle all the same. When the budget is
  spent, D14 holds: a cycle that cannot fit is skipped, sends nothing, and the last snapshot
  stays and goes stale. That is a cycle `GET rate_limit` shows below the floor before it
  starts; under the watch, one that the last completed cycle's cost would take below the
  floor (at this size, one that starts with fewer than about 1,390 points left), that cost
  being forgotten at the next reset and never used when it is more than the limit less the
  floor; and one
  that reaches the floor part-way, which stops there and sends nothing of what it read.
  Each is reported as `skipped` with the reason and its numbers, the same words in the log,
  a run's report and a dry run's, for example `rate limit: 1200 points are left and the last
  completed cycle cost 386, which would leave 814, below the floor of 1000; a cycle is run
  again once 1386 points are left, or once the limit has reset (by 2026-01-02T04:00:00Z),
  whichever comes first; the cycle is skipped and the app keeps its last snapshot`. Inside a cycle the number held to
  the floor is the lowest any answer gave: the answers of one sign-in came from two counters,
  over a hundred points apart and each with its own reset time, in no order. The look before
  the cycle sees only one of them. When that one is above the floor and the other below, the
  cycle starts, the first answer from the lower counter stops it, and it is skipped: nothing
  is sent and the source is not reported as failed, each cycle until the lower counter
  resets. The dashboard shows a skipped cycle only as the source ageing and then stale (R1):
  the app is not told why (D19). The snapshot is well inside the app's 20 MB cap.
  With that snapshot in a local run the read side answered every view, the join placed every
  issue of every workstream (51 workstreams, the largest of 99 issues five deep, none missing)
  and no view scrolled sideways at 1280 or 360 px; `make e2e` holds the views to an invented
  volume of the same size.
- The collector reads its config (owners or repos to scan, the app's URL, attach rules) from a TOML
  file on the host outside git, `~/.config/app-mission-control/collector.toml` unless
  `APP_MISSION_CONTROL_COLLECTOR_CONFIG` or `--config` names another; the repo ships an invented
  example, `docs/collector.example.toml`. A missing or invalid file is an error that names it.
- The app keeps the snapshots in the directory `APP_MISSION_CONTROL_SNAPSHOTS_DIR` names. Its
  default is `../data/snapshots` from the working directory: the checkout's gitignored `data/` under
  `make serve`, and `/data/snapshots` in the image, where the local run mounts its volume. A
  snapshot is written to a temporary file, synced, renamed over the previous one, and the
  directory synced after the rename; a start removes the temporary files that unfinished writes
  left behind, and never one of a write in progress, in this process or another, which it tells
  by a lock on the directory and not by the file's age (D18).

## 8. Delivery plan

Each stream is one issue, one branch and worktree, one PR, one implementer and one independent
reviewer. A PR merges on green required checks and a review with no open P0 or P1.

| ID  | Stream                                             | Depends on | Runs                  |
| --- | -------------------------------------------------- | ---------- | --------------------- |
| S1  | Contract (snapshots and read API), store, ingest, request guard, and the scaffolding every later stream fills | this doc | first, alone |
| S2  | GitHub collector                                   | S1         | wave 2, in parallel   |
| S3  | Sessions collector                                 | S1         | wave 2, in parallel   |
| S4  | Workstreams read model, REST and MCP               | S1         | wave 2, in parallel   |
| S5  | Web app, built on S1's response models and examples | S1        | wave 2, in parallel   |
| S6  | Local Docker run, end-to-end proof, examples removed | S2–S5    | wave 3                |
| S7  | Keep the collector running on the Mac (scheduled)  | S6         | after v1, other repo  |

S1 creates every module the later streams fill (python `snapshots`, `workstreams` and `collector`
with its shared config loader and sender; web `workstreams`), so wave 2 never touches the registry or
the repo index and its streams do not conflict; S4 and S5 both build against the
response models and examples S1 lands, not against each other's code, and S6 is where they meet. v1 is done when, from a clean checkout of `main`,
`make local-up` then `make collect` shows real workstreams, sessions, milestones and PRs in a
browser, and the same on a phone-sized viewport.

## 9. Later, not v1

Hosted deployment with authentication in front; history and trends (a `db` stack); write actions
(merge, nudge or stop a session); notifications; more sources (CI runs, project boards, other
agents' sessions); short-lived tokens for the collector service, renewed by themselves, in place
of one that lasts until it is revoked (D20, https://github.com/Richard-Lynch/app-mission-control/issues/52).
