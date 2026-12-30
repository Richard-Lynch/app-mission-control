<!-- Seeded by template-core: this file is yours. -->
# AGENTS.md

Rules for any agent working in app-mission-control.

## Find your way: REPO.md → PURPOSE.md → MODULE.md

Read the docs before the code. Three kinds of doc describe this repo, each with validated YAML
frontmatter (a flat subset: `key: value` or `key: [a, b]`, one per line):

- **`REPO.md`** (root): what the repo is, its stacks and entrypoints, and an index of every
  directory and module (between the `dk:index` markers; generated, never edited by hand).
- **`PURPOSE.md`** (every top-level directory): what the directory is for, who owns it (`template`
  or `project`) and whether it is committed.
- **`MODULE.md`** (every module under `python/src/<package>/modules/`): what the module does, its
  status, the interfaces it serves and `depends_on`, the other modules it may import.

## Rules

- **`make <target>` is the only entrypoint**, on the host and inside the devcontainer alike: on the
  host it runs the target in this checkout's devcontainer (starting or rebuilding it if needed).
  Never install tools on the host. `make check` is the gate: run it before declaring work done.
- **Git:** edit, commit and push from the host; the hooks run in the devcontainer. Work on a branch
  and open a PR (`gh pr create`): `main` only accepts squash-merged PRs with green CI.
- **Lifecycles** (add a stack or module, take a template release, clean up...) are listed in
  `docs/template/lifecycles.md`, each with its make target and the `.claude/skills/template-*`
  skill that drives it: use them rather than the tools underneath.
- **Is it the template's problem?** If a failure involves a file headed `managed by template-core`
  or `Seeded by template-core`, `dk`, the make bridge, a hook, the devcontainer, CI or a Renovate
  preset, or began with a template update, `make template-why FILE=<path>` says whose it is. Don't
  patch an owned file: report it with the `template-friction` skill (`make friction`), and work
  around it only in a project-owned place, with a comment linking the issue.
- Every development operation is a make target (`make` lists them). Add this project's own to
  `project.mk`, with a `## ` description; never edit the template-owned `Makefile` or `stack.mk`.
- **Ownership.** Files headed `managed by template-core` are the template's: never edit them here;
  change the template and take it with `make update`. Files headed `Seeded by template-core` (this
  one, README.md, REPO.md, the config overlays such as `python/ruff.toml`) were written once and
  are yours. Answers change through `make update ARGS="-d <question>=<value>"`.
- **Modules:** each group of related capabilities is a module under
  `python/src/app_mission_control/modules/<name>/` (`domain/`, `ports/`, `application/`, `adapters/`,
  `MODULE.md`; domain < ports < application < adapters).
  Add one with `make module NAME=notes [KIND=feature] DESCRIPTION="..."` (never by hand; `make
  module` alone lists the kinds): it renders `python/scaffold/<kind>/`, registers a module that
  serves interfaces in `registry.py`, records its kind in MODULE.md, and passes `make check` as made.
  A module's `adapters/cli.py` commands are `app-mission-control <module> <command>`: `cli.py` mounts
  every registered module's by itself. A command-only module (admin, ops) is `make module KIND=cli`.
  The template's example module is off (`python_example` and `web_example` in
  `.copier-answers.yml`): a template update never brings it back.
- **Integrations:** talking to another system is an integration module (`make module
  KIND=integration NAME=<system>`): a port, its errors, an httpx2 adapter and a contract suite that
  the fake and every adapter run (`docs/template/python.md`). Fakes are for tests only: the app
  never falls back to one, and a missing credential fails startup.
- **Module dependencies:** a module imports `common` freely and another module only through its
  `ports`, and only if its MODULE.md lists it in `depends_on`. **Never edit `depends_on`: run
  `make deps-sync`**, which writes it from the imports (`make deps` shows the graph). A forbidden
  import (a cycle, `common` importing a module, reaching into another module's internals, a
  framework in `domain` or `application`) fails `make lint` with the file, the line and the fix.
- Python: suppressions name the rule and give a reason (`# ruff: ignore[rule-name] why`); no `Any`,
  no `cast`. Dependencies: `make python-add ARGS=<pkg>` (respects the cooldown), then commit
  `python/uv.lock`. Patterns for typing and pydantic: `docs/template/python.md`.
- **Web modules** (`web/src/modules/<name>/`) are hex: `domain/` (zod schemas) < `ports/` <
  `adapters/` (over the owned `src/common/http.ts`), `ui/` on the ports, fakes in `test/` for tests
  only, `module.tsx` wiring them; ESLint holds the layers. Add one with `make module NAME=notes`
  (never by hand): it renders python's half and web's. `App.tsx` shows the `workstreams` module
  alone, by name: a new web module is added to its glob on purpose.
  Suppressions name the rule and give a reason (`// eslint-disable-next-line rule -- why`); no
  `any`, no `as` where a zod schema or a type guard does. Dependencies: `make web-add ARGS=<pkg>`
  (exact version, respects the cooldown), then commit `web/pnpm-lock.yaml`. Notes:
  `docs/template/web.md`.
- Scripts are Python (stdlib where possible); shell only where clearly better.
- Session output and scratch files go in `logs/` (gitignored); local datasets in `data/`.
- The app's MCP server is in `.mcp.json` (stdio bridge to this checkout's server); `make urls`
  prints the HTTP address. Never hardcode a host port: the dev servers' ports are Docker-assigned.
  The one fixed port is the local run's, `LOCAL_PORT` in `project.mk` (design D13), and nothing
  else names it.
- **The local run** (`local/`, `make local-up`, `make local-down`) is this project's own Compose
  project: the production image plus the built web app, on loopback only, with no credential.
  `make e2e` tests it end to end and runs with `make smoke`, which CI requires. This Mac's resources come from
  its `system` service (design D21): a change to `mac_probe.py`, a comment included, means a new
  authorized_keys line on the Mac, so say so in the PR. The collector
  (`make collect`, `make collect-watch`) runs on the host and sends to it. Its GitHub half can
  run as the local run's own `collector` service instead (design D20): `make collector-tokens`
  writes one read-only token per owner from a 1Password Environment to a directory outside the
  repo, and only that service mounts it. The app's container never holds a credential, and a
  token never goes in the repo, the image, the Compose file, an environment variable or a log.
