# The core (template-core)

<!-- managed by template-core: updated with the template; put your own notes elsewhere in docs/. -->

Every repo from template-core has the core; each other layer (a stack such as python or web, a
service such as db) adds its own directory, make file and doc ([README.md](README.md) lists the
ones this repo has).

## What it is

| Area or file | What it holds |
| --- | --- |
| `Makefile`, `make/` | the composite targets and the bridge that runs every target in the devcontainer |
| `project.mk` | this project's own targets, and the [settings and secrets](#passing-a-setting-or-a-secret) they get from the host (yours) |
| `.devcontainer/`, `compose.yaml` | the dev image and this checkout's compose project |
| `.github/` | CI (`core.yml` and one caller per layer), rulesets, repository settings |
| `tools/dev.py` | the host bootstrap (`make` on the host calls it) |
| `REPO.md`, `*/PURPOSE.md` | the self-describing docs and their generated index |
| `docs/`, `data/`, `logs/` | your docs (bar `docs/template/`), local data, session output |

## Targets

The composites run the core's part and then every layer's: each layer's make file adds its own to
them, so the same command works in every repo.

| Target | Does |
| --- | --- |
| `make setup` | every layer's dependencies and the git hooks (the devcontainer runs it) |
| `make check` | the gate: everything CI checks |
| `make lint`, `make test`, `make fix` | each part of the gate, or the autofixes, over every layer |
| `make audit`, `make upgrade` | known vulnerabilities; dependency upgrades inside the cooldown |
| `make run` | any other command, in the devcontainer ([below](#running-a-command-of-your-own)) |
| `make up`, `make down`, `make clean`, `make urls` | this checkout's containers, and the dev servers' addresses (`make up` first: `urls` starts nothing) |
| `make update`, `make drift`, `make regenerate` | take a template release; are we behind; re-apply the answers |
| `make add-stack`, `make remove-stack` | add or remove a layer (`STACK=python`) |
| `make template-why`, `make friction` | whose is this file; report a template problem |
| `make docs-index` | refresh REPO.md's index and required-checks table |
| `make repo-check`, `make repo-apply` | compare or apply `.github/`'s repository settings |

Run `make fix` before `make check`. The gate's hooks are the commit's, and some of them fix what they
find (Ruff, trailing whitespace; Prettier only reports). A hook that fixes a file fails the run,
which stops there and names the file: look at the change, then run it again. A commit does the same
(prek says `files were modified by this hook`): `git add` the fixed files and commit again. A push
or CI fails too, and there the fix goes in a new commit.

In every layer the template owns, `make lint`, and so `make check`, takes every file git doesn't
ignore, the ones you have not added yet too: no `git add` first. It never writes to git's index. A
hook that changes a new file fails and names it. In a layer of your own, lint with
`python3 make/prek_lint.py <directory>/`; `prek run --all-files` there takes tracked files only, and `make lint` warns while the layer has new
ones. Files that only your own global gitignore covers count as new, since the devcontainer
doesn't see it: list them in `.gitignore`. Two checks look at staged files only, so for a new file
they first run at the commit: its size, and gitleaks' search for secrets. The git hooks take the
files being committed or pushed. A hook that reads the whole tree (typos, the import rules, the type
checkers) sees new files as well.

A push runs every step of a commit again on the files being pushed, and each layer's type checker,
which a commit leaves out. The report is on stderr; look in it for `Failed`, since steps that passed
can follow. `make check` runs the same checks.

The first `make` with a new dev image pin needs the network: `tools/dev.py` checks that the pinned
devkit-core commit is its release tag's, and stops if it isn't. It remembers a proven pin in
`~/.cache/template-core/devkit-verified`, for every checkout on the machine. `make down` and
`make clean` always work.

### Running a command of your own

`make run ARGS="python -c 'print(1)'"` runs a command line in the devcontainer, from the repo's root,
on the host and in the devcontainer alike. Its stdin, stdout and stderr are the command's, and so is
your terminal if there is one.

- **Scratch scripts go in `logs/`**: git ignores it, so the hooks and the layers' linters, type
  checkers and coverage leave it alone. `make run ARGS="python logs/bench.py"`.
- **Python:** `python` and every tool of the stack are its venv's, and the package is importable.
- **Web:** a tool is `make run ARGS="pnpm --dir web exec tsc --version"`. Node looks for packages from
  the script's own directory, so hand a script in `logs/` to it on stdin, in `web/`:
  `make run ARGS="cd web && node --input-type=module < ../logs/x.mjs"` (`module-typescript` for a
  `.ts`).
- **Quoting:** your shell reads the line first, and takes `ARGS="..."` as it would any argument. The
  devcontainer's bash then reads what is in ARGS, once: pipes, `&&`, quotes and `$` work there, and
  make changes nothing. So in `ARGS='echo "$HOME"'` it is the devcontainer's `$HOME`, in
  `ARGS="echo $HOME"` the host's. It is one line; put more in a script. As in every recipe, an unset
  variable or a failure anywhere in a pipe fails the command (`bash -euo pipefail`).
- **Exit status:** 0 if the command succeeded. make itself exits with 2 for any failure, and prints the
  command's own status first (`Error 3`).

A `run` target of your own in `project.mk` replaces it.

### Passing a setting or a secret

On the host, a target that runs in the devcontainer sees nothing of your shell's environment, bar git's
own variables in a hook. A variable you set for it is dropped without a word: `make` can't tell which
of your shell's were meant. What does get there is declared in `project.mk`, outside its `ifeq`, and
arrives as an environment variable. The prod image that `make smoke` starts gets none of it: a python
app's made-up settings for that are in `python/smoke.toml` (`docs/template/python.md`).

**A setting:** add its name to `FORWARD_ENV`.

```make
FORWARD_ENV += E2E_PORT EXAMPLE_TOKENS
```

Then `E2E_PORT=4173 make <target>` works, and so does `make <target> E2E_PORT=4173`. The first arrives
exactly as you set it, also when it is empty, has several lines or is JSON; in the second make reads a
`$`, so write it `$$`. A name that isn't set stays unset. In a makefile, give a default with
`E2E_PORT ?= 3000`, since `:=` wins over the environment. The names that the devcontainer sets itself
(`PATH`, `HOME`, `IN_DEVCONTAINER`, ...) are refused; others that change how tools run, such as
`NODE_OPTIONS`, are yours to name. The variables of the template's own targets (`ARGS`, `NAME`,
`VERSION`, ...) are always passed on, so they don't go in the list.

**A secret:** name it, say where 1Password keeps it (in its app: Copy Secret Reference), and say which
target needs it.

```make
SECRET_EXAMPLE_API_KEY := op://<vault>/<item>/<field>
SECRETS_FOR_sync := EXAMPLE_API_KEY
```

`make sync` on the host then asks 1Password's CLI (`op`) for it, which may ask you, and the target has
`EXAMPLE_API_KEY` in its environment for that run. No other target gets it or makes 1Password ask. The
reference is committed: if its names say too much, 1Password takes their IDs as well. It needs the ID
for a name with anything but letters, digits, `-`, `_`, `.` and spaces, and make would change a `$` or a
`#`. A target that runs `sync` needs a line of its own (`SECRETS_FOR_all := $(SECRETS_FOR_sync)`).

- **It isn't written anywhere:** not to a file, `.env`, an argument, `docker inspect` or make's output.
  While the target runs, every process it starts has it, and other processes of the same user in the
  devcontainer, root and whoever controls Docker can read it there.
- **Let the program read it from its environment.** `--key=$(EXAMPLE_API_KEY)` in a recipe puts
  it in the output and the process list, and `make -p`, `env` or `set -x` in a recipe print it.
- **Never** put the value in `project.mk`, in `FORWARD_ENV` (arguments, which `ps` shows), in `.env` or
  on make's command line (your shell's history).
- **CI** doesn't ask 1Password, and the template's own jobs pass on none of yours: keep a target that
  needs a secret out of `make check`. In a workflow of your own, give the job's secret to
  workflows-python's `devcontainer-run` action, as a `NAME=value` line in its `env`.
- **A variable that is already set** on the host is used instead of 1Password's, and `make` says so.
- **When it can't be had,** the target doesn't start, and `make` says why: no `op`, not signed in, a
  wrong reference, an empty field, no answer within a minute, `IS_HEADLESS_HOOK=1` (it can't wait for
  you), or a `make` typed inside the devcontainer, which has no `op`.

### An end-to-end check of your own

A check that a pull request has to pass, beside the template's own, is a target in `project.mk` that
`SMOKE_CHECKS` names:

```make
SMOKE_CHECKS += e2e

ifeq ($(IN_DEVCONTAINER),1)
.PHONY: e2e
e2e: ## the end-to-end tests
	python3 tools/e2e.py
endif
```

It then runs in a CI job that is already required, and in the same `make` target on the host. In a repo
with a python app that is `make smoke`, after the app's own check (beside it with `make -j`). Any other
repo has no smoke job, so it runs in `make check-core`, and so in `make check`. If it fails, the job
fails. It runs beside the template's own check, not instead of it, and a name that isn't a target is an
error. The template's jobs pass on no secrets.

### Stopping a command

Ctrl-C, `kill`, `timeout` or a closed terminal ends a `make <target>` on the host and what it runs in
the devcontainer, with everything that started: a server's reloader and workers, a test run's
workers. They get the same signal, have 10 seconds to end, and are then killed; `make` returns after
that. Other commands in the same devcontainer aren't touched. A git hook works the same way, so a
commit or push you interrupt is refused and its checks stop.

`kill -9` can't be noticed, so it leaves the command running in the devcontainer. A program that both
detaches itself and clears its environment isn't found either. When Docker doesn't answer, or a
process can't be ended (one of root's, say), `make` says so. `make down` stops what is left.

### When Docker doesn't answer

A `make <target>` on the host, a commit or a push first asks Docker about the devcontainer. If an
answer takes over 10 seconds, a line on stderr says so; after 60 seconds the command stops with an
error. Check whether `docker ps` hangs too. If it does, Docker has to be restarted, which stops every
project's containers. If you are an agent, ask the user to do that instead of trying again.

A slow step, such as the first image build, has no limit. While the devcontainer starts, `make` asks
Docker the same question once a minute and prints a line. If there is no answer after a minute it asks
a second time, and if neither question has one a minute later, it stops the step. Once your command
has begun in the devcontainer it is never stopped for this, as it may work all the same: a line now
and then says that Docker doesn't answer, and Ctrl-C ends the wait.

### `IS_HEADLESS_HOOK=1`: fail instead of waiting

On the host, `make` starts the devcontainer when it isn't running, and builds its image when that is
missing or out of date, which can take minutes. A caller that can't wait, such as a Claude Code hook,
sets `IS_HEADLESS_HOOK=1` in the environment. Every target that runs in the devcontainer, and
`make up`, then fails within a few seconds unless the devcontainer is up and current. It builds,
pulls, creates and starts nothing, a stopped container included, and prints one line with the reason
and the command for you to run (usually `make up`). When the devcontainer is ready, the target runs
as always, however long it takes, so give the hook a timeout too. `make bootstrap`, which sets a new
repo up, isn't covered: it can write before it stops.

The git hooks are gates: with the variable set and no devcontainer ready, a commit or push is
refused, never let through unchecked. A push that only deletes branches or tags has nothing to
check, so it goes through, as it does without the variable.

The template ships no Claude Code hook that formats before a commit: git's pre-commit hook already
runs the formatters, on what is being committed. If you want one for yourself, put this in
`.claude/settings.local.json`:

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "if": "Bash(git commit *)",
            "command": "IS_HEADLESS_HOOK=1 make -C \"$CLAUDE_PROJECT_DIR\" fix >&2 || true",
            "timeout": 60
          }
        ]
      }
    ]
  }
}
```

Keep the `|| true`: a failed `make` exits with 2, which tells Claude Code to block the call. It
changes files on disk, not what is already staged.

`make` alone lists every target, each layer's included. [lifecycles.md](lifecycles.md) maps each
lifecycle to its target and skill.

## Make targets Claude Code must ask about

`.claude/settings.json` lets Claude Code run every `make` target without asking. If some of yours
change things outside the repo (a deploy, an organisation's settings, secrets), name them:

```sh
make update ARGS="-d ask_targets=[deploy,org-apply]"
```

The answer is kept in `.copier-answers.yml`; to change it, give the whole list again (`[]` for none).
Each name becomes [`permissions.ask` rules](https://code.claude.com/docs/en/permissions), which win over
the `make:*` that allows the rest. They catch `make deploy`, `make deploy ARGS=...` and the name
anywhere after `make` (`make check deploy`, `make -C dir deploy`), after `&&` or an `A=b` in front too.
Claude Code then asks in every mode, auto mode included; where nobody can answer, the call is refused.

The rules read the command's text, so they are a prompt for the usual forms and no security boundary.
They don't catch:

- another target that runs the named one: name that one too;
- a name that isn't written out as it is: `make "deploy"`, `make $TARGET`;
- make started by something else: `sh -c "make deploy"`, `uv run make deploy`, `/usr/bin/make deploy`,
  a script;
- the command that the recipe runs.

They also ask when the name is only a word in an argument (`make test ARGS="-k deploy -x"`). What must
never happen by mistake needs a guard of its own: a credential that isn't there, or a CI environment.

## A second devcontainer

`make` and the git hooks use the devcontainer of `.devcontainer/devcontainer.json`, and take no other one
of the same folder for it. But don't put a second one in `.devcontainer/<name>/`: `.env` sets
`COMPOSE_PROJECT_NAME` for this checkout, and the devcontainer CLI prefers that to a compose file's own
`name:`. The second one joins this checkout's compose project, and `make down` or `make clean` removes it.

Give it a folder of its own, with a compose file there that has its own `name:`, and includes the root
one if it needs those services:

```text
<name>/.devcontainer/devcontainer.json   "dockerComposeFile": ["../compose.yaml"]
<name>/compose.yaml                      name: <repo>-<name>
                                         include: [../compose.yaml]
```

Start it with `devcontainer up --workspace-folder <name>`. Both then run side by side.

## The secret scan

gitleaks looks for secrets in what you commit (the hook) and in every commit (`make check-core`), with
its own rules. The template exempts nothing. Two files at the repo's root are yours to add, and the
template never writes them:

- **For a single finding that is no secret:** put its fingerprint in `.gitleaksignore`, one a line
  (`gitleaks git --redact --verbose` in the devcontainer prints it).
- **For a data file full of them:** exempt their shape, in that file only, in `.gitleaks.toml`. For
  example, gitleaks takes a citation id such as `author1995-some-measurement` for an API key when its
  field is called `key`:

```toml
[extend]
useDefault = true

[[allowlists]]
description = "Citation ids, such as author1995-some-measurement"
targetRules = ["generic-api-key"]
condition = "AND"
paths = ['''^path/to/citations\.json$''']
regexTarget = "secret"
regexes = ['''^[a-z]+(19|20)[0-9]{2}(-[a-z0-9]{1,12})+$''']
```

Change the path and the shape, and keep the rest. Without `useDefault` gitleaks has no rules. Without
`condition = "AND"` the path or the shape is enough by itself. Without `targetRules` it applies to every
rule. Anchor both patterns with `^` and `$`; the path is from the repo's root.

**What it misses:** a real secret in a listed file whose whole value has that shape: a passphrase of a
word with a year and more lowercase words, or a UUID or another hyphenated token after a word with a year
(`prod2024-` and a UUID). So list only files that hold no secrets, and keep the shape narrow: the limit of
12 here is what still catches a long random token without hyphens after a citation id.

## Renovate rules of your own

`renovate.json5` is the template's: never edit it. Rules of your own go in a `renovate.json` at the
repo's root, which the template never writes. Renovate reads only the first config file it finds, and
`renovate.json` comes before `renovate.json5`, so yours extends the template's by the repo's own name:

```json
{
  "$schema": "https://docs.renovatebot.com/renovate-schema.json",
  "extends": ["github><owner>/<repo>:renovate.json5"],
  "packageRules": [
    {
      "description": "No update of a package merges itself unless a rule below says so.",
      "matchPackageNames": ["/.*/"],
      "automerge": false
    },
    {
      "description": "GitHub's own actions: a patch at least 5 days old merges itself on green checks.",
      "matchManagers": ["github-actions"],
      "matchPackageNames": ["actions/**"],
      "matchUpdateTypes": ["patch"],
      "minimumReleaseAge": "5 days",
      "automerge": true
    }
  ]
}
```

- Your `packageRules` come after the shared preset's and the template's, and a later rule wins, so
  yours win over both. The two above are an example: write what your repo needs.
- **Adding the file to a repo that Renovate already runs on?** Renovate can remember which config
  file it used, and go on with `renovate.json5` for as long as that exists. After the merge, look at
  "Repository config" in the next job's log: until its `fileName` is `renovate.json`, your rules are
  not in force. A repo whose `renovate.json` Renovate already used is not affected.
- Keep the `extends` line. Without it nothing of the template's applies: Renovate opens PRs against
  template-owned files, and template releases stop arriving.
- Leave `ignorePaths` out: a list of yours replaces the template's instead of adding to it.
