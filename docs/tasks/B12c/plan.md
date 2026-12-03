# B12c plan — part A: two invariants, a rename and a tightening (the rest split into B12d–B12h)

**auto-approved** (`/task B12c auto`, started by /pm, 3 Dec 2026; the owner: "Start B12c"). The D-answers (§5) are
the recommended ones (the project-lead's scope brief and this plan), taken under **the owner's standing approval
(27 Nov 2026)**. No D-decision needs the owner: no money policy, no removed protection, no golden file, no
contract change, no long run.

Branch `task/B12c` from `main` `a1fb76b` (contract 0.13.36, migration head 0024). **No contract change**, **no
migration** (0025 stays free for B12e), no golden file, no flag, no `ErrorCode`, no WS event. Detection only:
nothing is written; the checks run read-only in `snapshot()` as `drop_readonly`.

**Gates** (the owner's rule for this run: no `make gate` / `make perf` / `make verify`): `make check`, the new and
changed fast tests, and by file the slow tests listed in §6. `make gate` is **owed** (BACKLOG §3). `make perf
AB=main` is **not required**: `app/modules/invariants` is on neither `PERF_PATHS` nor the HTTP stack
(`tools/selection.py`), and there is no migration. `tests/load/test_load.py` changes (D5) but runs only at
`make load` (B12f). Reviews: **ledger-money** (the invariants read money: counters against the ledger, the refund
types, D1, the tightening) and **concurrency-clock, light** (the deadline invariant reuses B21i's resume placement;
B12's concurrency L6 is theirs; it reads no clock).

## 0. The split (B12c is L)

Part A is this task. The rest becomes five specs, written in this branch (`docs/tasks/B12d…B12h/spec.md`), as the
project-lead proposed at B25d's close and scoped here:

| ID | What | From B12c | Size | Owner decisions |
|---|---|---|---|---|
| B12d | `bid_hash_chain`'s deadlines in full (detection) | §4: the first bid's deadline, the placement rest, the recomputed `deadline_after`; optional index-validity invariant | M–L | none |
| B12e | the money triggers (migration 0025) | scope: the `bids` trigger, the optional `deadline_at` trigger; criterion 1; §4: the `/winners` index, the optional upgrade-under-load test | M | the perf run (every perf test, B13d); the optional trigger |
| B12f | cancel and admin lifecycle at launch size | scope: batched cancel, the ETB 2,000 ceiling, `FOR SHARE`; criteria 2–4, 5's S4 half; §4: postpone hold, race tests, failover leg, S4 with 0024; review Q3 | L (split at its scope) | the S4 run; the cancel bound; **the ETB 2,000 ceiling (money policy)** |
| B12g | when the database stops answering | criterion 6: M2 (`command_timeout`), L3 (a COMMIT that never left), `tx()`'s guard, 25006, F10 | L | the timeout value; F10 accept-and-document |
| B12h | 503s in the contract | criterion 6: contract L8; §4: `/result`'s in-flight cap | S–M | none (additive patch) |

The §4 "### B12c" rows each move to one of those (§7 of the report, for /pm's board commit); the SMS budget row
moves to §4 No task yet (an adapter, the owner's call once SMS is paid).

## 1. Criteria → tests

| # | Criterion (part A) | Tests |
|---|---|---|
| A1a | `spend_counter_mismatch` exists and catches its forged states; clean on the seed | `tests/integration/test_invariants.py`: `test_seeded_db_has_zero_violations` (seed), `test_detects_a_spend_counter_off_the_ledger[raised,lowered,deleted]`, `test_detects_a_spend_charged_to_another_addis_day`, `test_detects_a_cancel_refund_that_kept_its_limit_room`, `test_spend_counters_agree_with_the_limits_at_addis_midnight` (the SQL's day and month keys = `core.limits.addis_day_key` / `addis_month_key` on both sides of an Addis midnight and a month end, through `wallet.spend`) |
| A1b | the deadline at the last bid exists and catches its forged states; clean on the seed; doesn't flag a resume after the last bid, a PAUSED drop or a drop without bids | `test_invariants.py`: `test_detects_an_early_close_at_a_stale_deadline` (passes `close_time_wrong`, caught here), `test_detects_a_live_deadline_off_the_last_bid`, `test_a_resume_after_the_last_bid_sets_the_deadline` (real pause + resume: clean; the deadline left at the bid's → flagged), `test_a_resume_after_the_last_bid_that_cant_be_read_is_flagged` (its `resumedAt` edited: flagged, never excused), `test_a_paused_drop_and_a_drop_without_bids_are_clean`; `tests/unit/test_b12c_invariants.py`: `_deadline_now` cases (no resume, after by `lastSeq`, before, disagreeing time, before B21f by time, the same millisecond, two resumes); `tests/property/test_b21d_bid_chain_props.py::test_the_deadline_now_is_the_true_one` (random honest histories: exactly the final `deadline_at`) |
| A1c | `make invariants` green on the seed | `test_seeded_db_has_zero_violations`; `test_b27b_dev_data.py` (`make seed-drop`'s data, `check_all == []`) |
| A2 | the dispute refund's limit room decided in writing (criterion 6's piece) | D1 below and the report; `test_a_dispute_refund_leaves_its_spend_counted` (booked through `wallet.credit(reverses=…)`: clean; the counter lowered as if it gave room back: flagged); `tests/unit/test_b12c_invariants.py::test_the_refunds_that_free_a_spend_are_refund_spends` (the SQL's type list = `wallet.SPEND_REFUNDS`'s refunds) |
| A3 | `moved_drop_gated` renamed, with the kinds list and its tests | `test_invariants.py::test_every_sql_check_is_tested` (the kinds list), `::test_detects_a_moved_drop_that_was_postponed` (renamed); README table; `test_admin_postpone_api.py` docstring |
| A4 | `refund_without_cancel` accepts a POSTPONED drop's `ENTRY_FEE_REFUND` only when the gate's own transaction booked it | `test_invariants.py::test_an_old_gate_postpone_is_clean` (unchanged: still clean), `::test_detects_an_entry_refund_outside_the_old_gates_transaction` (the gate's time 1 s later or NULL, the refunds 1 s after its audit row: flagged; the gate's time 30 s earlier: clean) |
| — | every existing `check_all == []` suite stays green | the slow files of §6, by file |

## 2. What changes

- **`app/modules/invariants/service.py`**
  - `SQL_CHECKS["spend_counter_mismatch"]` (error): S4's query (B12 money review F6), with charges joined by the
    debit's own link (`bids.ledger_entry_id`, `registrations.entry_ledger_entry_id`), charged at the bid's
    `accepted_at` / the registration's `registered_at` (the `now` `spend` used), periods
    `AT TIME ZONE 'Africa/Addis_Ababa'`, and **released only by `ENTRY_FEE_REFUND` / `DROP_CANCEL_REFUND`** (D1).
    One id per `user:period` that disagrees (internal ids only).
  - `_deadline_now(last_deadline, last_accepted, resumes, *, last_seq)` (pure): `_deadline_in_force` for bid
    `last_seq + 1` at the end of time, i.e. the max of the last bid's `deadline_after` and the deadlines of the
    resumes placed after it (B21i: `lastSeq = last_seq` and a time at or after the bid; before B21f by time).
  - `_deadlines(conn)` → kind **`deadline_not_last_bid`** (error): drops with `last_seq > 0` whose `deadline_at`
    isn't `_deadline_now(...)`; a missing last bid is flagged too. Reads the last bid only (D2), so B12d can
    rewrite `_bid_chain` freely.
  - `moved_drop_gated` → **`moved_drop_postponed`** (D3).
  - `refund_without_cancel`'s POSTPONED half: the refund's `created_at` at or after `funding_checked_at` and
    before the gate's ENGINE `drop.postponed` audit row's `at` + 1 ms (D4, as amended by the ledger-money
    review's MINOR 1).
- **`app/modules/invariants/README.md`**: the three rows (the rename records its old name), the tightening.
- **`tests/load/test_load.py`**: S4 counts with `SQL_CHECKS["spend_counter_mismatch"]` (D5).
- **Tests**: as §1. Existing expectations that gain `spend_counter_mismatch` where a forged refund skipped the
  give-back (each says why).
- **Docs**: `docs/tasks/B12d…B12h/spec.md` (§0); the report.

## 3. Backlog rows taken (the lead's brief)

- §4 B12c: the `moved_drop_gated` rename (A3); `refund_without_cancel` NIT 6 (A4).
- B12 report, money row "S4's spend query lets a `DISPUTE_REFUND` give limit room back, `refund_spend` doesn't
  (latent)": D1.
- Not taken: §3's B18a row (ledger-money MINORs 3/4, "with B12c if yes"): only on the owner's yes; left for the
  owner (report §6).

## 4. Locking, clock, flags, timing

- **Locking:** none (read-only, `snapshot()`, REPEATABLE READ READ ONLY). Counters and the ledger move in one
  transaction, so one snapshot sees them agree.
- **Clock:** no clock read. Periods come from stored times; deadlines compare stored ms values (`deadline_at`,
  `deadline_after`, the audit row's ISO `deadlineAt`).
- **Flags:** none (no money path; ADR-009 untouched).
- **Timing:** no B13a marker (no new clock read or deadline in a test); no perf path.

## 5. D-decisions (recommended answers taken, standing approval)

- **D1 — how `spend_counter_mismatch` counts a `DISPUTE_REFUND`: A, mirror `refund_spend`.** Only
  `ENTRY_FEE_REFUND` and `DROP_CANCEL_REFUND` free their spend (`wallet.SPEND_REFUNDS`); a `DISPUTE_REFUND` leaves
  it counted. It matches today's code; no code books a dispute refund. A test pins the SQL's list to
  `SPEND_REFUNDS`, so the task that books disputes (§4 No task yet's two `DISPUTE_REFUND` rows) changes the
  invariant with the code. Whether a dispute should give limit room back is a safer-play rule left to that task
  (FYI for the owner).
- **D2 — the deadline rule's wording** (§7 conflict 1): "for a drop with `last_seq > 0`, `deadline_at` equals the
  deadline in force after bid `last_seq`: the deadline of the last resume placed after that bid, else that bid's
  `deadline_after`". A resume pair B21i says "extends nothing" expects the bid's `deadline_after` (so a real one
  that can't be read is flagged, never excused). A separate function from `_bid_chain`.
- **D3 — names:** `moved_drop_postponed` (was `moved_drop_gated`); `spend_counter_mismatch` (the spec's);
  `deadline_not_last_bid`.
- **D4 — take the tightening**, bounded by the gate's own transaction: from `funding_checked_at` to its ENGINE
  `drop.postponed` audit row (amended after the ledger-money review's MINOR 1; the plan first said a one-minute
  window, which a slow gate could pass). The old gate (B07 `a829632` to B25a `bb95458`) ran only while
  `funding_checked_at` was NULL and set it to its own `now` (the DB clock, ms) before booking its refunds in the
  same transaction (`created_at` = `clock_timestamp()`), then wrote that audit row (`at` = the clock then, ms), as
  `legacy_gate_postpone` copies. Staging's old rows: run `make invariants` there once after the next redeploy (a clock step back inside
  an old gate would show; none is known).
- **D5 — S4 counts with the invariant's SQL**, so the two can't drift.

## 6. Runs (by file)

`make check`; then by file: `test_invariants.py`, `test_invariants_b11.py`, `test_b27b_dev_data.py`, and every
other file that asserts `check_all == []` (24 runnable: `test_join_live.py`, `test_join_tick.py`,
`test_join_api.py`, `test_admin_postpone_api.py`, `test_b23b_bid_receipts.py`, `test_bids_api.py`,
`test_admin_lifecycle_api.py`, `test_engine_lifecycle.py`, `test_cancel_refunds.py`, the `_payments.py` /
`_notify.py` users, and in `tests/concurrency`: wallet, bid soak, failover, join live races, cancel, bid
concurrency, bid vs closer, join concurrency), plus `tests/unit/test_b21d_bid_chain.py` and the property file.
`make gate DRY=1` lists the selection (it only prints). The three perf-marked files (`test_bid_perf.py`,
`test_engine_close_latency.py`, `test_gateway_fanout_load.py`) and the load scenario's checks are read for setups
that would trip the new kinds (a debit without its counters, a deadline moved on a drop with bids) and reported.

## 7. Conflicts between docs (listed, not resolved silently)

1. **The spec's deadline rule vs `drops/repo.py:317`**: "a drop's `deadline_at` equal to the `deadline_after` of
   its bid with `seq = last_seq`" would flag every drop resumed after its last bid (`_MARK_RESUMED` sets
   `deadline_at` to the resume's deadline). D2's wording is used; the README says so.
2. **S4's query vs `refund_spend`** (spec, B12 report money row): any reversal frees the spend in S4's query,
   only the two spend refunds in the code. D1.
3. **`docs/decisions/ADR-020-no-hard-stop.md:142` names `moved_drop_gated`.** An ADR records a decision at its
   time and stays as written; the invariants README records the old name next to the new one.

## 8. Risks

- Tests that build state outside the real paths and expect `check_all == []` (a bid row with an unrelated
  `deadline_at`, a debit without its counters): found by the §6 runs, fixed in the test's setup or its expectation
  with the reason.
- Staging's first nightly run after the redeploy may raise the new kinds on old rows (a Sentry alert): run
  `make invariants` there once after the deploy (report §6, BACKLOG §3).
- Detection only: no money moves, nothing is written.
