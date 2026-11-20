# B01 — Plan: repo skeleton, tooling, CI, contract-drift harness

**Status:** awaiting approval · **Branch:** `task/B01` · **Spec:** [spec.md](spec.md)
**Read:** CLAUDE.md, KICKOFF.md, TDD v1.2 (§0, §1, §10–§12), `contracts/openapi.yaml` (0.1.0, 36 operations), `contracts/ws-events.schema.json`, `tools/gen_golden.py`, ADR-001/005.

## 1. Acceptance criteria → tests / evidence

| # | Criterion | Test(s) / evidence |
|---|---|---|
| 1 | `make dev` starts all processes; `GET /healthz` 200 on api and gateway | `tests/unit/test_health.py::test_api_healthz`, `::test_gateway_healthz` (in-process TestClient); `tests/unit/test_gateway_ws.py::test_ping_returns_pong` (WS `/v1/live`); manual run of `make dev` + `curl :8000/healthz` / `curl :8001/healthz`, output pasted in report.md |
| 2 | `make check` and `make verify` pass on a fresh clone | `make check` + `make verify` run from a fresh `git clone` into a temp dir; output in report.md. CI workflow runs the same targets |
| 3 | Route not in the contract makes `make verify` fail | `tests/contract/test_routes_match_contract.py::test_implemented_routes_exist_in_contract` (the real gate) **plus** permanent self-test `tests/meta/test_gates_catch_violations.py::test_drift_check_rejects_unknown_route` — builds an app with an extra `/v1/not-in-contract` route and asserts the drift checker reports it. Also proved once manually with a temporary route (shown in report.md) |
| 4 | import-linter fails if `app/core` imports `app.shared` | `tests/meta/test_gates_catch_violations.py::test_import_linter_rejects_core_importing_shared` — copies `app/` + `.importlinter` into a tmp dir, adds `app/core/_bad.py` with `import app.shared`, runs `lint-imports`, asserts non-zero exit and the contract name in output. Also proved once manually (report.md) |
| 5 | `ProblemError("TOO_LATE", 409, lateByMs=400)` renders contract problem+json | `tests/unit/test_errors.py::test_problem_error_shape` — status 409, `Content-Type: application/problem+json`, body validates against `components/schemas/Problem` from the YAML (jsonschema), `code=TOO_LATE`, `lateByMs=400`; `::test_unknown_code_rejected` (code must be in `ErrorCode` enum); `::test_validation_error_maps_to_VALIDATION`; `::test_unhandled_exception_is_problem_500_without_leaking` |

Supporting tests (spec scope, not a numbered criterion):
- `tests/contract/test_contract_valid.py` — openapi-spec-validator on the YAML; `Draft202012Validator.check_schema` on the WS schema.
- `tests/contract/test_routes_match_contract.py::test_contract_routes_not_yet_implemented` — one `xfail(strict=True)` param per contract operation not implemented; in B01 that's all 36. When a later task implements one, the xfail turns into XPASS → fails until the marker is removed (so "not implemented" is never silently a pass).
- `tests/golden/test_golden_files_fresh.py` — runs `tools/gen_golden.py --out <tmp>` and asserts byte-identical to `contracts/golden/`.
- `tests/unit/test_ids.py` — uuid7 is version 7 and time-ordered. `tests/unit/test_config.py` — settings load from env, defaults safe (flags OFF).
- `tests/unit/test_logging.py` — request-id middleware sets/echoes `X-Request-ID`; JSON log line contains it.
- `tests/integration/test_containers_smoke.py` — Testcontainers Postgres 16 + Redis 7 start; `SELECT clock_timestamp()` works; empty `alembic upgrade head` runs. (Keeps `make verify` honest about Docker from day one.)

## 2. Files to add

```
pyproject.toml  uv.lock  Makefile  Dockerfile  docker-compose.yml  .importlinter  .dockerignore
.github/workflows/ci.yml
app/__init__.py
app/core/__init__.py  README.md                      # empty, pure
app/shared/{__init__,config,logging,ids,errors,ports}.py   # ports.py = empty Protocol stubs placeholder
app/modules/<17 modules>/__init__.py + README.md stub   # auth users preferences limits drops registrations
                                                     # bids wallet topups awards claims notifications flags
                                                     # audit admin public_log support
app/adapters/{telebirr,sms}/__init__.py + README.md
app/entrypoints/{__init__,api,gateway,engine,worker}.py
migrations/env.py  script.py.mako  versions/.gitkeep  alembic.ini   # empty env, async, uses DATABASE_MIGRATOR_URL
tests/{unit,golden,integration,concurrency,contract,e2e_api,meta}/  conftest.py
tools/telebirr_mock_server.py                         # stub FastAPI app on :9090 (/healthz only) — B04 fills it
tools/sms_sink.py                                     # stub: logs POSTed messages, :9091
tools/load/README.md                                  # `make load` prints TODO
infra/README.md
```

**Entrypoints**
- `api.py`: FastAPI app, `/healthz` (outside `/v1`, excluded from contract), `APIRouter(prefix="/v1")` mounted with no routes yet, problem+json handlers, request-id middleware, OTel/Sentry init only when their env vars are set.
- `gateway.py`: Starlette app, `/healthz`, WebSocket `/v1/live` that accepts and answers `{"type":"ping"}` with a schema-valid `pong` (`serverTime`). No tickets yet (B08).
- `engine.py`: asyncio loop logging a heartbeat every 5 s; clean shutdown on SIGTERM. No DB yet (B07).
- `worker.py`: `WorkerSettings` with Redis from config and a no-op `heartbeat` cron.

**Makefile targets:** `dev`, `check`, `check-changed`, `verify`, `golden`, `openapi`, `migrate`, `seed` (prints "after B03"), `load` (prints TODO), `invariants` (prints "after B03"), plus `install`, `fmt`, `up`/`down`.
- `make dev`: `docker compose up -d postgres redis telebirr-mock sms-sink`, then runs the 4 processes locally with reload — `uvicorn --reload` (api :8000, gateway :8001), `watchfiles` for the engine (ships with `uvicorn[standard]`), `arq --watch` for the worker — in one shell with a `trap` that kills all on Ctrl-C. No extra process-manager dependency.
- `make check-changed`: ruff + mypy on `*.py` changed vs HEAD **and untracked** files; target < 3 s (mypy cache).
- `make check`: ruff check + format check, mypy strict on changed files, `pytest tests/unit tests/golden tests/contract -m "not slow"`, `lint-imports`. Target ~5 s.
- `make verify`: ruff, full mypy strict, all tests (incl. integration/concurrency/meta), `make openapi` diff, `lint-imports`, `bandit -r app`, `pip-audit`.
- `make openapi`: dump `app.openapi()` to `build/openapi.generated.json` and run the drift checker (implemented ⊆ contract). Full schema equality is not possible until routes exist; B01 diffs path+method sets.

**.importlinter contracts** (KICKOFF §3): core is independent (forbidden: `app.shared`, `app.modules`, `app.adapters`, `app.entrypoints`, plus I/O libs `sqlalchemy`, `asyncpg`, `redis`, `fastapi`, `starlette`, `httpx`); modules may import other modules only via `interface`/`events` (one `independence`-style contract with `ignore_imports` for `*.interface` / `*.events`); `app.adapters` only imported by `app.entrypoints` / `app.shared.ports` wiring; nothing imports `app.entrypoints`. "Only wallet writes wallets/ledger_entries" is a table rule, not an import rule — B03 adds a grep-style test for it.

**docker-compose.yml:** `postgres:16` (db `drop`; init script creates `drop_app`/`drop_migrator` roles matching `.env.example` — grants come in B03), `redis:7`, `telebirr-mock` and `sms-sink` built from the project `Dockerfile` running the stubs. Healthchecks on all.

**CI (`.github/workflows/ci.yml`):** push → `make check`; pull_request → `make verify`. Uses `astral-sh/setup-uv`, Python 3.12, uv cache. Integration tests use **Testcontainers** (Docker is available on `ubuntu-latest`), so no `services:` block — see conflict C3.

## 3. Changes to existing files
- `tools/gen_golden.py`: add `--out DIR` (default unchanged = `contracts/golden`). Output bytes unchanged — the freshness test proves it. Needed so the test can write to a temp dir (spec requires it; the script currently hard-codes `OUT`).
- `README.md`: add `uv sync` / `make install` step.
- No contract changes (no `/v1` routes added). `contracts/CHANGELOG.md` unchanged.
- No migrations (empty Alembic env only).

## 4. Dependencies
Exactly the spec's list. Two clarifications:
- `opentelemetry-instrumentation-fastapi` + `opentelemetry-instrumentation-asyncpg` (spec says "fastapi/asyncpg instrumentation") and `opentelemetry-exporter-otlp` (needed for `OTEL_EXPORTER_OTLP_ENDPOINT` in `.env.example` to do anything).
- `types-PyYAML` (dev) so mypy strict passes on the yaml-loading contract tests.

## 5. Conflicts between docs (not resolved silently — please decide)
| # | Conflict | Proposal |
|---|---|---|
| C1 | Contract `servers` URL already contains `/v1`, so contract paths are `/drops`, while FastAPI routes will be `/v1/drops`. | Drift checker strips the `/v1` prefix before comparing. Contract stays as is. |
| C2 | `tools/gen_golden.py` hard-codes the output dir; spec wants it run into a temp dir. CLAUDE.md says change the generator rather than CSVs. | Add `--out` (see §3). No CSV changes. |
| C3 | Spec says CI `make verify` uses `services: postgres, redis`; CLAUDE.md/TDD say integration tests use Testcontainers. Doing both is redundant. | Testcontainers only. Optionally later: honour `TEST_DATABASE_URL` to reuse an external DB. |
| C4 | TDD §1.2 diagram, §10.3 ("fast-check") and §12 still say NestJS/monorepo. | Already superseded by v1.2 note; follow KICKOFF/CLAUDE.md. No action, flagged only. |
| C5 | CLAUDE.md `make dev` lists postgres, redis, telebirr-mock; KICKOFF §4 adds an SMS sink. | Include `sms-sink` (spec also lists it). |
| C6 | `/task` step 5 says open a PR; repo has no remote and `gh` isn't installed. | Commit on `task/B01`; open the PR once you add a GitHub remote. |

## 6. Risks
- **Docker daemon is not running on this Mac right now.** `make dev` and the Testcontainers tests in `make verify` need it — please start Docker Desktop before implementation, otherwise criteria 1–2 can't be proved.
- `pip-audit` needs network and may flag a transitive CVE outside our control; if so I'll pin/upgrade or record an `--ignore-vuln` with a reason in report.md.
- `make check` ~5 s / `check-changed` < 3 s depends on a warm mypy cache; the first run will be slower.
- The `.claude/settings.json` hook runs `make check-changed` after every edit; until the Makefile exists it just prints a warning — harmless.
- No reviewer agents needed (no money/clock/auth code); `contract-keeper` will be run once on the drift harness.

## 7. Commit plan (small commits on `task/B01`)
1. pyproject + uv.lock + ruff/mypy config + `.gitignore` tweaks
2. app skeleton (packages, READMEs) + shared config/logging/ids/errors + entrypoints
3. tests: unit (health, ws, errors, ids, config, logging)
4. contract harness + golden freshness (+ `gen_golden.py --out`) + meta gate tests
5. `.importlinter`, Makefile, Dockerfile, docker-compose, stubs, alembic env, integration smoke
6. CI workflow + README; `report.md`
