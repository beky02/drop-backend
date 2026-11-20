# B03 — Schema v1.1, DB helpers, ledger service, invariants

**Depends on:** B01  
**Read first:** CLAUDE.md, docs/tdd.md (sections named below), contracts/

## Goal
The full database from TDD §4 + §4.1, safe transaction helpers, and the only code allowed to move money.

## Scope
- Alembic `0001_initial`: every table, index, CHECK and FK from TDD §4 and §4.1 (users, user_limits, spend_counters, products, drops, registrations, bids, bid_attempts, wallets, ledger_entries, free_tokens, topup_orders, payment_events, awards, prize_claims, claim_contact_attempts, audit_log, outbox, feature_flags, plus `idempotency_keys(user_id, key, request_hash, response_json, created_at)`). Fix TDD ordering issue: create `ledger_entries`, `free_tokens` before `bids`.
- DB roles: `drop_app` (INSERT-only on append-only tables, no UPDATE/DELETE there), `drop_migrator`, `drop_readonly`. Migration grants them.
- Production guard: CHECK/trigger rejecting `TEST_CREDIT` when `current_setting('drop.env') = 'production'`.
- `app/shared/db.py`: async engine, `async with tx() as conn` (READ COMMITTED), `await db_now(conn)` → `clock_timestamp()`.
- `modules/wallet`: `debit(conn, user_id, amount, type, ref_type, ref_id, idem_key)` and `credit(...)` — lock wallet `FOR UPDATE`, insert ledger with before/after, update projection, enforce cap ETB 1,000 on credits (`BALANCE_CAP`), never negative. Exposed in `wallet/interface.py`.
- `modules/limits/interface.py`: `charge_counters(conn, user_id, amount, now)` → upsert day+month rows `FOR UPDATE`, apply `core.limits.limit_check`.
- `modules/audit`: `write(conn, actor, action, entity, id, data)` with hash chain (`prev_hash`).
- Worker job `nightly_invariants` (TDD §4 invariants) → logs + Sentry alert on violation; also `make invariants` for tests.
- Seed script for dev.

## Acceptance criteria
1. `alembic upgrade head` on empty DB; `downgrade base` works.
2. Integration test: app role cannot UPDATE/DELETE `ledger_entries` (permission denied).
3. 200 concurrent debits of 1 santim on a 100-santim wallet → exactly 100 succeed, balance 0, ledger sums match.
4. Credit beyond cap → `BALANCE_CAP`, nothing written.
5. Invariants job reports zero violations on a seeded DB and detects a manually corrupted projection.
