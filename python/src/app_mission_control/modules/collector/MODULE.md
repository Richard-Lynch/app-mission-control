---
# Validated frontmatter (a flat YAML subset). Never edit `depends_on` by hand: `make deps-sync`
# writes it from the code's imports, so a new dependency shows up as a reviewed diff here.
name: collector
summary: "Collector, on the host or as the local run's service: build one snapshot per source and send it to the app."
owner: project
status: active
depends_on: [snapshots]
interfaces: [cli]
scaffold: python/cli@v2.1.0
---

# Collector

Host-side collector: build one snapshot per source and send it to the app (design sections 2 and 7).
Commands only (`make module KIND=cli`): no REST routes or MCP tools. It runs on the host through
`make collect` (`project.mk`; the README has the command underneath).

- `<app> collector run [--source github|sessions|system] [--watch] [--config FILE]`: collect once from
  each source and PUT each snapshot to the app; prints what happened to each source as JSON and
  exits 1 when one failed or the app refused a snapshot. With `--watch` each source repeats on
  the `interval_s` of its own config section (GitHub 900 s by default, sessions 60 s), each on a
  clock of its own (`adapters/cli.py`): a cycle is one line of JSON naming its source, a slow or
  failed cycle of one source never delays the other, and it runs until interrupted: an
  exception out of a cycle is logged (`watch_cycle_raised`: its type and the file and line that
  raised it, never its message or a traceback, which can hold a tool's output) and that source
  tries again after its interval, the other's clock untouched. A `--source` given twice is
  collected once. The JSON is all that goes to stdout; logs go to stderr. SIGTERM and SIGHUP
  cancel a run, watch or not, as an interrupt does (`stoppable` in `adapters/cli.py`): the
  host command under way is killed with its process group before the collector exits, with 128
  plus the number of the first signal received and `stopped by <signal>` on stderr. A second
  signal, while the first is still cleaning up, cancels every task of the run, a watch's clocks
  included, so a clean-up that cannot finish does not keep the collector alive: the command is
  killed before the clean-up waits, so a second signal cuts short only the wait to reap it, and
  the collector may exit with its command dead and not yet reaped. Once stopped,
  the collector ignores both signals for the moment it takes to exit. GitHub's is
  the slow clock because a cycle spends the rate limit everything else on the host's `gh`
  sign-in shares (D14).
- `<app> collector run --dry-run [--source ...] [--config FILE]`: collect once as `run` does,
  build each snapshot and hold it to the contract, and send nothing, to the app or anywhere
  else (the sender is not called). It prints one JSON document (`DryRunReport`,
  `domain/models.py`): per source its `outcome` (`collected`, `skipped`, `failed`), whether the
  snapshot would be `complete`, the items per list of its data (`counts`), the snapshot's own
  `errors` (what could not be read or was refused, in the fixed words a snapshot carries),
  `usage` (queries, rate-limit cost, points left, the hour's limit and what the cost comes to
  in an hour under the watch; null for a source that spends no shared budget),
  `snapshot_bytes` (as it would be sent) and `duration_s`. No title, branch, login or session
  name is in it. The command exits 1 when a source failed and 2 with `--watch`, which it
  cannot be combined with; through `make collect` either is make's own error, exit 2. It is how a wider config is tried first (the README has the steps), and it spends what
  a real cycle spends.
- `<app> collector config [--config FILE]`: check the config file and print it as read.
- `<app> collector egress --allow HOST:PORT [--port 3128]`: the collector service's way out
  (below): a proxy that answers `CONNECT` for a target on the list and refuses everything else.

It also runs as the `collector` service of the local run (design D20): the same `run --watch
--source github`, with GitHub's API called directly. "The collector service" below says how.

## What each source stream fills in

A source stream adds or replaces only its own files (listed per source below), so two streams
never edit the same lines. Its adapter file exports `build_source(*, clock, runner)` (the
`SourceBuilder` port, `ports/outbound.py`), which `module.py` calls with the system clock and the
command runner (`CommandRunner`: a host command such as `gh` or `ccs` as a child process, its exit
code and output handed back). What it builds is a `SnapshotSource`: `collect(config)` returns a
`Collection` (the snapshot's `data`, `complete`, `errors`), or `Skipped` (its `reason` in fixed
words, and what it had spent) to send nothing this cycle (D14), or raises `SourceError` when
nothing could be collected. A skipped source is reported as `skipped` with that reason as its
`detail`, in a run and in a dry run alike, and logged as `collection_skipped`; it is not a
failure and the exit code stays 0. The service builds the envelope,
sends it and reports. The shared tests (`test_service.py`, `test_cli.py`, `test_config.py`) run
over fake sources and name no real one.

### github (stream S2)

Its files: `adapters/github.py` (the source: one cycle, as D14 orders it), `adapters/github_queries.py`
(the GraphQL documents, every one a `query`), `adapters/github_wire.py` (what `gh` answers, and how
each node becomes the contract's shape), `adapters/github_gh.py` (what a failed `gh` command means,
in fixed words), `domain/github_config.py` (the config's `[github]`
section: `owners`, `repos`, `interval_s`, `rate_limit_floor`, and `tokens`, the 1Password
Environment and each owner's variable in it, which only `make collector-tokens` reads) and, under `tests/modules/collector/`,
`test_github.py`, `github_fake.py` (a `gh` double that answers by what is asked) and
`github_responses.json` (answers in the live API's shape, with invented names).

- It only reads, through `gh api --hostname github.com` on the host's sign-in: GraphQL queries, a
  free `GET rate_limit` before each cycle, and a `GET repos/{owner}/{name}` for an empty repo's
  default branch, which GraphQL does not name.
- A cycle: skipped when it cannot fit the rate limit (below); then every owner's repos with
  their open counts; then, for each repo with open items or activity in the last 14 days, its milestones, its
  open issues and those closed in the window, its open PRs and those merged or closed in the
  window; then the descendants of each open epic that the scans did not bring (closed before the
  window, or in a repo not scanned), asked for only where the snapshot holds fewer children than
  GitHub counts. The listing also says which of a repo's lists hold anything (no open issue, no
  milestone, nothing touched inside the window), and a query it shows to be empty is not sent.
- Every list is paged to its end and held against GitHub's count. An item's nested lists (labels,
  assignees, blocked-by, closing issues, check contexts) come one page each with the item; one
  that is longer is asked for again on its own, by the item's number, and paged to its end, so a
  PR with more than 100 check contexts gets its `checks.state` from all of them and the snapshot
  stays complete. A cycle in which no list overflows sends none of those queries.
- A PR whose check contexts could not be read whole (the read on its own failed, or GitHub
  withheld one) is never sent as `passing`, nor as `none`: `failing` when a failure is among
  those read, else `pending`, with the entry in `errors` that says the list is not whole
  (`to_checks` in `github_wire.py`).
- A list is read for at most 100 pages (`MAX_PAGES`): one that still names a next page then is an
  entry in `errors` (`stopped after 100 pages, with more to read`), what was read is kept, and
  the cycle goes on to the next list.
- A failed query, a count that differs, paging that does not advance (a cursor seen before, a
  page with nothing in it, more items than the count), an item GitHub withholds (a null node), an
  item the contract refuses, a repo node that is not what was asked for, a nested list that
  cannot be read whole are each an entry in
  `errors` (target: the repo or the owner), and the snapshot is partial. A budget that reaches
  the floor mid-cycle is not an entry: the cycle is skipped (below). `SourceError` only when
  nothing is configured, `gh` cannot run or is not signed in, or no repo could be listed at all.
- A command that fails on an HTTP 5xx is run once more, at once, before it counts as failed:
  every command only reads. Nothing else is retried.
- What `gh` writes to stderr never goes into `errors` or a `SourceError`: a failure it knows
  (not signed in, rate limit, not found, refused, a server error, unreachable) is named in fixed
  words, with at most the HTTP status, and any other is `gh exited <code>`. A text with an HTTP
  status in it means GitHub answered: a 504 (`Gateway Timeout`) is a server error, and
  unreachable is only said when no status is there.
- The message of a GraphQL error (the answer's `errors`) never goes into `errors` or a
  `SourceError` either: GitHub wrote it. The error's type picks fixed words (`RATE_LIMITED`,
  `NOT_FOUND`, `FORBIDDEN`, `INSUFFICIENT_SCOPES`, `MAX_NODE_LIMIT_EXCEEDED`); any other type is
  named as it is (`GitHub answered an error of type <TYPE>`) only when it matches
  `[A-Z_]{1,40}`, and otherwise not at all (`GitHub answered an error of no known type`). An
  answer's different reasons are told once each, the first three, and the rest counted. A
  message that speaks of a rate limit still stops the cycle, as the type `RATE_LIMITED` does,
  and a cycle so stopped is skipped (below).
- A timestamp in an answer must carry its time zone; one without is refused with the answer.
- A PR's `headRepository` must be in the answer, null or not: the wire model has no default for
  it, so a query that stops asking for it fails (an entry in `errors`) instead of sending every
  PR with a null `head_repo`.
- It logs `github_collected` with the points the cycle cost, the points left and what that
  cost comes to in an hour under the watch (`rate_limit_per_hour`), or `github_cycle_skipped`
  (a warning: the `reason`, the points left, the floor, the last completed cycle's cost, and
  what this cycle had asked, spent and read in detail before it was skipped).
  The same numbers go back to the service with the collection or the skip (`Usage`), which a
  dry run prints.
- A cycle that cannot fit the rate limit is skipped (D14): `collect` hands back `Skipped`,
  nothing is sent, and the app keeps its last snapshot, which goes stale. Three cases, each
  with its reason in fixed words that end `; the cycle is skipped and the app keeps its last
  snapshot`:
  - the look before the cycle shows fewer points than the floor: `rate limit: <n> points are
    left, below the floor of <floor>`;
  - the points left less the cost of the last cycle this source ran to its end (kept in the
    source, so only a watch has one; a stopped or skipped cycle is not one) would be below
    the floor: `rate limit: <n> points are left and the last completed cycle cost <cost>,
    which would leave <n - cost>, below the floor of <floor>; a cycle is run again once
    <floor + cost> points are left, or once the limit has reset (by <time, UTC>), whichever
    comes first`. The cost is kept with the reset the look before its cycle named
    (`rate_limit`'s `reset`, and no later than an hour and five minutes after that look:
    `test_a_reset_later_than_an_hour_and_the_slack_is_not_kept`), and forgotten once a look
    names a later reset or the clock passes the kept one, which is the time the reason
    names: the cycle after is run on the floor alone. A `reset` below 0 or past the year
    3000 is not an answer of `rate_limit`: `collect` raises `SourceError`, `gh api
    rate_limit answered something else: resources.graphql.reset: ...`
    (`test_a_reset_that_is_no_time_fails_the_source_in_fixed_words`). A cost of more than the limit
    less the floor is not predicted from at all, since no points left could fit it and every
    cycle would be skipped for ever: the cycle is run, and the next case stops it if it must
    (`test_a_cost_no_window_could_hold_is_not_predicted_from`,
    `test_a_cost_is_forgotten_once_the_look_names_a_later_reset`,
    `test_a_cost_is_forgotten_once_the_clock_passes_its_reset`);
  - an answer inside the cycle shows the points below the floor, or GitHub refuses a query
    for the rate limit: no further query is sent and nothing of the cycle is, `rate limit:
    <n> points are left, below the floor of <floor>, before any repo had been read in
    detail`, `..., after <k> of <m> repos had been read in detail` or, when every repo was
    read and the stop came after, `..., after all <m> repos had been read in detail, while
    the sub-issues of open epics were being read` (`rate limit: GitHub refused a query, ...`
    for a refusal). A repo counts as read in detail when all its lists were read before the
    stop.
- The budget (D19; the README has the measured costs).
  - `rate_limit_per_hour` is `cost * 3600 // (interval_s + the cycle's own seconds)`: the
    watch runs a cycle and then waits `interval_s` (`_watch_source` in `adapters/cli.py`), so
    that sum is the period at which cycles start. A cycle for which it is more than the limit
    `GET rate_limit` names less the floor is logged as `github_interval_over_budget` (a
    warning with the numbers); the cycle is still sent, and a later one that cannot fit is
    skipped.
  - Inside a cycle the points left are the lowest number any answer gave, not the last
    one's: one sign-in's answers were measured to come from more than one counter, over a
    hundred points apart and each with a reset of its own, in no order. That lowest number
    is what the floor is held against and what is reported.
  - The look before the cycle (`GET rate_limit`) sees one of those counters only. When it is
    above the floor and another is below, the cycle starts, the first answer from the lower
    counter stops it, and it is skipped: nothing is sent and the source is not reported as
    failed, every cycle until that counter resets
    (`test_a_counter_the_look_did_not_see_below_the_floor_skips_the_cycle`).

### The collector service (design D20)

Its files: `adapters/github_api.py` (GitHub's API called directly), `adapters/github_tokens.py`
(the token directory), `adapters/egress.py` (the proxy), `settings.py` (what turns it on) and,
under `tests/modules/collector/`, `test_github_api.py`, `test_github_tokens.py` and
`test_egress.py`. Outside the package: `local/compose.yaml` (the services), `local/collector.py`
(`make collector-tokens`, and `make local-up`'s part) and `local/github_fake.py` (the end-to-end
test's invented GitHub).

- **One switch.** `APP_MISSION_CONTROL_COLLECTOR_GITHUB_TOKENS_DIR` names a directory: then
  `module.py` (`build_runner`) gives the sources a `GithubApiRunner` in place of the host's
  `SubprocessRunner`. Unset, as on the host, nothing here runs: `make collect` and `make
  collect-watch` start the host's `gh` on its own sign-in, exactly as before.
- **The source does not change.** `GithubSource` still asks for everything as a `gh api`
  command. `GithubApiRunner` answers the three it sends (`graphql -f query=... -f/-F
  name=value`, `--method GET rate_limit`, `--method GET repos/<owner>/<name>`) over HTTPS and
  hands back what `gh` would: exit code 0 and the body for a 2xx, else exit code 1, no body,
  and a text `github_gh.failure` reads. Any other `gh api` command is a `CommandError` and
  nothing is sent; a command that is not `gh api` goes to the host runner it wraps.
  `test_the_recorded_answers_build_the_contract_example_through_the_api_too` runs the source's
  whole recorded cycle through it.
- **A token per owner.** A fine-grained token reaches one owner, so each request is sent with
  the token of the owner it asks about: a query's `owner` variable, the owner in a REST path.
  The directory holds one file per owner, named after it in lower case. The look before a cycle
  (`rate_limit`) is sent once with every token in the directory and answered with the fewest
  GraphQL points any has left, so the floor (D14) is held against the tightest budget; a token
  that fails there does not fail the look while another answers.
- **Read again each cycle and after a 401.** A token is read from its file at the cycle's look
  and kept for that cycle. An HTTP 401 makes the runner read the file again, and send the
  request once more only if the file now holds another token. So a file replaced by a rename
  (`make collector-tokens`, or a minter of short-lived tokens later) needs no restart.
- **Failures, in fixed words** (`OWN_WORDS` in `github_gh.py`; `failure` tells them as they
  are, and only a text that is exactly one of them):
  - `no token for this owner: the token directory has no file named after it`;
  - `the token file for this owner cannot be read, or holds no token` (unreadable, longer than
    8 KiB, or not one run of printable ASCII);
  - `GitHub refused the token for this owner (HTTP 401): it has expired or been revoked, or is
    not a token`, also logged as `github_token_refused` with the owner;
  - `the token directory holds no token, or cannot be read` (the look, with no file at all);
  - `GitHub's answer could not be read` (any failure of the HTTP client's that is not "no
    answer": a body whose coding is broken, say).
  Each is that owner's entry in `errors` (`<owner>: repos: <words>`), and the snapshot is
  partial with the other owners in it; when no token is accepted the look fails and the source
  with it (`gh api rate_limit failed: <words>`), so nothing is sent.
- **A token is never told.** It is read into memory and sent in `Authorization`. An answer's
  body is handed back only for a 2xx; a failure carries the HTTP status and fixed words, an
  HTTP client's own error text is replaced by `error connecting to GitHub`, and a token file's
  error never carries the file's path or content
  (`test_no_token_is_in_anything_handed_back_logged_or_raised`). When a token expires is
  logged at each look (`github_token_expires`: the owner, and GitHub's
  `github-authentication-token-expiration` header if it is a date and nothing else).
- **TLS.** GitHub's certificate is checked against `certifi`'s CA bundle, at `uv.lock`'s
  version (`tls_context`): the production image has no CA store, and the HTTP client reads the
  system's on Linux. `test_through_the_real_proxy_over_tls_only_a_trusted_certificate_is_talked_to`
  runs the real client through the real proxy to a TLS server with a certificate made in the
  test: refused while the bundle does not hold it, even when the environment names it. The
  end-to-end test's GitHub speaks plain HTTP, so it checks instead that the client in the
  running container trusts some authorities. `settings.py` refuses a `GITHUB_API_URL` that is
  not `https`, unless `GITHUB_API_PLAIN_HTTP_FOR_TESTS` is on, which only that test's overlay
  sets.
- **What the client will not do.** Follow a redirect; read a proxy from the environment; send
  a `POST` anywhere but `/graphql`; read more than 32 MiB of one answer (a `CommandError`).
- **The app by another address.** `APP_MISSION_CONTROL_COLLECTOR_APP_VIA` is where to connect
  (`http://app:8000` on the Compose network) when that is not the address the app answers to:
  the sender still names `app_url`'s host as `Host`, the one origin the request guard allows
  (D7). A config file whose own `app_url` is some other app is refused by this app (403), in
  the report.
- **The way out** (`adapters/egress.py`, the `egress` service): `GITHUB_PROXY` names it, and
  the client reaches GitHub through it and the app without it. It reads one request head (at
  most 8 KiB, within 10 s), answers `CONNECT <host>:<port>` only for a target on its
  allowlist, by name and port exactly, then carries bytes both ways until either side ends.
  Anything else is `403` and closed (`400` for a head that never ends, `502` when the target
  does not answer). A refusal logs the target only when it is a host name and a port
  (`egress_refused`). It holds no credential and asks no one who they are, so what it can be
  made to spend is bounded: at most 32 connections at once (one more is `503`,
  `egress_busy`), and a tunnel that carries nothing either way for 120 s is closed
  (`egress_idle_tunnel_closed`). A connection counts until it is really closed, and a close
  the other side holds up is cut short after 5 s.

### sessions (stream S3)

Its files: `adapters/sessions.py` (the source), `adapters/sessions_ccs.py` (what the `ccs` tool
prints, read through an allowlist), `adapters/sessions_git.py` (repo and branch of a working
directory), `domain/sessions_config.py` (the config's `[sessions]` section: the tool's command, its
`interval_s` and the attach rules) and `tests/modules/collector/test_sessions.py`.

- It runs two read-only commands, `ccs list --json --all` and `ccs crew pending --json` (checked
  against ccs 0.40.0), and never one that starts, stops, messages or approves anything.
- Design D8: a session is built only from the fields `CcsSession` names. The tool's prompt text
  (`last`, `escalation`, an approval's `request`) is never read, and a working directory is sent
  as its name (`repo_dir`), never its path. An error's message is fixed words only: never the
  tool's messages nor a name it gives a source outside a fixed vocabulary, since either can hold
  a host path (the detail is logged on the host). An account is named (in `accounts`, on a
  session, as an error's `target`) only when it is a plain short name: a row that names any
  other is unreadable, and its error, like that of a source whose key names any other, has the
  tool (`ccs`) as its target. A host with one unnamed account sends `default`. A session's id
  and its crew parent are read as plain short names too: a row with any other is unreadable.
  A name that is not one short line without
  a path separator is not sent (the session is, unnamed; `session_names_not_sent` counts them in
  the host's log, and the attach rules still see the tool's name), and what git prints as the
  branch is sent only when it is one by the contract, else null, which can be a branch git itself
  accepts (over 255 characters, or holding a control character git allows);
  `session_branches_not_sent` counts those sessions in the host's log (design D17). Git runs with config that cannot execute a program from
  the directory, and only subcommands that read refs and config.
- What the tool has and the contract does not: its states `waiting` (sent as `idle` with `waiting`
  true), `shell` (`idle`) and `starting` (`busy`). A row whose state is `unknown` (a session
  that may be live, whose status word the tool does not recognise) is set aside: it is not sent
  as a session, it is not an error and does not make the snapshot partial, and how many there
  are is sent as the snapshot's `state_unknown` (0 when none; when there are any, also logged on the
  host, `sessions_in_unknown_state_set_aside`), which the sessions view shows as a count (design
  D16). Every such row is counted, whatever else it holds and however old it is. The contract
  counts to 1,000,000: with more such rows than that nothing is sent and the source fails
  (`SourceError`, in fixed words), never a smaller number; a session with more open approvals
  than that is left out like any session the contract refuses, and the snapshot is partial.
  A row that
  cannot be read for any other reason is left out and counted in `errors`, and the snapshot is
  partial. It has no end time: `ended_at` is the last update
  of a session that is not live. Its remote-control dash and `?` are `none`. A name that is empty
  or only the session's id is null. Lineage is a row's `crew.parent`.
- Evidence for attaching a session (D6) and what of it this source sends. The app attaches by,
  in order: the host's attach rules (`attached_to`, worked out here and sent as their result
  alone), the PR on the session's branch, a number in its branch, a number in its name, then
  crew lineage. For those the app reads five fields this source already sent before that
  order existed: `attached_to`, `repo`, `branch`, `name` and `parent_session_id`. Nothing was
  added to the snapshot for it, and nothing else of a session is read for it: not the working
  directory's path (a session whose directory is gone has no `repo`, even where its path
  shows which checkout it was in), not a prompt, not a transcript.
- `repo` and `branch` come from git in the working directory (`remote get-url origin`, then
  `symbolic-ref`), once per directory and only for sessions that are sent; a directory that is
  gone, is not a checkout or has no GitHub `origin` gives nulls, a detached head no branch.
- Design D3: when `ccs` cannot be run, prints no listing, or lists no rows because every
  account's session list failed, it raises `SourceError` and nothing is sent, so the app keeps its last snapshot, which goes stale, and the run exits 1. When `ccs`
  answers but an account, some rows or the approvals cannot be read, what was read is sent with
  `complete: false` and the reason in `errors`.

## Shared pieces

- Config loader (`adapters/config.py`): a TOML file on the host, outside git (D10):
  `~/.config/app-mission-control/collector.toml`, or `APP_MISSION_CONTROL_COLLECTOR_CONFIG`
  (`settings.py`), or `--config`. `docs/collector.example.toml` is an invented one. A missing or
  invalid file is a `ConfigError` whose message names the file and every problem; the commands
  print it and exit 2.
- Where the app is: the file's `app_url`, else `APP_MISSION_CONTROL_COLLECTOR_APP_URL`
  (`settings.py`), which `make collect` sets to the local run's address from `LOCAL_PORT` in
  `project.mk`, the one place that port is defined. The package itself assumes no address: with
  neither, the config is invalid (`app_url: Field required`).
- Sender (`adapters/http.py`): one `PUT <app_url>/api/snapshots/<source>` as JSON. Any answer but
  a 2xx raises: `SnapshotRejectedError` (the app refused it; the status and its reason) or
  `AppUnreachableError` (no answer, or a 5xx).
- Command runner (`adapters/command.py`): runs a host command without a shell and with no input,
  and answers with its exit code, stdout and stderr. A command that cannot be started (an argument
  holding a NUL included), does not finish in time, or writes more than 32 MiB to stdout or to
  stderr is a `CommandError`. The command leads a process group of its own: when it runs out of
  time, goes over the bound or the run is cancelled, the whole group is killed (the command and
  whatever it started that stayed in the group), also when the command itself has already
  exited and left a member of the group holding its pipes, and the runner's ends of the pipes
  are closed, whoever still holds the other ends. To make that kill safe the runner starts the
  command with `subprocess.Popen` and reaps it itself, only after the pipes have ended or the
  group was killed: until then the group's id cannot have passed to another process. A command
  that ends by itself is not killed, nor is what it started.
- One source never stops another (`application/service.py`): a source that raises anything, one
  of the module's errors or not, is reported as `failed` and the next source still runs. An
  error that is not the module's own is logged as `collection_crashed` with what
  `watch_cycle_raised` logs and no more (its type, and the file and line that raised it: never
  its message, never a traceback), and reported by its type alone.
- What the host's log can hold, beside those two events. One of the module's own errors is
  logged as `collection_failed` with its message, which is also the report's `detail`: the
  module puts it together, but not only from its own words. It can carry the app's address as
  configured, the HTTP client's own text for a request that got no answer and the start of a
  refusal's body (`adapters/http.py`), the operating system's reason a command could not be
  started, which names the command (`adapters/command.py`), and a validation error's field
  names. The sessions source logs `sessions_command_failed` with the same `CommandError` text,
  and `sessions_command_exited` with the last 500 characters of what the sessions tool wrote to
  stderr. All of it goes to stderr on the host and to the JSON report on stdout: none of it is
  put in a snapshot, whose `errors` are fixed words (above, per source).

## Shape

- `domain/`: `models.py`, the config file, `CommandResult`, `Collection` and the run report;
  `base.py`, the models' base; one `<source>_config.py` per source.
- `ports/`: `inbound.py`, the use cases; `outbound.py`, `ConfigLoader`, `CommandRunner`,
  `SnapshotSource`, `SourceBuilder`, `SnapshotSender` and their errors.
- `application/`: `service.py`. Framework-free.
- `adapters/`: `cli.py`, `config.py`, `http.py`, `command.py`, one file per source, and the
  collector service's three (`github_api.py`, `github_tokens.py`, `egress.py`).
- `adapters/system.py` and `adapters/mac_probe.py` (design D21): the system source, which needs
  `[system]`, an SSH directory and `--source system` by name, and the probe it sends to the Mac on
  ssh's stdin. The probe is Python 3.9 and pinned by its sha256 in the Mac's authorized_keys: a
  change to one byte of it needs `make system-authorized-key` and that line replaced, and a test
  holds the hash so that none is made by accident.
- `module.py`: wires the service to its commands; `registry.py` lists it.

## Rules

`make lint` enforces them: domain < ports < application < adapters inside the module; no framework
in `domain` or `application`; other modules only through their `ports` and only as declared in
`depends_on`; `common` freely.
