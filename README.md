<!-- Seeded by template-core: this file is yours. -->
# app-mission-control

One screen over workstreams, agent sessions and teams, issues, milestones and PRs

Generated from [template-core](https://github.com/Richard-Lynch/template-core):
`.copier-answers.yml` records the version and answers; Renovate opens a PR for each template release
(or `make update` takes it locally, and `make drift` says whether you are behind). Start with
[REPO.md](REPO.md), the map of this repo.

The design, the contract and the delivery plan: [docs/design/mission-control-v1.md](docs/design/mission-control-v1.md).

## How it fits together

A collector on the host builds one snapshot per source (GitHub through `gh`, agent sessions through
`ccs`) and sends it to the app; the app holds no credentials, keeps the latest snapshot of each
source, and serves what it joins from them as REST, MCP tools and a web app.

| Module (python)  | What it does                                                             |
| ---------------- | ------------------------------------------------------------------------ |
| `snapshots`      | the snapshot contract (schema 1), `PUT /api/snapshots/{source}`, `GET /api/snapshots`, the JSON-file store |
| `workstreams`    | the read API's contract and its five routes and MCP tools (`/api/workstreams/...`) |
| `collector`      | the host-side command line: config loader, sources, sender               |

The contract is code: the pydantic models of those two modules, with one invented example per
snapshot source and per read endpoint in [contract/examples/](contract/PURPOSE.md) that the python
and the web tests both read. Every request passes the request guard
(`python/src/app_mission_control/guard.py`): the app answers only to the hosts in
`APP_MISSION_CONTROL_ALLOWED_HOSTS` (default: `127.0.0.1` and `localhost`), refuses a foreign
`Origin`, takes writes as JSON only, and never sends a CORS header.

## Collector (on the host)

The collector is the one part that runs on the host, where `gh` and `ccs` are signed in. It needs
only `uv`, which every template-core repo already needs:

```bash
make collect ARGS=--help   # what it takes; the first run builds its environment
make collect               # one snapshot per source, sent to the app
make collect-watch         # the same, every interval_s of the config
```

Underneath, that is one command, run from the checkout's root:

```bash
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/app-mission-control/collector-venv" \
  uv run --project python --locked --no-dev app-mission-control collector run --help
```

It installs this package at `python/uv.lock`'s versions into an environment of its own, outside the
checkout, so the devcontainer's environment (`/opt/venv`, inside the container) is never touched
and no `python/.venv` appears; `--locked` fails rather than rewrite `uv.lock`.

Its config is a TOML file on the host, outside git, because it names real owners and repos:
`~/.config/app-mission-control/collector.toml` (or `APP_MISSION_CONTROL_COLLECTOR_CONFIG`, or
`--config`). Copy [docs/collector.example.toml](docs/collector.example.toml), an invented one, and
check yours with `uv run ... app-mission-control collector config`. A missing or invalid file is an
error that names the file.

`make collect` exits 1 when a source failed. What each source does, one entry per source:

- `github`: `make collect ARGS="--source github"`. It needs the `gh` CLI signed in on the host and
  nothing else, and it only reads (GraphQL queries and REST GETs through `gh api`; no token is
  read, passed on or logged). For the owners and repos in the config's `[github]` section it sends
  repos, milestones, issues and PRs as design section 4.1 scopes them. It lists every repo with
  its open counts first and details only those with open items or activity in the last 14 days,
  one after another (D14). GitHub's rate limit is shared with everything else that uses `gh`: a
  cycle that starts below `rate_limit_floor` (1,000 points) is reported as skipped and sends
  nothing, and what a cycle cost is logged (`github_collected`). A query that fails, or a list
  shorter than GitHub counted, is named in the snapshot's `errors` and the snapshot is sent as
  partial; the run exits 1 only when nothing could be collected or the app did not store it.

- `sessions`: `make collect ARGS="--source sessions"` reads every account's agent sessions from
  `ccs` (agent-sessions; two read-only commands, `ccs list --json --all` and `ccs crew pending
  --json`) and sends the live ones and those that ended in the last 7 days, with crew lineage, and
  the GitHub repo and branch that git reports in each session's working directory. Only metadata
  leaves the host: no prompt or reply text and no path (a directory is sent as its name). The
  `[sessions]` attach rules of the config pick a session's epic by its name, repo, account or
  branch. When an account, some sessions or the approvals cannot be read, what was read is still
  sent, marked partial, with the reason in its `errors`. When `ccs` is missing or gives no
  listing at all, nothing is sent and the source is reported as failed: the app keeps the last
  snapshot, which goes stale.

## Develop

Host needs: docker (with compose), python3 and node (for the devcontainer CLI). Everything else runs
in this checkout's devcontainer, the same one CI uses. Each checkout and git worktree gets its own.

```bash
make bootstrap # once, after `copier copy`: git init, devcontainer, first commit, GitHub repo, CI
make up         # build/start the devcontainer (postCreate: `make setup` = deps + git hooks)
make            # list targets; on the host every target runs in this checkout's container
make check      # the gate: every hook and linter, types, tests
make fix        # format + autofix
make clean      # remove all this checkout made in Docker (`make down` keeps the volumes)
make serve      # dev server (REST /api, OpenAPI /docs, MCP /mcp); `make urls` prints its address
make module NAME=notes  # add a module: its interfaces, tests and MODULE.md, registered
make deps       # each module's declared and actual dependencies (`make deps-sync` updates them)
make smoke      # build the prod image and probe it
make web-test   # the web app's tests (its dev server runs whenever the devcontainer does)
make urls       # host addresses of the dev servers (ports are Docker-assigned per checkout)
```

Every lifecycle (add a stack or a module, take a template release, clean up) is a make target
with a Claude Code skill: [docs/template/lifecycles.md](docs/template/lifecycles.md).

Commit and push as usual from the host or the container: the git hooks run in the devcontainer.
`main` is protected: changes land by squash-merged PR once CI is green. Repository settings
(rulesets, environments, Pages) are code in `.github/`: `make repo-check`, `make repo-apply`.

## MCP

Claude Code picks up this checkout's MCP server from `.mcp.json`: a stdio bridge that starts the
devcontainer and dev server if needed. No URL or port to configure, in any worktree. The endpoint
has no authentication: do not expose it beyond development.
