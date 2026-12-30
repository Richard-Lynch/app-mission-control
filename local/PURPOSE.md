---
name: local
purpose: The local run - the production image serving the API and the built web app from one loopback origin, its optional GitHub collector and system services, and its end-to-end test.
owner: project
committed: true
contents: [compose.yaml, compose.e2e.yaml, Dockerfile, Dockerfile.dockerignore, collector.py, system.py, mac_fake/, e2e.py, github_fake.py, browser.py, screenshots.py]
---

# local

The local run of mission control (design section 7, D13): a Compose project of this project's own,
separate from the devcontainer's (the root `compose.yaml`, which the template owns).

| File                      | What it is                                                                                  |
| ------------------------- | ------------------------------------------------------------------------------------------- |
| `compose.yaml`            | the `app` service: one loopback-only port, the request guard pinned to it, a named volume; and, in the `collector` profile, the `collector` and `egress` services (design D20); and, in the `system` profile, `system` and `system-egress` (design D21) |
| `compose.e2e.yaml`        | laid over `compose.yaml` by the end-to-end test alone: no restart policy, the test's `browser` service its invented GitHub (`github-fake`) and its invented Mac (`mac-fake`) |
| `collector.py`            | the host's side of the collector service: `make collector-tokens`, and the part of `make local-up` that starts the service or says it is off |
| `system.py`               | the host's side of the system service: `make system-authorized-key`, and why `make local-up` leaves the service off |
| `mac_fake/`               | the end-to-end test's invented Mac: an sshd, and `top`, `vm_stat`, `sysctl` and `ccs` printing invented numbers |
| `github_fake.py`          | the end-to-end test's invented GitHub: the three requests the collector makes, answered per token |
| `Dockerfile`              | the production image of `python/Dockerfile`, plus an ssh client, the built web app and the volume's directory |
| `Dockerfile.dockerignore` | cuts that build's context down to `web/dist`                                                |
| `e2e.py`                  | the end-to-end test: `make e2e`, and part of `make smoke`, which CI requires                |
| `browser.py`              | what the test drives its headless browser with: the DevTools protocol over a pipe, standard library only |
| `screenshots.py`          | `make screenshots`: copies the test's screenshots from `logs/e2e/` over `docs/screenshots/` |

- `make local-up` builds the web app (in the devcontainer), builds the image and starts it at
  `http://127.0.0.1:8642`; `make local-down` stops it and keeps the volume. The port is `LOCAL_PORT`
  in `project.mk`, the one place it is defined: `make collect` sends there by default.
- The run is the machine's, not a checkout's: its project is `app-mission-control-local` whichever
  checkout starts it, so there is one dashboard and one volume of snapshots.
- The local run's restart policy is `unless-stopped`, written in `compose.yaml`: no variable in
  the environment changes it.
- `make e2e` runs the same Compose file under a name of the checkout's own, with
  `compose.e2e.yaml` laid over it: no restart policy. Its port is worked out from that name (one
  of 1,000), so two checkouts rarely share one; when they do, the second to start fails on a port
  in use. It removes what it made when it ends or is interrupted; a run killed outright leaves a
  container that stops itself within ten minutes, and the checkout's next run removes it. The
  timer that stops it is set as soon as the container has started, before the wait for it to be
  healthy.
- `make e2e` also opens the built web app in a headless Chromium (the `browser` service of
  `compose.e2e.yaml`: a pinned image, pulled by the test, in the app's network; the local run's
  own file does not name it) on a 360 px screen, with the examples and with an invented backlog
  of hundreds of attention rows whose names have nowhere to break (every view with the backlog),
  and fails if anything reaches outside the screen, or if a repo's name in the table of the
  examples' overview is broken inside a word (design W9). Then it lays a whole owner's worth
  of invented data over that (`add_wide` in `e2e.py`: about 2,000 issues, 1,100 pull requests,
  120 sessions, 50 milestones and 50 workstreams over 70 repos, the size the collector was
  measured at, design D19) and holds every view to it at 360 and 1280 px: the pull requests view
  opens folded with its groups listed on the first screen, the overview's workstream cards start
  within two screens, filtered views open from their addresses, a fold pressed open is in the
  address and open after a reload, a long group folded back leaves
  focus on its button and the button on the screen, and a collection with 84 errors puts five in the banner and the rest behind one
  button, with the pull requests view's groups still listed on the first screen (design W11 to
  W13). The image's pull is bounded (180 s a try, two
  tries), and a failed pull names the registry. It writes the examples' pages as screenshots to
  `logs/e2e/` (only that run's: an earlier run's are removed first).
- The times in the screenshots are fixed for the shot. A page is measured as the app serves it;
  then it is loaded once more for its screenshot alone, with a script run before the page's own
  code (`STEADY` in `e2e.py`) that stands the page's clock at the moment the read examples were
  answered (`2026-01-01T12:01:00Z`), moves the times in the API's answers back to the examples'
  own, and gives each source the age the examples say (60 s and 30 s). So a screenshot shows
  what `contract/examples/read-*.json` say ("Collected 1 min ago", "Collected 30 s ago",
  "Checked 0 s ago", "Due 2026-02-01"), laid out by the app's own code, and is the same bytes
  whenever it is taken.
- `make e2e` fails when `docs/screenshots/` is not that run's screenshots, byte for byte, naming
  each file that differs, is missing or is no longer made: with `make smoke` that is CI, on every
  PR. So a change to an example or to the look of the overview or of a workstream cannot leave
  the committed screenshots behind.
- **`make screenshots` refreshes `docs/screenshots/`**: it runs the same test, told not to hold
  the committed screenshots to itself (`E2E_SCREENSHOTS=refresh`), then copies that run's
  screenshots over the committed ones, removes one the run no longer makes, and names each
  file as `added`, `updated`, `removed` or `unchanged`. Look at the ones that changed, then
  commit them. On a tree that has not changed it reports `0 of 8 changed`.
- What the check costs: `smoke` is required, so a PR that changes what those two pages show
  must carry the refreshed screenshots. That includes a PR nobody wrote by hand: a Renovate
  bump of the browser image (`compose.e2e.yaml` pins it by digest) or of a web dependency
  that moves a pixel fails `smoke`, and Renovate cannot refresh. A person or an agent does:
  1. `git fetch origin && git switch <the PR's branch>` (in a worktree of its own);
  2. `make screenshots`, and look at each file it names as changed (`git diff --stat` lists
     them; open the images): the change should be what the bump explains;
  3. `git add docs/screenshots && git commit -m "docs: refresh the screenshots"`, then
     `git push`.
- Both the check and `make screenshots` print a line per screenshot with a short hash (12 hex
  digits of SHA-256) of the bytes written and of the bytes committed, whether or not they
  differ. When CI fails the check and `make screenshots` on the same commit reports
  `0 of 8 changed`, compare the two logs' `written` hashes. Equal `committed` hashes and
  different `written` ones mean the two machines lay the same tree out to different bytes
  (CI is amd64; a Mac's Docker is arm64), not that the tree is behind. So far they have agreed.
  The way out then, and only then: set `HOLD_COMMITTED_SCREENSHOTS = False` in `e2e.py`, with
  a comment that links an issue for it. The difference is then printed as a warning in every
  run and fails none, until the cause is found and the switch is set back. It is in the
  project's own file, so no workflow is edited.
- **The collector service** (design D20, the README's "Collect GitHub without the host"):
  `collector` runs the GitHub source's watch from the image the `app` service builds (named
  `<project>-app`, never pulled), and `egress`, from that image too, is its one
  way out, a proxy that tunnels to `api.github.com:443` and nothing else. Both are in the
  Compose profile `collector`, which `collector.py up` (the second step of `make local-up`)
  turns on only when the host has a token directory with a token in it and a config file;
  otherwise it starts the app alone, removes a collector an earlier start left, and prints
  `collector: off` with the reason. It hands Compose five values, all paths and ids, never a
  token: the config file's directory and name, the token directory, and the host user's uid and
  gid (the service runs as that user, so that user's `0600` files can be read through a bind
  mount on Linux). Both directories are mounted read-only and never created by Docker.
  `make collector-tokens` (`collector.py tokens`) fills the token directory from a 1Password
  Environment: it runs `collector.py write` inside `op run --environment`, the one process
  that is handed the tokens. The directory is that command's own: it lists what it wrote there
  and removes nothing else. `make local-down` stops the services of that profile too.
- `make e2e` ends with the collector service (`check_collector`): it starts `github-fake`,
  `egress` and `collector` in the test's own project, with an invented config and tokens under
  `logs/e2e-collector/` (removed when it passes), each container on the same timer as the app.
- The app holds no credential and mounts nothing of the host. The image runs as the production image
  does: no dev server, no source mount, a read-only root filesystem, a non-root user.
- `python/Dockerfile` is the template's and is not edited: `compose.yaml` builds it as it is (the
  `api` service, never started) and `Dockerfile` here starts from that image.
