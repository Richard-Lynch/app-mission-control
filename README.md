<!-- Seeded by template-core: this file is yours. -->
# app-mission-control

One screen over workstreams, agent sessions and teams, issues, milestones and PRs

Generated from [template-core](https://github.com/Richard-Lynch/template-core):
`.copier-answers.yml` records the version and answers; Renovate opens a PR for each template release
(or `make update` takes it locally, and `make drift` says whether you are behind). Start with
[REPO.md](REPO.md), the map of this repo.

The design, the contract and the delivery plan: [docs/design/mission-control-v1.md](docs/design/mission-control-v1.md).

## What it is

A dashboard, read mostly on a phone, that answers without opening GitHub or a terminal: which
workstreams are in flight and how far along, what needs you or is stuck, which agent sessions and
teams are running and on what, where each milestone is, and which pull requests are green, red or
waiting. It is read-only: it never changes an issue, a PR or a session.

**Long lists fold, and every list has filters.** At a whole owner's volume (about 1,100 pull
requests, 1,800 issues, 130 things that need you) each view still opens on a readable first screen
(design W11 to W13):

| Where | What folds | Filters |
| --- | --- | --- |
| Overview | The attention list is grouped per rule, what needs you first. A group of more than 5 is one line with its count until you open it; a shorter one is open, and so is the one group a filter to its rule leaves, up to 50 items. | Rule, and owners or repos (the scope). |
| Pull requests | The groups are listed first, with their counts. A group of more than 5 shows its first 3 rows; what was merged or closed in the last 14 days always opens folded. A group shown in full can be folded back from above its rows or under them, and you are left at that group, with its button on the screen. | Repo, state (open, draft, merged, closed), author, checks, review, and words in the title or ref. |
| Milestones | Nothing: one row a milestone. | Repo, and open or closed. |
| Sessions | Nothing: the tree is the point. | State and account. |
| The banner, on every view | A source's errors beyond the first 5, behind a button that says how many more. | |

Filters combine, and the line under them says how many rows match of how many and offers
one link that clears them. Filters that match nothing say so and say how many rows they hide.
Filters and folds live in the address (`#/pulls?repo=acme%2Frocket&checks=failing&open=ready`),
so a view as you left it can be bookmarked or sent, and survives a reload and the 30-second
refresh; anything in an address that the view does not know is ignored. Nothing is hidden
without its number, and none of it changes what is collected: the app is still read-only.

## Run it

Host needs: docker (with compose), python3, node (for the devcontainer CLI) and `uv`; for real
data, the `gh` and `ccs` command lines, signed in.

```bash
make local-up        # build and start it; prints http://127.0.0.1:8642
make collect         # send it one snapshot per source (GitHub, sessions) from this host
make collect-watch   # the same, repeated: GitHub every 15 minutes, sessions every minute
make local-down      # stop it; the last snapshots are kept
```

| Step | What happens |
| --- | --- |
| `make local-up` | Builds the web app, builds the production image with it inside, and starts one container that serves the API and the web app from one address: <http://127.0.0.1:8642>. The first run also builds this checkout's devcontainer, which takes a few minutes. |
| Configure | Copy [docs/collector.example.toml](docs/collector.example.toml) to `~/.config/app-mission-control/collector.toml` and name the GitHub owners or repos to scan. That file names real repos, so it lives on the host, outside git. See [Collector](#collector-on-the-host). |
| `make collect` | Runs both collectors once on the host, where `gh` and `ccs` are signed in, and sends what they gather to the app. Reload the page. |
| `make collect-watch` | Keeps collecting until interrupted, each source on its own interval, and keeps going when a round fails or raises: an error nothing expected is logged by its type and location, never with its message or a traceback, by whichever handler meets it (`collection_crashed` in a round, `watch_cycle_raised` around one), and that source tries again after its interval. Reports go to stdout, one JSON line a round, and logs to stderr. The other log lines and a report's `detail` are for the host only and can hold more: the app's address, an HTTP client's error text, the system's reason a command did not start, and up to 500 characters of what the sessions tool wrote to stderr. None of that is sent in a snapshot. Stopped by SIGTERM or SIGHUP, as by an interrupt, the collector first kills the `gh` or `ccs` command it is running (so does `make collect`), then exits with 128 plus the signal's number; a second signal ends a stop that is still cleaning up. Nothing is installed to run it permanently: that is a Mac configuration change, tracked separately. |
| `make local-down` | Stops and removes the container. The snapshots stay in a Docker volume (`app-mission-control-local_snapshots`), so the next `make local-up` shows them again, with their age. |

**The address.** The port is 8642 unless you set `LOCAL_PORT` (in the environment, or
`make local-up LOCAL_PORT=9000` with the same on `make collect`); it must be digits and nothing
else, or `make` stops before running anything. It is defined once, in
`project.mk`, and the collector sends there by default, so the two agree. An address you export
as `APP_MISSION_CONTROL_COLLECTOR_APP_URL` is left as it is, whatever characters it holds:
`make collect` sends there instead, and a config file's own `app_url` wins over both. The local run belongs
to the machine, not to a checkout: whichever checkout starts it, it is the same container, port
and volume.

**Loopback only.** The port is published on `127.0.0.1` and nowhere else: nothing off this machine
can reach it, and there is no login in front of it, so do not publish it more widely. The app also
answers only to its own origin (`127.0.0.1:8642` and `localhost:8642`): a request with another
`Host`, or an `Origin` from another site or port, is refused, and no CORS header is ever sent.

**What the app holds, and what it does not.**

| It holds | It never holds |
| --- | --- |
| The latest snapshot of each source, and only the latest: a new one replaces the old one whole. No history. | Credentials. The app's container has no token and no access to GitHub or to the host: a collector does the reading and pushes the result in, on the host or, for GitHub, in a container of its own that alone holds read-only tokens ([below](#collect-github-without-the-host-the-collector-service)). |
| Metadata only: repos, milestones, issues and pull requests (titles, states, labels, links, check and review state), and agent sessions (name, account, state, repo, branch, lineage, times). | Prompt text, replies or transcripts of any session, and host paths: a working directory is sent as its name only. |

`make e2e` checks all of this against the built image with invented data (it runs with
`make smoke`, which CI requires): every view's API answers, the web app is served, a foreign
`Host` or `Origin` is refused, the port is loopback only, the container's environment names no
credential, and the snapshots survive a restart. It also opens the web app in a headless browser
on a 360 px screen, with a long invented attention list and then a whole owner's worth of
invented data, and fails if anything reaches outside the screen, if the pull requests view does
not open folded with its groups on the first screen, if the overview's workstream cards start
more than two screens down, or if the banner lists more than five of 84 errors before its button. The browser is a pinned image the test pulls and runs itself: nothing is installed for
it. The screenshots in `docs/screenshots/` are a copy of the ones that run writes to `logs/e2e/`, with
the times in them fixed for the shot: the run fails when the two differ, and `make screenshots`
refreshes the copy (look at what changed, then commit it; a dependency bump that moves a pixel
needs the same, on its branch: `local/PURPOSE.md`).

### Collect GitHub without the host: the collector service

`make collect-watch` needs a terminal left open. The local run can do the GitHub half itself: a
`collector` service beside the app that reads GitHub on the config's `[github] interval_s` and
sends to the app, with a restart policy, so the dashboard refreshes with nothing running on the
host. It needs one read-only token per owner; the app's own container still holds none.
Sessions exist only on the host and still come from `make collect-watch ARGS="--source sessions"`.

```bash
make collector-tokens   # each owner's token, from a 1Password Environment to the token directory
make local-up           # now also starts the collector; says "collector: on" or why it is off
```

| Step | What to do |
| --- | --- |
| 1. Make the tokens | On GitHub: Settings, Developer settings, Fine-grained tokens. One token **per owner** whose repos the config scans (your account, and each organisation: a fine-grained token reaches one owner only). Resource owner: that owner. Repository access: all repositories, or the ones you scan. Permissions: the table below, all **read-only**. Give it an expiry. |
| 2. Store them | Put them in 1Password first, in one 1Password Environment (the app: Developer, View Environments): a variable per owner, named as you like (letters, digits and `_`, not starting with a digit), its value that owner's token. The token is then never typed or pasted anywhere else. |
| 3. Name them | In `~/.config/app-mission-control/collector.toml`, a `[github.tokens]` table: the Environment, as `environment_name = "..."` or `environment_id = "..."` (Manage environment, Copy environment ID), and under `[github.tokens.variables]` one line per owner: the owner, and the name of its variable. [docs/collector.example.toml](docs/collector.example.toml) has an invented one. The file holds names, never a token: a value that is not a variable's name, or that looks like a token, is refused without being repeated. A name must be that of exactly one Environment: with none or several of that name the command stops and says so, and the id says which. |
| 4. `make collector-tokens` | Runs one writer process inside `op run --environment <id>`, so the tokens exist as environment variables of that process alone, and it writes each to a file named after its owner (lower case), `0600`, in `${XDG_STATE_HOME:-~/.local/state}/app-mission-control/github-tokens/`. It prints which owners were written, never a token and nothing `op` wrote; an owner whose variable is missing or does not hold a token is reported and its file left as it was. **It removes the file of an owner the config no longer names**, and only files it wrote itself: it keeps a list of them in the directory (`.written-by-collector-tokens`). It needs the 1Password command line (`op`) at 2.41.0 or later, the first with `op run --environment`, unlocked: it is given no terminal to ask on. It also needs a `python3` of 3.11 or later on the host (the rest of the host tooling, `make local-up` included, runs on 3.10), and says so on an older one. |
| 5. `make local-up` | Finds the token directory and the config, and starts the `collector` and `egress` services with the app. Without a token directory, a token in it or a config file, it starts the app alone and prints `collector: off` with the reason. |

**The token directory is the command's own.** `COLLECTOR_TOKENS_DIR` names another than the
default, and the command then uses it only if it does not exist yet (it makes it, `0700`), is
empty (it says that it sets its mode to `0700`), or is one it made before. A directory that
holds anything the command did not write is refused and nothing in it is touched, and so is
the directory of the config file.

**One token for several owners: a GitHub App's.** In place of step 1's tokens, a read-only
GitHub App installed on each owner gives one token for them all, and it reads what theirs
cannot: every check with its name, and a blocked-by or closing link from one owner's private
repo to another's (seen on 2026-12-30 over two owners: no list was incomplete any more).

1. Give the App these repository permissions, all read-only: Metadata, Issues, Pull requests,
   Checks, Commit statuses, Contents (the ones it was tried with). Make it public if an owner
   is not the App's own, as GitHub lets a private App be installed only there. Being public
   gives nobody access to your repos.
2. Install it on each owner, for all repositories or the ones you scan.
3. In its settings turn on Device Flow and, under Optional features, turn off "User-to-server
   token expiration": nothing here renews a token that lasts 8 hours. A token that does not
   expire works until it is revoked, so keep the App read-only.
4. Sign in through the App's
   [device flow](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app#using-the-device-flow-to-generate-a-user-access-token)
   and put the token it gives straight into the 1Password Environment, as one variable.
5. Name that variable for every owner under `[github.tokens.variables]`, and go on from step 4
   of the table.

To revoke it: Settings, Applications, Authorized GitHub Apps, or "Revoke all user tokens" in
the App's own settings.

**Permissions of each fine-grained token** (repository permissions, all read-only; no account or
organisation permission). Start with these three and nothing else:

| Permission | Why it is on the list |
| --- | --- |
| Metadata | GitHub requires it of every fine-grained token: repos, their names and default branches |
| Issues | issues, labels, assignees, milestones, sub-issues and blocked-by |
| Pull requests | pull requests, their review state and the issues they close |

**What a personal token cannot read: the checks themselves.** The list of a pull request's
checks in a private repo needs the Checks permission. GitHub's API names it, but its support
has said that only a GitHub App can have it, not a fine-grained token
([discussion](https://github.com/orgs/community/discussions/129512)). No other
permission replaces it (seen on 2026-12-30 with tokens that could read Commit statuses and
Actions). GitHub still gives the one state it makes of all the checks, so the collector uses
that: such a pull request is shown as passing, failing or pending, with two differences. A
failing check that is hidden is not named, and a cancelled check counts as a failure. A public repo's checks
are read in full. An App's token, above, has neither difference.

**Not proved yet:** that the three permissions above are enough. The tokens tried so far held
more. A token that lacks one shows as entries in the snapshot's `errors` (the dashboard marks
GitHub partial), in fixed words such as `GitHub refused access`. Add Commit statuses only if the
pull requests of a private repo are then refused.

**What the service is given.** The directory of your config file and the token directory, both
mounted read-only, and nothing else of the host. So keep `collector.toml` in a directory of
its own (the default is), and keep the file itself there: when it is a link into another
directory (a dotfiles checkout, say), mounting it would mount that whole directory, so
`make local-up` refuses it, starts the app alone and says why. A token is in its file, in the collector's memory and in the request
header: not in the image, the Compose file, an environment variable, a log, an error or a
snapshot. `make collect` on the host does not use the tokens at all: it runs on the host's `gh`
sign-in as before.

**Where it can connect.** The collector is on a Compose network with no route off the machine.
Its only way out is the `egress` service, a small proxy that opens a tunnel to
`api.github.com:443` and refuses everything else; it holds no credential and cannot read the
TLS it carries. The collector itself refuses to start with a GitHub address that is not
`https`. That limit is Docker's, inside this Compose project: it is not a firewall on
the Mac, it trusts the machine's DNS for what `api.github.com` is, and a DNS lookup itself
still leaves the collector's network (design D20 says what is and is not enforced).

**Expiry and rotation.** A hand-made token expires silently on its date. The collector logs
each token's expiry once a cycle (`github_token_expires`, from GitHub's own answer); see it
with `docker compose --project-name app-mission-control-local logs collector`. When GitHub
refuses a token (expired, revoked), that owner's repos drop out of the next snapshot, the
dashboard shows GitHub as partial with `GitHub refused the token for this owner (HTTP 401): it
has expired or been revoked, or is not a token` against the owner, and the log says
`github_token_refused`; the other owners are still collected. To rotate:

1. make a new token on GitHub with the same owner and permissions (an App's: sign in again);
2. replace the value of its variable in the 1Password Environment with it;
3. `make collector-tokens`.

The running collector reads the new file at its next cycle, and at once after a 401: no
restart. Then delete the old token on GitHub. A token file that is missing or does not hold a
token is said in the same place, in fixed words, and never repeated. To stop collecting in the
container, delete the token directory and run `make local-up`: it removes the collector and
says it is off.

## This Mac's resources

Optional. The System view shows this Mac's CPU, load, memory, swap and disk, and how much of it
each live agent session uses; the same share is on the session's row. A container cannot see the
Mac's processes, so a service of the local run asks the Mac over SSH every 30 seconds: it sends a
small read-only probe on SSH's input and reads one line of numbers back. No script and no process
stays on the Mac; one line in `~/.ssh/authorized_keys` does. Until it is set up, `make local-up`
says `system: off` and why, and nothing else changes.

**Set it up** (Remote Login must be on: System Settings, General, Sharing):

1. **Make the key in 1Password first**, an SSH key item of type ed25519, then copy its private half
   (OpenSSH format, no passphrase) to the service's SSH directory. Use the key for this alone:

   ```bash
   mkdir -p -m 700 ~/.local/state/app-mission-control/system-ssh
   (umask 077; { op read "op://<vault>/<item>/private key?ssh-format=openssh"; echo; } \
     > ~/.local/state/app-mission-control/system-ssh/id_ed25519)
   ssh-keygen -y -f ~/.local/state/app-mission-control/system-ssh/id_ed25519
   ```

   The `echo` is there because ssh refuses a key file with no line break at its end. The last
   command prints the public half, which step 3 needs; an error there means the file is no key.
2. **Pin the Mac's own host key** beside it:

   ```bash
   awk '{print "host.docker.internal", $1, $2}' /etc/ssh/ssh_host_ed25519_key.pub \
     > ~/.local/state/app-mission-control/system-ssh/known_hosts
   ```

3. **Let the key run the probe, and nothing else.** This prints one line and writes nothing; add it
   to `~/.ssh/authorized_keys` yourself, on a line of its own (check that the line before it ends
   in a line break, or the two run together and neither the new key nor its limits are read):

   ```bash
   make system-authorized-key PUBLIC_KEY="ssh-ed25519 AAAA... mission-control"
   ```

4. **Name your Mac account** in the collector's config file, once every collector that reads the
   file is this version (an older one refuses a section it does not know):

   ```toml
   [system]
   user = "your-mac-account"
   ```

5. `make local-up`. It says `system: on`; the numbers arrive within a minute.

**When the probe changes**, its hash does, and the Mac refuses it until the line is replaced:
the service's log says so (`docker compose --project-name app-mission-control-local logs system`),
and the dashboard shows the System source as stale after 5 minutes. Run step 3 again and replace
the old line. **To turn it off**, delete the line and the directory, run `make local-up`,
then remove the last measurement, or the overview keeps listing it as stale:
`docker exec app-mission-control-local-app-1 rm -f /data/snapshots/system.json`.

What the key allows: the line's forced command reads the probe, checks its sha256 and runs it only
if it matches; `restrict` takes away terminals and every kind of forwarding. The probe runs as you,
so it could read what you can: it prints numbers and session ids, and the collector refuses
anything else. Never sent: command lines, process names, paths, users, session names. CPU is
always a share of the whole Mac; memory is each process's footprint, with what it has compressed
or swapped out, so the sum can be more than the Mac has.

## How it fits together

A collector on the host builds one snapshot per source (GitHub through `gh`, agent sessions through
`ccs`) and sends it to the app (the GitHub one can run as a service of the local run instead,
calling GitHub's API with a read-only token per owner); the app holds no credentials, keeps the latest snapshot of each
source, and serves what it joins from them as REST, MCP tools and a web app.

| Module (python)  | What it does                                                             |
| ---------------- | ------------------------------------------------------------------------ |
| `snapshots`      | the snapshot contract (schema 1), `PUT /api/snapshots/{source}`, `GET /api/snapshots`, the JSON-file store |
| `workstreams`    | the read API's contract and its six routes and MCP tools (`/api/workstreams/...`) |
| `collector`      | the collector's command line, on the host or as the local run's service: config loader, sources, sender, the service's GitHub client and its egress proxy |

The contract is code: the pydantic models of those two modules, with one invented example per
snapshot source and per read endpoint in [contract/examples/](contract/PURPOSE.md) that the python
and the web tests both read. Every request passes the request guard
(`python/src/app_mission_control/guard.py`): the app answers only to the hosts in
`APP_MISSION_CONTROL_ALLOWED_HOSTS` (default: `127.0.0.1` and `localhost` on any port, for the dev
servers; the local run pins its own port), refuses a foreign `Origin`, takes writes as JSON only,
and never sends a CORS header. The local run is `local/` ([local/PURPOSE.md](local/PURPOSE.md)):
the production image of `python/Dockerfile` with the built web app added, which the app serves
itself from `APP_MISSION_CONTROL_WEB_DIR`.

## Collector (on the host)

The collector is the one part that runs on the host, where `gh` and `ccs` are signed in. It needs
only `uv`, which every template-core repo already needs:

```bash
make collect ARGS=--help   # what it takes; the first run builds its environment
make collect               # one snapshot per source, sent to the app
make collect-watch         # the same, repeated, each source on its own interval
make collect ARGS="--source sessions"   # one source only
make collect ARGS="--dry-run --config <file>"   # try a config: collect, send nothing, print the numbers
```

Underneath, that is one command, run from the checkout's root (`project.mk` has it exactly):

```bash
APP_MISSION_CONTROL_COLLECTOR_APP_URL=http://127.0.0.1:8642 \
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/app-mission-control/collector-venv-<checkout>" \
  uv run --project python --locked --no-dev app-mission-control collector run --help
```

It installs this package at `python/uv.lock`'s versions into an environment of its own, outside the
checkout, so the devcontainer's environment (`/opt/venv`, inside the container) is never touched
and no `python/.venv` appears; `--locked` fails rather than rewrite `uv.lock`. The environment is
one per checkout (its name ends in a checksum of the checkout's path), so two checkouts or
worktrees never run each other's code.

**Config.** A TOML file on the host, outside git, because it names real owners and repos:
`~/.config/app-mission-control/collector.toml` (or `APP_MISSION_CONTROL_COLLECTOR_CONFIG`, or
`make collect ARGS="--config <file>"`). Copy [docs/collector.example.toml](docs/collector.example.toml),
an invented one; every key is optional. A missing or invalid file is an error that names the file
and every problem in it.

| Key | What it sets | Default |
| --- | --- | --- |
| `app_url` | where snapshots are sent | `APP_MISSION_CONTROL_COLLECTOR_APP_URL` if you exported it, else the local run (`make collect` hands over `http://127.0.0.1:<LOCAL_PORT>`) |
| `[github] owners`, `repos` | every repo of these owners, and these repos besides | none: the GitHub source then fails, saying so |
| `[github.tokens]` | only for the [collector service](#collect-github-without-the-host-the-collector-service): the 1Password Environment that holds the read-only tokens (`environment_name` or `environment_id`) and, under `[github.tokens.variables]`, the name of each owner's variable in it, for `make collector-tokens` | none: `make collector-tokens` then says so, and the host's `make collect` never reads it |
| `[github] interval_s` | seconds between GitHub collections under `make collect-watch` | 900 |
| `[github] rate_limit_floor` | rate-limit points left alone for everything else that uses `gh` | 1000 |
| `[sessions] command` | the agent-sessions command line | `ccs` |
| `[sessions] interval_s` | seconds between sessions collections under `make collect-watch` | 60 |
| `[system] user` | the Mac account the [system service](#this-macs-resources) signs in as; without the section that source is off, and `make collect` never runs it | none |
| `[system] host`, `interval_s` | where the Mac is from the container, and the seconds between measurements | `host.docker.internal`, 30 |
| `[[sessions.attach]]` | rules that attach a session to an epic by name, repo, account or branch | none |

**Intervals.** Under `make collect-watch` the two sources run side by side, each on its own clock,
and print one line of JSON per collection. GitHub's is the slow one: a collection over a busy owner
costs a few hundred of the 5,000 rate-limit points an hour that everything using `gh` on the host
shares, and takes minutes. A slow or failed collection of one source never delays the other, and
the watch keeps going whatever a round reports. The app marks a source stale when its snapshot is
older than 15 minutes, 30 for GitHub (`APP_MISSION_CONTROL_WORKSTREAMS_STALE_AFTER_S` and
`..._GITHUB_STALE_AFTER_S`, the app's settings). The GitHub limit is paired with `[github]
interval_s`: keep it at twice the interval. A healthy source is then never flagged, and one missed
GitHub cycle is: its snapshot is 34.5 to 39 minutes old before the next arrives (the worked example
is in section 7 of the design).

**Widening the config, and trying it first.** To scan more, add an owner to `[github] owners`
(every repo of it) or a repo to `[github] repos`. Before the dashboard sees any of it, try the
wider config on its own, without touching the one in use:

1. Copy `~/.config/app-mission-control/collector.toml` to a file of your own outside git (a
   checkout's `logs/` is gitignored) and widen the copy.
2. `make collect ARGS="--dry-run --source github --config <that file>"`. It collects exactly as a
   real run does and sends nothing, to the app or anywhere else. It prints one JSON document:
   per source, whether the snapshot would be `complete`, how many repos, milestones, issues and
   pull requests it holds (`counts`), the queries sent, the rate-limit points they cost, the
   points left and what that cost comes to in an hour under the watch (`usage`; below),
   the snapshot's size (`snapshot_bytes`; the app takes 20 MB), how long it took (`duration_s`),
   and what could not be read or was refused and why (`errors`, the same fixed words a snapshot
   carries: a repo or an item's reference, never a title, a branch or a person). A dry run
   spends what a real cycle spends, so it is itself held to `rate_limit_floor`. The command
   exits 1 when a source failed, which `make` reports as an error of its own (exit 2).
3. When the numbers are ones you can afford (below), make the same change in the real config.

**The GitHub budget.** GitHub allows a sign-in 5,000 GraphQL points an hour, and everything on the
host that uses `gh` spends from the same 5,000. Measured with `--dry-run` on one host (design
section 7 has the table): a config of two small repos costs about 10 points and 7 seconds a
cycle; with one large private repo added (about 500 issues and 180 pull requests in the
snapshot), about 70 points, 35 queries and 40 seconds; with a whole personal owner added (176
repos, 84 of them active; 1,840 issues, 1,087 pull requests, 50 milestones), about 390 points,
280 queries, four and a half minutes and a 1.5 MB snapshot.

| What | At the size of a whole owner (390 points a cycle) |
| --- | --- |
| Safe frequency | The default, `interval_s = 900`. Under `make collect-watch` a cycle runs and then the collector waits `interval_s`, so one cycle starts every `interval_s` plus the cycle's own duration: 900 + 262 s here, about 3.1 cycles an hour, about 1,200 points. With the floor of 1,000 that leaves about 2,800 of the hour's 5,000 for everything else. |
| How the hour's spend is worked out | `rate_limit_per_hour = cost * 3600 / (interval_s + the cycle's seconds)`, in a dry run's `usage` and in `github_collected`. It fits while it is at most `5000 - rate_limit_floor` (4,000 at the defaults) and nothing else uses `gh`: at this size that is at most 10 cycles an hour, one every 348 s or more, so with a 262 s cycle an `interval_s` of 86 or more. A one-off `make collect` or a dry run is one cycle whenever you run it; the figure is what the watch would spend. |
| When an interval cannot be sustained | The collector logs `github_interval_over_budget` (a warning, with the numbers) after any cycle whose `rate_limit_per_hour`, worked out as above, is more than the limit less the floor. It changes nothing by itself: the cycle is sent, and a later one that cannot fit is skipped (next row). Raise `interval_s` (and the app's GitHub stale limit with it, to twice the interval). |
| When the budget is spent | A cycle that cannot fit the rate limit is skipped: it sends nothing, is reported as `skipped` (not as failed) with the reason, and the app keeps the last snapshot, which is shown stale once it is 30 minutes old. Three cases. (1) Before a cycle the collector asks `gh api rate_limit`, which costs nothing; when that says fewer points are left than `rate_limit_floor`, the cycle does not start. (An answer whose `reset` is no time, negative or past the year 3000, fails the source as any other wrong answer does.) (2) Under `make collect-watch`, when the points left less what the last completed cycle cost would be below the floor, the cycle does not start either. That cost is gone by only until the limit next resets: it is forgotten once `gh api rate_limit` names a later reset than it did before the cycle that was measured, or the clock passes that reset, and the next cycle is run. A reset is believed no further than an hour and five minutes ahead, so the time a skip names is one that ends it. A one-off `make collect`, a dry run, the watch's first cycle and the first after a reset have no cost to go by, so only the floor decides. Nor is a cost of more than the limit less the floor gone by, since no points left could fit it: the cycle is run, and (3) stops it if it must. (3) A cycle that reaches the floor part-way stops asking and sends nothing of what it read: a snapshot replaces the last one whole, so a part would stand in for everything it did not reach. The reason is fixed words with the numbers, the same in the log (`github_cycle_skipped`), in the report of `make collect` and in a dry run, which so says what would be skipped: `rate limit: 1200 points are left and the last completed cycle cost 386, which would leave 814, below the floor of 1000; a cycle is run again once 1386 points are left, or once the limit has reset (by 2026-01-02T04:00:00Z), whichever comes first; the cycle is skipped and the app keeps its last snapshot`. A cycle stopped part-way says how far it had read: `before any repo had been read in detail`, `after 3 of 84 repos had been read in detail`, or `after all 84 repos had been read in detail, while the sub-issues of open epics were being read`. The dashboard shows it as the GitHub source ageing and then stale; it is not told why. The points come back when the hour's window resets (`gh api rate_limit` names the time), and every skip under (2) names the points and the time that end it, so nothing has to be done: it lasts an hour at most. When the cycles have become cheaper since the one that was measured (its first read more than the later ones do), the cost is too high until then; stopping the watch and starting it again forgets it at once. A config whose cycle costs more than the points above the floor is another matter: each cycle of it starts, is stopped at the floor under (3) and spends the points it read with, so nothing is sent unless one happens to end; `github_interval_over_budget` warns of it after any cycle that does end. Narrow the config or raise `interval_s`. |
| Which number is held to the floor | Inside a cycle, the lowest that any answer gave. One sign-in's answers were seen to come from two counters, over a hundred points apart and each with its own reset time, in no order, so the last answer's number is not the one to trust. **The look before the cycle sees only one of those counters.** When that one is above the floor and the other is below it, the cycle starts, the first answer from the lower counter stops it, and it is skipped as above: nothing is sent, the source is not reported as failed and the last whole snapshot stays. That repeats each cycle until the lower counter resets (design D14, D19). |

The collector's command exits 1 when a source failed, and `make collect` then reports an error
(make's own exit code, 2). What each source does, one entry per source:

- `github`: `make collect ARGS="--source github"`. It needs the `gh` CLI signed in on the host and
  nothing else, and it only reads (GraphQL queries and REST GETs through `gh api`; no token is
  read, passed on or logged). For the owners and repos in the config's `[github]` section it sends
  repos, milestones, issues and PRs as design section 4.1 scopes them. It lists every repo with
  its open counts first and details only those with open items or activity in the last 14 days,
  one after another (D14). GitHub's rate limit is shared with everything else that uses `gh`: a
  cycle that cannot fit it (it starts below `rate_limit_floor`, 1,000 points; the last cycle's
  cost would take it below; or it reaches the floor part-way) is reported as skipped and sends
  nothing, and what a cycle cost is logged (`github_collected`). A query that fails (after one more
  try when GitHub answered a server error), a list
  shorter than GitHub counted, or one still not at its end after 100 pages, is named in the
  snapshot's `errors` and the snapshot is sent as
  partial; the run exits 1 only when nothing could be collected or the app did not store it.
  An entry is in fixed words: neither what `gh` printed nor the message of a GraphQL error is
  repeated. A PR whose checks could not all be read is sent as `failing` if a failure was seen
  and as `pending` otherwise, never as `passing`.

- `sessions`: `make collect ARGS="--source sessions"` reads every account's agent sessions from
  `ccs` (agent-sessions; two read-only commands, `ccs list --json --all` and `ccs crew pending
  --json`) and sends the live ones and those that ended in the last 7 days, with crew lineage, and
  the GitHub repo and branch that git reports in each session's working directory. Only metadata
  leaves the host: no prompt or reply text and no path (a directory is sent as its name). The
  `[sessions]` attach rules of the config pick a session's epic by its name, repo, account or
  branch. A session is attached to a workstream by evidence only, the first of these that
  holds, and the sessions view says which: (1) an attach rule; (2) it is on the head branch of
  a pull request that closes an issue of the workstream; (3) its branch names an issue or
  pull request of its repo that is in the workstream; (4) its name does; (5) the session that
  started it is attached. For (3) the branch, with or without one prefix such as `feat/`, is
  the number and then words as GitHub names an issue's branch (`12-fix-the-loop`: `-` or `_`
  and two letters at least after the number), or `issue-12`, `gh-12` or `#12` alone or with
  `-` or `_` and words after it; or the whole branch is the repo's name or `owner/name`, then
  `-`, `_` or `#`, then the number (`rocket-12`, `acme/rocket#12`). For (4) the whole name is
  `#12`, or one of its words (split at spaces) is `issue-12`, `gh-12` or the repo's name and
  the number. `issue`, `gh` and the repo's name are read in any case. Nothing else is a
  reference: not a number alone or inside a longer word (`fix-12`, `v2`), a version or a
  counter (`release/2-0`, `renovate/2-x`, `rocket-2-0`, `#2.5`), a date
  (`2026-12-24-notes`), `#12` in a name that holds anything else (`attempt #2`), a leading
  number in a name, another repo's item (`launchpad#12`, `initech/api#12`), a form inside a
  longer or deeper branch (`fix-#12`, `feat/deep/12-fix`, `wip/rocket-12`), nor `issues/12`,
  `issue 12`, `GH12` or an issue's URL. Some forms are
  taken on trust, when the number is an item in a workstream: a branch like `3-way-merge` or
  `2026-plans` reads as issue 3 or 2026; a name like `rocket-2` reads as issue 2 though it may
  be a crew's second session; in a repo named after a product (`acme/python`) the branch
  `python-3` and the names `python-3 upgrade` and `upgrade to python-3` read as issue 3; and a
  prefix that is another repo's owner or name (`launchpad/#12`, `initech/issue-12`) is refused
  only when the app holds that repo (the GitHub snapshot lists it, it is the repo of an issue
  in a workstream or of any pull request, or a session is in it), and otherwise read like
  `feat/`. That refusal also drops an ordinary prefix that happens to be a held repo's owner
  or name: with `acme/docs`, `acme/fix`, `acme/release`, `Initech/Feature` and
  `ada-example/notes` held, a session in `acme/rocket` on `docs/2-update-readme`, `fix/2-loop`,
  `feature/2-thing`, `release/issue-2` or `ada-example/2-fix-loop` is not attached by its
  branch: unattached, never attached to the wrong item (the design's G12 has both lists in
  full). A session with
  none of these is not attached by guess: when it is in a repo it is shown against that repo
  as "in this repo, workstream unknown". Most real sessions sit on a default branch, so an
  attach rule is the way to say what a long-running session or a whole crew works on: one
  rule on a crew's first session attaches every session it started. When an account, some sessions or the approvals cannot be read, what was read is still
  sent, marked partial, with the reason in its `errors`. A session `ccs` lists in its state
  `unknown` (it may be live, but its status word is one `ccs` does not recognise) is not sent as
  a session and does not make the snapshot partial: the snapshot says how many there are, and the
  sessions view shows that count. When `ccs` is missing or gives no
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
make smoke      # build the prod image and probe it, then the end-to-end test (`make e2e`)
make e2e        # the local run's image, end to end, with the invented example snapshots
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
