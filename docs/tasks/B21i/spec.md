# B21i — the bid chain places a resume by position: the last bid's seq in the audit data

**Status:** listed from B21f's plan (D4, the lead's split, 29 Nov 2026) and B21d's concurrency-clock note (BACKLOG §4
B21f row 3); drafted by the project-lead at B21f's close. Not approved yet.
Done: merged into main `d0ecb7e` (29 Nov 2026).
**Depends on:** B21f (the `lastSeq` and `resumedAt` audit data).
**Blocks:** nothing.
**Read first:** `app/modules/invariants/service.py` (`_PAUSES_SQL`, `_pair_resumes`, `_deadline_in_force`,
`_bid_chain`), `app/modules/lifecycle/service.py` (`_pause`, `_resume`: the audit data), `docs/tasks/B21d/report.md`
(§7), `docs/tasks/B21f/plan.md` (§1.3, §1.4), `tests/integration/test_invariants.py`,
`tests/integration/test_b15_clock_step.py`

## Goal
`bid_hash_chain` places each resume between two bids by time (B21d). A bid whose `accepted_at` is forged (and
re-hashed) to a time after a following pause and resume lands after that resume, and the resume's deadline can
excuse it. Since B21f, `drop.paused` and `drop.resumed` carry `lastSeq` (the drop's `last_seq` at the command), and
`drop.resumed` carries `resumedAt`. A resume with `lastSeq = k` lies between bid k and bid k + 1, whatever the
times say.

## Scope (S, ~1 h + gates; `app/modules/invariants` only, no migration, no contract, not a perf path)
- `_PAUSES_SQL` also reads `lastSeq` (both rows) and `resumedAt`.
- A resume with a readable `lastSeq` counts for bid `lastSeq + 1` only. A resume row without one (written before
  B21f) keeps B21d's time read.
- A resume whose `lastSeq` can't be read (missing on one row of the pair, not an integer, negative, past the drop's
  last seq, or different from its pause's) extends nothing. Its drop can then be flagged, never excused, and the
  nightly run goes on (B21d MINOR 2's rule).
- Out of scope: the first bid's deadline (BACKLOG §4 B12c, B21d concurrency-clock NIT 4).

Criteria:
1. A bid forged (and re-hashed) to a time after a following pause and resume, on a drop whose audit rows carry
   `lastSeq`: `bid_hash_chain` flags the drop. The test fails on main.
2. Honest drops raise no violation: a resume in a bid's own millisecond; a pause longer than the time left, then a
   bid; two pauses between the same two bids; a resume before the first bid. B21d's and B21f's tests stay green.
3. A resume row without `lastSeq` keeps B21d's time read, and its existing tests are unchanged.
4. Unit tests on `_pair_resumes` cover a malformed or mismatched `lastSeq`: it excuses nothing and doesn't stop the
   run.
5. `app/modules/invariants/README.md` says how a resume is placed.

## Gates
`make gate`, which reaches the invariants' slow tests (`test_invariants.py`, `test_b15_clock_step.py`). No `make
perf`: not a perf path (B13), and no migration. Review: concurrency-clock.

## Open decisions (plan gate)
- D1: does a resume with `lastSeq` use its position alone, or its position and its time, both of which must hold?
- D2: a pair whose `resumedAt` differs from `pausedAt + pausedMs`: does it extend nothing, or get its own violation
  kind?
