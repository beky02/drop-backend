# B01 — Report: repo skeleton, tooling, CI, contract-drift harness

**Branch:** `task/B01` · **Plan:** [plan.md](plan.md) · **Status:** done, `make verify` green on a fresh clone

## What changed
- **Project:** `pyproject.toml` (uv, Python 3.12, deps exactly per spec + OTLP exporter + `types-pyyaml`), `uv.lock`; ruff, mypy `--strict`, pytest, bandit config.
- **App skeleton** per KICKOFF §3: `app/core` (empty, pure), `app/shared`, 17 module stubs, `app/adapters/{telebirr,sms}`, `app/entrypoints/{api,gateway,engine,worker}.py`. Each stub has `__init__.py` + `README.md`.
- **Shared:** `config.py` (pydantic-settings; refuses mock telebirr/SMS when `DROP_ENV=production`), `logging.py` (structlog JSON, `X-Request-ID` middleware, PII redaction for tokens/MSISDNs), `ids.py` (UUIDv7), `errors.py` (`ProblemError` + handlers → `application/problem+json`), `observability.py` (Sentry/OTel, no-ops unless configured, Sentry scrubs auth headers and bodies), `ports.py` placeholder.
- **Entrypoints:** api `/healthz` + `/v1` router; gateway `/healthz` + `/v1/live` ping→pong; engine heartbeat loop with SIGTERM shutdown; arq `WorkerSettings` with a heartbeat cron.
- **Gates:** `.importlinter` (6 contracts), `tools/contract_drift.py` (routes vs contract; `make openapi`), golden freshness test, permanent self-tests proving the gates fail on violations.
- **Infra:** `Makefile` (all KICKOFF §4 targets + `check-changed`, `install`, `up`/`down`, `fmt`, `help`), `tools/dev.sh`, `docker-compose.yml` (postgres:16, redis:7, telebirr-mock, sms-sink, all with healthchecks), dev role init SQL, `Dockerfile` (one image, non-root), empty async Alembic env, `.github/workflows/ci.yml`.
- **Stubs for later tasks:** `tools/telebirr_mock_server.py` (`/healthz`, filled in B04), `tools/sms_sink.py` (in-memory sink).
- **Existing files:** `tools/gen_golden.py` gains `--out DIR` (output is byte-identical); `README.md` setup section; **contract 0.1.1** (see deviations).

## Acceptance criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| 1 | `make dev` starts all processes; `/healthz` 200 on api and gateway | Ran `make dev`: compose services all `healthy`; `curl :8000/healthz` → `200 {"status":"ok"}` (+ `x-request-id`); `curl :8001/healthz` → `200`; WS `ws://:8001/v1/live` ping → `{"type":"pong","t0":123,"serverTime":"2026-11-20T15:07:05.741Z"}`; engine `engine_heartbeat beat=1..3`; worker `Starting worker for 1 functions: cron:heartbeat`; mocks `:9090`/`:9091` healthy; `make migrate` connects as `drop_migrator`. Tests: `test_api_healthz`, `test_gateway_healthz`, `test_ping_returns_pong` |
| 2 | `make check` and `make verify` pass on a fresh clone | `git clone --branch task/B01` into a temp dir → `make install && make check && make verify && make golden` → exit 0. verify: ruff ✓, mypy strict ✓ (60 files), **53 passed, 36 xfailed**, contract drift OK, 6/6 import contracts kept, bandit no issues, pip-audit "No known vulnerabilities found" |
| 3 | Route not in contract makes `make verify` fail | Temporary `GET /v1/temporary-not-in-contract` → `make openapi`: `DRIFT: GET /v1/temporary-not-in-contract is served but not in contracts/openapi.yaml` (exit 1) and `test_implemented_routes_exist_in_contract` FAILED; removed → OK. Permanent: `tests/meta/test_gates_catch_violations.py::test_drift_check_rejects_unknown_route`, `…wrong_method_on_contract_path`, `…sees_hidden_routes`, `…rejects_non_infra_route_outside_v1`, `…explicit_head_options_under_v1`, `…wrong_method_on_infra_path`, `…websocket_on_api`; gateway surface pinned by `test_gateway_routes_are_allowlisted` |
| 4 | import-linter fails if `app/core` imports `app.shared` | Temporary `app/core/_temporary_bad.py` (`import app.shared.config`) → `app.core is pure … BROKEN`, `Contracts: 5 kept, 1 broken`, exit 1; removed → 6 kept. Permanent: `test_import_linter_rejects_core_importing_shared`, `…core_importing_io`, `…module_reaching_into_another`, `…entrypoints_import`, and `…allows_module_interface` (no false positive) |
| 5 | `ProblemError("TOO_LATE", 409, lateByMs=400)` renders contract shape | `tests/unit/test_errors.py::test_problem_error_shape`: 409, `application/problem+json`, body validated against `#/components/schemas/Problem`, exactly `{"type":"https://drop.et/problems/too-late","title":"Too late","status":409,"code":"TOO_LATE","lateByMs":400}`. Also: validation → 422 `VALIDATION` without echoing input; unhandled → 500 `INTERNAL` without leaking the message; unknown codes rejected |

**Timings (this Mac):** `make check` 3.7 s warm (cold first run on a fresh clone ~25 s due to bytecode compile); `make check-changed` 1.0 s; `make verify` ~45 s (pip-audit network ~17 s, Testcontainers ~10 s with images cached).

## Deviations from the plan / spec
1. **Contract 0.1.1 (additive): `ErrorCode` gains `INTERNAL`; `Problem` declares `errors`.** `Problem.code` is required and must be an `ErrorCode`, but there was no value for an unexpected 500, so any unhandled error would break the contract. `errors` (VALIDATION field list) was already returned, so it's now declared and the frontend's generated types see it. CHANGELOG has the frontend notes. **Needs your OK**; the frontend must re-sync.
2. **Unimplemented contract ops use imperative `pytest.xfail`, not `xfail(strict=True)` markers.** Still never a pass, and later tasks don't have to edit markers: the test passes automatically once the route exists.
3. **No feature flags in `Settings`.** Flags live in the `feature_flags` table (TDD §11.2) and default OFF there (B03/B04). One source of truth stops an env var from quietly turning money on.
4. **Testcontainers on macOS:** `tests/conftest.py` sets `TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=/var/run/docker.sock` (darwin only), because the Ryuk reaper can't mount Docker Desktop's `~/.docker/run/docker.sock`.
5. **FastAPI 0.165 keeps included routers lazily** (`_IncludedRouter`), so the drift checker walks routes with the public `fastapi.routing.iter_route_contexts` (the same walk FastAPI's OpenAPI generator uses) instead of `app.routes`.
6. Plan conflicts C1–C6 were resolved as proposed (C1 strip `/v1`, C2 `--out`, C3 Testcontainers only, C5 include sms-sink). C6: there is no remote and `gh` isn't installed, so **no PR was opened**; the work is committed on `task/B01`.

## Reviewer agents
**contract-keeper** (run once on the contract change, drift gate, errors and pong). It confirmed: `ErrorCode` mirrors the contract in order; all four error handlers validate against `Problem`; the 36 unimplemented ops show as xfail; mounts, websockets, nested/hidden routes, path-param mismatches and trailing slashes are caught. Findings and what I did:

| Finding | Action |
|---|---|
| Explicit `HEAD`/`OPTIONS` routes under `/v1` bypassed the drift check | **Fixed.** All methods are compared now (APIRoute adds none implicitly); test `…explicit_head_options_under_v1` |
| Infra allowlist matched path only (`POST /healthz` passed) | **Fixed.** `INFRA_OPS` is a set of (method, path) pairs; test `…wrong_method_on_infra_path` |
| Gateway routes never drift-checked | **Fixed.** `test_gateway_routes_are_allowlisted` pins the surface (B08 extends it) |
| `{"t0": NaN}` echoed back as invalid JSON | **Fixed.** Only finite numbers are echoed; tests for NaN/Infinity |
| `errors` extension not declared in `Problem` | **Fixed.** Declared in contract 0.1.1 |
| CHANGELOG frontend note too thin | **Fixed.** Calls out exhaustive switches / i18n maps |
| Errors docstring named a non-existent test file | **Fixed** |
| No operation declares `500`/`default` responses | **Deferred.** It touches all 36 operations; see follow-ups. The CHANGELOG says so |

## Follow-ups
- **Starlette 1.10 deprecates `httpx` in `TestClient`** (wants `httpx2`). The warning is filtered in `pyproject.toml`; swap when B04 adds real HTTP tests.
- **testcontainers `@wait_container_is_ready` deprecation** is upstream and filtered; drop the filter when testcontainers updates.
- `make seed` / `make invariants` print placeholders until B03; `make load` until B12.
- CI not exercised yet (no GitHub remote). Add a remote, push, and check that the `check`/`verify` jobs go green.
- Pin GitHub Actions to commit SHAs during B12 hardening.
- **Contract:** add `default: Problem` to every operation (or a shared response referenced from each) so `INTERNAL` 500s are declared. It's a contract-wide edit, best done with the frontend in the loop.
