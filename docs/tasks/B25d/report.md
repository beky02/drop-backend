# B25d report — only a cancel refunds, in the database (migration 0024)

Branch `task/B25d`, cut from main `0c4ebe3` (contract 0.13.35, migration head 0023) in worktree
`friendly-perlman-f3cb40`, started by /pm (`/task B25d auto`). **Migration `0024_refund_needs_cancel`**; **no
contract change** (0.13.36 stays free for B21j); no golden file, `ErrorCode` or flag. Plan auto-approved under
**the owner's standing approval (27 Nov 2026)**: it adds protections and changes no money rule (O6, only a cancel
refunds, is the owner's, built by B25a). **Nothing the code still writes is refused** (plan §3), so no owner ask.
Not pushed, not merged; the shared dev database not migrated (Testcontainers only).

## 1. What changed
- **`migrations/versions/0024_refund_needs_cancel.py`**
  - `require_cancelled_drop_refund()` + trigger `ledger_entries_refund_needs_cancel` (`BEFORE INSERT … WHEN
    (NEW.type IN ('ENTRY_FEE_REFUND','DROP_CANCEL_REFUND'))`): the refund's drop is found through the debit it
    reverses, as `refund_without_cancel` finds it (an entry fee's `ref_id`; a bid fee's bid row by
    `bids.ledger_entry_id`, whose id is the debit's `ref_id`), the refund's own `ref_id` must be its debit's, and
    the drop must exist and be CANCELLED; else 23514. Plain reads, no lock (CANCELLED is final; the cancel sees
    its own update). Hardened as every guard. The name sorts after `…_mirrored_reversal` and `…_paid_flag`, so
    their refusals keep coming first.
  - `guard_drop_status()` replaced (`CREATE OR REPLACE`) without SCHEDULED → POSTPONED (D3); otherwise 0005's
    word for word (one template for up and down).
  - Between drops: `lock_timeout` 2 s; 55006 while a drop is LIVE or PAUSED or SCHEDULED within **30 minutes**
    (D5: the old gate's T−30), checked unlocked, then again under `LOCK TABLE ledger_entries IN SHARE ROW EXCLUSIVE
    MODE`. The docstring carries the deploy order (B25a's worker leads first), the rollback (past B25a: 0024 down
    first) and Render.
  - Downgrade: the same prologue; drops the trigger and function; 0005's guard back word for word. Loses nothing.
- **`app/core/lifecycle.py`**: `ALLOWED_TRANSITIONS["SCHEDULED"]` = `{LIVE, CANCELLED}` (the guard's mirror) and
  the docstring. No other app code changes.
- **`tools/render_db.py`, `tools/render_launch.py`**: the pre-deploy's "deploy between drops" window 20 → 30
  minutes ("the widest window covers them all").
- **Tests** (plan D4):
  - new `tests/integration/test_b25d_migration.py` (30 tests): both refund types against every status (only
    CANCELLED books), no drop / no bid / a missing bid row, the ref rule both ways and the bid row's id, SCHEDULED
    → POSTPONED refused (→ CANCELLED and → LIVE kept), hardening, trigger order, the runbook's pre-check
    (`PRE_DEPLOY_CHECK`), and on the migration database: the upgrade refused while a drop is LIVE and while one
    starts in 25 minutes, up, the downgrade refused while a drop is LIVE but not for one 25 minutes away, down
    (0005's guard back word for word), up again;
  - `test_engine_lifecycle.py::test_under_minimum_paid_drop_ends_no_winner_and_keeps_its_entries` (ledger NIT 5);
  - `tests/_drops.py`: `as_migrator_without(engine, *guards)` (a migrator transaction with those triggers off for
    it alone, every other guard on: `_tamper`'s way); `legacy_gate_postpone(engine, drop)` now writes the old
    gate's rows on it (`STATUS_GUARD`, `REFUND_GUARD` off), in its own transaction; `cancelled_drop`,
    `insert_bid_row`;
  - moved: the six `legacy_gate_postpone` callers (now pass an engine); the six `move_status(…, "POSTPONED")` /
    `UPDATE … 'POSTPONED'` sites (`test_admin_postpone_api` ×2, `test_admin_lifecycle_api`, `test_drops_api`,
    `test_handle_rename_api`, `test_join_api`: the last found by the money review) to `legacy_gate_postpone`; the refund fixtures of `test_wallet` (3 tests),
    `test_flags_in_db`, `test_refund_spend`, `test_wallet_api`, `test_b05_db_guards` to real CANCELLED drops (and
    real bid rows); the two `refund_without_cancel` detection tests now assert the trigger's 23514 first, then forge
    the row as the migrator with the trigger off; `tests/unit/core/test_lifecycle.py` (the mirror);
    `test_render_predeploy.py` (a drop 25 minutes away stops the pre-deploy).
- **Docs**: ADR-003's amendment and ADR-020 (built, not "proposed"); TDD §3.2 (a v1.4 line); the wallet,
  lifecycle, limits (`(cancel, postpone)`, stale since B25a) and invariants READMEs; render-staging.md (step 1's
  windows, the pre-deploy's 30 minutes, step 4's 0024 note).

## 2. Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| 1 | The trigger, both types, every status, no drop or bid; hardened | `test_b25d_migration.py`: `test_entry_fee_refund_needs_a_cancelled_drop[*]` (11), `test_bid_fee_refund_needs_a_cancelled_drop[*]` (11), `test_a_refund_with_no_drop_or_bid_is_refused`, `test_0024_functions_are_hardened`: passed |
| 2 | Older refusals keep their messages | `test_the_trigger_fires_after_the_older_guards`; `test_money_guards.py`, `test_ledger_constraints.py`, `test_wallet.py::test_reversal_rules` (its "must name", "exactly", "not found", "cannot reverse" and the second refund's unique `reverses_entry_id`): passed |
| 3 | D1, D2, D3 | `test_bid_fee_refund_needs_a_cancelled_drop`, `test_a_refund_names_its_debits_drop_or_bid`, `test_scheduled_never_becomes_postponed`, `test_b07_db_guards.py::test_drop_status_transitions` (every pair, pinned to `core.lifecycle`), `tests/unit/core/test_lifecycle.py`: passed |
| 4 | Old rows stay valid | `test_invariants.py::test_an_old_gate_postpone_is_clean` and every `legacy_gate_postpone` user (batch 3, §3): passed |
| 5 | NIT 5 | `test_engine_lifecycle.py::test_under_minimum_paid_drop_ends_no_winner_and_keeps_its_entries`: passed |
| 6 | Down and up | `test_upgrade_refused_mid_drop_and_downgrade_restores_0023` (the downgrade refused while a drop is LIVE, allowed with one 25 minutes away); `test_migrations.py` (head on an empty DB, `downgrade base` leaves nothing, round trip): passed |
| 7 | Between drops, 30 min, deploy note | the same migration test (the upgrade 55006 for LIVE and for a drop 25 minutes away); `test_render_predeploy.py::test_predeploy_stops_while_a_drop_starts_soon` (25 minutes); `test_the_pre_deploy_check` (the runbook's query); 0024's docstring, render-staging.md step 4's five steps |
| 8 | Real paths green | `test_cancel_refunds.py`, `tests/concurrency/test_cancel_concurrency.py`, `test_admin_lifecycle_api.py` and the files of §3: passed |

## 3. Runs (at the owner's word: no `make gate`, `make perf` or `make verify`)

At the owner's word (27 Nov 2026): no `make gate`, `make perf` or `make verify`; `make check`, the task's tests and
the slow files the change reaches, run by file (`pytest -m slow`). On AC power, load 3–8, 10 GiB free.

- **`make check`** on `c6f21c4`: ruff, format, mypy (changed files), **4,896 passed**, 1 skipped, import-linter 6
  kept / 0 broken (the first run caught two new clock-ish entries for `tools.timing_scan`; the tests then used
  minutes, so no timed entry is needed: the scan is clean).
- **The gate's static steps, by hand** on `af0e56c`: `mypy app tools tests migrations` (682 files, no issues),
  `bandit -c pyproject.toml -r app tools` (clean), `make openapi` (contract drift OK), `make golden` (no diff).
  `pip-audit` not run (no dependency change).
- **Slow files, by file:**
  - `test_b25d_migration.py` (28) and NIT 5's test: passed on `ff72a66`/`68f3f74`; again with `test_migrations.py`
    on `af0e56c` (the downgrade's lock): **37 passed**.
  - batch 1 on `c6f21c4`: `test_migrations`, `test_b07_db_guards`, `test_b05_db_guards`, `test_wallet`,
    `test_wallet_api`, `test_refund_spend`, `test_flags_in_db`, `test_money_guards`, `test_ledger_constraints`,
    `test_invariants`: **253 passed**.
  - batch 2 on `c6f21c4`: `test_cancel_refunds`, `tests/concurrency/test_cancel_concurrency`, `test_engine_lifecycle`,
    `test_admin_postpone_api`, `test_admin_lifecycle_api`, `test_drops_api`, `test_handle_rename_api`,
    `test_render_predeploy`: **188 passed** (2 min).
  - batch 3 on `c6f21c4` (the old-gate helper's users and the refund readers): contract `test_b07_…`, `test_b11_…`,
    `test_b23a_…`; `tests/golden/test_verifier_on_golden`, `tests/meta/test_verifier_standalone`; `test_b19b_results_api`,
    `test_b23a_winners_api`, `test_b31_shared_reads`, `test_daily_root`, `test_gateway_live`, `test_invariants_b11`,
    `test_my_drops_api`, `test_notifications`, `test_paid_bids_only`, `test_public_log_api`, `test_reports`,
    `test_result_api`, `test_support_api`, `test_inbox_notices`, `test_reminders`, `test_ledger_presentation_api`,
    `test_b23b_bid_receipts`, `test_join_live`: **339 passed** (7 min).
  - after the reviews: on `e47c4e7`, `test_join_api`, `test_b25d_migration`, `test_invariants` and NIT 5's test:
    **112 passed**. On `0bb1dea` (final code): `test_b25d_migration` + `test_migrations` **39 passed**; then
    `test_admin_postpone_api`, `test_drops_api`, `test_handle_rename_api`, `test_admin_lifecycle_api`,
    `test_notifications`, `test_my_drops_api`, `test_engine_lifecycle`, `test_wallet`, `test_flags_in_db`:
    **274 passed** (3 min).
  Then `test_join_api` + `test_render_predeploy` on `0bb1dea`: **40 passed**.
- **`make check`** on `0bb1dea` (final): **4,896 passed**, 1 skipped, import-linter 6 kept / 0 broken;
  `tools.timing_scan` clean.
- **`make gate DRY=1`** on `af0e56c`: 35 changed paths; **slow tests 180 of 188 files** (2,975 of 3,013 tests: a
  new migration on bid-transaction tables, B13d); **perf: every perf test, 19** (0024 touches `ledger_entries`,
  `drops`, `bids`).
- **Owed (BACKLOG §3):** `make gate` (the 180 files) and `make perf AB=main` (the 19), at the owner's word.

## 4. Reviews

Both read-only on `af0e56c`: slow tests were running, so neither reviewer ran tests (they read the diff, grep,
git). The panel the lead set: ledger-money and concurrency-clock (no PII, auth or contract change).

- **ledger-money:** 0 BLOCKER, **1 MAJOR**, 2 MINOR, 6 NIT. The money logic was confirmed with file:line evidence.
  The trigger refuses every refund outside a CANCELLED drop and nothing the app writes (the only writers are
  `_refund_drop`'s two `refund_spend` calls; `mark_cancelled` comes first; a replay never inserts; a refused
  refund rolls back before `give_back_counters`). D2 matches the code for both types. The old rows and the
  invariants agree. DISPUTE_REFUND and ADMIN_ADJUSTMENT are untouched. The trigger order holds.
  - **MAJOR 1** (fixed `e47c4e7`): `test_join_api.py::test_join_drop_not_scheduled_join_closed[POSTPONED]` still
    moved a drop to POSTPONED (red since D3). It was in no run of mine, and `make check` skips it (slow). It now
    uses `legacy_gate_postpone`, and the file passes.
  - **MINOR 1** (fixed): the lifecycle and limits READMEs said "a spend refund" / "a refund", but only the two
    named types are guarded; they now name them. The open sibling, `DISPUTE_REFUND` (any debit, any status,
    only 0002's mirror; no writer yet), is §6 item 4.
  - **MINOR 2** (fixed): an old POSTPONED drop with an ACTIVE registration could no longer be refunded by any app
    path. The runbook now checks before the deploy that none exists; the only repair route is in the docstring.
  - **NITs fixed:**
    - NIT 1 and NIT 2: NIT 5's test and the detection tests assert 0024's message, not only 23514, and NIT 5's
      test asserts the fee was charged;
    - NIT 3: a test for the `b.id = v_ref` clause (`test_a_bid_fee_refund_needs_the_bid_its_debit_names`);
    - NIT 4: the downgrade's wording;
    - NIT 5: `lock_timeout` 5 s in `as_migrator_without`.
  - **Left:** NIT 6 (`refund_without_cancel` could accept a POSTPONED refund only if it was booked in the gate's
    transaction; an app change, §6 item 5).
- **concurrency-clock:** 0 BLOCKER, 0 MAJOR, 2 MINOR, 6 NIT. Confirmed with evidence:
  - the bid and the join pay only the `WHEN` test;
  - the unlocked read is safe (READ COMMITTED, the plpgsql function VOLATILE, CANCELLED final, `mark_cancelled`
    first);
  - no lock-order change;
  - the upgrade's lock is never upgraded, and the downgrade's ACCESS EXCLUSIVE up front is right;
  - B13a is clean.
  - **MINOR 1** (fixed `0bb1dea`): a worker older than B25a on 0024 can't **start** an under-minimum drop either.
    If the worker's deploy fails after the pre-deploy migrated, Render keeps the old worker. The runbook's 0024
    note is now five steps: the pre-check; the deploy in one push (or B25a's commit first); B25a's
    `funding_checked_at` SQL when the deploy fails; the lock's writers; the rollback. The docstring says the same.
  - **MINOR 2:** `test_join_api` (the money review's MAJOR, already fixed).
  - **NITs fixed:**
    - NIT 1: "the check again after the wait"; `drops` is not locked;
    - NIT 2: every ledger writer waits on the lock, listed;
    - NIT 3: the downgrade refuses only while a drop is LIVE or PAUSED, with a test (refused while LIVE, allowed
      with a drop 25 minutes away), and "loses nothing";
    - NIT 4: `as_migrator_without`'s docstring says no concurrent writer;
    - NIT 6: the pre-check also counts entry and bid fees whose debit names another drop or bid (a cancel's refund
      of one would now be refused). The check is `PRE_DEPLOY_CHECK` in 0024, tested by
      `test_the_pre_deploy_check`, with the same SQL in the runbook.
  - **Left:** NIT 5 (information only). The optional deploy-time stall test (a join loop while 0024 applies) is
    §6 item 3.
- **No BLOCKER or MAJOR open.** The fixes were not re-read by a reviewer.

## 5. Deviations from the plan
- **The downgrade locks `ledger_entries` in ACCESS EXCLUSIVE** (what `DROP TRIGGER` takes), not SHARE ROW
  EXCLUSIVE as the upgrade: locked up front, so the transaction never upgrades a lock it holds (a reader that
  then writes the ledger would deadlock with an upgrade). The plan said "the same prologue".
- **`legacy_gate_postpone` takes an engine** and runs its own migrator transaction (it took the caller's
  connection): every caller called it alone in its transaction, so none lost anything.
- `test_wallet_api.py::test_over_cap_balance_shown` keeps `expect_violations` (its cancel is an SQL status
  change, with no audit row and the registration not marked REFUNDED): only the wallet view is under test there.
- The invariants' code comment above `refund_without_cancel` is unchanged (its README row says what changed): no
  app code beyond `core.lifecycle`'s table, so the owed gate stays as narrow as the change.
- **From the reviews:**
  - the downgrade refuses only while a drop is LIVE or PAUSED (the plan: the same 30-minute window both ways);
  - 0024 carries `PRE_DEPLOY_CHECK` (the runbook's query, tested);
  - the runbook's 0024 note grew from a paragraph to five steps;
  - `test_join_api.py` was added to the moved files (the plan's §7 list missed it).

## 6. Follow-ups
1. **Owed (BACKLOG §3):** `make gate` (180 of 188 slow files) and `make perf AB=main` on every perf test, 19
   (B13d: `ledger_entries`, `drops` and `bids` are tables the bid transaction uses; 0024 also replaces a `drops`
   trigger function). The bid's `BID_DEBIT` and the join's `ENTRY_FEE_DEBIT` pay only the `WHEN` test: expected
   neutral, not measured. The numbers that matter (concurrency review): `test_bid_perf.py`,
   `test_bid_wallet_wait.py`, `test_join_wallet_wait.py`, `test_b09d_flood.py` (the webhook's `TOPUP_CREDIT`),
   `test_engine_close_latency.py` (the replaced guard).
2. **Deploy (/pm, the owner):**
   - `make migrate` on the dev database between drops (the dev worker runs B25a's code already).
   - On staging, follow render-staging.md's 0024 note: the pre-check first (`0 | 0 | 0`), then one push with the
     pending "B29 + B25a + B30 + B31" redeploy, between drops with nothing starting within 30 minutes.
   - If the worker's deploy fails, run B25a's `funding_checked_at` SQL.
3. Optional (concurrency review): a concurrency test that applies 0024 while a join loop runs, and checks the
   worst join wait stays under `lock_timeout` plus a margin. B12c's S4 measures the cancel's added cost (three
   index lookups per refund row).
4. **`DISPUTE_REFUND` in the database** (money review MINOR 1): it can reverse any debit of the same user for a
   drop in any status, behind only 0002's mirror check. Before its first writer lands (B11's dispute flow),
   require an APPROVED two-admin dispute approval, as 0005 does for `ADMIN_ADJUSTMENT`.
5. Optional (money review NIT 6): `refund_without_cancel` could accept a POSTPONED drop's `ENTRY_FEE_REFUND` only
   when it was booked in the gate's transaction (e.g. `r.created_at` within a minute of `d.funding_checked_at`).
   Today any one written with the trigger off passes; `postponed_without_gate` covers part of that. With the
   next task that changes the invariants.
6. Unchanged (BACKLOG): remove the old gate's code paths and `legacy_gate_postpone`'s users before launch, once
   staging's old POSTPONED rows are gone. `as_migrator_without`'s `STATUS_GUARD` users go with them.

## 7. Board changes for the merge (for /pm's board commit)

The project-lead's close (`close B25d`), as text for /pm's board commit; it edited no file. Write B25d's merge sha
for `<merge>`. BACKLOG line numbers are for main `f2e0486` (one board commit after this branch's base; the branch
touches neither BACKLOG nor, apart from its In flight line, README's Next up, which is replaced whole); apply the
BACKLOG edits bottom-up, in the order given.

```
BACKLOG: +9 rows (§1 B25d; §3 B25d staging deploy, B25d dev migrate, B25d gate, B25d perf; §4 B12c ×3; §4 No task
  yet: DISPUTE_REFUND), 1 row amended (No task yet: the old-row code), 0 ticked, 1 removed (§4 "### B25d" with its
  heading), §1 row: yes, §3: B25d make gate (180 of 188 slow files), make perf AB=main (all 19 perf tests), the 0024
  staging deploy, the dev make migrate
NEW TASKS: none (DISPUTE_REFUND's guard is a MINOR with no writer yet: it goes with the task that books dispute refunds)
```

### 7.1 Done line for `docs/tasks/B25d/spec.md` (under its Status line)
```
Done: merged into main `<merge>` (3 Dec 2026): migration 0024. A `BEFORE INSERT` trigger on `ledger_entries` books
an `ENTRY_FEE_REFUND` or `DROP_CANCEL_REFUND` only for a CANCELLED drop and only against its own debit's drop or bid
(D1, D2); `guard_drop_status` refuses SCHEDULED → POSTPONED, mirrored in `core.lifecycle` (D3); the pre-deploy's
window is 30 min (D5). No contract change. `make gate` and `make perf AB=main` (all 19 perf tests) owed (BACKLOG §3).
```

### 7.2 BACKLOG edits (main `f2e0486`, bottom-up)

**(a) Lines 2236–2239 (§4 No task yet, the old-row code): replace the row with**
```
- [ ] The funding gate's old-row code: the worker's `drop.postponed` handler, the gate's SMS lines (`POSTPONED`,
  `POSTPONED_REFUND` without `startAt`, `app/core/notices.py`), and the tests that use
  `tests/_drops.legacy_gate_postpone`. The tests that use `tests/_drops.as_migrator_without` with `STATUS_GUARD` go
  with them: since 0024 only the migrator with the guard off can make an old POSTPONED row. Remove them once
  staging's old POSTPONED rows and events are gone, or keep them for history — B25a plan D5, report §6 item 2; B25d
  report §6 item 6 — before launch
```

**(b) After line 2222 (§4 No task yet, the row ending "books dispute refunds"): insert**
```
- [ ] `DISPUTE_REFUND` in the database: it can reverse any debit of the same user, for a drop in any status, behind
  only 0002's mirror check (0024 guards only `ENTRY_FEE_REFUND` and `DROP_CANCEL_REFUND`). Before its first writer
  lands, require an APPROVED two-admin dispute approval for it in the database, as 0005 does for `ADMIN_ADJUSTMENT`
  (a new migration on `ledger_entries`, a bid-transaction table: every perf test under B13d). No writer today. B11
  report item 8 left dispute refunds against running drops for later (its "trigger tying a spend refund's ref to its
  debit's" is done by 0024, B25d D2). B12c's spec asks how a dispute refund counts and whether a running drop's
  debit may be disputed — B25d ledger-money MINOR 1, report §6 item 4 — the task that books dispute refunds, before
  its first writer
```

**(c) After line 1993 (§4 B12c, its last row, ending "optional"): insert**
```
- [ ] Optional: `refund_without_cancel` accepts a POSTPONED drop's `ENTRY_FEE_REFUND` only when the gate's own
  transaction booked it (e.g. its `created_at` within a minute of `d.funding_checked_at`). Today any such row written
  with 0024's trigger off passes; `postponed_without_gate` covers part of that — B25d ledger-money NIT 6 (left),
  report §6 item 5 — B12c (it adds invariants in the same module)
- [ ] S4's re-measure of the cancel counts 0024's trigger: each `ENTRY_FEE_REFUND` / `DROP_CANCEL_REFUND` row now
  pays up to three index lookups (its debit, a bid fee's bid row, the drop) — B25d concurrency-clock review, report
  §6 item 3 — B12c's batched-cancel item (S4)
- [ ] Optional: a concurrency test that applies 0024's upgrade while a join loop runs, and checks that the worst join
  wait stays under `lock_timeout` (2 s) plus a margin — B25d concurrency-clock review (optional test), report §6
  item 3 — B12c (`tests/concurrency/`), optional
```

**(d) Lines 1785–1794: delete them**: the `### B25d (proposed at B25a's close, no spec yet)` heading, the blank line
after it, its row (1787–1793) and the blank line that follows. Line 1784 (blank) is then followed by `### B25c`.

**(e) After line 1565 (§3, the end of B31's perf row): insert**
```
- [ ] **B25d** (merged `<merge>`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 on `af0e56c`: 35 changed
  paths, 180 of 188 slow files (2,975 of 3,013 slow tests: 0024 is a new migration on bid-transaction tables, B13d).
  Ran instead: B25d's §1 row. Command: `make gate DIFF=<merge>^1..<merge>`, or extend the quiet slot to `make gate
  DIFF=c6e974d..<merge>`. AC power, `make dev` stopped, alone — B25d report §3 — before the demo
- [ ] **B25d** (merged `<merge>`): `make perf AB=main` **required, owed** (B13d). 0024 adds a `BEFORE INSERT` trigger
  on `ledger_entries` and replaces the `guard_drop_status` trigger function on `drops`, so all 19 perf tests run.
  Expected neutral: the bid's `BID_DEBIT` and the join's `ENTRY_FEE_DEBIT` pay only the trigger's `WHEN` test. The
  numbers that matter: `test_bid_perf.py`, `test_bid_wallet_wait.py`, `test_join_wallet_wait.py`, `test_b09d_flood.py`
  (the webhook's `TOPUP_CREDIT`), `test_engine_close_latency.py` (the replaced guard). **Reusing the A/B:** the quiet
  slot's `make perf AB=788b43c` on main after `<merge>` runs every perf test. A neutral result closes this row;
  otherwise `make perf AB=<merge>^1`. AC power, `make dev` stopped, alone, after the gate — B25d report §3, §6
  item 1 — before the demo
```

**(f) After line 1515 (§3, the end of B31's staging-deploy row): insert**
```
- [ ] **B25d, at its staging deploy** (migration 0024, no contract change), per render-staging.md step 4's 0024
  note: (1) the pre-check first (0024's `PRE_DEPLOY_CHECK`, the same SQL as in the runbook) must print `0 | 0 | 0`;
  anything else, stop and ask; (2) one push with the pending B29 + B25a + B30 + B31 redeploy (or B25a's commit
  first), between drops, none starting within 30 min (0024 and the pre-deploy refuse otherwise; on 55006 / 55P03,
  retry later); (3) if the worker's deploy fails after its pre-deploy applied 0024, Render keeps the old worker,
  which can't start an under-minimum drop: run B25a's `funding_checked_at` SQL; (4) rolling the worker back past
  B25a needs 0024 downgraded first — B25d report §6 item 2, concurrency-clock MINOR 1, ledger-money MINOR 2 —
  closes at the owner's redeploy
- [ ] **B25d, on the dev database:** `make migrate` between drops (the dev worker already runs B25a's code) — B25d
  report §6 item 2 — /pm, right after the merge; closes when the dev database is at 0024
```

**(g) After line 549 (§1, the end of B31's row): insert**
```
- [ ] **B25d** — reviews on `af0e56c`, read-only (slow tests were running; neither reviewer ran tests): ledger-money
  0 BLOCKER, 1 MAJOR, 2 MINOR, 6 NIT; concurrency-clock 0, 0, 2 MINOR, 6 NIT. Fixes not re-read: `e47c4e7` (ledger
  MAJOR 1: `test_join_api`'s POSTPONED case, red since D3, now through `legacy_gate_postpone`; MINOR 1: the READMEs
  name the two guarded refund types; MINOR 2: the runbook's pre-check of old POSTPONED drops; NITs 1–5) and `0bb1dea`
  (concurrency MINOR 1: the runbook's five 0024 steps, since an old worker can't start an under-minimum drop and a
  failed worker deploy needs B25a's SQL; MINOR 2 is ledger MAJOR 1; NITs 1–4 and 6: the downgrade refuses only while
  a drop runs, tested; `PRE_DEPLOY_CHECK`, tested). Runs: `make check` 4,896 passed, 1 skipped on `c6f21c4` and
  again on `0bb1dea`; by hand on `af0e56c`: mypy (682 files), bandit, contract drift, `make golden`, all clean; slow
  files by file: 253 + 188 + 339 passed on `c6f21c4`, 37 on `af0e56c`, 112 on `e47c4e7` (`test_join_api.py`
  included); on `0bb1dea`: `test_b25d_migration.py` + `test_migrations.py` 39, `test_join_api.py` +
  `test_render_predeploy.py` 40, and the old-gate helper's users with `test_engine_lifecycle`, `test_wallet`,
  `test_flags_in_db` 274, all passed. Merged `<merge>`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or
  MAJOR open. Left: ledger NIT 6 (§4 B12c) and MINOR 1's sibling `DISPUTE_REFUND` (§4 No task yet); concurrency
  NIT 5 (information only) and the optional stall test (§4 B12c)
```

**B12c's struck refund-trigger bullet** (`docs/tasks/B12c/spec.md:16-18`): discharged by B25d for both types. It is
already struck ("moved to B25d"), so no edit now; B12c's scope can add "(done: B25d `<merge>`)" when it splits the
spec.

### 7.3 README "## Next up" (replace the whole section)
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 3 Dec 2026, main `<merge>` (contract 0.13.35, migration head 0024; next 0025). M1 built: the owner's
AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c (V14). M3: B25c (V14), B23f (the photo).
No funding gate since B25a; since B25d only a cancel refunds, in the database too. Staging: live on Render since
1 Dec (B28); products from Postman since B29; B25a, B30, B31 and 0024 wait for one redeploy. Before paid
production: B20e (top-ups), P5, KYC.

- **In flight:** none (B25d merged `<merge>`, 3 Dec 2026: 0024, only a cancel books an entry or bid fee refund, and
  only against its own debit; no SCHEDULED → POSTPONED; no contract change).
- **Next:** [B12c](B12c/spec.md) part A — the two invariants (`spend_counter_mismatch`, the deadline at the last bid)
  and §4's `moved_drop_gated` rename (M, ~2 h + `make gate`; no perf path). Next in the order, no outside wait.
- **Then:** [B30a](B30a/spec.md) — the socket drops measured on staging (S–M), after the redeploy and drop-frontend's
  client log; the rest of B12c, split at its scope (B12d…B12g); [B16f](B16f/spec.md) when something reads delivery state.
- **Alongside, own session:** [B21j](B21j/spec.md) — the leave's in-progress rule (020), once D1 is answered and the
  quiet slot's perf has run (its Depends on). It touches registrations and the contract, B12c the invariants: no
  shared file. It takes 0.13.36 if it merges before B26c (whose plan names 0.13.36 too). Never two gate or perf runs at once.
- **Not to pick yet:** [B26c](B26c/spec.md) (plan on `task/B26c`), then [B25c](B25c/spec.md) — with V14;
  [B23f](B23f/spec.md) — after the media answer.
- **Your asks:** push main and redeploy staging for B29, B25a, B30, B31 and B25d, between drops (none starting within
  30 min). First 0024's pre-check (render-staging.md step 4's 0024 note) → `0 | 0 | 0`, then one push. The worker
  first; create, publish or postpone nothing until its log shows `engine_leader_acquired`. If the worker's deploy
  fails, run B25a's `funding_checked_at` SQL. The API, then B31's check: `curl -sD - -o /dev/null
  https://drop-staging-api-n5km.onrender.com/v1/drops?status=results` → `s-maxage=5`, still `cf-cache-status:
  DYNAMIC`, `age` on a second read within 5 s. The gateway, then `/livez` → `{"status":"ok"}`. Then the Blueprint
  sync. Sources: render-staging.md's B25a, B30 and 0024 notes, B31 report §6. Then one live drop with drop-frontend
  logging its sockets (B30a). B21j's D1. One quiet slot: `make gate DIFF=c6e974d..<merge>`, then `make perf
  AB=788b43c` (B22g…B25d; B21j's leave waits on it). Test drops: `--start-in 20` after that deploy, `--start-in 60
  --min-registrations 1` before it. The call-desk number (`SUPPORT_PHONE` / `SUPPORT_CALLS_FROM`,
  `SUPPORT_CHAT_URL`); where DROP's media lives → B23f; `make sms-test STATUS_AFTER=20 LOCALE=am|om`; B16b's M1;
  wrong-try recount; rule 2, PRD; `endedAt`; join burst; KYC; `.env`. FYI: `smsReminders`, the free-entry SMS line
  (M6). The gateway stays on the free plan ("B31 only", 3 Dec 2026); Render's edge caching stays off (BACKLOG §4).
- **Owed before launch:** §3 — demo: gates B21d…B31, B25d and B27c, perf B20b…B20d, B26b, B22e, B16b, B22g, B23c,
  B23b, B25, B25a, B30, B31, B25d, the timed entries of B25 and B30, full verify, rule 2/11, PRD, B27b's `make dev`;
  hosted phone demo: B16b's am/om sends; staging: the smoke checklist (B28), the B25a + B30 + B31 + B25d redeploy
  (0024's pre-check, B31's curl check), the day-30 Postgres, 0017, 0020–0024 (`MEDIA_HOST` placeholder), break
  count; paid production: B20e, KYC, `PRODUCT_IMAGE_HOSTS` (B29); pilot: B18 A/B, B21a knee (with B30's K); launch:
  B12, B16b's M1 share, the gate's old-row code (B25a, with `as_migrator_without`'s `STATUS_GUARD` users).
- **Waiting on others:** drop-frontend: the live client's socket log for one staging drop after B30's deploy (each
  replaced socket's rule, close code and time; pong gaps) → B30a. Their sync of 0.13.33 (admin only), 0.13.34 (WS
  `postponed`'s two times required) and 0.13.35 (the bell stops polling, shared reads go without the token; their
  024 → `in-contract`) in one task (F59, if it hasn't started). Older notes: 0.13.18 first, 0.13.19 the bell, 0.13.20
  with V5. V5 → B21's deploy. Your admin UI design (§2), then V14 → B26c, B25c. AfroMessage's sender-name approval →
  production SMS. The media host (owner, ops) → B23f (staging on a placeholder). drop-frontend's host and its /d/
  forward → share links on staging.
```

### 7.4 The lead's picks and drift
- **Next:** B12c part A: the invariants `spend_counter_mismatch` and the deadline at the last bid (criterion 5), with
  §4 B12c's `moved_drop_gated` rename and the optional `refund_without_cancel` tightening. M (~2 h + gates). Why:
  the order's next pick that is ready and waits on nothing outside. B30a waits on the redeploy and drop-frontend's
  log; B21j on D1 and the quiet slot's perf. Start: `/task B12c` (its scope writes the split; part A first).
  - Expected decision at the plan gate: how `spend_counter_mismatch` counts a `DISPUTE_REFUND`.
  - Proposed split of B12c (L): B12d, the three `bid_hash_chain` rows; B12e, the triggers (migration 0025, every
    perf test); B12f, the cancel at size (S4, batched cancel, the ETB 2,000 ceiling as an owner money call); B12g,
    the B12 review items.
- **Then:** B30a (after the redeploy and drop-frontend's socket log); B12c's next part.
- **Alongside:** B21j. It shares no file with part A. Contract 0.13.36 is also named by B26c's plan: the first to
  merge keeps it.
- **Asks for the owner:**
  - the one staging redeploy, now with 0024's pre-check;
  - one quiet slot: `make gate DIFF=c6e974d..<merge>`, then `make perf AB=788b43c`;
  - B21j's D1;
  - the standing asks, unchanged.
- **Drift:**
  - Contract 0.13.36 is named twice (B26c's plan and Next up's B21j): the new Next up says the first to merge takes
    it.
  - B11 report item 8's "trigger tying a spend refund's ref to its debit's" is done by 0024 (D2): noted in the
    `DISPUTE_REFUND` row (reports aren't edited).
  - §3 keeps five ticked rows from the 28 Nov block (lines 1014, 1136, 1574, 1581, 1587): left as is.
