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
  and carries no text taken from the request: not a value, not a field's name that is not the
  contract's, not the tag of a wrong `source` (`validation.py`, for every route of the app).
- Ingest's limits (`domain/limits.py`), each a 422 in fixed words: a ref's number has 10 digits at
  most, and an issue or a session has at most 100 ancestors in its snapshot (a chain that loops is
  refused too). A PR that leaves its `head_repo` key out is refused the same way (null is an
  answer, a missing key is not), and so is a sessions snapshot that leaves its `state_unknown`
  count out or sends it as null (design D16: 0 is an answer, null is not). They are held at
  `put`, not in the models, so what the store already holds is still read: a snapshot stored
  before `head_repo` or `state_unknown` existed loads, with null for it.
- A count about sessions (`state_unknown`, a session's `pending_approvals`) is a JSON integer
  from 0 to 1,000,000 (`SessionCount`, `MAX_SESSION_COUNT` in `domain/models.py`): a boolean, a
  string or a number with a fraction part is refused, never read as a count, and a larger number
  is refused too: the bound is far below where a reader's integers stop being exact, so nothing
  is stored that a reader then refuses (design section 4.2).
- The models hold what a sessions tool prints to a shape (design D17): an account, a session's
  id and its parent are plain short names, a name is one short line that is not a path, a branch
  has no character git refuses and is capped (the cap and the control-character rule are the
  contract's own, tighter than git's). The patterns are in `domain/models.py`, published in the
  API's and the tools' schemas, and written to read alike in pydantic's engine and in Python's
  `re` under a full match; under a search (`re.search`, as a JSON Schema validator in Python
  uses) Python's `$` also matches before a final line break, so a value ending in one passes
  there and not here.
- `GET /api/snapshots` (and `<app> snapshots list`) lists each source as `reported`, `absent` or
  `unreadable`, with `collected_at`, `received_at`, `complete`, `errors` and item counts (the
  length of each list of `data`; `state_unknown` is no list and is not among them).
- No MCP tools: ingest is not an agent's tool, and what an agent reads is `workstreams`'.

## The contract

`domain/models.py` is the snapshot contract, schema 1: the envelope and the `github`, `sessions` and
`system` data. Other modules import it from `ports/models.py`; an invented example of each source is in
`contract/examples/`. A change to a shape is a change to that file, the examples and the design.

## Shape

- `domain/`: `models.py`, the contract; `limits.py`, what ingest refuses beyond it.
- `ports/`: `inbound.py`, the use cases (`put`, `sources`, `latest`, which the read model calls);
  `outbound.py`, the `SnapshotStore` port; `models.py`, the contract for other modules.
- `application/`: `service.py`, the use cases over the store and the clock.
- `adapters/`: `rest.py`, `cli.py`, and `json_store.py`, the store as one JSON file per source in
  the directory `APP_MISSION_CONTROL_SNAPSHOTS_DIR` names (`settings.py`). A write is atomic and durable (a
  temporary file, synced, then renamed, then the directory synced); building the store removes
  the temporary files unfinished writes left, unless a write is in progress: a write holds a
  shared lock on the directory and a start removes only while it holds the lock alone, so no
  file's age is read (design D18); a file that is not a schema-1 snapshot of its source is
  reported as unreadable, never as absent.
- `module.py`: `build_service` (one service, which `registry.py` shares with `workstreams`) and
  `build_module`.

## Rules

`make lint` enforces them: domain < ports < application < adapters inside the module; no framework
in `domain` or `application`; other modules only through their `ports` and only as declared in
`depends_on`; `common` freely.
