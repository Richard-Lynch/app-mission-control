---
# Validated frontmatter (a flat YAML subset). Never edit `depends_on` by hand: `make deps-sync`
# writes it from the code's imports, so a new dependency shows up as a reviewed diff here.
name: collector
summary: "Host-side collector: build one snapshot per source and send it to the app."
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

- `<app> collector run [--source github|sessions] [--watch] [--config FILE]`: collect once from
  each source and PUT each snapshot to the app; prints what happened to each source as JSON and
  exits 1 when one failed or the app refused a snapshot. With `--watch` each source repeats on
  the `interval_s` of its own config section (GitHub 900 s by default, sessions 60 s), each on a
  clock of its own (`adapters/cli.py`): a cycle is one line of JSON naming its source, a slow or
  failed cycle of one source never delays the other, and it runs until interrupted: an
  exception out of a cycle is logged (`watch_cycle_raised`: its type and the file and line that
  raised it, never its message or a traceback, which can hold a tool's output) and that source
  tries again after its interval, the other's clock untouched. A `--source` given twice is
  collected once. The JSON is all that goes to stdout; logs go to stderr. GitHub's is
  the slow clock because a cycle spends the rate limit everything else on the host's `gh`
  sign-in shares (D14).
- `<app> collector config [--config FILE]`: check the config file and print it as read.

## What each source stream fills in

A source stream adds or replaces only its own files (listed per source below), so two streams
never edit the same lines. Its adapter file exports `build_source(*, clock, runner)` (the
`SourceBuilder` port, `ports/outbound.py`), which `module.py` calls with the system clock and the
command runner (`CommandRunner`: a host command such as `gh` or `ccs` as a child process, its exit
code and output handed back). What it builds is a `SnapshotSource`: `collect(config)` returns a
`Collection` (the snapshot's `data`, `complete`, `errors`), or None to send nothing this cycle
(D14), or raises `SourceError` when nothing could be collected. The service builds the envelope,
sends it and reports. The shared tests (`test_service.py`, `test_cli.py`, `test_config.py`) run
over fake sources and name no real one.

### github (stream S2)

Its files: `adapters/github.py` (the source: one cycle, as D14 orders it), `adapters/github_queries.py`
(the GraphQL documents, every one a `query`), `adapters/github_wire.py` (what `gh` answers, and how
each node becomes the contract's shape), `adapters/github_gh.py` (what a failed `gh` command means,
in fixed words), `domain/github_config.py` (the config's `[github]`
section: `owners`, `repos`, `interval_s`, `rate_limit_floor`) and, under `tests/modules/collector/`,
`test_github.py`, `github_fake.py` (a `gh` double that answers by what is asked) and
`github_responses.json` (answers in the live API's shape, with invented names).

- It only reads, through `gh api --hostname github.com` on the host's sign-in: GraphQL queries, a
  free `GET rate_limit` before each cycle, and a `GET repos/{owner}/{name}` for an empty repo's
  default branch, which GraphQL does not name.
- A cycle: skipped (None) below `rate_limit_floor`; then every owner's repos with their open
  counts; then, for each repo with open items or activity in the last 14 days, its milestones, its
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
- A failed query, a count that differs, paging that does not advance (a cursor seen before, a
  page with nothing in it, more items than the count), an item GitHub withholds (a null node), an
  item the contract refuses, a repo node that is not what was asked for, a nested list that
  cannot be read whole and a budget that reaches the floor mid-cycle are each an entry in
  `errors` (target: the repo or the owner), and the snapshot is partial. `SourceError` only when
  nothing is configured, `gh` cannot run or is not signed in, or no repo could be listed at all.
- A command that fails on an HTTP 5xx is run once more, at once, before it counts as failed:
  every command only reads. Nothing else is retried.
- What `gh` writes to stderr never goes into `errors` or a `SourceError`: a failure it knows
  (not signed in, rate limit, not found, refused, a server error, unreachable) is named in fixed
  words, with at most the HTTP status, and any other is `gh exited <code>`. A GraphQL error's
  own message, from the answer's `errors`, is kept.
- A timestamp in an answer must carry its time zone; one without is refused with the answer.
- A PR's `headRepository` must be in the answer, null or not: the wire model has no default for
  it, so a query that stops asking for it fails (an entry in `errors`) instead of sending every
  PR with a null `head_repo`.
- It logs `github_collected` with the points the cycle cost and the points left, or
  `github_cycle_skipped`.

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
  and its crew parent are read as plain short names too: a row with any other is unreadable. A name that is not one short line without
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
  are is sent as the snapshot's `state_unknown` (0 when none; also logged on the host,
  `sessions_in_unknown_state_set_aside`), which the sessions view shows as a count (design
  D16). Every such row is counted, whatever else it holds and however old it is. A row that
  cannot be read for any other reason is left out and counted in `errors`, and the snapshot is
  partial. It has no end time: `ended_at` is the last update
  of a session that is not live. Its remote-control dash and `?` are `none`. A name that is empty
  or only the session's id is null. Lineage is a row's `crew.parent`.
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
  stderr is a `CommandError`. The command runs in a process group of its own: when it runs out of
  time, goes over the bound or the run is cancelled, it is killed with everything it started.
- One source never stops another (`application/service.py`): a source that raises anything, one
  of the module's errors or not, is reported as `failed` and the next source still runs. An
  error that is not the module's own is logged with its traceback (`collection_crashed`) and
  reported by its type alone.

## Shape

- `domain/`: `models.py`, the config file, `CommandResult`, `Collection` and the run report;
  `base.py`, the models' base; one `<source>_config.py` per source.
- `ports/`: `inbound.py`, the use cases; `outbound.py`, `ConfigLoader`, `CommandRunner`,
  `SnapshotSource`, `SourceBuilder`, `SnapshotSender` and their errors.
- `application/`: `service.py`. Framework-free.
- `adapters/`: `cli.py`, `config.py`, `http.py`, `command.py`, and one file per source.
- `module.py`: wires the service to its commands; `registry.py` lists it.

## Rules

`make lint` enforces them: domain < ports < application < adapters inside the module; no framework
in `domain` or `application`; other modules only through their `ports` and only as declared in
`depends_on`; `common` freely.
