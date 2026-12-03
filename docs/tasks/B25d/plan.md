# B25d plan — only a cancel refunds, in the database (migration 0024)

**auto-approved** (`/task B25d auto`, started by /pm, 3 Dec 2026). The D-answers in §2 are the recommended ones
(the project-lead's scope brief and this plan), taken under **the owner's standing approval (27 Nov 2026)**. This
adds protections and changes no money rule: O6 (only a cancel refunds) is the owner's, built by B25a. **Nothing the
code still writes is refused** (§3): the only writer of either refund type is `lifecycle._refund_drop`, called by
the cancel alone, after it has set the drop CANCELLED in the same transaction; nothing writes POSTPONED since B25a.
So no owner ask.

Branch `task/B25d` from `main` `0c4ebe3` (contract 0.13.35, migration head 0023). **Migration `0024`**. **No
contract change** (a refused refund could only be a code bug, a 500; 0.13.36 stays free for B21j). No golden file,
no `ErrorCode`, no flag, no app code change outside `app/core/lifecycle.py`'s transition table (D3).

**Gates** (the spec; the owner's rule of 27 Nov 2026): `make check`, `python -m tools.timing_scan`, the migration
tests and the slow test files the trigger reaches, by file (§6). `make gate` and `make perf AB=main` on every perf
test (B13d: `ledger_entries` is a table the bid transaction uses) are **owed** in BACKLOG §3. Reviews:
ledger-money and concurrency-clock (the spec's panel; no PII, auth or contract change, so neither
security-privacy nor contract-keeper).

## 1. What changes
- **`0024_refund_needs_cancel`**: `require_cancelled_drop_refund()` and the trigger
  `ledger_entries_refund_needs_cancel` `BEFORE INSERT ON ledger_entries FOR EACH ROW WHEN (NEW.type IN
  ('ENTRY_FEE_REFUND','DROP_CANCEL_REFUND'))`. It finds the refund's drop through the debit it reverses, as the
  `refund_without_cancel` invariant does:
  - `ENTRY_FEE_REFUND`: the `ENTRY_FEE_DEBIT`'s `ref_id` (the drop: `registrations.join` books it so);
  - `DROP_CANCEL_REFUND`: the bid whose `ledger_entry_id` is the reversed `BID_DEBIT` (UNIQUE, indexed), and that
    bid's id is the debit's `ref_id`; then the bid's `drop_id`;
  - and the refund's own `ref_id` must be its debit's (D2).
  It refuses (`check_violation`, 23514) unless that drop exists and is CANCELLED. A plain read: no row lock
  (§4). Hardened as every guard (owned by `drop_migrator`, `SET search_path = pg_catalog, pg_temp`,
  `public.`-qualified names, not SECURITY DEFINER, EXECUTE revoked from PUBLIC).
- **`guard_drop_status()`** (0005) replaced with `CREATE OR REPLACE`, word for word but for SCHEDULED's targets:
  `('LIVE','CANCELLED')` (D3). POSTPONED stays a status (old drops keep it) and stays final.
- **`app/core/lifecycle.py`**: `ALLOWED_TRANSITIONS["SCHEDULED"]` loses POSTPONED (the mirror of the guard, pinned
  by `test_drop_status_transitions`); the module docstring says so.
- **Between drops** (as 0021–0023; D5): `SET LOCAL lock_timeout = '2s'`; 55006 `object_in_use` while a drop is LIVE
  or PAUSED or SCHEDULED to start within **30 minutes**; `LOCK TABLE ledger_entries IN SHARE ROW EXCLUSIVE MODE`
  (what `CREATE TRIGGER` takes anyway: every insert waits on it), then the check again under the lock. The
  pre-deploy's window (`tools/render_db.py` `_DROPS_IN_THE_WAY`, its message in `render_launch.py`) widens from 20
  to 30 minutes ("the widest window covers them all").
- **Downgrade**: same between-drops prologue; drops the trigger and the function; puts 0005's `guard_drop_status`
  back (the same template, so word for word). It refuses nothing: no data depends on 0024.
- **Tests** (§3, D4): the new `tests/integration/test_b25d_migration.py`; NIT 5 in `test_engine_lifecycle.py`; the
  fixtures that book refunds on drops that are not cancelled move to real CANCELLED drops, or (old or forged rows)
  are written as the migrator with the two guards off for that transaction (the `_tamper` way).
- **Docs**: ADR-003's amendment and ADR-020 (no longer "proposed as B25d"); TDD §3.2 (a v1.4 sentence: the
  database refuses a spend refund unless the drop is CANCELLED, and SCHEDULED → POSTPONED); the invariants README
  (`refund_without_cancel` is detection for old rows and rows written with the trigger off), the wallet,
  lifecycle and limits READMEs (`limits/README.md:44` "(cancel, postpone)", stale since B25a); render-staging.md
  (step 1's windows, the pre-deploy's 30 minutes, step 4's 0024 note).

## 2. Decisions (recommended answers taken: standing approval)
| # | Question | Answer |
|---|---|---|
| D1 | Guard `DROP_CANCEL_REFUND` the same way? | **Yes.** The cancel is its only writer (`_refund_drop`), the `refund_without_cancel` invariant has demanded a CANCELLED drop for it since B07 with no old-row exception (the gate refunded entry fees only), it costs only the cancel, and B12c's struck bullet named both types: this discharges it in full. ~5 more test sites. |
| D2 | Also require the refund's `ref_id` to be its debit's (the drop, the bid)? | **Yes.** The refund sums by the refund's own `ref_id` (`wallet/repo.py` `drop_refunds`, the result, My drops), so a refund naming another drop or bid would make them lie even when the money is right. Today only `reversal_mismatch` (detection) holds it; the code always writes it so. |
| D3 | `guard_drop_status` loses SCHEDULED → POSTPONED? | **Yes.** Nothing produces POSTPONED since B25a. With D1, a drop that became POSTPONED by mistake would strand its entries: POSTPONED → CANCELLED is refused, and no refund could be booked for it. Old POSTPONED drops keep their status (a trigger on UPDATE sees new changes only). `core.lifecycle` mirrors it. |
| D4 | How tests make old or forged rows | **As the migrator, the guard off for one transaction** (`ALTER TABLE … DISABLE TRIGGER`, then `ENABLE`, as `test_invariants._tamper` does): `legacy_gate_postpone` (the old gate's POSTPONED + refunds), and the two detection tests of `refund_without_cancel`. Every other guard stays on for those rows (unlike the superuser's `session_replication_role = replica`, which switches every trigger off). Tests of other rules (the cap, the ceiling, the flags, mirrored reversal) book their refunds on **real CANCELLED drops** (and real bid rows for bid fees), so the trigger under test is never off. |
| D5 | The migration's refusal window | **LIVE or PAUSED, or SCHEDULED within 30 minutes**: it covers the old gate's T−30 for a worker older than B25a still leading during the pre-deploy (staging hasn't had B25a's code yet). 0023 used 20. |

## 3. What the trigger would refuse today (the owner's condition)
- **App code**: nothing. `refund_spend` with either type is called only from `lifecycle._refund_drop`
  (`app/modules/lifecycle/service.py`), whose only caller is the cancel, after `mark_cancelled` in the same
  transaction under the drop's lock. A replayed refund books nothing (the key is found first), so it never reaches
  the trigger. `DISPUTE_REFUND` (B11) is another type: untouched. POSTPONED: no writer since B25a.
- **Old code on staging** (a worker older than B25a, until the redeploy): its T−30 gate's `ENTRY_FEE_REFUND`s and
  its SCHEDULED → POSTPONED would be refused. Hence D5 and the deploy order (§5): never an old worker after 0024.
- **Tests**: ~14 sites book refunds on drops that aren't cancelled, or move a drop to POSTPONED (D4).

## 4. Locking, clock, cost
- **No new lock in any app transaction.** The trigger reads `ledger_entries` (the debit, by primary key),
  `bids` (by `ledger_entry_id`, UNIQUE) and `drops` (by primary key) without a row lock. Safe because CANCELLED is
  final (`guard_drop_status` has no way out of it), and the cancel sees its own update. A lock on the drop here
  would break the lock order (drop → registration → wallet: the ledger insert runs under the wallet lock).
- **No clock read** in the trigger or the guard.
- **The bid transaction** inserts `BID_DEBIT`s only: it pays the `WHEN` test (no function call). A join's
  `ENTRY_FEE_DEBIT` the same. Expected neutral; unmeasured until `make perf AB=main` (owed).
- **The cancel** pays three index lookups per refund row (S4's cancel cost is B12c's to measure).
- **Deploy**: `CREATE TRIGGER` takes `ledger_entries` in SHARE ROW EXCLUSIVE: every bid, join and refund waits
  while it holds it (milliseconds). `lock_timeout` 2 s bounds the wait for it (behind a long transaction it fails
  fast; retry), and the window keeps it out of drops. `CREATE OR REPLACE FUNCTION` takes no table lock. Lock order
  with the bid path: the migration holds `drops` in ACCESS SHARE (the check) then `ledger_entries`; a bid holds
  ROW SHARE / ROW EXCLUSIVE on `drops` (compatible) before its ledger insert: no cycle.

## 5. Deploy note (in the migration's docstring and render-staging.md)
- **Order:** B25a's code must be the leading worker **before** 0024 is applied (an older engine's gate would be
  refused and retried every tick: nothing written, but noise; and a gated free drop's POSTPONED too). On Render the
  migration runs in the worker's pre-deploy while the old worker still leads: deploy B25a's worker first (the
  pending "B29 + B25a + B30 + B31" redeploy), or apply 0024 with no drop starting within 30 minutes (0024 refuses
  otherwise, and the pre-deploy stops first). Then the code (nothing reads 0024: any order after).
- **Between drops**, `lock_timeout` 2 s, 55006 / 55P03 → retry later.
- **Rollback:** the code may roll back to anything from B25a on. **Rolling the worker back past B25a needs 0024
  downgraded first** (a project decision: runbook step 5), or the old gate's refunds are refused. The downgrade
  refuses nothing and loses nothing.

## 6. Criteria → tests
| # | Criterion | Test(s) |
|---|---|---|
| 1 | The trigger: CANCELLED booked; SCHEDULED, LIVE, PAUSED, NO_WINNER, POSTPONED and no drop refused (23514), both types, as the app role; hardened | `test_b25d_migration.py::test_entry_fee_refund_needs_a_cancelled_drop`, `::test_bid_fee_refund_needs_a_cancelled_drop`, `::test_a_refund_with_no_drop_or_bid_is_refused`, `::test_0024_functions_are_hardened` |
| 2 | Trigger order: the older refusals keep their messages | `::test_the_trigger_fires_after_the_older_guards` (names in `pg_trigger` order); `test_money_guards.py`, `test_wallet.py::test_reversal_rules`, `test_ledger_constraints.py` unchanged and green |
| 3 | D1 (`DROP_CANCEL_REFUND`), D2 (the ref), D3 (no SCHEDULED → POSTPONED) | `::test_bid_fee_refund_needs_a_cancelled_drop`, `::test_a_refund_names_its_debits_drop_or_bid`, `::test_scheduled_never_becomes_postponed`; `test_b07_db_guards.py::test_drop_status_transitions` (pinned to `core.lifecycle`); `tests/unit/core/test_lifecycle.py` |
| 4 | Old rows stay valid | `test_invariants.py::test_an_old_gate_postpone_is_clean` (the helper now writes as the migrator, guards off) and every `legacy_gate_postpone` user |
| 5 | NIT 5: a paid drop under its minimum starts, ends NO_WINNER, keeps its entries; its refund refused | `test_engine_lifecycle.py::test_under_minimum_paid_drop_ends_no_winner_and_keeps_its_entries` |
| 6 | Downgrade and up again; 0005's guard back word for word | `::test_upgrade_refused_mid_drop_and_downgrade_restores_0023` (migration database) |
| 7 | Between drops (30 min), `lock_timeout`, deploy note | the same migration test (LIVE and a drop starting in 25 minutes refused 55006); `test_render_predeploy.py` (a drop 25 minutes away stops the pre-deploy); docstring + runbook |
| 8 | Every real path green | `test_cancel_refunds.py`, `tests/concurrency/test_cancel_concurrency.py`, `test_admin_lifecycle_api.py`, the files of §7 |

## 7. Runs (by file; no gate, no perf)
`make check`; `python -m tools.timing_scan`; slow files: `test_b25d_migration.py`, `test_migrations.py`,
`test_b07_db_guards.py`, `test_b05_db_guards.py`, `test_wallet.py`, `test_wallet_api.py`, `test_refund_spend.py`,
`test_flags_in_db.py`, `test_money_guards.py`, `test_ledger_constraints.py`, `test_invariants.py`,
`test_cancel_refunds.py`, `tests/concurrency/test_cancel_concurrency.py`, `test_engine_lifecycle.py`,
`test_admin_postpone_api.py`, `test_admin_lifecycle_api.py`, `test_drops_api.py`, `test_handle_rename_api.py`,
`test_gateway_live.py`, `test_my_drops_api.py`, `test_notifications.py`, `test_render_predeploy.py`, the importers
of `tests/_public_log.py` and of `legacy_gate_postpone`, and the refund readers (`test_ledger_presentation_api.py`,
`test_b23b_bid_receipts.py`, `test_join_live.py`, `test_reports.py`, `test_result_api.py`). Each run under
~15 minutes (else ask first).

## 8. Backlog rows taken
- BACKLOG §4 "### B25d" (the whole row: the trigger, the optional guard, NIT 5).
- `docs/tasks/B12c/spec.md:16-18`, the struck refund-trigger bullet (both types, narrowed to CANCELLED).
- B25a report §6 item 1, and item 4's second half (NIT 5).
- Not a row, same subject: `app/modules/limits/README.md:44` "(cancel, postpone)".

Left: removing the old gate's code and `legacy_gate_postpone`'s users (before launch); `count_active` (B21j); the
two-engine SCHEDULED leg (B12c); B20e's safer-play trigger (phase 2).

## 9. Risks and doc conflicts
- **Doc conflicts: none.** TDD v1.4 (§0, §3.2), ADR-003's amendment, ADR-020 §4–§5 and the invariants agree; two
  notes, not conflicts: the invariant still accepts the old gate's POSTPONED refunds while the trigger refuses new
  ones (detection vs prevention, on purpose); ADR-009's "refunds are never gated" is about the flags (the refund
  trigger is no flag).
- **Staging still runs a worker older than B25a** (the redeploy is pending): §5's order; D5's window.
- **Test churn** is the main cost (~14 sites, one helper); a missed site shows as a red test, not a silent hole.
- **Timing:** no new wall-clock read or deadline in a test (the NIT 5 test backdates the deadline in SQL, the
  migration test seeds times from the DB clock); `tools.timing_scan` confirms.
