<!-- Seeded by template-core: this file is yours. -->
# app-mission-control (web)

One screen over workstreams, agent sessions and teams, issues, milestones and PRs

The React app: `src/main.tsx` mounts `src/App.tsx`, which shows every module in `src/modules/`
(each one's `index.tsx`). Run everything through `make` from the repo root (`make` lists the
targets; the web ones start with `web-`). The dev server runs whenever the devcontainer does:
`make urls` prints its address.
