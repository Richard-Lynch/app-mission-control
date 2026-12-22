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
  exits 1 when one failed or the app refused a snapshot.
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
each node becomes the contract's shape), `domain/github_config.py` (the config's `[github]`
section: `owners`, `repos`, `rate_limit_floor`) and, under `tests/modules/collector/`,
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
- Every list is paged to its end and held against GitHub's count. A failed query, a count that
  differs, an item the contract refuses, a nested list cut short and a budget that reaches the
  floor mid-cycle are each an entry in `errors` (target: the repo or the owner), and the snapshot
  is partial. `SourceError` only when nothing is configured, `gh` cannot run or is not signed in,
  or no repo could be listed at all.
- It logs `github_collected` with the points the cycle cost and the points left, or
  `github_cycle_skipped`.

### sessions (stream S3)

Its files: `adapters/sessions.py` (a placeholder that fails loudly), `domain/sessions_config.py`
(the config's `[sessions]` section) and `tests/modules/collector/test_sessions.py`.

## Shared pieces

- Config loader (`adapters/config.py`): a TOML file on the host, outside git (D10):
  `~/.config/app-mission-control/collector.toml`, or `APP_MISSION_CONTROL_COLLECTOR_CONFIG`
  (`settings.py`), or `--config`. `docs/collector.example.toml` is an invented one. A missing or
  invalid file is a `ConfigError` whose message names the file and every problem; the commands
  print it and exit 2.
- Sender (`adapters/http.py`): one `PUT <app_url>/api/snapshots/<source>` as JSON. Any answer but
  a 2xx raises: `SnapshotRejectedError` (the app refused it; the status and its reason) or
  `AppUnreachableError` (no answer, or a 5xx).
- Command runner (`adapters/command.py`): runs a host command without a shell and with no input,
  and answers with its exit code, stdout and stderr. A command that cannot be started or does not
  finish in time is a `CommandError`.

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
