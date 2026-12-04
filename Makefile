# DROP backend — see KICKOFF.md §4 and CLAUDE.md "Commands".
SHELL := /bin/bash
.DEFAULT_GOAL := help
UV ?= uv

# Python files changed vs HEAD plus untracked ones (used by check-changed / check).
CHANGED_PY = $(shell { git diff --name-only --diff-filter=ACMR HEAD 2>/dev/null; git ls-files --others --exclude-standard 2>/dev/null; } | grep -E '\.py$$' | grep -vE '^migrations/versions/' | sort -u | while read -r f; do [ -f "$$f" ] && echo "$$f"; done)

.PHONY: help install dev up down keys admin-token staging-secrets staging-admin-token test-credit sms-test flags-on flags-off check check-changed verify gate perf load chaos smoke-reconcile golden openapi migrate seed seed-drop invariants board fmt clean

help: ## list targets
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-14s %s\n", $$1, $$2}'

install: ## uv sync (all deps incl. dev)
	$(UV) sync --frozen

dev: ## compose up (postgres, redis, telebirr-mock, sms-sink) + api, gateway, engine, worker with reload
	./tools/dev.sh

up: keys ## compose up infra only
	DROP_UID=$$(id -u) DROP_GID=$$(id -g) docker compose up -d --wait postgres redis telebirr-mock sms-sink

keys: ## generate dev-only JWT, admin, merchant and telebirr-mock keys into tools/keys/ (gitignored; idempotent)
	$(UV) run --frozen python -m tools.dev_keys

ROLE ?= OPS
admin-token: keys ## dev/test only: print an admin token (ROLE=ADMIN|OPS|FINANCE|SUPPORT|COMPLIANCE, default OPS)
	@set -a; [ -f .env ] && . ./.env; set +a; $(UV) run --frozen python -m tools.admin_token --role $(ROLE)

staging-secrets: ## B28: a fresh Render staging key set into ~/.drop-staging/keys (outside the repo; key material never printed)
	$(UV) run --frozen python -m tools.staging_secrets

TTL ?= 900
staging-admin-token: ## B28: print a short Render staging admin token (ROLE=…, TTL=seconds ≤ 3600, KEY=a rotated laptop-only key) signed with the laptop-only staging key; reads no .env
	@$(UV) run --frozen python -m tools.staging_admin_token --role $(ROLE) --ttl $(TTL)$(if $(KEY), --key "$(KEY)")

test-credit: ## dev/test only: add demo money (AMOUNT whole ETB) to the account holding PHONE, through the admin API (B16a)
	@set -a; [ -f .env ] && . ./.env; set +a; PHONE="$(PHONE)" $(UV) run --frozen python -m tools.demo_credit --amount-etb "$(AMOUNT)"

LOCALE ?= en
STATUS_AFTER ?= 0
sms-test: ## send ONE real SMS through AfroMessage (B16b; the owner only: spends balance): asks for the number and a y (LOCALE=en|am|om, STATUS_AFTER=seconds)
	@set -a; [ -f .env ] && . ./.env; set +a; $(UV) run --frozen python -m tools.sms_test --locale "$(LOCALE)" --status-after "$(STATUS_AFTER)"

flags-on: ## dev/test only: switch the three switchable flags ON as the migrator (ADR-009; FREE_TOKENS_ENABLED is locked OFF)
	@set -a; [ -f .env ] && . ./.env; set +a; $(UV) run --frozen python -m tools.dev_flags on

flags-off: ## dev/test only: switch the three switchable flags OFF as the migrator
	@set -a; [ -f .env ] && . ./.env; set +a; $(UV) run --frozen python -m tools.dev_flags off

down: ## compose down (keeps volumes)
	docker compose down

check-changed: ## ruff + mypy on changed files only (< 3 s; run by the Claude Code hook)
	@if [ -n "$(strip $(CHANGED_PY))" ]; then \
		$(UV) run --frozen ruff check --force-exclude $(CHANGED_PY) && \
		$(UV) run --frozen ruff format --check --force-exclude $(CHANGED_PY) && \
		$(UV) run --frozen mypy $(CHANGED_PY); \
	else echo "check-changed: no changed Python files"; fi

check: ## fast gate (~5 s): ruff, mypy on changed, unit + golden + contract tests, import-linter
	$(UV) run --frozen ruff check .
	$(UV) run --frozen ruff format --check .
	@if [ -n "$(strip $(CHANGED_PY))" ]; then $(UV) run --frozen mypy $(CHANGED_PY); fi
	DROP_FAST_PROPERTIES=1 $(UV) run --frozen pytest -m "not slow and not perf" -o faulthandler_timeout=600  # properties at 100 examples; verify runs 500
	$(UV) run --frozen lint-imports

verify: ## full gate, no timing tests (B13; B13b: at the owner's word): ruff, mypy, all tests but `perf`, app/core 100% coverage, contract drift, import-linter, bandit, pip-audit; every step runs, then a table
	UV=$(UV) $(UV) run --frozen python -m tools.gate

# B13b: NOT_CODE="a b" counts paths as no code change (the owner's word, one run); EXTRA="tests/x.py" adds slow
# tests; DIFF=A..B replays a past range; BASE (default main); PERF=0 prints the perf tests and stays red; DRY=1
gate: ## change-scoped gate (B13b): static steps, every fast test, the slow tests the diff reaches, perf only on perf paths
	UV=$(UV) $(UV) run --frozen python -m tools.gate --scoped $(if $(BASE),--base $(BASE)) $(if $(DIFF),--diff $(DIFF)) \
		$(foreach p,$(NOT_CODE),--not-code $(p)) $(foreach t,$(EXTRA),--extra $(t)) \
		$(if $(filter 0,$(PERF)),--no-perf) $(if $(DRY),--dry-run)

ROUNDS ?= 2
perf: ## timing tests without coverage (B13); refuses on battery, warns above load 4, writes build/perf.json; AB=main compares with a ref, ROUNDS times
	$(UV) run --frozen python -m tools.perf --rounds $(ROUNDS) $(if $(AB),--ab $(AB))

smoke-reconcile: ## B09b criterion 6: API + worker + telebirr mock as processes, a lost notify credited in 300 s (~5 min)
	DROP_SMOKE=1 $(UV) run --frozen pytest -s -m slow -o faulthandler_timeout=600 tests/smoke/test_reconcile_smoke.py

golden: ## regenerate contracts/golden and fail if anything changed
	$(UV) run --frozen python tools/gen_golden.py
	@if [ -n "$$(git status --porcelain -- contracts/golden)" ]; then \
		git status --short -- contracts/golden; \
		echo "golden CSVs changed: commit them, bump contracts/CHANGELOG.md and tell drop-frontend"; exit 1; \
	fi

openapi: ## dump build/openapi.generated.json and diff routes vs contracts/openapi.yaml
	$(UV) run --frozen python -m tools.contract_drift

migrate: ## alembic upgrade head (DATABASE_MIGRATOR_URL; DROP_ENV must be set, dev loads it from .env)
	@set -a; [ -f .env ] && . ./.env; set +a; $(UV) run --frozen alembic upgrade head

seed: ## seed dev data (switches paid flags ON as the migrator first; refuses unless DROP_ENV is dev or test)
	$(UV) run --frozen python -m tools.seed

MINUTES ?= 5
seed-drop: ## dev/test only: add a SCHEDULED drop starting in MINUTES (default 5) and a LIVE one (runs seed first)
	$(UV) run --frozen python -m tools.seed_drop --minutes "$(MINUTES)"

invariants: ## run ledger/projection/hash-chain invariants against DATABASE_READONLY_URL (exit 1 on violation)
	$(UV) run --frozen python -m tools.invariants

SCENARIO ?=
load: ## B12 load scenarios (tests/load): refuses on battery; SCENARIO=s1|s2|s3|s4|k runs one (all: ~70 min); writes build/load_*.json
	$(UV) run --frozen python -m tools.heavy load $(SCENARIO)

chaos: ## B12 chaos scenarios (tests/chaos): engine leader, gateway, Postgres failover, Redis; refuses on battery (~10 min)
	$(UV) run --frozen python -m tools.heavy chaos

board: ## where every task stands (done, open, ready, waiting, parked), the backlog, drop-frontend's requests; JSON=1 for JSON
	@$(UV) run --frozen python -m tools.board $(if $(JSON),--json)

fmt: ## ruff format + autofix
	$(UV) run --frozen ruff format .
	$(UV) run --frozen ruff check --fix .

clean: ## remove caches and build output
	rm -rf build .mypy_cache .ruff_cache .pytest_cache .hypothesis
