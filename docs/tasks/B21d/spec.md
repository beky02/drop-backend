# B21d — the drop's time across a pause: the bid-chain invariant

**Status:** listed from B21b's concurrency-clock review (28 Nov 2026; a MAJOR and a NIT outside B21b's diff) and B21b's
report §8; drafted by the project-lead at B21b's close. Approved at the plan gate (28 Nov 2026) under the owner's
standing approval (27 Nov 2026): part A here, part B split into B21f.
**Depends on:** B21b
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
  times: `drop.resumed` carries `deadlineAt`, `pausedMs`, `pausedTotalMs`; `drop.paused` carries `pausedAt`,
  `leftMs` (both since B07, c3bf604; the pause floored at the last bid since B21b: corrected at the plan, which
  read "since B21b"). The plan picks the read and says what older drops' rows carry.
- The other link rules are unchanged: seq, prev hash, `deadline_after` never down, `accepted_at` never down.

Criteria:
1. bid → pause longer than the time left → resume → bid → `check_all`: no `bid_hash_chain` violation (an
   integration test that fails on main).
2. A bid past the deadline in force is still a violation (a forged row, as `test_invariants.py`'s negative cases;
   assumed).
3. `test_invariants.py` and `test_b15_clock_step.py` still pass.
4. The test moves time with the fake clock or SQL. Any real clock read is `perf`-marked or listed in
   `tests/meta/timed_in_verify.py` (B13a).

## Part B — split into B21f (28 Nov 2026, at this task's plan)
The stored time floor and the cancel on it (criteria 5–8, D1, D2) are `docs/tasks/B21f/spec.md`: their own wait
(B20b's 0018, the perf slot), their own gates (a `drops` migration, `make perf AB=main`) and perf-path files. One
task, one branch, one merge: `make board` would show B21d done while part B was open.

## Gates
Part A: `make gate` ("perf: no perf path changed", expected). Reviews: concurrency-clock.

## Open decisions (plan gate)
None for part A. D1 and D2 went to B21f with part B.
