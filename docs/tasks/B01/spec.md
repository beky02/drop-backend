# B01 — Repo skeleton, tooling, CI and contract-drift harness

**Depends on:** —  
**Read first:** CLAUDE.md, docs/tdd.md (sections named below), contracts/

## Goal
A runnable empty backend with all four processes, tooling and gates in place, so every later task only adds code.

## Scope
- `pyproject.toml` (uv), Python 3.12; deps: fastapi, uvicorn[standard], pydantic>=2, pydantic-settings, sqlalchemy[asyncio]>=2, asyncpg, alembic, redis, arq, pyjwt[crypto], cryptography, structlog, opentelemetry-sdk + fastapi/asyncpg instrumentation, sentry-sdk, uuid-utils (uuid7). Dev: pytest, pytest-asyncio, hypothesis, testcontainers[postgres,redis], httpx, ruff, mypy, import-linter, bandit, pip-audit, pyyaml, jsonschema, openapi-spec-validator, websockets.
- Folder layout exactly as KICKOFF §3 (empty modules get `__init__.py` + README.md stub).
- `app/entrypoints/api.py` with `/healthz` and `/v1` router mount; `gateway.py` with `/healthz` and a `/v1/live` websocket that accepts and echoes `pong`; `engine.py` loop that logs a heartbeat; `worker.py` arq settings.
- `app/shared/errors.py`: `ProblemError(code, status, **extra)` + exception handler → `application/problem+json` per `contracts/openapi.yaml#/components/schemas/Problem`.
- `app/shared/config.py` (pydantic-settings, `.env`), `logging.py` (structlog JSON, request id middleware), `ids.py` (uuid7).
- `docker-compose.yml`: postgres:16, redis:7, telebirr-mock (placeholder container running `tools/telebirr_mock_server.py`, can be a stub until B04), sms sink.
- `Makefile` targets from KICKOFF §4 plus `check-changed` (ruff + mypy on files changed vs HEAD, < 3 s; used by the Claude Code hook in `.claude/settings.json`). `load` may print TODO.
- `.importlinter` with the contracts from KICKOFF §3.
- `tests/contract/test_routes_match_contract.py`: loads `contracts/openapi.yaml`, compares against `app.openapi()` — every implemented route under `/v1` (path + method) must exist in the contract (infra routes like `/healthz` are excluded); report contract routes not yet implemented as **xfail list** (allowed until their task), never as pass.
- `tests/contract/test_contract_valid.py`: openapi-spec-validator on the YAML; jsonschema check_schema on the WS schema.
- `tests/golden/test_golden_files_fresh.py`: runs `tools/gen_golden.py` into a temp dir and asserts identical to `contracts/golden/`.
- GitHub Actions: `make check` on push, `make verify` on PR (services: postgres, redis).
- `.claude/settings.json` hook already provided — make sure `make check` exists so it works.

## Acceptance criteria
1. `make dev` starts all processes; `GET /healthz` returns 200 on api and gateway.
2. `make check` and `make verify` pass on a fresh clone.
3. Adding a FastAPI route not in the contract makes `make verify` fail (prove with a temporary test).
4. import-linter fails if `app/core` imports `app.shared` (prove with a temporary file, then remove).
5. A `ProblemError("TOO_LATE", 409, lateByMs=400)` renders the problem+json shape from the contract.

## Out of scope
Business logic, migrations beyond an empty alembic env.
