# This project's own make targets (seeded by template-core; yours to change). Document each with
# `## ` so `make help` lists it. Keep recipes to single tool or script invocations (logic goes in
# tools/ or a stack's code). The root Makefile includes this file on the host and in the
# devcontainer, before the bridge:
# - most targets go inside the `ifeq` below: on the host, the bridge re-runs them in the devcontainer;
# - a target that must run on the host (it needs your git or gh credentials, or Docker as you) goes
#   outside it, listed in HOST_TARGETS.

# The local run (design D13): the one definition of its port. `make local-up` publishes the app
# there, on loopback only, and `make collect` sends to it, so the two always agree. Another port:
# LOCAL_PORT=9000 in the environment, or on the command line of both (`make local-up
# LOCAL_PORT=9000`, `make collect LOCAL_PORT=9000`).
# It goes into recipes and into a URL, so it is held to digits alone before anything else reads
# it: `$(value ...)` is the text as given, which make has not expanded, and a value that is
# anything else (empty, a space, a quote, a `$`) stops make here, whatever the target.
LOCAL_PORT ?= 8642
LOCAL_PORT_GIVEN := $(value LOCAL_PORT)
LOCAL_PORT_REST := $(subst 0,,$(subst 1,,$(subst 2,,$(subst 3,,$(subst 4,,$(subst 5,,$(subst 6,,$(subst 7,,$(subst 8,,$(subst 9,,$(LOCAL_PORT_GIVEN)))))))))))
ifneq ($(words x$(LOCAL_PORT_GIVEN)x)$(if $(LOCAL_PORT_GIVEN),,empty)$(LOCAL_PORT_REST),1)
$(error LOCAL_PORT must be a port number: digits and nothing else)
endif
override LOCAL_PORT := $(LOCAL_PORT_GIVEN)
LOCAL_URL := http://127.0.0.1:$(LOCAL_PORT)
LOCAL_COMPOSE := LOCAL_PORT="$(LOCAL_PORT)" docker compose --file local/compose.yaml

# On the host: the port is yours to choose (the bridge passes no such variable into the
# devcontainer), and the containers are this machine's, not this checkout's: one local run, one
# volume, whichever checkout starts it. Only the web app's build runs in the devcontainer, where
# node is.
#
# The collector service (design D20) is part of the local run when the host has a token
# directory for it: local/collector.py decides, starts the Compose project either way, and says
# which. `make collector-tokens` writes that directory from a 1Password Environment: it runs
# `op` as you, on the host, and the tokens never pass through make or the devcontainer.
#
# The system service (design D21) is decided the same way, by local/system.py: it needs an SSH
# directory. `make system-authorized-key` prints the line that lets its key run the probe here;
# the key is read from the environment by the script, never by make.
HOST_TARGETS += local-up local-down collector-tokens system-authorized-key
.PHONY: local-up local-down collector-tokens system-authorized-key
local-up: ## host: build and start the local run (the API and the built web app, loopback only; the GitHub collector service when `make collector-tokens` has been run; and the service that measures this Mac when it has its SSH key) and print its URL: [LOCAL_PORT=8642]
	@python3 tools/dev.py run make web-build
	@LOCAL_PORT="$(LOCAL_PORT)" python3 local/collector.py up
	@echo "mission control: $(LOCAL_URL) (send it data with \`make collect\`; stop it with \`make local-down\`)"
local-down: ## host: stop the local run, its collector and system services included; its volume, and so the last snapshots, are kept
	@$(LOCAL_COMPOSE) --profile collector --profile system down
collector-tokens: ## host: write each owner's read-only GitHub token from a 1Password Environment (`op run --environment`; the host's collector config names it and each owner's variable) into the token directory the collector service mounts; run it again to rotate
	@python3 local/collector.py tokens
system-authorized-key: export PUBLIC_KEY := $(value PUBLIC_KEY)
system-authorized-key: ## host: print the ~/.ssh/authorized_keys line that lets one key run this version of the system probe and nothing else (writes nothing): PUBLIC_KEY="ssh-ed25519 AAAA... name"
	@python3 local/system.py authorize

# The collector runs on the host (design section 2): its sources are the host's signed-in `gh` and
# `ccs`. `uv run` gives it this package at python/uv.lock's versions, in an environment of its own
# outside the checkout. The devcontainer's environment is /opt/venv inside the container, and no
# python/.venv is ever made, so the two never touch. --locked fails rather than rewrite uv.lock.
# The environment is this checkout's alone (its name ends in a checksum of the checkout's path):
# the package is installed editable, so two checkouts sharing one would each run the other's code.
# A config file that names no `app_url` sends to the local run above, unless the environment
# already names an app (APP_MISSION_CONTROL_COLLECTOR_APP_URL, exported): that address is handed
# on as it is, never replaced by the local run's. The recipe's shell reads it, not make, which
# would expand a `$` in it and let a `"` end the quoting: an exported value arrives unchanged,
# whatever it holds. (Given on make's command line instead, it is make's to read first, as every
# such variable is: write `$$` for a `$` there.)
COLLECTOR_VENV ?= $(or $(XDG_CACHE_HOME),$(HOME)/.cache)/app-mission-control/collector-venv-$(shell printf %s "$(CURDIR)" | cksum | cut -d " " -f 1)
COLLECTOR := APP_MISSION_CONTROL_COLLECTOR_APP_URL="$${APP_MISSION_CONTROL_COLLECTOR_APP_URL:-$(LOCAL_URL)}" UV_PROJECT_ENVIRONMENT="$(COLLECTOR_VENV)" uv run --project python --locked --no-dev app-mission-control collector

HOST_TARGETS += collect collect-watch
.PHONY: collect collect-watch
collect: ## host: collect one snapshot per source and send each to the app: [ARGS="--source github"]; try a config and send nothing: ARGS="--dry-run --config FILE"
	@$(COLLECTOR) run $(ARGS)
collect-watch: ## host: the same, repeated, each source on the interval_s of its own config section: [ARGS=...]
	@$(COLLECTOR) run --watch $(ARGS)

ifeq ($(IN_DEVCONTAINER),1)
.PHONY: e2e
e2e: web-build ## end-to-end: build and start the local run's image under a name and port of this checkout's own, send the example snapshots, check the views' API, the web app and the request guard; a killed run's container stops by itself
	python3 local/e2e.py

# docs/screenshots/ is the committed copy of the screenshots that run writes to logs/e2e/, and
# the run fails when the two differ. This is the one way the copy is brought in step: the same
# run first, told not to hold the committed ones to itself, so the copy is of a run that passed.
.PHONY: screenshots
screenshots: web-build ## run the end-to-end test, then copy its screenshots (logs/e2e/) over docs/screenshots/, naming each file that changed: look at them, then commit them
	E2E_SCREENSHOTS=refresh python3 local/e2e.py
	python3 local/screenshots.py

# CI's required `make smoke` check (the python workflow, the template's) builds the production
# image and probes it. The end-to-end test goes with it: the workflow files are the template's,
# and this is the hook a project has into them.
smoke: e2e
endif
