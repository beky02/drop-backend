# B12d report — part A: the first bid's deadline and `deadline_after` recomputed (part B later)

Branch `task/B12d`, cut from main `81e8842` (contract 0.13.36, migration head 0024), in worktree
`wonderful-cori-b0b5d5`, started by /pm (`/task B12d auto`; the owner: "Start both", B16g alongside in its own session).
**No contract change** (0.13.37 stays B16g's), **no migration**, no golden file, `ErrorCode`, flag or WS event, no
perf path. Detection only: no app path writes anything new. Not pushed, not merged. The shared dev database was only
read (`make invariants`, as `drop_readonly`).

## 1. What changed

All in `app/modules/invariants/service.py` (and its README rows); `bid_hash_chain` and `deadline_not_last_bid` keep
their names and severities.

- **The chain's seed (criterion 1, B21d concurrency NIT 4).** A drop with its ENGINE `drop.started` audit row (every
  drop `lifecycle.start_drop` started, the only way to LIVE since B07) has the start as bid 0: the first bid must be
  at or after the row's `startedAt` and before `start_deadline(startedAt, phases)`, or a resume's deadline before it
  (`_deadline_in_force` with the start as bid 0: `lastSeq` 0, or by time on rows from before B21f). A start row that
  can't be read flags the drop. A drop without one (the stand-in start in `tests/_bidders.py`, `make seed`,
  `make seed-drop`) is seeded from its first bid's stored `deadline_after`, unchecked (**D1**, §5).
- **Each `deadline_after` recomputed (criterion 3, B21i concurrency MINOR 1).** `_recompute` (pure) rebuilds every
  bid's deadline as `new_deadline(start, paused total, deadline in force, accepted_at, phases)`, where the deadline in
  force is `_deadline_in_force` over the *recomputed* previous deadline and the paused total is `_paused_total`: the
  `pausedTotalMs` of the last resume before the bid (by `lastSeq` < seq and time, or by time alone before B21f;
  **D2**). The stored value must equal it (**D3**, replacing "never decreases"), and the next bid's bound is the
  recomputed one, so raising a stored value excuses nothing. A late bid, a bid before the previous one, no start time,
  phases that don't parse or that `require_phases` refuses stop the drop's recompute and flag it (**D4**); nothing can
  raise out of `check_all` (ValueError and OverflowError are caught per drop).
- **`deadline_not_last_bid`** compares `drops.deadline_at` with `_deadline_now` over the recomputed tail (the last
  bid's recomputed `deadline_after`); a drop without a tail, or whose tail isn't bid `last_seq`, keeps B12c's stored
  value (another kind flags it anyway).
- **One read (B12c concurrency NIT 1).** `check_all` reads the bids (`_BIDS_SQL`, now with the drop's `started_at`
  and `phases`), then the clock audit rows once (`_CLOCK_SQL`, was `_PAUSES_SQL`: + the ENGINE's `drop.started`, the
  resume's `pausedTotalMs`, the start's `startedAt`), then the drops for `_deadlines`. `_bid_chain` is pure over those
  rows (unit-testable) and returns the tails; `_links_ok` holds the hash and seq checks unchanged. The snapshot rule is
  kept: the bids are still read before the audit rows (B21d's argument holds for `bid_hash_chain`), and
  `deadline_not_last_bid` needs `snapshot()` as before (README).
- `Resume` gains `paused_total_ms` (default 0 for tests' hand-made resumes); a resume row without a readable
  `pausedTotalMs` (not ASCII digits) is unreadable and extends nothing, like a missing `pausedMs`. `_starts` reads the
  start rows; `_phases` the stored phases.

- **Review fixes** (`fc56ba8`, concurrency-clock, §4): outside dev and test (`deployment.env`, `_STAND_IN_ENVS`) a
  drop with bids and no start row is flagged instead of seeded from bid 1 (MINOR 1); a second start row, or one whose
  `startedAt` isn't `drops.started_at`, flags the drop (NIT 3); the paused total is the largest placed one, whatever
  the order (NIT 1); `TypeError` / `OverflowError` caught (NIT 4); `Resume.paused_total_ms` has no default (NIT 5);
  `_deadlines` takes the tail's `accepted_at` (NIT 6).

## 2. Criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| 1 | A first bid at or after its deadline in force (the start's, or a resume's before it) is flagged; an honest one never is | unit `tests/unit/test_b12d_bid_chain.py`: `test_a_first_bid_at_the_start_deadline_is_late`, `test_a_first_bid_before_the_start_is_flagged`, `test_a_resume_before_the_first_bid_sets_its_deadline[lastSeq 0, before B21f, by time]`, `test_a_resume_after_the_first_bid_is_not_its`, `test_without_a_start_row_the_first_bid_seeds_the_chain`, `test_without_stand_ins_a_drop_needs_its_start_row`, `test_the_start_row_is_read[…]`, `test_a_second_start_row_is_flagged`, `test_a_start_row_off_the_drops_start_is_flagged[…]`; property `tests/property/test_b21d_bid_chain_props.py::test_the_recomputed_chain_is_exact` (every honest first bid in time; "a resume before the first bid sets its deadline" in 16 % of 500 examples), `::test_a_late_first_bid_is_flagged`; database `tests/integration/test_b15_clock_step.py::test_an_engine_started_first_bid_is_checked[1 ms before it, at it]`, `::test_a_first_bid_after_a_long_pause_before_it[1 ms before it, at it]`: all pass |
| 2 | (part B) | not in this task: BACKLOG §4 "### B12d" |
| 3 | A raised `deadline_after` on an earlier bid no longer excuses a re-hashed later bid | unit `test_a_raised_deadline_after_excuses_nothing` (the recompute alone finds bid 2 late: `(False, False, None)`), `test_a_stored_deadline_off_the_recomputed_one_is_flagged[…]`; property `test_a_raised_earlier_deadline_excuses_nothing` (any bid, every earlier stored value raised); database `test_b15_clock_step.py::test_a_raised_deadline_after_no_longer_excuses_a_forged_bid` (engine-started drop: `["bid_hash_chain"]`; by main's rules the same rows pass: reasoned, not run on main) |
| 4 | Property tests exact on honest histories (B21d's, B21i's, B12c's `deadline_now`), on B21f's rows and rows from before B21f | `tests/property/test_b21d_bid_chain_props.py`: the three existing properties unchanged in meaning plus the three new ones, 500 examples each, rows drawn in both shapes (B21f's 49 %, before B21f 40 %; a resume in a bid's own millisecond in both); the paused total at every bid equals the drop's (plan D2); `tests/unit/test_b21d_bid_chain.py`, `tests/unit/test_b12c_invariants.py` pass on the new row shape |
| 5 | `make invariants` green on the seed, on `make seed-drop`'s data and on the B15/B21 clock-step suites' states | `tests/integration/test_invariants.py` (the seed: `test_seeded_db_has_zero_violations`, 69 passed), `tests/integration/test_b27b_dev_data.py` (`make seed-drop`'s data through `check_all`, 12 passed), `tests/integration/test_b15_clock_step.py` (29 passed: every test's rig runs `check_all` at teardown), the B21 suites in §3; and `make invariants` on the shared dev database (as `drop_readonly`): **OK** before and after the review fixes — 176 drops with bids, 33 started by the engine (the first-bid check), 15 with resumes |

## 3. Runs (the owner's rule for this run: no `make gate` / `make perf` / `make verify`)

Machine: on battery (67 % → 60 %), 20 GiB free, load 3.5–8.6; B16g's slow batches before and after mine, never at the
same time (messages both ways).

- **`make check`** on `20f17a9` + the clock-step tests: 4957 passed, 1 failed (`tests/meta/test_b13_gate.py::test_timing_outside_perf_is_listed`:
  B13a's scan read the forge helper's `deadline=` keyword as a timeout; renamed `deadline_after`, `c4cf77e`; the meta
  file then 59 passed). **Final run on `fc56ba8`: 4962 passed, 1 skipped**, import-linter 6 contracts kept.
- **Fast:** `tests/unit/test_b12d_bid_chain.py` (32 after the review fixes), `tests/unit/test_b21d_bid_chain.py` (43),
  `tests/unit/test_b12c_invariants.py` (9), `tests/property/test_b21d_bid_chain_props.py` (6 properties × 500): 90
  passed on `fc56ba8`.
- **`make gate DRY=1`** (with `EXTRA=` the seven fixture files): 27 slow files, 570 tests; no perf path, no migration.
- **Slow, by file, on `c4cf77e`** (before the review fixes):
  - batch 1, all green: `test_invariants.py` 69, `test_invariants_b11.py` 12, `test_b15_clock_step.py` 29,
    `test_b27b_dev_data.py` 12, `test_admin_lifecycle_api.py` 37, `test_engine_lifecycle.py` 18, `test_bids_api.py`
    56, `test_b23b_bid_receipts.py` 7, `test_cancel_refunds.py` 8, `test_admin_postpone_api.py` 19 (267 passed);
  - batch 2: `test_join_api.py` 30, `test_join_live.py` 21, `test_join_tick.py` 39, `test_admin_claims_api.py` 51,
    `test_b09g_no_returns.py` 52, `test_claim_jobs.py` 13, `test_payment_webhook.py` 38, `test_bid_ceiling.py` 5,
    `test_bid_concurrency.py` 9, `test_bid_vs_closer.py` 3, `test_bid_wallet_wait.py` 6 (4 perf deselected),
    `test_cancel_concurrency.py` 3, `test_engine_failover.py` 4, `test_join_concurrency.py` 14,
    `test_wallet_concurrency.py` 1: all green (289 passed). **Red, not on this code:** `test_join_live_races.py` 2
    failed, 11 passed (since B20c: the stand-in lacks `safer_play`, a `TypeError` in `join` before any `check_all`; §4
    No task yet row) and `test_bid_soak.py` 1 failed (503s under load 8.6 on battery, the assertion before its
    `check_all`; BACKLOG §3's rerun on the quiet machine).
- **After the review fixes** (`fc56ba8`): `make invariants` on the dev database OK; the 12 slow files the fixes reach
  (engine-started drops, start rows, the deadline checks), all green: `test_invariants.py` 69,
  `test_invariants_b11.py` 12, `test_b15_clock_step.py` 29, `test_b27b_dev_data.py` 12, `test_engine_lifecycle.py`
  18, `test_admin_lifecycle_api.py` 37, `test_admin_postpone_api.py` 19, `test_join_live.py` 21,
  `test_join_tick.py` 39, `test_engine_failover.py` 4, `test_cancel_concurrency.py` 3, `test_bid_vs_closer.py` 3
  (266 passed); the final `make check` (above). The other 13 green files of the first pass were not rerun on
  `fc56ba8` (the owed `make gate` runs them all).
- **Not run (owed, BACKLOG §3):** `make gate` with `EXTRA=` the seven files; the perf-marked tests that run
  `check_all` (`test_bid_perf.py`, `test_engine_close_latency.py`, the two `_due_now` tests in
  `test_bid_wallet_wait.py`); `make perf AB=main` is not required (no perf path).

## 4. Reviews (the lead's panel: concurrency-clock)

**concurrency-clock**, read-only on `c4cf77e` (no test runs: B16g's batch, battery): **0 BLOCKER, 0 MAJOR, 1 MINOR,
6 NIT.** It found the recompute exact on every honest history since B21f (the start's `startedAt` and
`drops.started_at` from one `now`; only the start, a bid and a resume write `deadline_at`; a resume in a bid's own
millisecond after it pauses 0 ms and its deadline is the bid's `deadline_after`), no excuse from an unreadable row,
no exception out of `check_all`, and the snapshot rule right after the single read. All seven fixed in `fc56ba8`, not
re-read by the reviewer:
- MINOR 1 (D1's fallback failed open: a drop whose start row went missing, by a regression or a forger, would trust
  bid 1's stored `deadline_after` again): the fallback only where `deployment.env` is dev or test.
- NIT 1 (`_paused_total` relied on list order): the largest placed total.
- NIT 2 (plan §6 understated which old rows may be flagged: B15–B21f step backs and a pair straddling B21f's deploy):
  plan §6 reworded; dev databases only, and the shared one is clean.
- NIT 3 (a second start row ignored; `startedAt` not checked against `drops.started_at`): both flag the drop. The
  start row's `deadlineAt` is not compared (the recompute uses `start_deadline` from the terms).
- NIT 4 (a naive time's `TypeError`, `_phases`' `OverflowError`): caught.
- NIT 5 (`Resume`'s default 0 could hide a missing total in a test): removed; 27 hand-made resumes name it.
- NIT 6 (`Tail.accepted_at` unused; plan §3's `_phases` sharing): used in `_deadlines`; plan §3 corrected.

No ledger-money (no money check taken, D6); no contract-keeper or security-privacy (no contract; violations carry
ids only).

## 5. Deviations from the plan, and decisions

- **D1–D6 as planned** (plan §4, the standing approval of 27 Nov 2026). Doc conflicts listed in the plan, not picked
  silently: the spec's `started_at` vs the hash-chained start row (D1), and the spec's paused total naming only
  `lastSeq` placement while criterion 4 wants rows from before B21f exact (D2: a by-time rule, proved by
  `test_the_recomputed_chain_is_exact` on both row shapes).
- **`_phases` is not shared with `_genesis`** (plan §3 said shared): `_genesis` hashes whatever phases are stored
  (`h0` takes an empty or zero-reset list), while the recompute needs `require_phases`; keeping `_genesis` untouched
  keeps `genesis_mismatch`'s verdicts exactly as they were.
- **The forge helper's keyword is `deadline_after`**, not `deadline` (plan §3): B13a's timing scan reads a
  `deadline=` argument as a timeout and listed four clock-step tests as unlisted timing (`make check`'s
  `test_timing_outside_perf_is_listed`, first run). No timing was added.
- **D1's cost, stated:** on a drop with no start row (stand-ins and seeds only; none in production) the first bid's
  stored `deadline_after` is trusted, so criterion 3's forgery is caught there from bid 2 on. The database run of
  criterion 3 uses an engine-started drop for that reason.
- **Left (D6):** the old gate's refunds by count and sum stay optional, now under B12i (the lead's advice): rows
  nothing has written since B25a, already bounded by B12c's transaction window; about S with ledger-money on the panel
  (its data shape is `tests/_drops.legacy_gate_postpone`'s audit row).
- **Part B left**, moved to a new task **B12i** at the close (§7; the board counts `task/B12d` done once merged):
  criterion 2 (the placement's order checks before the first bid and after the last), the `resumedAt` ≠ `pausedAt +
  pausedMs` warning kind, the optional `registrations_user_drop_idx` invariant, the optional old-gate refund count.

## 6. Follow-ups

1. **A started drop has its start row** (→ B12i criterion 2, §7): an invariant like
   `cancel_unaudited` (a drop with `started_at` has its ENGINE `drop.started` row, and `drops.started_at` equals its
   `startedAt`) would close D1's fallback, but needs the stand-in start (`tests/_bidders.start_drop`), `tools/seed.py`
   and `tools/seed_drop.py` to write one (and the tests that build LIVE drops by `move_status`). Detection only.
2. **Owed (BACKLOG §3):** `make gate` with `EXTRA=` the seven fixture files (§3 below); the perf-marked tests that run
   `check_all` on states B12d now checks (`tests/concurrency/test_bid_perf.py`,
   `tests/concurrency/test_engine_close_latency.py`, the two `_due_now` tests in
   `tests/concurrency/test_bid_wallet_wait.py`), in the quiet slot's `make perf`. `_due_now` stays clean under D1
   (its one bid is a stand-in drop's first: the seed); the two others start their drops through stand-ins with their
   own deadlines, so they are seeded from bid 1 too.
3. **Staging:** the next redeploy's `make invariants` (B12c's row) runs B12d's checks on staging's rows too; nothing
   new to do. The dev database (176 drops with bids, 33 started by the engine, 15 with resumes) is
   clean with them.

## 7. Board changes for the merge (for /pm's board commit)

The project-lead's close (`close B12d`) as board text: no board file edited in this branch (B16g runs alongside and
gets its own board edits). Replace `<merge>` with B12d's merge sha. BACKLOG line numbers are for main `81e8842`
(2,408 lines), applied bottom-up; README lines for the same commit. The branch adds one file the board reads:
`docs/tasks/B12i/spec.md` (§7.3).

```
BACKLOG: +4 rows (§1 B12d; §3 B12d make gate, B12d's check_all perf tests; §4 B12i the start-row invariant),
  3 moved (### B12d's placement, index and old-gate-refund rows → new ### B12i), 3 amended in place (§1 B12c's
  "NIT 1 (§4 B12d)", §3 B18a's "with B12d", §4 tools/selection.py's "(B12d)"), 0 ticked, 3 removed (the first
  bid, the recompute, NIT 1's single read: done by B12d), §1 row: yes, §3: make gate (EXTRA= the 7 fixture
  files), test_bid_perf / test_engine_close_latency / the two _due_now tests in the quiet slot's make perf
NEW TASKS: B12i — `bid_hash_chain`'s placement in full, and a started drop's start row — B12d's part B could not
  stay under B12d's ID: the board counts task/B12d done once it is merged, so part B would never show as ready.
```

### 7.1 B12d's spec: Status line

`docs/tasks/B12d/spec.md` lines 3–4 (the `**Status:**` line). Replace the last sentence, `Not started.`, so it reads:
```
**Status:** split from B12c at its plan gate (3 Dec 2026, the project-lead's split, the owner's standing approval
of 27 Nov 2026; B12c's plan §0). Done in part: merged into main `<merge>` (3 Dec 2026), part A: criteria 1, 3, 4
and 5 (part A's reach). The first bid is checked against its ENGINE `drop.started` row (D1; outside dev and test a
drop with bids must have one); each `deadline_after` is recomputed and must equal the stored value (D2, D3);
`deadline_not_last_bid` compares with the recomputed tail; the clock audit rows are read once (B12c concurrency
NIT 1). No contract, migration, golden or perf-path change. Moved to B12i: criterion 2 (the placement's order
checks, the optional warning kind), the optional index check, the optional count and sum of the old gate's
refunds, and the start-row invariant.
```

### 7.2 BACKLOG edits, bottom-up, main `81e8842`

**E1. Replace lines 2017–2046** (the `### B12d` heading through its last row; blank line 2047 stays) with:
```
### B12i (B12d's part B, and its report §6 item 1)

- [ ] `bid_hash_chain`'s placement, the rest (`app/modules/invariants/service.py`). Flag each disagreement
  between a resume's `lastSeq` and its time on its own: bid k's `accepted_at` ≤ its following pause's `pausedAt`,
  and the resume's time ≤ bid k + 1's `accepted_at`, with order checks before the first bid (the start row as bid
  0, B12d) and after the last. That also catches a bid forged to another time that still meets its bound
  (harmless to the outcome). Optionally, a warning kind for a pair whose `resumedAt` differs from `pausedAt +
  pausedMs` (D2: today it extends nothing and goes unseen unless a bid needed that resume) — B21i plan §1.3, §1.4,
  report §6; B12d criterion 2, left at its plan — B12i (criterion 1)
- [ ] A started drop has its ENGINE `drop.started` row: an invariant like `cancel_unaudited` (a drop with
  `started_at` has exactly one, and its `startedAt` = `drops.started_at`). B12d's review fix (`fc56ba8`, MINOR 1,
  NIT 3) already flags three cases outside dev and test (`_STAND_IN_ENVS`): a drop with bids and no start row, a
  second start row, and a start row off `drops.started_at`. The invariant would also cover drops without bids,
  and would remove D1's dev/test fallback (bid 1's stored `deadline_after` trusted). It needs the stand-in start
  (`tests/_bidders.start_drop`; `git grep`: 87 test files import it or call a `start_drop(`), `tools/seed.py`,
  `tools/seed_drop.py` and the tests that move drops to LIVE with `move_status` to write the row. So its gate is
  wide (nearly every slow test), and the shared dev database's ~143 drops with bids but no start row (B12d report
  §2: 176 with bids, 33 started by the engine) need a decision: re-seed, or keep the fallback for older drops.
  Detection only — B12d plan D1, concurrency-clock MINOR 1, report §6 item 1 — B12i (criterion 2; its own part
  if B12i runs L)
- [ ] Optional: an invariant (or start-up check) that `registrations_user_drop_idx` exists and is valid and ready
  at head (`pg_index.indisvalid`, `indisready`). 0021 only moves the version once the index is valid, but a later
  failed `REINDEX CONCURRENTLY` or a hand repair can leave an INVALID index that Postgres never reads, so
  `GET /me` and `GET /me/drops` silently fall back to the scans 0021 removed — B22e concurrency-clock review
  (left, report §4) — B12i, optional
- [ ] Optional: the old gate's refunds checked against its ENGINE `drop.postponed` audit row's `refunds` and
  `refundedSantim` (count and sum), on top of B12c's transaction window in `refund_without_cancel`. Left again by
  B12d (its D6): nothing has written these rows since B25a, B12c's window already bounds them, and the data shape
  is `tests/_drops.legacy_gate_postpone`'s audit row — B12c ledger-money FYI, report §4 — B12i, optional (same
  module; puts ledger-money on the panel if taken)
```

**E2. Line 1854:** replace `` until then a task that changes the invariants (B12d) adds them with `` with
`` until then a task that changes the invariants (B12d did, B12i next) adds them with ``.

**E3. After line 1672** (the end of B12c's perf row), insert:
```
- [ ] **B12d** (merged `<merge>`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 with `EXTRA=` (report
  §3): 27 slow files, 570 tests; no perf path, no migration. The selection still misses the 7 fixture files (§4
  `tools/selection.py`): `make gate DIFF=<merge>^1..<merge> EXTRA="tests/integration/test_b15_clock_step.py
  tests/concurrency/test_bid_wallet_wait.py tests/concurrency/test_bid_ceiling.py tests/integration/test_payment_webhook.py
  tests/integration/test_b09g_no_returns.py tests/integration/test_admin_claims_api.py tests/integration/test_claim_jobs.py"`,
  or extend the quiet slot to `make gate DIFF=c6e974d..<main's head>` with the same `EXTRA` (one run closes B12c's
  row too). Ran instead: B12d's §1 row. `test_bid_soak.py` (503s under load, before its `check_all`) and
  `test_join_live_races.py`'s two pre-existing failures are as in B12c's row. AC power, `make dev` stopped, alone —
  B12d report §3, §6 item 2 — before the demo
- [ ] **B12d** (merged `<merge>`): the perf-marked tests that run `check_all` have not run against B12d's checks:
  `tests/concurrency/test_bid_perf.py`, `tests/concurrency/test_engine_close_latency.py` and the two `_due_now`
  tests in `tests/concurrency/test_bid_wallet_wait.py` (B12c's row above). `make perf AB=main` is not required (no
  perf path). Expected clean: their drops start through stand-ins, so bid 1 seeds the chain (D1). The quiet slot's
  `make perf AB=788b43c` on main after `<merge>` runs every perf test; all green closes this row — B12d report §6
  item 2 — before the demo
```

**E4. Line 1106:** replace `the two invariants with B12d (same module)` with `the two invariants with B12i (same module)`.

**E5. After line 591** (the end of B12c's §1 row, before `## 2.`), insert:
```
- [ ] **B12d** — review on `c4cf77e`, read-only (no test runs: B16g's batch, battery): concurrency-clock 0 BLOCKER,
  0 MAJOR, 1 MINOR, 6 NIT. ledger-money, contract-keeper and security-privacy were not on the panel (no money check
  taken, D6; no contract; violations carry ids only). Fix `fc56ba8`, not re-read:
  MINOR 1 (D1's fallback failed open; now, outside dev and test (`deployment.env` / `_STAND_IN_ENVS`), a drop with
  bids and no ENGINE `drop.started` row is flagged instead of seeded from bid 1);
  NIT 1 (the paused total is the largest placed one, whatever the order); NIT 2 (plan §6's old rows);
  NIT 3 (a second start row, or one whose `startedAt` isn't `drops.started_at`, flags the drop);
  NIT 4 (`TypeError` / `OverflowError` caught); NIT 5 (`Resume.paused_total_ms` required);
  NIT 6 (`_deadlines` uses the tail's `accepted_at`).
  Runs: `make check` 4,957 passed, 1 failed on `20f17a9` (B13a's scan read a `deadline=` keyword; renamed in
  `c4cf77e`). Slow by file on `c4cf77e`: 27 files, 25 green (556 passed); `test_join_live_races` 11 passed,
  2 failed (pre-existing since B20c: §4 No task yet); `test_bid_soak` 1 failed (503s under load 8.6 on battery,
  before its `check_all`; §3). On `fc56ba8`: fast 90 passed, `make invariants` on the dev database OK,
  the 12 slow files the fixes reach green (266 passed), `make check` 4,962 passed, 1 skipped (report §3).
  Merged `<merge>`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open. Left: nothing from the review;
  the start-row invariant (report §6 item 1) goes to §4 B12i
```

**E6. Line 589:** replace `Left: concurrency NIT 1 (§4 B12d), NIT 6` with
``Left: concurrency NIT 1 (done in B12d, `<merge>`), NIT 6``.

### 7.3 New spec: written in this branch

`docs/tasks/B12i/spec.md` (the lead's text: criterion 1 the placement's order checks, criterion 2 the start-row
invariant, criterion 3 `make invariants` green; S–M for criterion 1 alone, split there if L). Not approved yet; its
`<merge>` placeholder is B12d's merge sha.

### 7.4 README: replace lines 22–74 (`## Next up` through the "Waiting on others" bullet; `## Parked` untouched)

```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 3 Dec 2026, main `<merge>` (contract 0.13.36, migration head 0024; 0025 kept for B12e). M1 built: the owner's
AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c merged; V14 / F11 builds on it. M3: B23f (the
photo). B12c and B12d part A merged (invariants); the rest is B12e–B12h and [B12i](B12i/spec.md). Staging: live on
Render since 1 Dec (B28); B25a, B30, B31, 0024, B26c, B12c and B12d wait for one redeploy. Before paid production:
B20e (top-ups), P5, KYC.

- **In flight:** [B16g](B16g/spec.md) — the 30-second refresh retry, in its own session (patch 0.13.37, no perf path).
- **Next:** [B12i](B12i/spec.md) criterion 1 — the placement's order checks, B12d's part B (S–M, ~1–1.5 h +
  `make gate`). The only ready task that waits on no answer. Invariants only, no file shared with B16g.
- **Then:** [B21j](B21j/spec.md) — the leave's in-progress rule, after D1 and the quiet slot's perf (0.13.38 after
  B16g); [B30a](B30a/spec.md) — the socket drops on staging, after the redeploy and drop-frontend's socket log;
  [B12h](B12h/spec.md) — 503s in the contract, after B21j's bump. If those asks clear first, they go before B12i.
- **Alongside, own session:** none (B12i already runs beside B16g; never two slow runs at once).
- **Not to pick yet:** [B23f](B23f/spec.md) — after the media answer. [B12e](B12e/spec.md) — needs your go for every
  perf test (0025); [B12f](B12f/spec.md) after it (the S4 run, the ETB 2,000 ceiling); [B12g](B12g/spec.md) — the
  timeout value, perf if it lands in `api.py`; [B16f](B16f/spec.md) — until something reads delivery state.
- **Your asks:** B16g's merge on your yes when its report lands → F63. Push main and redeploy staging for B29, B25a,
  B30, B31, B25d, B26c, B12c and B12d, between drops (none starting within 30 min): 0024's pre-check first →
  `0 | 0 | 0`; the worker first, nothing created until its log shows `engine_leader_acquired` (a failed worker
  deploy: B25a's `funding_checked_at` SQL); the API, then B31's curl check (`s-maxage=5`, `cf-cache-status: DYNAMIC`,
  `age` on a second read); the gateway, `/livez`; the Blueprint sync, the Postman re-import (B26c), a 6–8-phase or
  over-an-hour DRAFT created again, the 6–8-phase query; then the invariants once (B12c, B12d). Sources:
  render-staging.md's B25a, B30, 0024 and B26c notes, B31 report §6. Then one live drop with drop-frontend logging
  its sockets (B30a). B21j's D1. One quiet slot: `make gate DIFF=c6e974d..<main's head>` (EXTRA= the 7 fixture
  files, BACKLOG §3 B12c/B12d), then `make perf AB=788b43c` (B22g…B25d, B12c's two `_due_now` tests, B12d's
  `check_all` perf tests; B21j's leave waits on it). B18a's MINORs 3/4 (the revoke → B12e, the invariants → B12i).
  Test drops: `--start-in 20`, after the redeploy. The call-desk number (`SUPPORT_PHONE` / `SUPPORT_CALLS_FROM`,
  `SUPPORT_CHAT_URL`); where DROP's media lives → B23f; `make sms-test STATUS_AFTER=20 LOCALE=am|om`; B16b's M1;
  wrong-try recount; rule 2, PRD; `endedAt`; join burst; KYC; `.env`. FYI: B12c's D1 (a dispute refund keeps its
  spend counted; whether it should give room back is yours, with the dispute task), `smsReminders`, the free-entry
  SMS line (M6). The gateway stays on the free plan ("B31 only", 3 Dec 2026); Render's edge caching stays off
  (BACKLOG §4).
- **Owed before launch:** §3 — demo: gates B21d…B31, B25d, B26c, B27c, B12c and B12d, perf B20b…B20d, B26b, B22e,
  B16b, B22g, B23c, B23b, B25, B25a, B30, B31, B25d, B12c's two `_due_now` tests and B12d's `check_all` perf tests,
  the timed entries of B25 and B30, full verify, rule 2/11, PRD, B27b's `make dev`; hosted phone demo: B16b's am/om
  sends; staging: the smoke checklist (B28), the B25a…B12d redeploy (0024's pre-check, B31's curl check, the Postman
  re-import, the invariants once), the day-30 Postgres, 0017, 0020–0024 (`MEDIA_HOST` placeholder), break count;
  paid production: B20e, KYC, `PRODUCT_IMAGE_HOSTS` (B29); pilot: B18 A/B, B21a knee (with B30's K), B18a's MINORs
  3/4; launch: B12 (S3, S4 → B12f, S2, K), B16b's M1 share, the gate's old-row code (B25a, with
  `as_migrator_without`'s `STATUS_GUARD` users), the 6–8-phase query (§4).
- **Waiting on others:** drop-frontend: the live client's socket log for one staging drop after the redeploy (each
  replaced socket's rule, close code and time; pong gaps) → B30a; their sync of 0.13.33–0.13.36 (F59, if it hasn't
  started; their 024 → `in-contract`; V14 / F11 builds on 0.13.36); their formal request for evicting a drop's shared
  copies (F64) → §4 No task yet. Older notes: 0.13.18 first, 0.13.19 the bell, 0.13.20 with V5; V5 → B21's deploy. Your
  admin UI design (§2) → V14's plan. AfroMessage's sender-name approval → production SMS. The media host (owner, ops)
  → B23f. drop-frontend's host and its /d/ forward → share links on staging.
```

If B16g merges before B12d, apply its close first, then this 7.4: drop the In flight line and B16g's merge ask, and
change "(0.13.38 after B16g)" if its version changed. Drift this fixes: README's "Your asks" still asks for B16g's
direct yes, which `81e8842` already records; BACKLOG lines 1106 and 1854 name B12d for work that is now B12i's.

## 8. Next

**Next (the lead's pick):** B12i criterion 1, the placement's order checks from B12d's part B (S–M, ~1–1.5 h +
`make gate`; `/task B12i`, its spec in this branch). The only ready task that waits on no answer; no file shared with
B16g. B21j and B30a go first if D1, the quiet slot or the staging redeploy clear before then.
