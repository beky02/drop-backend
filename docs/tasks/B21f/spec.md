# B21f — the drop's time after a resume: one stored time floor, the cancel on it

**Status:** split from B21d's spec (its part B) at B21d's plan (28 Nov 2026), from B21b's concurrency-clock review (a
MAJOR and a NIT outside B21b's diff) and B21b's report §8. The text is B21d part B's, unchanged. Not approved yet.
The owner's standing approval (27 Nov 2026) takes the recommended answers. (B21f, not B21e: B21c's spec proposes B21e
for its own part 2.)
**Depends on:** B21d (the invariant reads the resume's deadline), B20b (the migration head 0018, the perf slot;
assumed).
**Blocks:** nothing.
**Read first:** `app/modules/lifecycle/service.py` (`_pause_floor`, `_pause`, `_resume`, `_cancel`),
`app/modules/bids/service.py` (the drop lock, B15's floor), `app/core/clock.py` (`bid_now`, `resume_deadline`),
`docs/decisions/ADR-002-db-clock.md` (B21b's amendment, "Left"), `docs/tasks/B21b/report.md` (§4, §8),
`docs/tasks/B21d/plan.md` (§1: the invariant's read of a resume, and the gap this task closes),
`tests/integration/test_b15_clock_step.py` Done, merged into main 8dfaf28 (29 Nov 2026).

## Goal
The drop's time never goes back across a resume. Today a bid or a pause takes B15's floor (the last bid, or
`started_at`), which a resume doesn't move: after a clock step back that follows a resume, a bid can be stamped
before the resume and take an earlier phase's reset, and the nightly `bid_hash_chain` (B21d) then misses the
resume's deadline for it and reports a false `error`. The cancel's `ended_at` is the raw clock.

## Scope (M, ~1.5–2 h + gates; a `drops` migration, perf)
- One floor that every bid, pause and resume sets, read by the bid lock and the pause instead of the last bid. A step
  back after a resume then stamps no bid or pause before the resume.
- The cancel takes `bid_now(clock, floor)`: `ended_at` is never before the last bid.
- B21d's invariant compares a resume's time of record (its pause's `pausedAt` + its `pausedMs`) with the bids'
  times: with bids floored at the resume, that read is exact (B21d plan §1.4). Keep it so, or say why not.
- Consider (B21d concurrency-clock review): from now on, write the last bid's `seq` (and a `resumedAt`) into the
  `drop.paused` / `drop.resumed` audit data. The invariant could then place a resume between bids by position, not
  by time, whatever floor D1 picks, and would need no pause/resume pairing. Older rows keep the time read.

Criteria:
1. A step back after a resume: the next bid is no earlier than the resume, and its phase comes from the true live
   time (`test_b15_clock_step.py`). `check_all` then has no `bid_hash_chain` violation.
2. A cancel in a step back: `ended_at` ≥ the last bid's `accepted_at`.
3. A new migration on `drops` (0019, or the next free number), up and down, with its test.
4. `make perf AB=main`: `test_bid_tx_p95_under_5ms_at_200_per_s` and `test_bid_http_p95_reported` within noise.

## Gates
`make gate` and `make perf AB=main` (a migration on a bid-transaction table runs every perf test, B13d; lifecycle and
bids). Reviews: concurrency-clock.

## Open decisions (plan gate)
- D1: where the floor lives: a new `drops` column, or a resume time kept on the row and the floor derived from it.
- D2: fold B12c's "`deadline_at` never decreases" row (the same statements, the same perf run; BACKLOG §4 B12c's
  last row, B26a concurrency-clock NIT 3).
