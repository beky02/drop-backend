# B21d — the drop's time across a pause: the bid-chain invariant, one stored time floor, the cancel

**Status:** listed from B21b's concurrency-clock review (28 Nov 2026; a MAJOR and a NIT outside B21b's diff) and B21b's
report §8; drafted by the project-lead at B21b's close. Not approved yet. The owner's standing approval (27 Nov 2026)
takes the recommended answers.
**Depends on:** B21b
**Part B waits for:** B20b (the migration head 0018, the perf slot; assumed).
**Blocks:** nothing outright. Part A before the demo's paused drops (a false `error` every night after one).
**Read first:** `app/modules/invariants/service.py` (`_bid_chain`), `app/modules/lifecycle/service.py` (`_pause_floor`,
`_pause`, `_resume`, `_cancel`), `app/core/clock.py` (`bid_now`, `resume_deadline`),
`docs/decisions/ADR-002-db-clock.md` (B21b's amendment, "Left"), `docs/tasks/B21b/report.md` (§4, §8),
`tests/integration/test_invariants.py`, `tests/integration/test_b15_clock_step.py`

## Goal
The nightly invariants and the clock agree about a paused drop. Today `bid_hash_chain` wants each bid before the
previous bid's `deadline_after`, but a resume moves `drops.deadline_at`. A drop paused longer than its time left and
then bid on again is reported as an `error` although every bid was in time.

## Part A — the invariant (S, ~1 h + gates; no migration, contract, golden or perf path)
- `_bid_chain` checks each bid against the deadline in force when it was accepted: the previous bid's
  `deadline_after`, or, if the drop was resumed between the two bids, that resume's deadline. The audit log has the
  times: `drop.resumed` carries `deadlineAt`, `pausedMs`, `pausedTotalMs`; `drop.paused` has carried `pausedAt`,
  `leftMs` since B21b. The plan picks the read and says what older drops' rows carry.
- The other link rules are unchanged: seq, prev hash, `deadline_after` never down, `accepted_at` never down.

Criteria:
1. bid → pause longer than the time left → resume → bid → `check_all`: no `bid_hash_chain` violation (an
   integration test that fails on main).
2. A bid past the deadline in force is still a violation (a forged row, as `test_invariants.py`'s negative cases;
   assumed).
3. `test_invariants.py` and `test_b15_clock_step.py` still pass.
4. The test moves time with the fake clock or SQL. Any real clock read is `perf`-marked or listed in
   `tests/meta/timed_in_verify.py` (B13a).

## Part B — one stored time floor, the cancel on it (M, ~1.5–2 h + gates; a `drops` migration, perf)
- One floor that every bid, pause and resume sets, read by the bid lock and the pause instead of the last bid. A step
  back after a resume then stamps no bid or pause before the resume.
- The cancel takes `bid_now(clock, floor)`: `ended_at` is never before the last bid.

Criteria:
5. A step back after a resume: the next bid is no earlier than the resume, and its phase comes from the true live
   time (`test_b15_clock_step.py`).
6. A cancel in a step back: `ended_at` ≥ the last bid's `accepted_at`.
7. A new migration on `drops` (0019, or the next free number), up and down, with its test.
8. `make perf AB=main`: `test_bid_tx_p95_under_5ms_at_200_per_s` and `test_bid_http_p95_reported` within noise.

## Gates
Part A: `make gate` ("perf: no perf path changed", expected). Part B: `make gate` and `make perf AB=main` (a migration
on a bid-transaction table runs every perf test, B13d; lifecycle and bids). Reviews: concurrency-clock for both parts.

## Open decisions (plan gate)
- D1 (B): where the floor lives: a new `drops` column, or a resume time kept on the row and the floor derived from it.
- D2 (B): fold B12c's "`deadline_at` never decreases" row (the same statements, the same perf run).
