---
# Validated frontmatter (a flat YAML subset). Never edit `depends_on` by hand: `make deps-sync`
# writes it from the code's imports, so a new dependency shows up as a reviewed diff here.
name: snapshots
summary: "Validate, store and list the latest snapshot each collector source sent."
owner: project
status: active
depends_on: []
interfaces: [rest, cli]
scaffold: python/feature@v2.1.0
---

# Snapshots

Validate, store and list the latest snapshot each collector source sent (design section 4).

- `PUT /api/snapshots/{source}` stores a valid snapshot whole, replacing the previous one. An
  unknown schema, a source that differs from the path or a body that fails the contract is a 422;
  the request guard answers a content type that is not JSON with a 415 and a body over the cap with
  a 413. Nothing is stored in any of those cases. A 422 names what is wrong and where, bounded,
  and never sends a value of the request back (`validation.py`, for every route of the app).
- Ingest's limits (`domain/limits.py`), each a 422 in fixed words: a ref's number has 10 digits at
  most, and an issue or a session has at most 100 ancestors in its snapshot (a chain that loops is
  refused too). They are held at `put`, not in the models, so what the store already holds is
  still read.
- `GET /api/snapshots` (and `<app> snapshots list`) lists each source as `reported`, `absent` or
  `unreadable`, with `collected_at`, `received_at`, `complete`, `errors` and item counts.
- No MCP tools: ingest is not an agent's tool, and what an agent reads is `workstreams`'.

## The contract

`domain/models.py` is the snapshot contract, schema 1: the envelope and the `github` and `sessions`
data. Other modules import it from `ports/models.py`; an invented example of each source is in
`contract/examples/`. A change to a shape is a change to that file, the examples and the design.

## Shape

- `domain/`: `models.py`, the contract; `limits.py`, what ingest refuses beyond it.
- `ports/`: `inbound.py`, the use cases (`put`, `sources`, `latest`, which the read model calls);
  `outbound.py`, the `SnapshotStore` port; `models.py`, the contract for other modules.
- `application/`: `service.py`, the use cases over the store and the clock.
- `adapters/`: `rest.py`, `cli.py`, and `json_store.py`, the store as one JSON file per source in
  the directory `APP_MISSION_CONTROL_SNAPSHOTS_DIR` names (`settings.py`). A write is atomic and durable (a
  temporary file, synced, then renamed, then the directory synced); building the store removes
  the temporary files unfinished writes left (over a minute old); a file that is not a schema-1 snapshot of its source is
  reported as unreadable, never as absent.
- `module.py`: `build_service` (one service, which `registry.py` shares with `workstreams`) and
  `build_module`.

## Rules

`make lint` enforces them: domain < ports < application < adapters inside the module; no framework
in `domain` or `application`; other modules only through their `ports` and only as declared in
`depends_on`; `common` freely.
