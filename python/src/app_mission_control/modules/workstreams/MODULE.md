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

## The contract, and what is not here yet

`domain/models.py` is the read API's contract: every shape of section 5. One invented example per
endpoint is in `contract/examples/`, and `tests/test_contract_examples.py` holds them to the models
and to the snapshot examples they were joined from.

`application/service.py` is scaffolding: every query answers a valid response with the real
`freshness` and an empty payload, and nothing is a workstream yet (A2 is a 404). The join, the
attention rules and the trees are the read-model stream's: it fills in the service's five methods,
and should make it answer the `read-*` examples for the `snapshot-*` examples at the time
`contract/PURPOSE.md` names. A stored snapshot that is unreadable is a 503 (a tool error over MCP),
never empty data.

## Shape

- `domain/`: `models.py`, the contract. It builds on the snapshot contract through the `snapshots`
  module's `ports/models.py`.
- `ports/`: `inbound.py`, the five queries. No driven port of its own: it reads the latest
  snapshots through the `snapshots` module's inbound port, and the time through `common`'s clock.
- `application/`: `service.py`.
- `adapters/`: `rest.py`, `mcp.py`, `cli.py`, one function per query, sharing its name.
- `module.py`: wires the service over the snapshots service `registry.py` hands it; `settings.py`
  reads `APP_MISSION_CONTROL_WORKSTREAMS_STALE_AFTER_S` (default 900).

## Rules

`make lint` enforces them: domain < ports < application < adapters inside the module; no framework
in `domain` or `application`; other modules only through their `ports` and only as declared in
`depends_on`; `common` freely.
