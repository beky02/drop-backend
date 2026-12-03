# B12c report — part A: two invariants, a rename and the old gate's refund window (the rest split into B12d–B12h)

Branch `task/B12c`, cut from main `a1fb76b` (contract 0.13.36, migration head 0024), in worktree
`priceless-lamport-5d86e4`, started by /pm (`/task B12c auto`; the owner: "Start B12c"). **No contract change**,
**no migration** (0025 stays free for B12e), no golden file, `ErrorCode`, flag or WS event. Detection only: no app
path writes anything new. Not pushed, not merged; the shared dev database untouched (Testcontainers only).

## 1. What changed

- **`spend_counter_mismatch`** (new, error; B12 money review F6): each user's `spend_counters` row equals the
  spends nothing gave back, on the Addis day (`D:`) and month (`M:`) they were charged to — a `BID_DEBIT` at its
  bid's `accepted_at`, an `ENTRY_FEE_DEBIT` at its registration's `registered_at` (both the `now` `wallet.spend`
  charged with). Only `ENTRY_FEE_REFUND` and `DROP_CANCEL_REFUND` release a spend (**D1**: what `refund_spend`
  gives limit room back for; a `DISPUTE_REFUND` leaves its spend counted). One id per `user:period`.
  `app/modules/invariants/service.py` (`SQL_CHECKS`).
- **`deadline_not_last_bid`** (new, error; B12 concurrency review L6): a drop with bids has `deadline_at` = the
  deadline in force after bid `last_seq` — the last resume placed after that bid (B21i's placement), else that
  bid's `deadline_after` (**D2**, the spec's wording amended: §5). `_deadline_now` (pure: `_deadline_in_force` for
  bid `last_seq + 1` at the end of time) and `_deadlines(conn)`, separate from `_bid_chain` so B12d can rewrite it.
  Drops without bids are skipped; a missing last bid is flagged.
- **`moved_drop_gated` → `moved_drop_postponed`** (§4 B12c row, B25a ledger-money NIT 4): the name says what it
  checks since B25a; the README records the old name (ADR-020 keeps it, a record of its time).
- **`refund_without_cancel` tightened** (§4 B12c row, B25d ledger-money NIT 6): a POSTPONED drop's
  `ENTRY_FEE_REFUND` counts only if booked in the old gate's own transaction — `created_at` at or after its
  `funding_checked_at` and before its ENGINE `drop.postponed` audit row's `at` + 1 ms (**D4**, amended after the
  ledger-money review's MINOR 1 from a one-minute window). The gate ran only while `funding_checked_at` was NULL,
  set it to its `now`, booked its refunds, then wrote that row (`git show bb95458^`, `legacy_gate_postpone`).
- **S4** (`tests/load/test_load.py`) counts the counters with the invariant's own SQL (**D5**); not run (B12f).
- **`tools/seed.py`**: a seeded registration is recorded at its charge's `now` (as a join records it), not the
  column's later default — `make seed` / `make seed-drop` data can't straddle an Addis midnight.
- **README** (`app/modules/invariants/README.md`): the three rows and the tightening.
- **Specs** `docs/tasks/B12d…B12h/spec.md`: the rest of B12c, split at the plan (plan §0).

## 2. Criteria ↔ evidence

| # | Criterion (part A) | Evidence |
|---|---|---|
| A1a | `spend_counter_mismatch` exists, catches its forged states, clean on the seed | `test_invariants.py` (69 passed on `5994f5a`): `test_seeded_db_has_zero_violations`; `test_detects_a_spend_counter_off_the_ledger[raised,lowered,deleted]`; `test_detects_a_spend_charged_to_another_addis_day`; `test_detects_a_cancel_refund_that_kept_its_limit_room`; `test_spend_counters_agree_with_the_limits_at_addis_midnight` (entry fees on both sides of an Addis midnight that ends a month and of an ordinary one, through `wallet.spend` and `core.limits`; a cancel's give-back across both: clean; a registration 1 ms back over the midnight: four rows); the three forged-refund tests now also report it (a `credit` refund gave no room back); `tests/unit/test_b12c_invariants.py::test_the_charges_counted_are_the_spends` |
| A1b | the deadline at the last bid exists, catches its forged states, clean on the seed; a resume after the last bid, a PAUSED drop and a drop without bids are clean | `test_invariants.py`: `test_detects_an_early_close_at_a_stale_deadline` (passes `close_time_wrong`, caught here), `test_detects_a_live_deadline_off_the_last_bid[±1 ms]`, `test_a_resume_after_the_last_bid_sets_the_deadline`, `test_a_resume_after_the_last_bid_that_cant_be_read_is_flagged`, `test_a_paused_drop_and_a_drop_without_bids_are_clean`, `test_detects_bid_removed_from_chain` (the missing last bid); `tests/unit/test_b12c_invariants.py` (7 `_deadline_now` cases); `tests/property/test_b21d_bid_chain_props.py::test_the_deadline_now_is_the_true_one` (500 honest histories under `make check`: exact, both row shapes); `test_b15_clock_step.py` (24, the clock-step and B21i suites) |
| A1c | `make invariants` green on the seed | `test_seeded_db_has_zero_violations`, `test_b27b_dev_data.py` (12: `make seed-drop`'s data, `check_all == []`); every `check_all == []` suite of §3 green |
| A2 | the dispute refund's limit room decided in writing | §5 D1; `test_a_dispute_refund_leaves_its_spend_counted`; `test_the_refunds_that_free_a_spend_are_refund_spends` (the SQL's list = `SPEND_REFUNDS`); `test_balance_above_cap_is_a_warning` (an existing dispute refund, still only the warning) |
| A3 | `moved_drop_gated` renamed with the kinds list and its tests | `test_every_sql_check_has_a_detection_test` (the kinds list), `test_detects_a_moved_drop_that_was_postponed`; README; `test_admin_postpone_api.py` docstring (19 passed) |
| A4 | `refund_without_cancel` accepts a POSTPONED drop's entry refund only from the old gate's transaction | `test_an_old_gate_postpone_is_clean`; `test_detects_an_entry_refund_outside_the_old_gates_transaction[gate-time-earlier-is-clean, refunds-before-the-gate, no-gate-time, refunds-after-its-audit-row]`; the old-gate users green (`test_join_api` 30, `test_admin_postpone_api` 19, `test_admin_lifecycle_api` 37, `test_b25d_migration` 30, on `5994f5a`) |

## 3. Runs (the owner's rule for this run: no `make gate` / `make perf` / `make verify`)

AC power; 11 GiB free; load 12–20 from other sessions' work (drop-frontend's typecheck, Spotlight) through the
runs. Testcontainers only; nothing else of mine ran alongside a slow file. Each slow file ran alone
(`-m "slow and not perf and not load and not chaos" -o faulthandler_timeout=600`).
- **`make check`** on `4773fd6`: green — ruff, mypy (changed files), **4922 passed, 1 skipped** (unit, property at
  500 examples, golden), import-linter 6 contracts kept (2 m 03 s). The first run (`5cf3ad2`) failed only
  `tests/meta/test_b13_gate.py::test_timing_outside_perf_is_listed`: five new test functions' data shifts and the
  lifecycle lock timeout weren't in `timed_in_verify.py`; listed in `4773fd6` (all `data` / `server`). After the
  review fixes: ruff, mypy on the changed files, and the unit, property and B13 meta files green on `5994f5a`
  (the fixes touch tests, the README, the plan and one SQL clause).
- **`make gate DRY=1`** (prints only): 25 slow files, 565 tests (the invariants module reaches every file that
  imports `check_all`; `tools/seed.py` reaches `test_db_roles`, `test_b19_migration`, `test_b25d_migration`); no
  perf path. It misses 7 files that reach `check_all` through fixtures (§6 item 3); I ran those too.
- **Slow, by file — first batch, on `4773fd6`** (the review fixes landed while its last files ran:
  `test_b15_clock_step` and the meta files ran with them): `test_invariants` **67** + `test_invariants_b11`
  **12**; `test_db_roles` **107**, `test_b19_migration` **46**, `test_b25d_migration` **30**,
  `test_b27b_dev_data` **12**, `test_b23b_bid_receipts` **7**, `test_cancel_refunds` **8**,
  `test_engine_lifecycle` **18**, `test_join_tick` **39**, `test_join_live` **21**, `test_join_api` **30**,
  `test_admin_lifecycle_api` **37**, `test_admin_postpone_api` **19**, `test_bids_api` **56**,
  `test_admin_claims_api` **51**, `test_claim_jobs` **13**, `test_b09g_no_returns` **52**,
  `test_payment_webhook` **38**, `test_b15_clock_step` **24** (with concurrency MAJOR 1's expectation),
  `meta/test_b13_gate` **3**, `meta/test_gates_catch_violations` **5** — all passed.
- **Slow, by file — final batch, on `5994f5a`** (the files the fixes reach: the changed tests, the old-gate
  users after the bound changed, and every concurrency file): `test_invariants` **69**, `test_invariants_b11`
  **12**, `test_join_api` **30**, `test_admin_postpone_api` **19**, `test_admin_lifecycle_api` **37**,
  `test_b25d_migration` **30**; concurrency: `test_wallet_concurrency` **1**, `test_cancel_concurrency` **3**,
  `test_engine_failover` **4**, `test_bid_vs_closer` **3**, `test_join_concurrency` **14**,
  `test_bid_concurrency` **9**, `test_bid_ceiling` **5**, `test_bid_wallet_wait` **6** (its 4 perf tests
  deselected) — all passed. Two files failed, neither on B12c's code (rerun alone, same result):
  - `test_join_live_races.py`: **2 failed, 11 passed** — `test_live_join_holds_the_drop_exclusively` and
    `test_pre_start_join_shares_the_drop`: a `TypeError` in the join (`registrations/service.py:299` passes
    `safer_play=` to `assert_can_play`; the test's stand-in `paused(conn, user_id, now)` at line 187 doesn't take
    it). Pre-existing since B20c (`60f6058`, 29 Nov); B12c touches neither file. §6 item 7.
  - `test_bid_soak.py`: **1 failed** — 196 of 5,955 bids answered 503 `INTERNAL` (busy wallets / lock waits) under
    load 12–19, so it stopped at its "no 503" assertion, before its `check_all`. B12c changes nothing on the bid
    path; owed to the quiet slot with the gate (§6 item 2).
- **Not run:** `make gate` and `make verify` (the owner's rule; owed, BACKLOG §3); `make perf AB=main` not
  required (no perf path, no migration); the two perf tests MAJOR 2 changed (§6 item 2); `tests/load` (S4: B12f).

## 4. Reviews (the lead's panel: ledger-money; concurrency-clock light)

Both read-only (no test runs, at my request), on `4773fd6` (ledger-money) and the same tree (concurrency-clock).
Every finding below is fixed in `5994f5a` unless marked left; the fixes were not re-read by the reviewers.

**ledger-money** — no BLOCKER or MAJOR; 1 MINOR, 5 NIT. Checked and found right: every writer of
`spend_counters` (`charge` only from `wallet._spend`, `uncharge` in the same transaction, `give_back` only from
`refund_spend` with `charged_at` = `accepted_at` / `registered_at` since B07); charge time = stored time on the
bid, the join (before the start and B20a live) and the seed tools; FREE_TOKEN history bids (no debit), entry fee
0, a refused charge's 0 row, safer play off, the clipped give-back, `UNIQUE (reverses_entry_id)`; D1 (protective:
a later dispute task that gives room back without the invariant raises an alert, never hidden drift); the
tightening against every old gate version (c3bf604 … 72d6a18).
- **MINOR 1 (fixed):** the one-minute window was a guess (no lifecycle transaction had a time limit; a gate
  waiting on ~12 slow wallets could pass it and raise an error on an honest old row). Now bounded by the gate's
  own transaction: from `funding_checked_at` to its ENGINE `drop.postponed` audit row's `at` + 1 ms (written last
  in that transaction; `postponed_without_gate` already requires it). Plan D4 amended.
- NIT 1 (fixed): the moved-counter test could collide with the seed's previous-day row when the seed ran in the
  2 min 40 s after an Addis midnight: it moves to `D:2000-01-01`; `_day_and_month`'s docstring corrected.
- NIT 2 (fixed): the window's width is pinned: the gate's time 30 s earlier is clean; refunds 1 s after the audit
  row are flagged.
- NIT 3 (fixed): the midnight test also cancels one of two drops (refunds given back across both midnights: clean).
- NIT 4 (fixed): the plan's test name. NIT 5 (fixed): the D1 comment no longer states a policy.
- FYI (left, §6): the task that books dispute refunds needs its own idempotency-key namespace (the tests' dispute
  now uses `dispute:`); count/sum against the gate's audit row (`refunds`, `refundedSantim`) is optional, not taken.

**concurrency-clock (light)** — the invariant's logic correct; 2 MAJOR (both existing tests the new kind trips),
no MINOR, 6 NIT. Checked: the three writers of `deadline_at`; a bid stores the `deadline_after` it writes; B21f
rows place a resume after the last bid by `lastSeq` and its floored time; older rows by time (a same-ms resume
before the bid never exceeds the bid's `deadline_after`); several resumes; PAUSED; B26a (staging has no older
rows); the chaos/load harnesses touch only drops without bids; every caller of `check_all` uses `snapshot()`;
millisecond precision; `drop_readonly`'s grants; the spend keys against `addis_day_key`.
- **MAJOR 1 (fixed):** `test_b15_clock_step.py::test_a_bid_forged_past_a_following_resume_is_flagged` now also
  finds `deadline_not_last_bid` (the forged bid postdates the resume that set `deadline_at`: both rules broken);
  the expectation says so. Not in my plan's run list: the file reaches `check_all` through the `pay` fixture.
- **MAJOR 2 (fixed):** two perf tests in `tests/concurrency/test_bid_wallet_wait.py` moved `deadline_at` to now
  after their one bid, and the `pay` fixture's teardown would flag it: `_due_now` moves the drop's deadline and
  its last bid's `deadline_after` together (replica mode, as before). Perf-marked: not run here (§3).
- NIT 2 (fixed): a test of a real resume whose audit row can't be read (`resumedAt` edited): flagged with
  `audit_hash_chain`. NIT 3 (fixed): `test_detects_bid_removed_from_chain` pins the missing-last-bid branch.
  NIT 4 (fixed): the SQL's debit types pinned to `wallet.SPEND_TYPES`. NIT 5 (fixed): `assume(h.bids)`, the
  field's comment.
- NIT 1 (left, B12d): `_deadlines` is safe only inside a snapshot (documented; every caller complies), and
  `_PAUSES_SQL` is read twice per run; B12d rewrites these functions.
- NIT 6 (left): rows from before B21b written while the clock stepped back could be flagged falsely; staging has
  none (deployed after B21i), and "flagged, never excused" is B21d's stance.

## 5. Deviations from the plan, and decisions

- **D1 (dispute refund's limit room, criterion 6's piece):** decided in writing here: a `DISPUTE_REFUND` leaves
  its spend counted, as `refund_spend` does today; the SQL's list is pinned to `wallet.SPEND_REFUNDS` by
  `test_the_refunds_that_free_a_spend_are_refund_spends`, so the task that books disputes (§4 No task yet's two
  `DISPUTE_REFUND` rows) changes code and invariant together. Whether a dispute should give limit room back is a
  safer-play rule for that task (FYI for the owner).
- **The spec's deadline rule (plan §7 conflict 1)** would flag every drop resumed after its last bid
  (`_MARK_RESUMED` writes the resume's deadline): D2's wording is used, the README says so.
- **ADR-020:142** still says `moved_drop_gated` (plan §7 conflict 3): left as written; the README records the old
  name.
- **Not taken:** §3's B18a row (ledger-money MINORs 3/4, "with B12c if yes") needs the owner's yes; left (§6).
- **D4 amended after review:** the old gate's refunds are bounded by its own transaction (to its audit row), not a
  one-minute window (ledger-money MINOR 1).
- **Two runs the plan didn't list:** `test_b15_clock_step.py` and `test_bid_wallet_wait.py` reach `check_all`
  through the `pay` fixture; the concurrency review found their trips (fixed), and every fixture user was then
  run (§3; the two perf tests excepted).
- **`tools/seed.py`** changed (not in the plan's file list): seeded registrations at their charge's `now`.

## 6. Follow-ups

1. **Staging, after the next redeploy** (in the pending one): run `make invariants` there once. Old rows may
   raise the new kinds (`spend_counter_mismatch`, `deadline_not_last_bid`, the tightened `refund_without_cancel`),
   and the first nightly run would page through Sentry otherwise. A finding is a data question for the owner,
   not a code bug by itself.
2. **`make gate` owed** (BACKLOG §3), and the two perf tests `_due_now` touched
   (`tests/concurrency/test_bid_wallet_wait.py::test_colluding_busy_wallets_never_make_an_honest_bid_too_late`,
   `::test_final_second_bid_is_not_decided_by_anothers_wallet`) at the next `make perf` on the bid path. No perf
   path changed, so `make perf AB=main` isn't required for B12c itself. `test_bid_soak.py` again on a quiet
   machine with the gate (it failed on 503s under load here, before its `check_all`).
3. **The gate's selection misses `check_all` reached through fixtures** (`tools/selection.py`): files that use
   the `pay` fixture (`tests/_payments.py`, a conftest plugin) or `_notify.invariants_clean` (a lazy import)
   aren't selected when `app/modules/invariants` changes — here `test_b15_clock_step.py`, `test_bid_wallet_wait.py`,
   `test_bid_ceiling.py`, `test_payment_webhook.py`, `test_b09g_no_returns.py`, `test_admin_claims_api.py`,
   `test_claim_jobs.py`. One of them failed until the review caught it. A path rule (invariants → every file
   using those fixtures) or following fixtures in the graph — the next task that changes `tools/selection.py`.
4. **The dispute task** (§4 No task yet's two `DISPUTE_REFUND` rows) decides whether a dispute gives limit room
   back (a safer-play rule; D1 keeps it counted, FYI for the owner), changes `SPEND_REFUNDS` / the give-back and
   the invariant together (a unit test pins them), and books under its own idempotency-key namespace.
5. **B12d** takes concurrency NIT 1 (snapshot-only reads, `_PAUSES_SQL` read twice) with its rewrite.
6. **Left for the owner:** §3's B18a row (ledger-money MINORs 3/4 of B18a, "with B12c if yes") — its two
   invariant pieces would fit an invariant task; its revoke goes with B12e's migration.
7. **Pre-existing, not B12c:** `tests/concurrency/test_join_live_races.py`'s `_join_paused_after_its_lock` stand-in (line 187)
   lacks B20c's `safer_play` keyword, so two tests fail with a `TypeError` (§3). A one-line test fix
   (`safer_play: bool = True`, passed on) — the next task that touches the join or that file, or the quiet slot's
   gate first.

## 7. Board changes for the merge (for /pm's board commit)

The project-lead's close (`close B12c`), as text for /pm's board commit; it edited no file. **Amended by the task
session after the final batch** (the lead wrote it while that batch ran, "green on your word"): E12's run line,
E8's soak, and a new E0 row for the pre-existing `test_join_live_races` failure; the counts below include them.
Write B12c's merge sha for `<merge>`. BACKLOG line numbers are for main `470da4b` (2,342 lines), bottom-up; the
branch touches neither BACKLOG nor README.

```
BACKLOG: +9 rows (§1 B12c; §3 B12c staging invariants, B12c make gate, B12c's two perf tests; §4 tools/selection.py
  fixture reach, B12d ×2 [concurrency NIT 1, optional old-gate count/sum], No task yet: dispute limit room, the
  join-live-races stand-in), 14 moved (12 from ### B12c to new headings ### B12d…### B12h; the SMS budget row to
  No task yet; No task yet's `command_timeout` row to ### B12g, which folds it), 4 amended in place (§3 B18a "with
  B12c if yes", §3 B12 load runs "S4 (B12c's…)", §4 No task yet "wallet.credit (B12c, if it does)" and "or B12c"),
  0 ticked, 2 removed (the rename and the refund_without_cancel tightening, done by B12c), §1 row: yes,
  §3: make gate (with EXTRA= the 7 test files the selection misses, and test_bid_soak on a quiet machine), the two
  `_due_now` perf tests, invariants once on staging after the redeploy
NEW TASKS: none at the close. B12d–B12h were written in the branch at the plan.
```

### 7.1 B12c's spec: Status and Done lines

`docs/tasks/B12c/spec.md` has no Status line. Insert after line 2 (the blank line under the title), before
`**Depends on:** B12 …`:
```
**Status:** done in part: part A here; the rest split at its plan gate (3 Dec 2026, the project-lead's split, the
owner's standing approval of 27 Nov 2026) into B12d–B12h (plan §0).
Done: merged into main `<merge>` (3 Dec 2026), part A: invariants `spend_counter_mismatch` (D1: a `DISPUTE_REFUND`
leaves its spend counted, pinned to `wallet.SPEND_REFUNDS`) and `deadline_not_last_bid` (D2's wording);
`moved_drop_gated` renamed `moved_drop_postponed`; `refund_without_cancel` accepts a POSTPONED drop's
`ENTRY_FEE_REFUND` only inside the old gate's own transaction (to its `drop.postponed` audit row + 1 ms). No
contract, migration, golden or perf-path change. Moved: the first bid's deadline and the placement (B12d); the
`bids` trigger and the optional `deadline_at` trigger (B12e); the batched cancel, S4 at size and the ETB 2,000
ceiling (B12f); criterion 6's database-stops-answering items (B12g) and its 503s (B12h).
```
The board counts B12c done once merged (`tools/board.py`: the branch merged, or a "Merge task/B12c" commit); the
Status line is only displayed. After the merge B12d turns ready (its Depends on names B12c). No Parked line.

### 7.2 BACKLOG edits, bottom-up, main `470da4b`

**E0. After line 2342** (end of file), append (task session, after the final batch):
```
- [ ] `tests/concurrency/test_join_live_races.py::_join_paused_after_its_lock`'s stand-in `paused(conn, user_id,
  now)` (line 187) lacks the `safer_play` keyword the join passes to `assert_can_play` since B20c (`60f6058`,
  `registrations/service.py:299`), so `test_live_join_holds_the_drop_exclusively` and
  `test_pre_start_join_shares_the_drop` fail with a `TypeError` (the join never reaches its play check). Test-only:
  take `safer_play: bool = True` and pass it on — found by B12c's run (report §3, §6 item 7), pre-existing — the
  quiet slot's gate first, or the next task that touches the join or that file
```

**E1. After line 2342** (then after E0's row), append:
```
- [ ] The hourly SMS budget (`app/adapters/sms/budget.py`) counts in each process's memory while Redis is down
  (`RateLimiter`, ADR-011), so N processes may send up to N× the owner's numbers for that spell; its fixed
  windows also let a burst at a window's edge reach 2× in an hour (AfroMessage's plan caps the day). If too loose
  for paid SMS: refuse notices (or every send) while Redis is down, or split the number by process — B16b plan
  D4, §8, report §6; moved from ### B12c at its close (an SMS adapter item, not one of B12d–B12h) — the owner's
  call once SMS is paid, before the pilot (assumed)
```

**E2. Delete lines 2319–2324**: the `api_engine` … `command_timeout` row (it moves to ### B12g in E6).

**E3. After line 2281** (the end of the `DISPUTE_REFUND` in the database row), insert:
```
- [ ] Whether a dispute refund gives limit room back: B12c's D1 keeps its spend counted, as `refund_spend` does
  today (a safer-play rule: the owner's call; FYI given at B12c). The task that books disputes changes
  `wallet.SPEND_REFUNDS` / the give-back and `spend_counter_mismatch` together
  (`tests/unit/test_b12c_invariants.py::test_the_refunds_that_free_a_spend_are_refund_spends` pins them), and books
  under its own idempotency-key namespace (B12c's tests use `dispute:`) — B12c plan D1, ledger-money FYI, report
  §5, §6 item 4 — the task that books dispute refunds
```

**E4. Line 2233**: replace `` `tests/concurrency/test_bid_perf.py`) or B12c, before `` with
`` `tests/concurrency/test_bid_perf.py`) or B12f (optional there), before ``.

**E5. Line 2135**: replace ``  `wallet.credit` (B12c, if it does)`` with ``  `wallet.credit` ``.

**E6. Replace lines 1976–2044** (the `### B12c` heading through its last row; blank line 2045 stays) with:
```
### B12d (from ### B12c: `bid_hash_chain`'s deadlines in full; ready once B12c is merged)

- [ ] `bid_hash_chain` checks no deadline for a drop's first bid (`_bid_chain`, `app/modules/invariants/service.py`):
  not against `started_at` + the first reset, nor against a resume's deadline before it (B21d's `_deadline_in_force`
  with the start as bid 0 would do it). Pre-existing, detection only — B21d concurrency-clock NIT 4 — B12d (part A
  if split), next to B12c's `deadline_not_last_bid` (same file)
- [ ] `bid_hash_chain`'s placement, the rest (`app/modules/invariants/service.py`). Flag each disagreement
  between a resume's `lastSeq` and its time on its own: bid k's `accepted_at` ≤ its following pause's `pausedAt`,
  and the resume's time ≤ bid k + 1's `accepted_at`. That also catches a bid forged to another time that still
  meets its bound (harmless to the outcome). It needs order checks before the first bid and after the last, so it
  goes with the row above. Optionally, a warning kind for a pair whose `resumedAt` differs from `pausedAt +
  pausedMs` (D2: today it extends nothing and goes unseen unless a bid needed that resume) — B21i plan §1.3, §1.4,
  report §6 — B12d (part B if split)
- [ ] `bid_hash_chain` trusts each bid's `deadline_after`, which isn't in the hash. A forger who re-hashes a
  bid's time can also raise the `deadline_after` of the bids before it (it never goes down, no hash changes) and
  get the forgery excused. Recompute it as `new_deadline(started, paused_total_at_bid, in_force, accepted_at,
  phases)`: the paused total at bid k + 1 is the `pausedTotalMs` of the last resume with `lastSeq ≤ k`, which
  B21i's placement makes readable; `deadline_not_last_bid` then compares with the recomputed value too — B21i
  concurrency-clock MINOR 1 (older than B21i), report §6.4 — B12d (part A if split)
- [ ] Optional: an invariant (or start-up check) that `registrations_user_drop_idx` exists and is valid and ready
  at head (`pg_index.indisvalid`, `indisready`). 0021 only moves the version once the index is valid, but a later
  failed `REINDEX CONCURRENTLY` or a hand repair can leave an INVALID index that Postgres never reads, so
  `GET /me` and `GET /me/drops` silently fall back to the scans 0021 removed — B22e concurrency-clock review
  (left, report §4) — B12d, optional (part B if split)
- [ ] `_deadlines` is safe only inside a `snapshot()` (documented; every caller of `check_all` uses one), and
  `_PAUSES_SQL` is read twice per run (`_bid_chain`, `_deadlines`): read the pauses once and keep the snapshot rule
  in the rewrite — B12c concurrency-clock NIT 1 (left), report §4, §6 item 5 — B12d
- [ ] Optional: the old gate's refunds checked against its ENGINE `drop.postponed` audit row's `refunds` and
  `refundedSantim` (count and sum), on top of B12c's transaction window in `refund_without_cancel` — B12c
  ledger-money FYI (left), report §4 — B12d, optional (same module)

### B12e (from ### B12c: the money triggers, migration 0025)

- [ ] An index for `GET /winners` (its sort and `q`'s ILIKE run unindexed): a migration, `drops (closed_at DESC,
  id DESC) WHERE status IN ('AWARDED','FULFILLED','FORFEITED')`, and a trigram index on `products.name` if search
  grows; a B12 load scenario for the Winners tab rush. `drops` is a bid-transaction table, so B13d's rule runs every
  perf test — B23a security-privacy MINOR 2's rest, plan §5, report Follow-ups 1 — B12e (in 0025, paid once with
  the triggers' perf run), before the pilot
- [ ] Optional: a concurrency test that applies a migration's upgrade under load and checks that the worst wait
  stays under `lock_timeout` (2 s) plus a margin: asked for 0024 under a join loop; B12e's spec does it for 0025
  under a bid loop — B25d concurrency-clock review (optional test), report §6 item 3 — B12e (`tests/concurrency/`),
  optional

### B12f (from ### B12c: cancel and admin lifecycle at launch size; after B12e)

- [ ] How long the postpone's approval holds the drop row while it writes its notices (DROP_POSTPONED and SMS rows
  in 500-row chunks in the approval's transaction, plan D2) is unmeasured. Add a `perf` test at 5,000 and 20,000
  ACTIVE registrants (the hold, and a join's wait behind it). If the hold is long, move the notices to the worker
  with a fan-out mark, as the reminder does — B25 concurrency-clock MINOR 2 (left: hardening after the features,
  the owner, 30 Nov 2026), report §4, plan §8 — B12f, before launch
- [ ] Race tests for the postpone's approval against the engine's start (the old start falls due while the
  approval holds the drop row) and against a join (`FOR SHARE` before the start): correct by construction,
  untested — B25 concurrency-clock MINOR 4 (left), report §4 — B12f (`tests/concurrency/`), before the pilot
- [ ] A SCHEDULED leg in `tests/concurrency/test_engine_failover.py::test_two_engines_one_award_per_drop`: two real
  engines start one drop once — B25a concurrency-clock NIT 4 (left), report §6 item 4 — B12f (`tests/concurrency/`),
  optional
- [ ] S4's re-measure of the cancel counts 0024's trigger: each `ENTRY_FEE_REFUND` / `DROP_CANCEL_REFUND` row now
  pays up to three index lookups (its debit, a bid fee's bid row, the drop) — B25d concurrency-clock review, report
  §6 item 3 — B12f (S4 at size)

### B12g (from ### B12c: when the database stops answering)

- [ ] `/config` under a saturated pool: each request still waits up to `DB_POOL_TIMEOUT_S` before it serves the last
  flags; a single-flight refill would spare the pool — B18 security-privacy (M4's nit). B31's `SharedReadCache`
  (`app/shared/shared_reads.py`) has a bounded single-flight to reuse (waiters wait at most `lead_bound_s`, then
  take over) — B31 report §6 — B12g, optional
- [ ] `api_engine` (`app/entrypoints/api.py`) sets no asyncpg `command_timeout` (nor a role `statement_timeout`):
  a read on a half-open connection (a failover, a network blip after `pool_pre_ping`) hangs until TCP gives up,
  minutes. Only `/winners` has a statement limit. B31's cache bounds how long other requests wait on such a read
  (`min(lead_bound_s, N)`), not the read itself. Set a `command_timeout` on the API's engine, above the slowest
  honest read, with its 503 path — B31 concurrency-clock re-read (a note, pre-existing); moved from No task yet at
  B12c's close — B12g (its statement-timeout item), before the pilot (assumed)

### B12h (from ### B12c: 503s in the contract; after B21j's contract bump)

- [ ] `/result` has no in-flight cap and runs more statements since 0.13.9: put it under
  `PUBLIC_LOG_MAX_IN_FLIGHT` or its own cap (a 503 + `Retry-After` in the contract first), and add a B12 load
  scenario for the result rush at a drop's end. Include a winner who shows the mask, and readers with a token: those
  results are never shared, so every such read reaches the database (B31 security-privacy NIT 4). The optional
  per-process cache is done (B31, merged `589980a`): whole anonymous result bodies for 30 s, never one with a mask;
  concurrent misses wait for the first — B19b security-privacy MINOR 1's follow-up, report Follow-ups 1; B31
  report §6 — B12h, before the pilot (assumed)
```
Dropped from that block: old 2016–2020 (the SMS budget, E1); old 2029–2031 (the rename) and 2035–2038 (the
tightening), done by B12c. Older §1 rows' "(§4 B12c)" pointers stay (each new heading says "from ### B12c").

**E7. After line 1814** (end of `### tools/selection.py`), insert:
```
- [ ] `check_all` reached through fixtures isn't followed: a change to `app/modules/invariants` doesn't select the
  files that use the `pay` fixture (`tests/_payments.py`, loaded as a conftest plugin) or `_notify.invariants_clean`
  (a lazy import) — at B12c `test_b15_clock_step.py`, `test_bid_wallet_wait.py`, `test_bid_ceiling.py`,
  `test_payment_webhook.py`, `test_b09g_no_returns.py`, `test_admin_claims_api.py`, `test_claim_jobs.py`; one of them
  failed until a review caught it (B12c concurrency-clock MAJOR 1). A path rule (invariants → every file using those
  fixtures) or fixtures followed in the graph; until then a task that changes the invariants (B12d) adds them with
  `EXTRA=` — B12c report §6 item 3 — the next task that changes `tools/selection.py`
```

**E8. After line 1638** (end of B26c's `make gate` row), insert (the soak clause added after the final batch):
```
- [ ] **B12c** (merged `<merge>`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 (report §3): 25 slow
  files, 565 tests; no perf path, no migration. The selection misses 7 files that reach `check_all` through fixtures
  (§4 `tools/selection.py`), so add them: `make gate DIFF=<merge>^1..<merge> EXTRA="tests/integration/test_b15_clock_step.py
  tests/concurrency/test_bid_wallet_wait.py tests/concurrency/test_bid_ceiling.py tests/integration/test_payment_webhook.py
  tests/integration/test_b09g_no_returns.py tests/integration/test_admin_claims_api.py tests/integration/test_claim_jobs.py"`,
  or extend the quiet slot to `make gate DIFF=c6e974d..<merge>` with the same `EXTRA`. Ran instead: B12c's §1 row;
  `test_bid_soak.py` failed there on 503s under load 12–19, before its `check_all` (rerun it on the quiet machine),
  and `test_join_live_races.py`'s two pre-existing failures (§4 No task yet) stay red until that row's fix. AC power,
  `make dev` stopped, alone — B12c report §3, §6 items 2–3 — before the demo
- [ ] **B12c** (merged `<merge>`): the two perf tests its concurrency MAJOR 2 fix changed (`_due_now` in
  `tests/concurrency/test_bid_wallet_wait.py`: `::test_colluding_busy_wallets_never_make_an_honest_bid_too_late`,
  `::test_final_second_bid_is_not_decided_by_anothers_wallet`) haven't run since. `make perf AB=main` isn't required
  for B12c (no perf path); the quiet slot's `make perf AB=788b43c` on main after `<merge>` runs every perf test, and
  both green closes this row — B12c report §4, §6 item 2 — before the demo
```
(Assumption: `EXTRA=` takes space-separated paths.)

**E9. After line 1570** (end of B26c's staging-deploy row), insert:
```
- [ ] **B12c, after its staging deploy** (no migration, no contract change; in the one push with the pending B29 +
  B25a + B30 + B31 + B25d + B26c redeploy): run the invariants once on staging before the first nightly run. Old
  rows may raise the new kinds (`spend_counter_mismatch`, `deadline_not_last_bid`) or the tightened
  `refund_without_cancel`, which would page through Sentry; a finding is a data question for the owner, not a code
  bug by itself. render-staging.md has no invariants step (assumed: `make invariants` from the worker's Shell) —
  B12c report §6 item 1 — closes at the owner's redeploy
```

**E10. Line 1139**: replace `S4 (B12c's batched cancel)` with `S4 (B12f: at size, then a batched cancel only if it
misses the bound)`.

**E11. Line 1092**: replace `— with B12c if yes —` with `— if yes, the revoke with B12e's migration 0025, the two
invariants with B12d (same module) —`.

**E12. After line 577** (end of B26c's §1 row, right before `## 2.`), insert (its run line corrected after the
final batch):
```
- [ ] **B12c** — reviews on `4773fd6`, read-only (no test runs): ledger-money 0 BLOCKER, 0 MAJOR, 1 MINOR, 5 NIT;
  concurrency-clock (light) 0, 2 MAJOR, 0 MINOR, 6 NIT; contract-keeper and security-privacy not on the panel (no
  contract, no personal data). Fix `5994f5a`, not re-read: ledger MINOR 1 (the old gate's refunds bounded by its own
  transaction, `funding_checked_at` to its ENGINE `drop.postponed` audit row + 1 ms, not one minute), NITs 1–5;
  concurrency MAJOR 1 (`test_b15_clock_step.py`'s forged-bid test expects `deadline_not_last_bid` too), MAJOR 2
  (`test_bid_wallet_wait.py`'s `_due_now` moves the last bid's `deadline_after` with the drop's deadline; two perf
  tests, not run: §3), NITs 2–5. Runs: `make check` 4,922 passed, 1 skipped on `4773fd6`; slow by file: invariants 67
  and B11 12 (first pass), 20 integration/meta files on `4773fd6` (616 passed, B15 clock step with MAJOR 1's fix);
  on `5994f5a` 14 files green (invariants 69, B11 12, join 30, admin postpone 19, admin lifecycle 37, B25d 30, and
  8 concurrency files), `test_join_live_races` 2 failed (pre-existing since B20c: §4 No task yet) and `test_bid_soak`
  1 failed (503s under load 12–19, before its `check_all`; §3) (report §3). Merged `<merge>`; `make gate` owed (§3),
  no perf path. No BLOCKER or MAJOR open. Left: concurrency NIT 1 (§4 B12d), NIT 6 (pre-B21b rows written during a
  clock step back could be flagged; staging has none: no row); ledger FYI, the dispute's key namespace and limit room
  (§4 No task yet)
```

### 7.3 README "## Next up" (replace the whole section)

```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 3 Dec 2026, main `<merge>` (contract 0.13.36, migration head 0024; 0025 kept for B12e). M1 built: the owner's
AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c merged; V14 / F11 builds on it. M3: B23f (the
photo). B12c part A merged (two invariants); its rest is B12d–B12h. Staging: live on Render since 1 Dec (B28); B25a,
B30, B31, 0024, B26c and B12c wait for one redeploy. Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none (B12c part A merged `<merge>`, 3 Dec 2026: `spend_counter_mismatch`, `deadline_not_last_bid`,
  `moved_drop_postponed`, the old gate's refund window; no contract, no migration).
- **Next:** [B16g](B16g/spec.md) — a 30-second retry for a lost refresh answer (M, ~2 h + `make gate`; patch 0.13.37,
  no perf path). Blocks drop-frontend's F63 follow-up; starts on your direct yes (it loosens reuse detection).
- **Then:** [B30a](B30a/spec.md) — the socket drops on staging (S–M), after the redeploy and drop-frontend's socket log;
  [B21j](B21j/spec.md) — the leave's in-progress rule, after D1 and the quiet slot's perf (0.13.38 if B16g goes
  first); [B12h](B12h/spec.md) — 503s in the contract (S–M), after B21j's bump.
- **Alongside, own session:** [B12d](B12d/spec.md) part A — the first bid's deadline and `deadline_after` recomputed
  (M, ~2 h; part B, the placement's order checks, later). Invariants only vs B16g's auth and contract: no shared file,
  no migration. The main pick if B16g's yes doesn't come. Its gate adds the 7 fixture test files with `EXTRA=` (BACKLOG
  §3, B12c). Never two slow runs at once.
- **Not to pick yet:** [B23f](B23f/spec.md) — after the media answer. [B12e](B12e/spec.md) — needs your go for every
  perf test (0025); [B12f](B12f/spec.md) after it (the S4 run, the ETB 2,000 ceiling); [B12g](B12g/spec.md) — the
  timeout value, perf if it lands in `api.py`.
- **Your asks:** merge `task/B12c` → B12d. B16g: your direct yes (the relayed "Yes, allow it" isn't enough, per its
  Status) → B16g, F63. Push main and redeploy staging for B29, B25a, B30, B31, B25d, B26c and B12c, between drops
  (none starting within 30 min): 0024's pre-check first → `0 | 0 | 0`; the worker first, nothing created until its log
  shows `engine_leader_acquired` (a failed worker deploy: B25a's `funding_checked_at` SQL); the API, then B31's curl
  check (`s-maxage=5`, `cf-cache-status: DYNAMIC`, `age` on a second read); the gateway, `/livez`; the Blueprint sync,
  the Postman re-import (B26c), a 6–8-phase or over-an-hour DRAFT created again, the 6–8-phase query; then the
  invariants once (B12c). Sources: render-staging.md's B25a, B30, 0024 and B26c notes, B31 report §6. Then one live
  drop with drop-frontend logging its sockets (B30a). B21j's D1. One quiet slot: `make gate DIFF=c6e974d..<merge>`
  (EXTRA= B12c's 7 files), then `make perf AB=788b43c` (B22g…B25d, B12c's two `_due_now` tests; B21j's leave waits on
  it). B18a's MINORs 3/4 (the revoke → B12e, the invariants → B12d). Test drops: `--start-in 20`, after the
  redeploy. The call-desk number (`SUPPORT_PHONE` / `SUPPORT_CALLS_FROM`, `SUPPORT_CHAT_URL`); where DROP's media
  lives → B23f; `make sms-test STATUS_AFTER=20 LOCALE=am|om`; B16b's M1; wrong-try recount; rule 2, PRD; `endedAt`;
  join burst; KYC; `.env`. FYI: B12c's D1 (a dispute refund keeps its spend counted; whether it should give room back
  is yours, with the dispute task), `smsReminders`, the free-entry SMS line (M6). The gateway stays on the free plan
  ("B31 only", 3 Dec 2026); Render's edge caching stays off (BACKLOG §4).
- **Owed before launch:** §3 — demo: gates B21d…B31, B25d, B26c, B27c and B12c, perf B20b…B20d, B26b, B22e, B16b,
  B22g, B23c, B23b, B25, B25a, B30, B31, B25d and B12c's two `_due_now` tests, the timed entries of B25 and B30, full
  verify, rule 2/11, PRD, B27b's `make dev`; hosted phone demo: B16b's am/om sends; staging: the smoke checklist
  (B28), the B25a…B12c redeploy (0024's pre-check, B31's curl check, the Postman re-import, the invariants once), the
  day-30 Postgres, 0017, 0020–0024 (`MEDIA_HOST` placeholder), break count; paid production: B20e, KYC,
  `PRODUCT_IMAGE_HOSTS` (B29); pilot: B18 A/B, B21a knee (with B30's K), B18a's MINORs 3/4; launch: B12 (S3, S4 →
  B12f, S2, K), B16b's M1 share, the gate's old-row code (B25a, with `as_migrator_without`'s `STATUS_GUARD` users),
  the 6–8-phase query (§4).
- **Waiting on others:** drop-frontend: the live client's socket log for one staging drop after the redeploy (each
  replaced socket's rule, close code and time; pong gaps) → B30a; their sync of 0.13.33–0.13.36 (F59, if it hasn't
  started; their 024 → `in-contract`; V14 / F11 builds on 0.13.36); their formal request for evicting a drop's shared
  copies (F64) → §4 No task yet. Older notes: 0.13.18 first, 0.13.19 the bell, 0.13.20 with V5; V5 → B21's deploy. Your
  admin UI design (§2) → V14's plan. AfroMessage's sender-name approval → production SMS. The media host (owner, ops)
  → B23f. drop-frontend's host and its /d/ forward → share links on staging.
```

### 7.4 The lead's picks and drift

```
NEXT: B16g — a 30-second retry for a lost refresh answer · M (~2 h + gates) · why: rule 4 (blocks drop-frontend's
  F63 follow-up) and the owner's features-first order (30 Nov 2026) · start: /task B16g after the owner's direct yes.
  Without it, B12d part A takes this slot.
THEN: 1. B30a — after the staging redeploy and drop-frontend's socket log  2. B21j — after D1 and the quiet slot's
  perf (0.13.38 if B16g takes 0.13.37); B12h follows B21j's bump
ALONGSIDE: B12d part A (first bid's deadline + recomputed deadline_after; criteria 1, 3, 4, 5; M ~2 h); part B = the
  placement's order checks, the warning kind, the index-validity invariant (criterion 2). Invariants only.
ASKS FOR THE OWNER: merge task/B12c → B12d ready; a direct yes on B16g; the staging redeploy (with B12c) + the
  invariants once; B21j's D1; one quiet slot (make gate with EXTRA=, then make perf AB=788b43c); B18a's MINORs 3/4
DRIFT (fixed in the branch before the final commit): the report's §1 tightening bullet (now the audit-row bound);
  B12h's Depends on ("after B21j's contract bump", not 0.13.37); README's Next up and §4 "### B12c" (fixed by 7.2/7.3)
```

## 8. Next

The lead's pick: **B16g** (a 30-second retry for a lost refresh answer, M) on the owner's direct yes; otherwise
**B12d part A** (the first bid's deadline and `deadline_after` recomputed, M), which B12c's merge makes ready.
