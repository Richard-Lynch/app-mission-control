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

`adapters/github.py` and `adapters/sessions.py` are placeholders that fail loudly. A source stream
replaces its own file's `collect` (the `SnapshotSource` port, `ports/outbound.py`): it returns a
`Collection` (the snapshot's `data`, `complete`, `errors`), or None to send nothing this cycle
(D14), or raises `SourceError` when nothing could be collected. The service builds the envelope,
sends it and reports; `module.py` already lists both sources. A source's own options go in its own
section of the config (`GithubConfig`, `SessionsConfig` in `domain/models.py`).

## Shared pieces

- Config loader (`adapters/config.py`): a TOML file on the host, outside git (D10):
  `~/.config/app-mission-control/collector.toml`, or `APP_MISSION_CONTROL_COLLECTOR_CONFIG`
  (`settings.py`), or `--config`. `docs/collector.example.toml` is an invented one. A missing or
  invalid file is a `ConfigError` whose message names the file and every problem; the commands
  print it and exit 2.
- Sender (`adapters/http.py`): one `PUT <app_url>/api/snapshots/<source>` as JSON. Any answer but
  a 2xx raises: `SnapshotRejectedError` (the app refused it; the status and its reason) or
  `AppUnreachableError` (no answer, or a 5xx).

## Shape

- `domain/`: `models.py`, the config file, `Collection` and the run report.
- `ports/`: `inbound.py`, the use cases; `outbound.py`, `ConfigLoader`, `SnapshotSource`,
  `SnapshotSender` and their errors.
- `application/`: `service.py`. Framework-free.
- `adapters/`: `cli.py`, `config.py`, `http.py`, and one file per source.
- `module.py`: wires the service to its commands; `registry.py` lists it.

## Rules

`make lint` enforces them: domain < ports < application < adapters inside the module; no framework
in `domain` or `application`; other modules only through their `ports` and only as declared in
`depends_on`; `common` freely.
