# B21i plan — the bid chain places a resume by position (`lastSeq`) and time

**auto-approved.** The owner's standing approval (27 Nov 2026, "Yeah lets accept there recommendations") takes the
recommended answers below (D1, D2). Run by /pm in parallel with B20c part 1 (its own worktree). Branch `task/B21i`
from `main` at `1f667b9` (contract 0.13.22, migration head `0020_drop_time_floor`).

## 0. Fixes to the spec (wording, not doc conflicts)

- **Criterion 3, "its existing tests are unchanged".** True of the database tests (`test_b15_clock_step.py`, B21d's
  and B21f's sections). The unit and property tests build `_PAUSES_SQL` rows by hand as 5-tuples and compare
  2-tuple resumes (`tests/unit/test_b21d_bid_chain.py`, `tests/property/test_b21d_bid_chain_props.py`). The two
  new columns and the resume's position change those shapes. The change is mechanical: the row builders put
  `None` in the new columns (a row from before B21f), the expected resumes get a `None` position, and
  `_deadline_in_force` gets the bid's seq. Every case and every verdict stays (the lead's scope).
- **"Past the drop's last seq".** `_pair_resumes` never sees the drop's `last_seq`, and needs no join to `drops`. A
  resume placed after bid n counts for bid n + 1, which doesn't exist, so it extends nothing by construction. A
  `_deadline_in_force` unit test shows it (the resume counts for bid `lastSeq + 1` and no other).

## 1. Design (`app/modules/invariants/service.py` only)

### 1.1 The read
`_PAUSES_SQL` also reads `data->>'lastSeq'` (both rows) and `data->>'resumedAt'` (the resume). A resume becomes
`Resume(at, deadline, after_seq)`, a `NamedTuple`. `at` and `deadline` keep B21d's read: `at` is its pause's
`pausedAt` plus its `pausedMs`, and `deadline` is its `deadlineAt`. `after_seq` is new:
- **none of B21f's keys on the pair** (no `lastSeq` on either row, no `resumedAt`): `None`. This is a row from
  before B21f, so B21d's time read applies, unchanged (criterion 3).
- **all three readable and agreeing**: `lastSeq`. That means both `lastSeq` values are integers, ≥ 0 and equal
  (no bid while paused), and `resumedAt` is the same instant as `pausedAt + pausedMs` (D2).
- **anything else** (one missing, not an integer, negative, the pause's and the resume's differ, `resumedAt`
  missing, malformed, naive or different): the pair is skipped. It extends nothing, its drop can be flagged but
  never excused, and the run goes on (B21d MINOR 2's rule, criterion 4). `_pair_resumes` stays total: it never
  raises.

### 1.2 The deadline in force (D1 = both)
`_deadline_in_force(prev_deadline, prev_accepted, accepted_at, resumes, *, seq)`. A resume raises bid `seq`'s
bound when both of these hold:
- **time** (B21d, every resume): it lies in `[prev_accepted, accepted_at]`;
- **position** (B21i, a resume with `after_seq`): `after_seq == seq - 1`.

So a resume with a position counts for bid `lastSeq + 1` only, and only if its time also lies between that bid and
the one before. A resume without a position keeps B21d's time window alone. `_bid_chain` passes the bid's `seq`.
The docstring's own-millisecond carve-out (a resume after this bid, in its millisecond, raises its bound) now
holds only for rows from before B21f.

Why both, and not position alone (the lead's reasons):
1. It is the intersection of main's rule and the position rule. It never excuses a bid that either one flags.
   It raises no false error on honest data: since B21f's floor, every honest resume lies between its two bids by
   time (B21f plan §1.3). The property test proves it (criterion 2).
2. Position alone can excuse what main catches. Take bid k, a pause and resume R1, then a second pause, longer
   than the time left, resumed at R2, then bid k + 1. Both resumes carry `lastSeq = k`. Forge bid k + 1 to a time
   between R1's deadline and R2. Main's window counts R1 only, and flags the bid. Position alone would count R2's
   later deadline, and excuse it.
3. It is the smallest change. The window and its tests stay, and a resume with a position adds one condition.

### 1.3 D2 = a `resumedAt` mismatch extends nothing (no new violation kind)
- It is the spec's rule for a resume that can't be read (B21d MINOR 2). Under D1 the time is one of the two
  readings, so a resume whose two time records disagree has no time to be placed by.
- Two things can produce the mismatch. One is a forged audit row, which `audit_hash_chain` catches unless the
  whole chain is re-hashed. The other is a writer bug, and B21f's `test_every_event_sets_the_drops_time_floor`
  already asserts `pausedAt + pausedMs = resumedAt`.
- A new kind would mean a README row, an alert and more tests, for a state honest code never writes. The trade-off
  is that the mismatch goes unseen unless a bid needed that resume's deadline. It is noted as a possible warning
  kind in the report's follow-ups.

### 1.4 Not in this task
- **Flagging every disagreement between position and time on its own.** That would also catch a bid forged to
  another time that still meets its bound (harmless to the outcome). It needs order checks before the first bid
  and after the last, which is B12c's first-bid area (the lead's scope). It is listed as a follow-up to fold
  into B12c.
- **The first bid's deadline** (BACKLOG §4 B12c, B21d concurrency-clock NIT 4): out of scope, per the spec.
- **A half-written pair** (`lastSeq` on one row only) extends nothing, as the spec says. Honest code writes one
  only if the code is deployed or rolled back while a drop is paused, which breaks 0020's between-drops rule. A
  drop paused longer than its time left could then raise a false `error`. The alternative is to read a half pair
  by time, as rows from before B21f. It is noted, not taken (the lead's risk).

## 2. Acceptance criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| 1 | A bid forged (and re-hashed) to a time after a following pause and resume, on a drop whose rows carry `lastSeq`: `bid_hash_chain` flags it, and the test fails on main | `tests/integration/test_b15_clock_step.py::test_a_bid_forged_past_a_following_resume_is_flagged` (new; shown failing on main). Unit: `tests/unit/test_b21d_bid_chain.py::test_a_placed_resume_counts_for_the_next_bid_only`, `::test_a_placed_resume_counts_only_in_its_window` (new) |
| 2 | Honest drops raise nothing: a resume in a bid's own millisecond, a pause longer than the time left then a bid, two pauses between the same two bids, a resume before the first bid; B21d's and B21f's tests stay green | `test_b15_clock_step.py::test_honest_pauses_around_bids_raise_nothing` (new, all four in one drop); `tests/property/test_b21d_bid_chain_props.py::test_the_deadline_in_force_is_the_true_one`, with rows drawn in both shapes, exact for every bid on B21f's rows; B21d's and B21f's sections of `test_b15_clock_step.py` (now read by position) |
| 3 | A resume row without `lastSeq` keeps B21d's time read; its tests unchanged | B21d's unit cases in `test_b21d_bid_chain.py` (§0's shape change only); the property with rows from before B21f (B21d's assertions, its own-millisecond exception included) |
| 4 | Unit tests on `_pair_resumes`: a malformed or mismatched `lastSeq` excuses nothing and doesn't stop the run | `test_b21d_bid_chain.py::test_an_unreadable_position_extends_nothing` (parametrized), `::test_an_unreadable_pair_doesnt_stop_the_next`, `::test_a_pair_with_b21f_data_is_placed` (new) |
| 5 | `app/modules/invariants/README.md` says how a resume is placed | the `bid_hash_chain` row |

## 3. Files
- `app/modules/invariants/service.py`: `_PAUSES_SQL`, `Resume`, `_pair_resumes` (plus a small `_position`
  helper), `_deadline_in_force`, one argument in `_bid_chain`, docstrings.
- `app/modules/invariants/README.md`: the `bid_hash_chain` row.
- `tests/unit/test_b21d_bid_chain.py`, `tests/property/test_b21d_bid_chain_props.py`,
  `tests/integration/test_b15_clock_step.py`. `tests/meta/timed_in_verify.py` only if `tools.timing_scan` asks
  (shared with B20c: whoever merges second rebases it).
- No migration, no contract change (no contract names audit data keys: B21f plan §1.4), no golden file, no new
  dependency, not a perf path (B13).
- B20c's files (`app/modules/limits/`, `registrations/`, `bids/`, `contracts/`) are not touched.

## 4. Backlog, gates, review
- **Taken:** BACKLOG §4 "B21i" (B21d report §7, B21f plan D4), which is this task.
- **Left:** §4 B12c (the first bid's deadline), §4 the stuck-claim invariant (B23d), B21d NIT 3 (old data), and
  §3 B21d's owed `make gate` (one later range run can cover both).
- **Gates now (the owner's word, 27 Nov 2026):** `make check`, then the changed and reached test files with
  `-o faulthandler_timeout=600`, output to a file:
  - `tests/unit/test_b21d_bid_chain.py`, `tests/property/test_b21d_bid_chain_props.py`;
  - `tests/integration/test_b15_clock_step.py`, `tests/integration/test_invariants.py`.

  Plus `python -m tools.timing_scan`. Slow runs follow the handshake with B20c ("starting X now", its reply,
  "X ended").
- **Owed:** `make gate`, in the report's "Board changes for the merge". No `make perf` (not a perf path, no
  migration).
- **Review:** concurrency-clock (the deadline in force, placement against the chain, B21f's floor reasoning). Not
  ledger-money (no money path), security-privacy (it reads times and a seq the role already reads; violations hold
  ids only) or contract-keeper (no contract change).

## 5. Risks
- **Detection only.** A bug here means a missed or false 02:00 alert, never a money or state move. `_pair_resumes`
  must never raise (B21d MINOR 2), and criterion 4's tests pin that.
- **Honest drops never flagged** rests on the property with B21f's rows, not only on the four examples.
- **Parallel run.** The only shared file is `tests/meta/timed_in_verify.py`, and only if the scan asks. B20c may
  touch `test_b15_clock_step.py` (bids). Any clash is a test-file merge, which B20c is told about.

## 6. Doc conflicts
None. B21f plan §1.3 ("the window places every resume exactly, no change to `modules/invariants`") is about honest
data, while B21i is about a forged `accepted_at`, so the two agree (the lead's scope).
