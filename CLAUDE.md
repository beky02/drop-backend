# CLAUDE.md — drop-backend

DROP is a live product-auction **telebirr mini-app** for Ethiopia: users join a scheduled drop (entry fee), place up to 10 bids on a gentle fee ladder, each bid resets a step-down clock, and the last bidder when the clock hits zero wins the product. This repo is the **backend**: REST API, WebSocket gateway, drop engine, workers, and the **API contract** the frontend repo consumes.

Read before any task: `docs/tdd.md` (technical design, v1.2 — the source of truth), `docs/prd.md` (product), `contracts/` (API + WS + golden cases), and the task's `docs/tasks/<ID>/spec.md`.

## Non-negotiable rules
1. **Money is integer santim** (`int`, 1 ETB = 100). Never `float`, never `Decimal` in money paths. Names end in `_santim` / `Santim`.
2. **The database clock decides.** Every deadline comparison and every new deadline uses `clock_timestamp()` inside the transaction. Never `datetime.now()` for auction logic. A bid's time is the database clock, **never earlier than the drop's last bid** (or its start before the first bid): `core.clock.bid_now` (B15, ADR-002).
3. **One serialized write path per drop.** Bid, join, close, pause, cancel all take `SELECT … FOR UPDATE` (join: `FOR SHARE` before the drop's start time, B20a) on the `drops` row first. **Lock order: drop → registration → wallet → spend_counters.** Payments (ADR-015): **wallet → topup_orders → return_refunds**. No network calls inside these transactions.
4. **Append-only money tables.** `ledger_entries`, `bids`, `bid_attempts`, `payment_events`, `audit_log` are insert-only. Corrections are new rows. `wallets`/`registrations`/`spend_counters`/`drops` are projections updated in the same transaction.
5. **Idempotency everywhere money or state moves.** `Idempotency-Key` header → `bid_attempts`/`idempotency_keys` unique on `(user_id, key)`; a replay returns the stored response (exceptions: R9, a replayed top-up's `telebirrPayload` is null unless that sheet is payable and allowed now; B10, a replayed claim's personal fields are read now: the key tables are append-only and keep no personal data; B16: a replayed OTP verify or sign-up mints a new session (revoking the first) or a new sign-up token, never the stored one; its replay state is kept hashed with the code or token, not in the key tables).
6. **Commit first, broadcast second** via the `outbox` table. Never publish to Redis from inside a request handler.
7. **Contract first.** Change `contracts/openapi.yaml` / `ws-events.schema.json` before code; `make verify` fails on drift. Bump `contracts/CHANGELOG.md`.
8. **Golden CSVs are law.** `app/core` must pass every row in `contracts/golden/`. Never hand-edit them; change `tools/gen_golden.py` and regenerate (and tell the user — the frontend uses the same files).
9. **Feature flags are enforced server-side**, default OFF (`TOPUP_ENABLED`, `PAID_BIDDING_ENABLED`, `PRIZE_FULFILLMENT_ENABLED`). With paid flags off, no ETB can move, even via direct API calls. **No free bids** (O36): every bid is paid from the balance; `FREE_TOKENS_ENABLED` is locked OFF in the database and no code grants or spends a token (ADR-009).
10. **No bots, no house bidding, ever** in this repo. Practice drops live only in the frontend.
11. **Privacy.** Never return another user's full MSISDN. `phoneMask` (`+251 9•• ••• •NN`) only if that user opted in (`show_masked_phone`, default false). Never log tokens, PINs, full phone numbers or telebirr payloads with personal data.

## Architecture boundaries (enforced by import-linter in `make check`)
- `app/core/*` is **pure** (no I/O, no DB, no FastAPI, no time.now). Same inputs → same outputs.
- A module may import another module **only via its `interface.py`** (functions/DTOs) or subscribe to its `events.py`.
- Only `modules/wallet` writes `wallets` and `ledger_entries`.
- `adapters/*` are reached through ports defined in `app/shared/ports.py`; tests use the mock adapters.
- `entrypoints/*` wire things together; nothing imports from `entrypoints`.

## How to work
- Use `/task <ID>` (see `.claude/commands/task.md`): plan → (approval) → implement → verify → report. One task = one branch = one merge into local `main` on the owner's yes.
- The `project-lead` agent (project manager + senior backend engineer) picks, scopes and closes tasks and keeps `docs/tasks/README.md` "Next up" and `docs/tasks/BACKLOG.md`. `/next` = what's next (read-only), `/task next` = run that one here, `/pm` = run the queue, each task in its own session. `make board` is the state of every task, worked out from git.
- **Every task's gate is `make gate`** (B13b): the static steps, every fast test, the slow tests the diff against
  `main` reaches (`tools/selection.py`: the import graph, the routes, the path rules; every slow test when the diff
  touches `tests/conftest.py`, `pyproject.toml`, `uv.lock`, `docker-compose*`, `migrations/env.py`, `alembic.ini`
  or a migration already on `main`; a new migration runs the migration tests and the slow tests of the code and the
  tests that name the tables it touches, with the tables their triggers guard (every slow test when none can be
  read), and every perf test when one is a table the bid transaction uses (B13d)), and perf on perf paths. It
  prints what it picked and why, and the report quotes it. The full `make verify` runs only at the owner's word.
  Chain mode merges on a green `make gate`, perf where the perf paths require it, and no open BLOCKER or MAJOR.
- **Timing is measured by `make perf`, not `make verify`** (B13). A task that touches the bid path
  (`app/modules/bids`, `app/modules/registrations`), the engine (`app/entrypoints/engine.py`,
  `app/modules/lifecycle`), the gateway (`app/entrypoints/gateway.py`, `app/modules/live`), the webhook
  (`app/modules/topups/webhooks.py`, `app/modules/topups/router.py`) or the HTTP stack in front of them
  (`app/entrypoints/api.py` and its middlewares, `app/shared/logging.py`, `app/shared/ratelimit.py`,
  `app/shared/json_body.py`), or adds a migration on a table the bid transaction uses, runs `make perf AB=main`
  on AC power on the perf tests the change reaches (`make gate` does, as its last step, after pytest), and the
  report carries the numbers. A new clock read or deadline in a test (B13a) is marked `perf` (or `load` / `chaos`: B12, run only
  by `make load` / `make chaos`), or is listed in
  `tests/meta/timed_in_verify.py` with its bound and the worst seen under a loaded `make verify`, at least 4× apart:
  `tools/timing_scan.py` finds them, and `DROP_MEASURE_DEADLINES=1 make verify` then
  `python -m tools.timing_scan --measured` measures them.
- Write tests first for `app/core`, money paths and the engine.
- If two docs disagree, **stop and list the conflict in `plan.md`** — don't pick silently. TDD v1.2 §0 beats older sections; PRD has a status note about the entry fee.
- Don't add dependencies without saying why in the plan.
- Don't edit applied migrations; add a new one.

## Commands
- `make dev` — docker compose (postgres, redis, telebirr-mock) + api, gateway, engine, worker with reload; migrates the dev database to head first (B27b; a revision this checkout doesn't know stops it). `DEV_TLS=1 make dev` (B27c): the gateway over `wss://localhost:8001/v1/live` with a dev CA's localhost cert (`tools/dev_tls.py`); trust `tools/keys/dev_tls_ca.pem` (printed), never installed in a trust store
- `make check` — ruff, mypy (strict) on changed files, unit tests, golden tests, import-linter (~5 s)
- `make gate` — the change-scoped gate, every task's gate (B13b): ruff, mypy, import-linter, contract drift, `make golden`, bandit/pip-audit, every non-slow test as verify runs them (500 property examples, app/core at 100 %), the slow tests the diff against `main` reaches (no coverage), then `make perf AB=main` on the perf tests a perf-path change reaches. Prints what it picked and why; every step runs, then a table (`tools/gate.py --scoped`). `EXTRA=` adds tests the graph can't see, `DIFF=A..B` replays a range, `DRY=1` only prints
- `make verify` — the full gate, at the owner's word (B13b): all tests but `perf`, `load` and `chaos` (incl. Testcontainers integration + concurrency), contract drift, WS schema, invariants, bandit/pip-audit. Every step runs even after one fails, then a table (`tools/gate.py`)
- `make load [SCENARIO=s1|s2|s3|s4|k]` / `make chaos` — B12's load and chaos runs (`tests/load`, `tests/chaos`): the processes as at launch, numbers to `build/load_*.json` / `build/chaos_*.json`; refuse on battery and below 3 GiB free (`tools/heavy.py`). All load scenarios take ~70 min, chaos ~10 min
- `make perf` — the `perf` (timing) tests without coverage; refuses on battery, marks results above load 4, writes `build/perf.json`. `make perf AB=main` alternates `main` and the working tree (`ROUNDS`, default 2) and prints both (`tools/perf.py`)
- `make check-changed` — ruff + mypy on changed files only (runs automatically after edits via the hook)
- `make board` — every task's state (done/open/ready/waiting/parked), BACKLOG's open rows, drop-frontend's contract requests (`tools/board.py`; `JSON=1`)
- `make golden` — regenerate `contracts/golden/` and fail if git diff is non-empty
- `make openapi` — dump FastAPI's schema to `build/openapi.generated.json` and diff with the contract
- `make keys` — generate the dev-only JWT / admin / merchant / telebirr-mock keys into `tools/keys/` (gitignored; `make dev` runs it)
- `make admin-token ROLE=OPS` — dev/test only: print an admin token signed with the dev admin key (ADR-010; real admin tokens come from the admin identity proxy)
- `make flags-on` / `make flags-off` — dev/test only: switch feature flags as the migrator (ADR-009: paid inserts are refused in the DB while OFF; `make seed` turns the paid flags ON itself)
- `make seed-drop [MINUTES=5]` — dev/test only: add a SCHEDULED drop starting in `MINUTES` (≥ 1) and a LIVE one with two seed bids, on the seed phone (runs `make seed` first; additive, not idempotent: B27b)

## Conventions
Python 3.12 · FastAPI · Pydantic v2 · SQLAlchemy 2.0 Core async (asyncpg) · Alembic · uv · Ruff · mypy strict · pytest + pytest-asyncio + Hypothesis + Testcontainers. Type everything. Small functions. Errors are `ProblemError(code=…)` mapped to `application/problem+json`. UUIDv7 ids. Times in UTC; "today"/"this month" for limits use Africa/Addis_Ababa.
