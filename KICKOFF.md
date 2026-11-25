# DROP backend — project kickoff

**Repo:** `drop-backend` · **Owner:** Bereket · **Date:** 19 Nov 2026
**Companion repo:** `drop-frontend` (Next.js mini-app + admin). This repo **owns `contracts/`**; the frontend syncs a copy.

## 1. What we are building
The server side of DROP (see `docs/prd.md`, `docs/tdd.md`):
- **REST API** for the telebirr mini-app and the admin console (`contracts/openapi.yaml`).
- **WebSocket gateway** for live drops (`contracts/ws-events.schema.json`).
- **Drop engine**: scheduler, funding gate, start, closer, sweeper, outbox relay — the clock-critical part.
- **Workers**: telebirr reconciliation, SMS/push, nightly invariants, daily public hash, claim reminders.
- **Ledger** (append-only), **join** (entry fee) and **bid** transactions with strict locking.

## 2. Stack decision (ADR-001)
**FastAPI (Python 3.12).** The bid path is bound by a PostgreSQL row lock (~1–5 ms per transaction), not by framework speed, so FastAPI vs NestJS doesn't change throughput at our scale (target 200 bids/s per drop, 20k viewers). FastAPI wins on: reuse of the Kelal Sport backend patterns (ledger, outbox, module boundaries, `/task` workflow), automatic OpenAPI for the frontend's typed client, Pydantic v2 validation, and one strong test toolchain (pytest + Hypothesis + Testcontainers). Trade-off accepted: two languages across repos — mitigated by contract-first OpenAPI + shared golden CSVs.

| Concern | Choice |
|---|---|
| Web | FastAPI + uvicorn (API), Starlette WebSocket app (gateway, separate process) |
| DB | PostgreSQL 16, SQLAlchemy 2.0 **Core** async on asyncpg; raw SQL in join/bid/close paths |
| Migrations | Alembic with explicit SQL (`op.execute`) — matches TDD §4 DDL |
| Cache / fan-out | Redis 7 (pub/sub for fan-out, rate limits, ws tickets) |
| Jobs | Engine = own asyncio process (Postgres only, advisory-lock leader). `arq` for non-critical jobs |
| Auth | telebirr auth-code exchange → ES256 JWT (15 min) + rotating refresh |
| Tooling | uv, Ruff, mypy --strict, import-linter, pytest, pytest-asyncio, Hypothesis, Testcontainers, bandit, pip-audit |
| Observability | structlog JSON logs, OpenTelemetry traces/metrics, Sentry |
| Deploy | Docker images; in-country hosting (data localisation, Proc. 1321/2024) |

## 3. Repository structure (target after B01)
```
drop-backend/
├─ CLAUDE.md · KICKOFF.md · README.md · Makefile · pyproject.toml · uv.lock
├─ .env.example · docker-compose.yml · Dockerfile · .importlinter
├─ .claude/
│  ├─ commands/task.md          # /task <ID> [auto]
│  ├─ agents/                   # ledger-money · concurrency-clock · security-privacy · contract-keeper
│  └─ settings.json             # permissions + hooks
├─ contracts/                   # OWNED HERE — synced to drop-frontend
│  ├─ openapi.yaml · ws-events.schema.json · CHANGELOG.md · README.md
│  └─ golden/                   # clock, phase, fee ladder, ladder validation, limits, hash chain
├─ docs/
│  ├─ prd.md · tdd.md · telebirr.md
│  ├─ decisions/                # ADR-001 … ADR-007
│  └─ tasks/<ID>/               # spec.md (given) · plan.md · report.md (written by /task)
├─ app/
│  ├─ core/                     # PURE: clock.py fees.py limits.py hashchain.py money.py phone.py payments.py
│  ├─ shared/                   # config, db (engine, tx(), now()), ids (uuid7), errors (problem+json),
│  │                            # idempotency, outbox, redis, security (jwt), ports.py, logging, ratelimit, flags
│  ├─ modules/                  # each: router.py schemas.py service.py repo.py events.py interface.py tests/ README.md
│  │  ├─ auth · users · preferences · limits · drops · registrations · bids · wallet · topups
│  │  └─ awards · claims · notifications · flags · audit · admin · public_log · support
│  ├─ adapters/
│  │  ├─ telebirr/              # port impls: real.py (RSA signing, notify verify) · mock.py
│  │  └─ sms/                   # gateway.py · mock.py
│  └─ entrypoints/
│     ├─ api.py                 # uvicorn app.entrypoints.api:app
│     ├─ gateway.py             # uvicorn app.entrypoints.gateway:app
│     ├─ engine.py              # python -m app.entrypoints.engine
│     └─ worker.py              # arq app.entrypoints.worker.WorkerSettings
├─ migrations/                  # alembic; versions/0001_initial.py … (SQL from TDD §4 + §4.1)
├─ tests/
│  ├─ golden/                   # parametrized over contracts/golden/*.csv
│  ├─ integration/              # Testcontainers Postgres + Redis
│  ├─ concurrency/              # N parallel bidders; bid vs closer race; invariants after each run
│  ├─ contract/                 # routes ⇄ openapi.yaml; WS payloads ⇄ schema
│  └─ e2e_api/                  # join → top-up (mock) → bid → close → claim
├─ tools/
│  ├─ gen_golden.py             # reference implementation (exists)
│  ├─ verify_hash_chain.py      # public verifier for log.csv
│  ├─ telebirr_mock_server.py   # local fake telebirr (create order, notify, settlement)
│  └─ load/                     # locust or k6 scenarios
└─ infra/                       # deploy (compose/k8s/ansible), nginx, observability (dashboards, alerts)
```

### Module rules (import-linter contracts)
- `app.core` → imports nothing from `app.*`.
- `app.modules.X` → may import `app.core`, `app.shared`, and **only** `app.modules.Y.interface` / `.events`.
- Only `app.modules.wallet` touches `wallets` / `ledger_entries` tables.
- `app.adapters` are used only via `app.shared.ports`.
- Nothing imports `app.entrypoints`.

## 4. Commands (Makefile targets to create in B01)
| Command | Does |
|---|---|
| `make dev` | compose up (postgres, redis, telebirr-mock, sms-sink) + 4 processes with reload |
| `make check` | ruff, mypy changed, unit + golden tests, import-linter (~5 s) |
| `make verify` | everything: integration, concurrency, contract drift, WS schema, invariants on seeded DB, bandit, pip-audit |
| `make golden` | regenerate golden CSVs; fail on diff |
| `make openapi` | dump generated schema, diff vs `contracts/openapi.yaml` |
| `make migrate` / `make seed` | alembic upgrade head / seed products, drops, users (dev only) |
| `make load` | load scenario against local stack |

## 5. How to run this kickoff with Claude Code
1. Create the repo, copy this pack in, `git init`, first commit.
2. Open Claude Code in the repo and paste:

> Read CLAUDE.md, KICKOFF.md, docs/tdd.md (v1.2) and contracts/. Then run `/task B01`. Stop after the plan for my approval.

3. Approve or edit `docs/tasks/B01/plan.md`; Claude implements, runs `make verify`, writes `report.md`.
4. Continue in order: B01 → B02 → B03 → B04 → B05 → B06 → B07 → B08 → B09 → B10 → B11 → B12 (B09's fixes B09a–f run one at a time and must land before paid features are switched on; B10 and B11 don't wait for them). Tasks B02 and B04 can run in parallel worktrees after B01.
5. After B08, publish the contract to the frontend: `contracts/` is copied by `drop-frontend`'s `pnpm contract:sync`.

## 6. Task backlog
| ID | Task | Depends |
|---|---|---|
| B01 | Repo skeleton, tooling, compose, Makefile, CI, contract-drift test harness | — |
| B02 | `app/core`: clock, phases, fees + guardrails, limits, hash chain, phone mask — all golden CSVs pass | B01 |
| B03 | Schema v1.1 migrations, DB helpers (`tx()`, `now()`), ledger service, nightly invariants job | B01 |
| B04 | Ports + telebirr mock adapter + mock server; auth (auth-code → JWT), consent, `/me`, preferences, limits, break | B01 |
| B05 | Drops (public list/detail), admin create with guardrails, publish; join transaction with entry fee (§5.5) | B02 B03 B04 |
| B06 | Bid transaction (§5.2) + rate limit + concurrency tests | B05 |
| B07 | Drop engine: funding gate (refund entry), start, closer, sweeper, pause/resume, cancel (refunds), outbox relay | B06 |
| B08 | WebSocket gateway: tickets, sub/unsub, snapshot, `you`, fan-out, coalescing, phone masking, time sync pong | B07 |
| B09 | Top-up + notify webhook + reconciliation **Partial: criterion 3 fails, see B09b–g** (returns removed by B09g) | B03 B04 |
| B09a | ~~Refund safety~~ superseded by B09g: there are no refunds at telebirr | — |
| B09b | Reconciliation: lost notify within 5 minutes under load (blocks `TOPUP_ENABLED`) | B09 |
| B09c | A bid never stalls a drop for its wallet (blocks `PAID_BIDDING_ENABLED`) | B09 |
| B09d | Webhook and worker hardening (blocks public webhook URLs and `TOPUP_ENABLED`) | B09 |
| B09e | Contract 0.7.0 made true, payment sheets (blocks frontend sync and `TOPUP_ENABLED`) | B09 |
| B09f | Finance: cases and exceptional payouts recorded, two admins (blocks `TOPUP_ENABLED`) | B07 B09 B09g |
| B09g | No returns to telebirr: a payment over the cap waits (ADR-016; blocks `TOPUP_ENABLED`) | B09 |
| B09h | What B09e's review left: contract wording, schema test (blocks frontend sync and `TOPUP_ENABLED`) | B09e |
| B09i | An order with a flagged payment or refund: no failure, no new sheet (blocks `TOPUP_ENABLED`) | B09h |
| B09j | A JSON body the server can't read: one declared answer, UTF-8 only (from B09h's review R-11) | B09h |
| B10 | Awards + claims (call desk), notifications (SMS/push), share links | B07 |
| B11 | Public log CSV + daily root hash + `tools/verify_hash_chain.py`; support cases; admin reports | B07 |
| B12 | Hardening: load test (20k viewers, 200 bids/s), chaos (kill engine, failover, Redis, a gateway), the ingress and the B04/B05 launch blockers, runbooks (D1 = A: the rest is B12a–c) | all |
| B12a | Observability: OpenTelemetry metrics, dashboards and the TDD §10.2 alerts, the outbox and notifications purge (a pilot blocker) | B12 |
| B12b | Security after B12: the gateway's column role, the deferred rate-limit items, Redis TLS and credentials, admin and secrets checklists | B12 |
| B12c | Money and capacity after B12: the bid/refund/deadline triggers, a batched cancel if S4 needs it, the ETB 2,000 ceiling | B12 |

## 7. Definition of done (every task)
- Acceptance criteria in the spec each map to at least one test (listed in `plan.md`).
- `make verify` green; no new mypy ignores without a comment.
- Contract updated first if the API changed; CHANGELOG bumped.
- Reviewer agents run for money/clock/security-sensitive changes; findings fixed or justified in `report.md`.
- `report.md` lists what changed, test evidence, follow-ups.

## 8. Open questions (track in `docs/telebirr.md`)
Exact telebirr mini-app auth/payment bridge APIs and signing; acceptance of a balance that can't be withdrawn; merchant push notifications; hosting (Ethio Telecom cloud?); entry-fee business decision (PRD says free, design says ETB 10 — code supports both via `entry_fee_santim`).
