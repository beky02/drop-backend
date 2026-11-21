# B03 — Schema v1.1, DB helpers, ledger service, invariants — plan

**Branch:** `task/B03` (from `main` a433342) · **Status:** approved 20 Nov 2026 with the recommended options for every conflict (K1 refunds may exceed the cap up to a ETB 2,000 backstop; K6 `deployment` table, fail closed; K2, K3, K5, K8 as proposed).
**Sources:** `spec.md`, TDD §0, §3.2–3.4, §4, §4.1, §5.2, §5.3, §5.5, §8.1–8.2, §11.1–11.2; ADR-002 (DB clock),
ADR-006 (outbox), ADR-008 (`paused_total_ms`); B02 report follow-ups for B03; `contracts/openapi.yaml`
(`ErrorCode`, `LedgerEntry.type`).

## 1. Acceptance criteria → tests

All DB tests are `@pytest.mark.slow` (Testcontainers Postgres 16), so they run in `make verify`, not `make check`.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | `alembic upgrade head` on an empty DB; `downgrade base` works | `tests/integration/test_migrations.py::test_upgrade_head_on_empty_db`, `::test_downgrade_base_leaves_no_objects` (no tables, triggers, functions or sequences left in `public`), `::test_upgrade_downgrade_upgrade_roundtrip`, `::test_schema_matches_tdd` (every table/column from §4 + §4.1 + the additions in §3 exists) |
| 2 | The app role can't UPDATE/DELETE `ledger_entries` | `tests/integration/test_db_roles.py::test_app_cannot_update_or_delete_append_only[ledger_entries\|bids\|bid_attempts\|payment_events\|audit_log\|idempotency_keys-UPDATE\|DELETE\|TRUNCATE]` (expects `InsufficientPrivilegeError`), `::test_append_only_trigger_blocks_owner_too`, `::test_app_can_insert_and_select_append_only`, `::test_readonly_role_cannot_write_anything`, `::test_every_table_has_explicit_app_grants` (fails if a future migration forgets grants) |
| 3 | 200 concurrent 1-santim debits on a 100-santim wallet → exactly 100 succeed, balance 0, ledger sums match | `tests/concurrency/test_wallet_concurrency.py::test_200_concurrent_debits_exactly_100_succeed` (200 tasks, each in its own `tx()`, pool ≥ 50; checks 100 OK + 100 `INSUFFICIENT_FUNDS`, balance 0, `sum(amount) = −100` after the credit, before/after chain unbroken, the invariants job is clean) |
| 4 | Credit beyond the cap → `BALANCE_CAP`, nothing written | `tests/integration/test_wallet.py::test_credit_beyond_cap_rejected_nothing_written` (ledger row count and wallet `version` unchanged), `::test_credit_exactly_to_cap_ok`, plus the cap rule for refunds (see conflict K1) |
| 5 | Invariants job: zero violations on a seeded DB, and it detects a corrupted projection | `tests/integration/test_invariants.py::test_seeded_db_has_zero_violations`, `::test_detects_corrupted_wallet_balance`, `::test_detects_bids_used_mismatch`, `::test_detects_wrong_award_winner`, `::test_detects_bid_debit_without_bid`, `::test_detects_broken_bid_hash_chain`, `::test_detects_broken_audit_chain`, `::test_detects_ledger_before_after_gap`; `tests/unit/test_invariants_job.py::test_violation_logs_and_alerts_without_pii` (Sentry capture mocked) |

**Supporting tests (not tied to a criterion)**
- `tests/integration/test_wallet.py`:
  - debit and credit write before/after correctly
  - the debit error carries `shortfallSantim`
  - replaying the same `idem_key` returns the original entry and writes nothing
  - the same key with a different amount/type raises
  - a debit on a missing wallet → `INSUFFICIENT_FUNDS`
  - a credit creates the wallet
  - non-int, zero or negative amounts → `TypeError`/`ValueError`
  - a type passed to the wrong function (e.g. `credit(..., BID_DEBIT)`) raises
- `tests/integration/test_ledger_constraints.py`:
  - DB CHECKs reject a wrong-sign amount for the type, an unknown type, a non-zero `ADMIN_ADJUSTMENT` that breaks `after = before + amount`, and a negative balance
  - `TEST_CREDIT` is rejected when the deployment env is `production` (K6)
- `tests/integration/test_limits.py`:
  - `charge_counters` creates the day and month rows
  - it rejects daily before monthly, and writes nothing on reject
  - a pending raise only applies after `pending_effective_at`
  - the day key uses Addis time at 23:59 / 00:01 EAT
  - concurrent charges never exceed the limit
- `tests/integration/test_audit.py`: the chain links; 50 concurrent writers still give one unbroken chain; `verify_chain` finds a tampered row.
- `tests/integration/test_db_helpers.py`:
  - `tx()` commits, and rolls back on exception
  - the isolation level is READ COMMITTED
  - `db_now()` moves forward inside one transaction (it's `clock_timestamp()`, not `now()`)
- `tests/unit/core/test_audit_hash.py` + `test_money.py` additions for the new pure helpers (keeps `app/core` at 100%).

## 2. Files

**Migrations**
- `migrations/versions/0001_initial.py`. Explicit SQL via `op.execute`, in FK order: users → user_limits → spend_counters → products → drops → registrations (without the `entry_ledger_entry_id` FK) → wallets → ledger_entries → free_tokens → bids → bid_attempts → idempotency_keys → topup_orders → payment_events → awards → prize_claims → claim_contact_attempts → audit_log → outbox → feature_flags → deployment (K6). It then adds the registrations→ledger FK and seeds `feature_flags` with the 4 keys, all `enabled=false`.
- §4.1 columns are folded into the CREATE statements, not ALTERs. It's one migration and nothing has been applied yet.
- Triggers:
  - `forbid_mutation()` BEFORE UPDATE OR DELETE on the 6 append-only tables
  - `reject_test_credit_in_production()` BEFORE INSERT on `ledger_entries`
- Grants: see §3.
- `downgrade()` drops everything in reverse order and revokes the grants.

**Schema beyond TDD §4/§4.1** (each one is from an accepted ADR or a B02 follow-up. I'm listing them so you can veto):
- `drops.paused_total_ms bigint NOT NULL DEFAULT 0 CHECK (>= 0)` replaces `paused_total_s` (ADR-008).
- `CHECK (0 < ALL(fee_ladder_santim))` and `entry_fee_santim` CHECK as in §4.1.
- `bids.handle text NOT NULL`: a snapshot of the handle that was hashed (C9). A later rename can't break old chains, and the invariants job can verify the chain.
- Millisecond alignment: `CHECK (col = date_trunc('milliseconds', col))` on `bids.accepted_at`, `bids.deadline_after`, `drops.started_at`, `drops.deadline_at`, `drops.paused_at` and `drops.closed_at`. Core hashes and compares in ms, so a µs value that is stored but not hashed would make the chain unverifiable. B06/B07 must write `date_trunc('milliseconds', clock_timestamp())`.
- `ledger_entries.type` CHECK (the 10 contract types) plus a sign CHECK per type: debits `< 0`, credits `> 0`, `ADMIN_ADJUSTMENT <> 0`. There are also `balance_before >= 0`, `balance_after >= 0`, and the TDD's `after = before + amount`.
- `ref_type` CHECK in (`TOPUP_ORDER`, `BID`, `DROP`, `REGISTRATION`, `DISPUTE`, `RETURN`, `ADMIN`, `TEST`). See K3.
- `idempotency_keys (user_id uuid REFERENCES users, key text, request_hash bytea NOT NULL, response_json jsonb NOT NULL, status_code smallint NOT NULL, created_at timestamptz DEFAULT clock_timestamp(), PRIMARY KEY (user_id, key))`. `status_code` is my addition: a replay has to return the same HTTP status.
- Indexes for known reads:
  - `ledger_entries (user_id, created_at DESC)` for `/wallet/ledger`
  - `bids (drop_id, user_id)`
  - `outbox (id) WHERE published_at IS NULL`
  - `topup_orders (user_id, created_at)`
  - `payment_events (merch_order_id)`
  - `audit_log (entity, entity_id)`
  - `free_tokens` partial (TDD)
  - `drops` × 2 (TDD)

**App code**
- `app/shared/db.py`:
  - `create_engine(url)` / `get_engine()`, an asyncpg pool with `pool_pre_ping`
  - `tx()`: `async with tx() as conn`. It uses `engine.begin()`, `isolation_level="READ COMMITTED"`, and `SET LOCAL lock_timeout = '2s'` so a stuck lock surfaces as an error instead of a pile-up
  - `db_now(conn) -> datetime` (`SELECT clock_timestamp()`)
  - `dispose_engine()`
- `app/shared/config.py`: adds `database_readonly_url`, used by the invariants job.
- `app/core/money.py`: `BALANCE_CAP_SANTIM: Final = 100_000` (PRD §6 "Maximum DROP balance: ETB 1,000").
- `app/core/audit_hash.py` (pure). `audit_hash(prev_hex | None, actor_type, actor_id, action, entity, entity_id, data, at_iso) -> hex` serialises with sorted keys, no whitespace and `ensure_ascii=False`, joined with `|` as in the bid chain. This chain is backend-only, so it gets no golden file.
- `app/modules/wallet/`:
  - `interface.py`: `debit`, `credit`, `get_balance`, the DTOs `LedgerEntry` and `LedgerType` (StrEnum), and the debit/credit type sets
  - `service.py`: the rules
  - `repo.py`: SQL via SQLAlchemy Core `text()` with bound params
  - `README.md` updated

  Algorithm, inside the caller's transaction:
  1. Credit only: `INSERT wallets ON CONFLICT DO NOTHING`.
  2. `SELECT … FOR UPDATE` on the wallet.
  3. Look up `(user_id, idem_key)`: a match returns the stored entry; a mismatch raises `LedgerIdempotencyMismatch`.
  4. Check never-negative and the cap.
  5. Insert the ledger row and update the projection (`version + 1`).

  It never commits and never makes network calls.
- `app/modules/limits/interface.py` + `service.py`:
  1. `charge_counters(conn, user_id, amount, now)` reads the effective limits from `user_limits` (a pending raise counts once `pending_effective_at <= now`; there's a default row if missing).
  2. It upserts the `D:` and `M:` rows (`ON CONFLICT DO NOTHING`), then `SELECT … ORDER BY period FOR UPDATE`. That's a fixed order: day, then month.
  3. It runs `core.limits.limit_check` on the **pre-charge** values.
  4. It then either raises `ProblemError(LIMIT_REACHED_DAILY|MONTHLY, 409)` or adds the amount.

  It returns `SpendSnapshot(today_spent, daily_limit, …)` for the `you` event.
- `app/modules/audit/interface.py` + `service.py`:
  - `write(conn, actor_type, actor_id, action, entity, entity_id, data) -> int` takes `pg_advisory_xact_lock(<audit key>)` (K5), reads the head hash, computes `audit_hash` with `at = date_trunc('ms', clock_timestamp())`, and inserts.
  - `verify_chain(conn) -> list[int]` returns the bad ids.
- `app/modules/invariants/` (new module; read-only SQL across tables, no writes, imports only `core` and `audit.interface.verify_chain`):
  - `check_all(conn) -> list[Violation]`. `Violation` = kind + entity ids + counts, never MSISDNs or names.
  - The checks: the TDD §4 five, plus the per-user before/after chain having no gaps, `drops.last_seq = max(bids.seq)`, `drops.last_bid_hash` equal to the last bid's hash, `registrations.entry_ledger_entry_id` pointing to an `ENTRY_FEE_DEBIT` of the same amount, and the audit chain.
  - Bid chain: per drop, check that `bids.prev_hash` of seq n equals the hash of n−1, and recompute `hn` with core. I can't recompute `h0` for seq 1 until B07 stores the genesis inputs. See K8.
- `app/entrypoints/worker.py`: `nightly_invariants` cron at 02:00 Addis (23:00 UTC). It runs as `drop_readonly`, logs `invariants_ok` or one `invariant_violation` per kind, and on any violation calls `sentry_sdk.capture_message(level="error")` with counts only.
- `tools/invariants.py` (`make invariants`): the same check against `DATABASE_READONLY_URL`. Exit code 1 on any violation.
- `tools/seed.py` (`make seed`):
  - Refuses unless `DROP_ENV in {dev, test}`.
  - Creates 6 users with fake numbers `+2519000000NN` and canonical handles, 2 products, and 3 drops: a SCHEDULED one with an entry fee, a LIVE one with bids, and an AWARDED one.
  - Money moves through `wallet.credit(TEST_CREDIT)` / `wallet.debit(...)` and limits through `charge_counters`. Bids are inserted directly with a correct `hn` chain, because the bid path arrives in B06.
  - Writes audit rows.
  - Idempotent: it does nothing if the seed marker user exists.
- `Makefile`: `seed` and `invariants` stop being stubs.
- `tests/integration/conftest.py`:
  - Creates the 3 roles in the container by running `infra/postgres/init/01-roles.sql`, adapted for the container's DB name.
  - Runs `alembic upgrade head` as `drop_migrator`.
  - Provides `app_engine`, `readonly_engine` and `migrator_engine`, plus per-test `TRUNCATE … RESTART IDENTITY` as the migrator.
- `.importlinter`: no change needed (`app.modules.*` independence already covers `invariants`).
- `docs/decisions/ADR-009-…` only if you pick an option below that changes the TDD (K1, K6).

**Contracts:** no change. `BALANCE_CAP`, `INSUFFICIENT_FUNDS` + `shortfallSantim`, the split `LIMIT_REACHED_*` codes and the 10 ledger types are already in `openapi.yaml`. No CHANGELOG bump; I'll confirm with `make openapi` and contract-keeper.

**Dependencies:** none new.

## 3. DB roles and grants

The roles are **not** created by the migration (that needs CREATEROLE, and prod roles are an ops concern). Dev uses `infra/postgres/init/01-roles.sql` and tests run the same file. The migration only GRANTs, so a missing role makes it fail loudly.

| Tables | `drop_app` | `drop_readonly` |
|---|---|---|
| `ledger_entries`, `bids`, `bid_attempts`, `payment_events`, `audit_log`, `idempotency_keys` (append-only) | SELECT, INSERT | SELECT |
| `wallets`, `registrations`, `spend_counters`, `drops`, `users`, `user_limits`, `free_tokens`, `topup_orders`, `awards`, `prize_claims`, `outbox`, `products` | SELECT, INSERT, UPDATE | SELECT |
| `registrations` (leave before start), `prize_claims` (contact phone purge, 90 days) | + DELETE | SELECT |
| `claim_contact_attempts` | SELECT, INSERT | SELECT |
| `feature_flags`, `deployment` | SELECT | SELECT |
| sequences (`audit_log_id_seq`, `outbox_id_seq`) | USAGE | — |

`drop_migrator` owns everything. A `forbid_mutation()` trigger on the append-only tables also stops the owner (defence in depth; a superuser can still disable it on purpose). Flag changes (two approvals, B04/B10) need UPDATE on `feature_flags`, so B04 will add that grant **to an admin path**. In B03 the app role can't flip a flag at all.

## 4. Conflicts and open decisions (not resolved silently)

| # | Conflict | Sources | What I'll do unless you say otherwise |
|---|---|---|---|
| **K1** | **The cap vs refunds.** TDD §4 puts `CHECK (balance_santim <= 100000)` on `wallets`, and the spec says "enforce cap on credits". But a user at ETB 980 who tops up to 1,000 and then gets a `DROP_CANCEL_REFUND` / `ENTRY_FEE_REFUND` would be blocked from a refund they're owed (and a drop cancel would fail as a whole). | TDD §4, spec, PRD "Maximum DROP balance: ETB 1,000" | **Recommend:** the cap applies to *inflows of new money* (`TOPUP_CREDIT`, `TEST_CREDIT`, credit `ADMIN_ADJUSTMENT`). Refund and reversal types (`ENTRY_FEE_REFUND`, `DROP_CANCEL_REFUND`, `DISPUTE_REFUND`, `RETURN_REVERSAL`) may go above it. The DB CHECK becomes `>= 0` plus a hard ceiling of ETB 2,000 as a backstop, and an invariant warns on any balance above 1,000. **Alternative:** a strict 1,000 everywhere, where refunds over the cap fail and need manual finance handling. **Needs your call.** |
| K2 | `INSUFFICIENT_FUNDS` HTTP status: `errors.py` docstring example says 402, the contract lists it under 409 for join and bid | `app/shared/errors.py`, `openapi.yaml` | Use **409** (contract wins), fix the docstring. `BALANCE_CAP` → 409 too (the contract gives no status; topups are B09). |
| K3 | Entry-fee ledger ref: TDD §5.5 says `ref=registration`, but `registrations` has a composite PK and no uuid, while `ledger_entries.ref_id uuid NOT NULL`; TDD's ref_type list has no `REGISTRATION` | TDD §4, §5.5 | `ref_type='REGISTRATION'`, `ref_id=drop_id` (the user is on the row). Same for `ENTRY_FEE_REFUND`. Add `ADMIN` and `TEST` ref types for adjustments and test credits. |
| K4 | Wallet sign rules: the TDD has no CHECK on `type` or its sign | TDD §4 ("enums as text + CHECK") | Add both (§2). |
| K5 | `audit_log` hash chain under concurrency: two writers would read the same head and fork the chain | TDD §4, §8.2 | Serialise audit writes with `pg_advisory_xact_lock` on a fixed key, taken **last** in any transaction (after drop → registration → wallet → spend_counters). Audit writes are not on the bid hot path (bids don't audit), so global serialisation is fine. |
| **K6** | **`TEST_CREDIT` production guard.** The spec says use `current_setting('drop.env')`, but custom GUCs can be `SET` by any session, so the app role could bypass the guard, and if the setting is unset the guard silently allows. | spec, TDD §11.1 | **Recommend:** a one-row `deployment(env)` table, written only by the migrator (the app has SELECT only). The trigger reads it and **fails closed**: `TEST_CREDIT` is allowed only when env ∈ {dev, test, staging}. The migration sets `env` from the `DROP_ENV` of the migrating process, and prod must run migrations with `DROP_ENV=production`. **Needs your OK**, since it differs from the spec's wording. |
| K7 | Do refunds decrement `spend_counters`? TDD §3.4 says the entry-fee types "both count" | TDD §3.4 | Not needed in B03 (no refunds are written yet). `charge_counters` only adds. I'll list it as a B07 decision. |
| K8 | The genesis hash (`h0`) has no stored inputs: `drops` has no column for the h0 value, and §8.1 makes it depend on `start_at` as it was when the drop went LIVE | TDD §4, §8.1, B02 follow-up | B03 checks links n ≥ 2 and recomputes each `hn` from its stored prev. I propose `drops.genesis_hash bytea` (set by B07 at go-live, ms-aligned `start_at`) so seq 1 can be checked too. Adding it now is cheap; say no if you'd rather B07 decide. |
| K9 | CLAUDE.md calls the TDD "v1.2"; the file's title line still says "v1.0" (with v1.1 and v1.2 notes under it) | `docs/tdd.md` line 1 | Cosmetic. Not touching it. |

## 5. Risks

- **The concurrency test on macOS Docker** may be slow or flaky with 200 tasks. I'll use one asyncpg pool (size 50, overflow 0). Each task opens its own `tx()`. The assertions are on outcomes only, not timing.
- **Clock alignment CHECKs** make B06/B07 writes fail if they forget `date_trunc('milliseconds', …)`. That's intended (a loud failure). Documented in the wallet/drops READMEs and the core README.
- **Global audit lock:** if audit is ever written on the bid path, it becomes a bottleneck. The audit README will say "not on the bid path", and concurrency-clock will check it.
- **Seed inserts bids directly** (no bid service until B06). It's isolated in `tools/seed.py`, dev/test only, and still produces a valid chain and ledger, so the invariants are meaningful.
- **`make verify` time** grows by the migration and integration tests (one container per session, truncate between tests).
- **No git remote**, so the PR can't be opened (same as B02). The report will give the title.

## 6. Order of work (small commits)

1. Integration conftest (roles + migrate) and failing migration/role tests.
2. `0001_initial` + grants + triggers, until criteria 1–2 are green.
3. `db.py` + helper tests.
4. `core` additions (cap constant, `audit_hash`) with unit tests, keeping 100% coverage.
5. Wallet: tests first (criteria 3–4), then the service.
6. Limits `charge_counters`, tests first.
7. Audit writer + chain verify.
8. Invariants module, worker cron, `tools/invariants.py`, `tools/seed.py`, Makefile (criterion 5).
9. `make verify`. Then the reviewers: ledger-money, concurrency-clock, security-privacy, contract-keeper. Then `report.md`.
