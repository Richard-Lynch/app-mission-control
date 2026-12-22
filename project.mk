# This project's own make targets (seeded by template-core; yours to change). Document each with
# `## ` so `make help` lists it. Keep recipes to single tool or script invocations (logic goes in
# tools/ or a stack's code). The root Makefile includes this file on the host and in the
# devcontainer, before the bridge:
# - most targets go inside the `ifeq` below: on the host, the bridge re-runs them in the devcontainer;
# - a target that must run on the host (it needs your git or gh credentials, or Docker as you) goes
#   outside it, listed in HOST_TARGETS.
#
# HOST_TARGETS += release
# .PHONY: release
# release: ## host: tag and push a release: VERSION=v1.2.3
# 	python3 tools/dev.py dk release tag $(VERSION)

# The collector runs on the host (design section 2): its sources are the host's signed-in `gh` and
# `ccs`. `uv run` gives it this package at python/uv.lock's versions, in an environment of its own
# outside the checkout. The devcontainer's environment is /opt/venv inside the container, and no
# python/.venv is ever made, so the two never touch. --locked fails rather than rewrite uv.lock.
COLLECTOR_VENV ?= $(or $(XDG_CACHE_HOME),$(HOME)/.cache)/app-mission-control/collector-venv
COLLECTOR := UV_PROJECT_ENVIRONMENT="$(COLLECTOR_VENV)" uv run --project python --locked --no-dev app-mission-control collector

HOST_TARGETS += collect collect-watch
.PHONY: collect collect-watch
collect: ## host: collect one snapshot per source and send each to the app: [ARGS="--source github"]
	@$(COLLECTOR) run $(ARGS)
collect-watch: ## host: the same, repeated every interval_s of the collector's config: [ARGS=...]
	@$(COLLECTOR) run --watch $(ARGS)

ifeq ($(IN_DEVCONTAINER),1)
# .PHONY: seed
# seed: ## load example data
# 	uv --directory python run python -m mypackage.seed
endif
