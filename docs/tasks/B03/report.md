# B03 — Schema v1.1, DB helpers, ledger service, invariants — report

**Branch:** `task/B03` (5 commits on top of `main` a433342) · **Status:** done; `make verify` green.
**PR:** not opened, because the repo still has no git remote (same as B01/B02). Title when it is opened:
`B03: Schema v1.1, DB helpers, ledger service, invariants`.

## What changed

- **`migrations/versions/0001_initial.py`.** One migration with explicit SQL for every table in TDD §4 + §4.1 (§4.1 is folded into the CREATEs), plus `idempotency_keys` and `deployment`. Tables are created in FK order: `ledger_entries` and `free_tokens` come before `bids`. Beyond the TDD:
  - `drops.paused_total_ms` (ADR-008).
  - `drops.genesis_hash` (K8).
  - `bids.handle`, a snapshot of the handle that was hashed (B02 C9).
  - `ledger_entries.wallet_version` and `ledger_entries.reverses_entry_id`.
  - CHECKs that clock columns are millisecond-aligned.
  - CHECKs on ledger type, sign, and that each type carries the right ref type; a refund must name the debit it reverses.
  - Balance between 0 and the ETB 2,000 ceiling on both wallets and ledger rows.
  - Deadline never past the hard stop.
  - Entry fee + ladder ≤ ETB 200, and every ladder fee > 0.
- **Roles and grants.**
  - `drop_app` has SELECT + INSERT only on the six append-only tables. A `forbid_mutation` trigger blocks UPDATE, DELETE and TRUNCATE there, even for the owner.
  - `drop_readonly` has SELECT only.
  - PUBLIC loses CREATE on `public` and TEMPORARY on the database.
  - A trigger stops anyone deleting a registration that paid an entry fee or placed bids (TDD §5.5).
  - The migration only GRANTs; roles come from `infra/postgres/init/01-roles.sql` (dev and tests) or from ops (prod).
- **TEST_CREDIT guard (K6).**
  - A trigger reads the one-row `deployment(env)` table, which only the migrator can write. It **fails closed**: TEST_CREDIT is allowed only in dev, test or staging.
  - The migration takes `DROP_ENV` from the process environment only. It refuses if the variable is missing or invalid, and refuses offline (`--sql`) mode.
  - The worker refuses to start if `deployment.env` differs from its own `DROP_ENV`.
- **`app/shared/db.py`.**
  - `create_engine`, `get_engine`, `dispose_engine`.
  - `tx()`: READ COMMITTED with `SET LOCAL lock_timeout = '2s'`.
  - `snapshot()`: REPEATABLE READ, READ ONLY.
  - `db_now()` (`clock_timestamp()`) and `db_now_ms()`.
  - `assert_deployment_env()`.
  - Config gains `DATABASE_READONLY_URL`. In production, all three DB URLs must be set explicitly.
- **`app/core`.**
  - `money.BALANCE_CAP_SANTIM` (ETB 1,000) and `BALANCE_HARD_CEILING_SANTIM` (ETB 2,000).
  - New pure `audit_hash` module: canonical JSON, floats rejected. Backend-only, so no golden file.
- **`modules/wallet`.**
  - `debit`, `credit(..., reverses=)`, `spend`, `get_balance`.
  - The wallet row is locked `FOR UPDATE` before the replay check, so replays can't race.
  - Never negative (`INSUFFICIENT_FUNDS` 409 with `shortfallSantim`).
  - The cap applies to new money only (K1).
  - A refund must give back exactly its debit, to the same user, at most once.
  - `spend()` does the debit and `limits.charge_counters` in one savepoint: a rejection leaves nothing even if the caller commits, and a replay doesn't count twice.
- **`modules/limits`.** `charge_counters` locks the `D:` then `M:` rows, applies `core.limits.limit_check` to the pre-charge values, then adds the charge. `effective_limits` applies a pending raise once its 24 h wait is over.
- **`modules/audit`.**
  - `write()` is serialised by `pg_advisory_xact_lock` and hash-chained.
  - It refuses PII, using the shared redaction rules.
  - `verify_chain()` checks the chain.
- **`modules/invariants`** (new). 14 kinds, listed in its README. They cover the TDD §4 five plus:
  - the ledger chain by `wallet_version`, and wallet version contiguity
  - entry-fee links, orphan entry-fee debits and REFUNDED status
  - reversal mismatches
  - each paid bid's fee equals the ladder fee
  - `registrations.spent_santim`
  - the drop head (last seq, last hash, leader)
  - the bid hash chain, including deadlines never going down
  - the audit chain
  - balance above the cap (a warning, not an error)

  Violations carry ids and counts only.
- **Worker:** `nightly_invariants` cron at 23:00 UTC (02:00 Addis), with `WorkerSettings.timezone = UTC`. It runs as `drop_readonly` in one snapshot and sends a Sentry alert with counts only.
- **Tools:**
  - `tools/invariants.py`: `make invariants`, exit 1 on any error-level violation.
  - `tools/seed.py`: `make seed`, dev/test only, checked against both `DROP_ENV` and `deployment.env`. It creates 6 users, 3 drops and 9 bids, moving money only through `spend`/`credit`. It is idempotent.
  - `make migrate` loads `.env` so dev keeps working now that `DROP_ENV` must be explicit.
- **Contract 0.1.2 (docs only).** `Wallet.balanceCapSantim` caps new money; refunds can push a balance above it. CHANGELOG bumped. The app version now reads `0.1.2`. **Frontend:** don't assume `balanceSantim <= balanceCapSantim`.
- **Tests:**
  - Shared Testcontainers fixtures (`tests/_db.py`): one container, an engine per role, a superuser truncate between tests, and a separate empty DB for migration tests.
  - The superseded alembic smoke test was removed (`test_migrations.py` replaces it).
  - The docstring example in `errors.py` now uses 409 for `INSUFFICIENT_FUNDS` (K2).

## Acceptance criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| 1 | `alembic upgrade head` on an empty DB; `downgrade base` works | `tests/integration/test_migrations.py`: 9 passed. On a fresh DB, upgrade produces exactly the expected columns for all 21 tables. The 4 flags are seeded OFF and `deployment` is `test`. After `downgrade base`, **0** relations, functions or triggers are left. Up → down → up round-trips. A missing or invalid `DROP_ENV` and `--sql` mode are both refused, with nothing created. |
| 2 | The app role can't UPDATE/DELETE `ledger_entries` (permission denied) | `tests/integration/test_db_roles.py`: 55 passed. UPDATE, DELETE and TRUNCATE on all 6 append-only tables give SQLSTATE **42501** "permission denied". The owner is blocked by the trigger ("append-only"), TRUNCATE included. `drop_readonly` can't write to any of the 21 tables. The app role can't change flags or `deployment`, can't create temp tables or objects in `public`, and can't delete a paid registration. A grants snapshot test fails if a future table is missing grants or has too many. |
| 3 | 200 concurrent 1-santim debits on a 100-santim wallet → exactly 100 succeed, balance 0, ledger sums match | `tests/concurrency/test_wallet_concurrency.py`: passed. **100 OK / 100 INSUFFICIENT_FUNDS**, balance 0, ledger sum 0, 101 rows. The `balance_after` values in `wallet_version` order are exactly 99 → 0, so the run was strictly serial. `check_all` reports no violations. The concurrency reviewer ran it 5 more times: 0.61–0.73 s, all green. |
| 4 | Credit beyond the cap → `BALANCE_CAP`, nothing written | `test_wallet.py::test_credit_beyond_cap_rejected_nothing_written` covers TOPUP, TEST and ADMIN credits: 409 `BALANCE_CAP`, and the ledger row count and wallet `version` are unchanged. `…_on_new_wallet_writes_nothing` checks that no wallet row is created. Exactly reaching the cap is OK. Under K1, refunds may exceed the cap up to ETB 2,000 and then hit `BALANCE_CAP` (`test_refund_stops_at_hard_ceiling`). |
| 5 | Invariants: zero violations on a seeded DB, and a corrupted projection is detected | `tests/integration/test_invariants.py`: 24 passed. The seeded DB has **0** violations. Each of the 14 kinds has a test that corrupts the data and checks the exact kind and id is reported. The wallet balance +1 test reports `wallet_ledger_mismatch` with that user's id. `test_every_sql_check_has_a_detection_test` fails if a new SQL check has no detection test. `tools.invariants.run` returns 0 on the seed and 1 after corruption. `tests/unit/test_invariants_report.py` checks the alert text (counts only, no PII) and the cron schedule. |

**Full gates**
- `make verify`: exit 0.
  - ruff clean; mypy strict "no issues found in 123 source files".
  - **707 passed, 36 xfailed.** The xfails are contract routes not built yet, carried over from B01.
  - `app/core` coverage: **100.00%** (330 statements, 128 branches).
  - Contract drift OK; import-linter 6 kept, 0 broken; bandit clean; pip-audit "No known vulnerabilities found".
- `make check`: 5.8 s (531 passed). It was about 5 s before; DB tests are `slow` and run only in verify.
- No golden CSV or `tools/gen_golden.py` change.
- **Not run:** `make up && make migrate && make seed && make invariants` against the docker-compose dev stack. The same code paths (migration, seed, `tools.invariants.run`) run against Testcontainers.

## Reviews

All four reviewers ran: ledger-money, concurrency-clock, security-privacy and contract-keeper. Fixed in commit 74a224a:

| Finding | Fix |
|---|---|
| **Blocker (security B1):** the TEST_CREDIT guard failed open if a migration ran without `DROP_ENV` (the default and `.env` said `dev`) | `DROP_ENV` is required from the process environment and `--sql` is refused; the worker checks `deployment.env` at startup; tests cover each case |
| Temp tables could shadow real tables on a pooled connection; CREATE on `public` relied on PG16 defaults | REVOKE TEMPORARY / CREATE from PUBLIC, with tests |
| Row triggers don't stop TRUNCATE | Statement-level TRUNCATE triggers. Tests now truncate as superuser in `replica` mode |
| Nothing stopped PII entering permanent audit rows | `audit.write` rejects anything the redaction rules would change |
| Ledger chain was ordered by wall-clock `created_at` (NTP steps could give false alerts) | `wallet_version` + `UNIQUE(user_id, wallet_version)`; the invariant orders by it and checks contiguity |
| A debit could commit for a rejected bid if the caller caught `LIMIT_REACHED` and committed; a replay counted the limits twice | `wallet.spend()`: savepoint, and the counters are skipped on a replay |
| Refunds weren't tied to their debit (a double refund would pass every check) | `reverses_entry_id UNIQUE` + CHECK; `credit` checks user, amount and type; `reversal_mismatch` invariant |
| A paid registration could be deleted without trace | DELETE trigger; `entry_fee_orphan` invariant, which also checks REFUNDED status |
| No DB backstop for the hard stop or the per-drop guardrail; no CHECK pairing type and ref; no ceiling on ledger rows | CHECKs added (all tested) |
| Missing invariants: ladder fee, `spent_santim`, leader, deadline never going down | Added, each with a detection test |
| `db_now()` returns µs but clock columns reject µs | `db_now_ms()` |
| arq cron ran in host-local time | `WorkerSettings.timezone = UTC` |
| Contract: balances may exceed `balanceCapSantim`; `LedgerType` and migration type lists not pinned | Contract 0.1.2 note + CHANGELOG; pin tests in `tests/contract` |
| Production could silently use the dev DB URLs | `_production_guards` requires explicit URLs |
| `registered_at` used `now()` | `clock_timestamp()` |

## Deviations from the plan

- **Schema additions beyond the plan, all from reviews:**
  - `ledger_entries.wallet_version`, `ledger_entries.reverses_entry_id`
  - the `ladder_total()` function and the guardrail CHECK
  - the hard-stop CHECK
  - the TRUNCATE triggers and the registration delete guard
  - the REVOKEs on TEMPORARY and CREATE
- **`RefType.DROP` was removed.** Each ledger type now has exactly one ref type, and cancel refunds reference the bid. K3 is unchanged: entry fees use `REGISTRATION` + drop id.
- **`wallet.spend()` is new API.** Bids and entry fees should use it, not `debit` + `charge_counters`.
- **K6 is stricter than planned.** The plan let the migration take its env from settings. It now requires `DROP_ENV` explicitly, and the worker checks the env at startup.
- **A contract change was made.** The plan expected none; this one is docs only (0.1.2).
- **Not done here:** the api and engine startup check of `deployment.env`. Neither touches the DB yet. Add it when they do (B04/B06).

## Decisions waiting on you

1. **Decided 21 Nov 2026: yes, in B04** (`docs/decisions/ADR-009-flags-enforced-in-db.md`, added to
   `docs/tasks/B04/spec.md` as scope + criterion 7). ADR-009 refines the proposal: new `topup_orders` are
   gated rather than `TOPUP_CREDIT`, so a top-up paid before a flag flip is still credited.
   Original finding: **Feature flags enforced inside the DB** (money review #8). Rule 9 says no ETB may move while the paid flags are off, even through direct API calls. Today only callers check the flags, and the TDD reads them before the transaction, so a flag switched off mid-request can race. The proposal is a `BEFORE INSERT` trigger on `ledger_entries`:
   - `BID_DEBIT` and `ENTRY_FEE_DEBIT` require `PAID_BIDDING_ENABLED`.
   - `TOPUP_CREDIT` requires `TOPUP_ENABLED`.
   - Refunds stay allowed.

   This is robust because the app role can't UPDATE `feature_flags`. The catch is that dev, seed and tests would have to switch the flags on as the migrator. I didn't do it because it changes how B04/B06 treat flags. Recommendation: yes, as a new migration in B04.
2. **Re-joining a postponed drop** (money review #7). TDD §3.2 says users join the same drop again after a postponement. But the `registrations` PK `(drop_id, user_id)` and the ledger key `entry:<drop_id>` allow only one round: the second debit would replay as a no-op. Options:
   - a `round` column in the key and the ref
   - archive the refunded row
   - make postpone create a new drop

   This needs deciding before B05/B07.
3. **K7: do refunds give spend-limit room back?** `charge_counters` only adds today. This is a B07 decision.

## Follow-ups

- **B04:**
  - Enforce `break_until` / `excluded_until` in join and bid; `charge_counters` only checks amounts.
  - Decide whether `user_limits` is locked `FOR SHARE`; it's read without a lock now (concurrency N1).
  - Call `assert_deployment_env` at api startup.
  - ADR-009: paid flags enforced in the DB (migration `0002`, criterion 7 in the B04 spec).
- **B05/B06:**
  - Use `spend()` and `db_now_ms()`.
  - Map SQLSTATE 55P03 (lock_timeout) to a retryable Problem, which needs a contract change.
  - Record rejected `bid_attempts` in their own transaction (TDD §5.2).
  - Derive ledger keys on the server.
- **B07:**
  - Cancel/postpone refunds must lock wallets `ORDER BY user_id` and use `credit(..., reverses=)`.
  - Set `drops.genesis_hash` at go-live.
  - Don't set `last_bid_hash` on a drop with no bids, or `drop_head_mismatch` fires.
- **B09:** a `returns` table for `/wallet/returns`. `RETURN_TO_TELEBIRR_DEBIT` needs a ref target.
- **Products/admin task:**
  - The contract's `Product.images` (required), `warranty`, `deliveryTerms` and `referenceSource` have no columns.
  - `condition` has no CHECK.
  - `drops.status` has DRAFT, which `DropStatus` lacks.
  - `DropResult.cancelReason` has no column.
  - `awards.fulfilment_status` has no CHECK.

  All are TDD/contract gaps; add them with a new migration.
- **Retention:** `idempotency_keys` is append-only, so a TTL purge needs a migrator job.
- **Operations:**
  - The nightly job holds one snapshot for the whole scan; batch it or set an arq `timeout` as data grows.
  - The audit hash is unkeyed, and any session can hold the audit advisory key. Consider HMAC or a SECURITY DEFINER writer.
- **Dev:** run `make up && make migrate && make seed && make invariants` once on the compose stack.
