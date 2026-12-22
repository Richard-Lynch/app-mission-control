<!-- Seeded by template-core: this file is yours. -->
# app-mission-control

One screen over workstreams, agent sessions and teams, issues, milestones and PRs

Generated from [template-core](https://github.com/Richard-Lynch/template-core):
`.copier-answers.yml` records the version and answers; Renovate opens a PR for each template release
(or `make update` takes it locally, and `make drift` says whether you are behind). Start with
[REPO.md](REPO.md), the map of this repo.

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
