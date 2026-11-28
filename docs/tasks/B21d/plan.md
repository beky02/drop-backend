# B21d plan — `bid_hash_chain` takes the deadline in force across a pause (part A)

**auto-approved** (chain mode, started by /pm). Every plan-gate answer below is the recommended one, taken under
**the owner's standing approval (27 Nov 2026)** and listed in §6. No owner ask: no money, golden file, contract
change, removed protection or long run.

Branch `task/B21d` from main `d1e74db` (contract 0.13.17, migration head 0017), in its own worktree, alongside
**B20b** (users, registrations, migration 0018, the contract; its own worktree). Files here:
`app/modules/invariants/`, `tests/integration/test_b15_clock_step.py`, two new test files (§3), this task's folder
and the new `docs/tasks/B21e/spec.md`. No file shared with B20b (`tests/meta/timed_in_verify.py` turned out not to be
needed: §2, criterion 4).

Scope brief: the project-lead (`scope B21d`, 28 Nov 2026): ready, S, part A only, no doc conflict; split part B into
its own spec (§6 Q1).

## 1. Design

### 1.1 The bug
`_bid_chain` wants each bid's `accepted_at` before the previous bid's `deadline_after`. A resume moves
`drops.deadline_at` (`resume_deadline`: the resume's time + max(time left at the pause, the reset)), so after a pause
longer than the time left, the next bid is after the previous bid's `deadline_after` but before the deadline in
force, and the nightly run reports a false `error`.

### 1.2 The read: each drop's resumes, as (time, deadline)
One more statement in `_bid_chain`, in the same snapshot (REPEATABLE READ, READ ONLY) as the bids:

```sql
SELECT entity_id, action, data->>'pausedAt', data->>'pausedMs', data->>'deadlineAt' FROM audit_log
WHERE entity = 'drop' AND action IN ('drop.paused', 'drop.resumed') ORDER BY entity_id, id
```

- `id` is the audit chain's order: rows are written under `pg_advisory_xact_lock(AUDIT_LOCK_KEY)`, held to commit, so
  per drop a resume's row follows its own pause's row.
- **A resume's time is its time of record**: its pause's `pausedAt` + its `pausedMs`. That is exactly the `at_ms`
  `_resume` decided on (`paused_ms = at_ms − paused_at`, with `paused_at` = the stored `drops.paused_at` = the pause
  row's `pausedAt`). Its deadline is `deadlineAt`.
- Parsed in Python (`datetime.fromisoformat`, `int`), as `_genesis` parses its terms. A resume whose row can't be
  read (no pause before it, a missing or malformed field) extends nothing: the drop can then be flagged, never
  excused. Such a row also breaks `audit_hash_chain`, unless the code wrote it.
- The invariants role reads `audit_log` already (`cancel_unaudited`).

### 1.3 The rule
For bid N after bid P (seq N − 1), the deadline in force is the larger of P's `deadline_after` and the `deadlineAt` of
every resume whose time is in **[P.accepted_at, N.accepted_at]**. N must be strictly before it. Bid 1 is unchanged (no
deadline check, as today).

- **The max is exact for honest rows.** Between two bids only resumes change the deadline, and each resume's deadline
  is ≥ the deadline before it (`resume_deadline`: "never earlier than `deadline_at`"). So the max over the resumes in
  the gap is the last one's deadline.
- **Both ends inclusive, because a tie can't excuse a late bid.**
  - A resume before P counted in N's gap (same ms, or after a step back) adds nothing: P took
    `max(deadline in force, its time + reset)` (`new_deadline`), so P's `deadline_after` ≥ that resume's deadline.
  - A resume after N counted (a pause floored at N's ms, then a resume in the same ms) only matters for a forged N.
  - Excluding either kind instead could raise a false error: a bid in the resume's own millisecond.
- **The lower bound matters.** A resume before P doesn't extend N's deadline: P's `deadline_after` is the deadline in
  force after P. It isn't in the hash, so without the bound a lowered one would hide a late N (§2, criterion 2b).
- **Unchanged:** seq, prev hash, the hash, `deadline_after` never down (against the previous bid's, as today: against
  the resume's deadline it would flag a pause and a 0 ms resume in a bid's own millisecond), `accepted_at` never
  down.

### 1.4 Why the time of record, not the audit row's `at`
The lead's brief proposed the resume row's `at` (hashed, one statement, no pairing).
- `at` is a later clock read: `write_command_audit` is the transaction's last statement.
- Bids are floored at the drop's time. Once B21e floors them at the resume, a bid after a step back can be stamped at
  the resume's time of record and still be before its `at`. The window would miss the resume: a false error again.
- `pausedAt` + `pausedMs` is the value B21e floors on, so the read is exact after B21e and needs no change there.
- The brief's premise for `at` also doesn't hold: it says the pause row carries `pausedAt` only since B21b, but B07
  (`c3bf604`) wrote it (§5).

### 1.5 What older drops' rows carry
- Every `drop.paused` row since B07 (`c3bf604`, where pause and resume began) carries `pausedAt` and `leftMs`.
- Every `drop.resumed` row carries `deadlineAt`, `pausedMs` and `pausedTotalMs`.
- Before B21b, the pause was the raw clock, and the resume was refused (a `resume_deadline` 500) before its pause, so
  `pausedMs` ≥ 0 and the sum is still the resume's own clock.
- No drop needs a fallback read. One pre-B21b case stays a false error, as on main (review NIT 3):
  - a step back between bid P and the pause put the raw pause, and its resume, before P;
  - the window's lower bound then misses the resume, and a bid in [P's `deadline_after`, the resume's deadline) is
    flagged.
  - It needs pre-B21b data and a step back, and is left as it is (no code).

### 1.6 The gap part A leaves (B21e)
After a resume, a clock step back stamps the next bid on B15's floor, the last bid, which can be before the resume. By
time, that bid is then before the resume, the window misses the resume, and the drop is still flagged `error`. This is
rare (ops see `bids.clock_behind`) and needs the step back to land right after a resume. B21e's stored floor closes
it; its spec says to keep this read (criterion 1 there). Part A's tests don't cover it.

## 2. Criteria → tests
All new tests are in `tests/integration/test_b15_clock_step.py`, where the fake clock (`FakeClock`), `_command`
(pause, resume), `_bid` and `_drop_with_bidders` live (the lead's pick; moving the rig would grow the diff). The `pay`
rig ends every test with `violations() == []` unless `expect_violations` is set, and each test asserts it itself.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | bid → pause longer than the time left → resume → bid → no `bid_hash_chain` (fails on main) | `test_a_bid_after_a_pause_longer_than_the_time_left_is_in_time` |
| 2 | a bid past the deadline in force is still a violation (forged, hashes recomputed) | `test_the_resumes_deadline_is_the_one_in_force[1 ms before]` (no violation), `[at it]` (`bid_hash_chain`); `test_a_resume_before_the_previous_bid_extends_nothing` (the window's lower bound, §1.3) |
| 3 | `test_invariants.py` and `test_b15_clock_step.py` still pass | both files run whole (slow, `-o faulthandler_timeout=600`, output to a file) |
| 4 | time moves on the fake clock or by SQL; real clock reads `perf` or listed | every new test runs on `clock.freeze`; `python -m tools.timing_scan` flags none of them (no seconds or ms `timedelta` in a comparison or a `*_in` / `*_ago` / `deadline*` argument), so `tests/meta/timed_in_verify.py` is unchanged (review NIT 5); `tests/meta/test_b13_gate.py` (in `make check`) |

The run for 1 and 2 (`_paused_past_its_time`):
- Freeze at T = start + 60 s (phase 0, reset 5:00) and bid (A): `deadline_after` = T + 5:00.
- Pause at T + 1 s, with 4:59 left. Resume at R = T + 10:00, so the resume's deadline = R + max(4:59, 5:00) = R + 5:00.
- Bid (B) at R + 1 s: after bid 1's `deadline_after`, before the resume's deadline.
- Premise asserts pin each number.

Criterion 2:
- **2a:** bid 2's `accepted_at` is moved to the resume's deadline − 1 ms, then to the deadline, with the chain's
  hashes and `last_bid_hash` recomputed, as `test_detects_bid_accepted_out_of_time_order` does.
- **2b:** a third bid (A) at R + 3 s. Bid 2's `deadline_after` is lowered to R + 2 s: still ≥ bid 1's, so "never down"
  passes, and not in the hash. Bid 3 is then late against it. Counting the resume before bid 2 would excuse bid 3.

## 3. Files
- `app/modules/invariants/service.py`: `_pair_resumes(rows)` (§1.2, pure since the review) and
  `_deadline_in_force(...)` (§1.3); `_bid_chain` takes them (bids read first, review NIT 1); its docstring.
- `app/modules/invariants/README.md`: the `bid_hash_chain` row (the deadline in force, B21d).
- `tests/integration/test_b15_clock_step.py`: the run helper and three tests (§2); the module docstring names B21d.
- `tests/unit/test_b21d_bid_chain.py`: the rule and the pairing, every unreadable row (fast, in `make check`).
- `tests/property/test_b21d_bid_chain_props.py`: random honest histories through `core.clock` (review MINOR 1).
- `docs/tasks/B21d/spec.md`: part B cut to a pointer to B21e; a fact corrected (§5).
- `docs/tasks/B21e/spec.md`: new, part B's text unchanged, criteria 5–8 renumbered 1–4, D1 and D2 (§6 Q1).
- No migration, no contract, no golden, no perf path (`app/modules/invariants` and these tests aren't perf paths), no
  new dependency.

## 4. Gates, testing, review
- **Testing, at the owner's word (27 Nov 2026: no `make gate` / `make perf` / `make verify` for now):**
  - `make check`.
  - `tests/integration/test_invariants.py` and `tests/integration/test_b15_clock_step.py`, whole, with
    `-o faulthandler_timeout=600` and the output to a file.
  - The new tests fail on main: the criterion 1 test run once with `service.py` stashed back to main's (a WIP commit
    reverted, not `git stash`).
- **Owed:** `make gate` (expected "perf: no perf path changed"; its slow selection reaches every test that imports
  `invariants`), recorded under the report's "Board changes for the merge". No `make perf AB=main`, load or chaos run.
- **Slow runs with B20b, one session at a time:** "starting X now", wait for the reply, "X ended" afterwards.
- **Review panel:** concurrency-clock (the deadline rule on the database clock, ADR-002; the resume and pause times;
  the step-back gap). Not ledger-money (no money path), security-privacy (no new output; this role already reads
  `audit_log`) or contract-keeper (no contract).
- **Backlog rows taken:** §4 B21d row 1 (this task). Left: §4 B21d rows 2 and 3 → B21e. B12c's "`deadline_at` never
  decreases" row is B21e's D2. B18a's `usable_free_token` invariant stays the owner's call.

## 5. Risks and doc conflicts
- **Doc conflicts: none.** TDD §5 says only "the hash chain verifies"; the rule lives in the module README and the
  docstring, both updated. `docs/runbooks/db-clock-step.md` stays true.
- **Facts corrected, not conflicts:**
  - The spec said `drop.paused` carried `pausedAt` / `leftMs` "since B21b", and so did the lead's brief. B07 wrote both
    (`git show c3bf604:app/modules/lifecycle/service.py`, `_pause`). The spec is corrected.
  - /pm's message put the new test in `test_invariants.py`. It goes in `test_b15_clock_step.py`, where the fake clock
    is (the lead's pick, §2); `test_invariants.py` is the regression run.
- **Clock:** the step back after a resume (§1.6, B21e).
- **Detection:** only resumes in [P, N] extend N's deadline (§1.3, test 2b).
- **Cost:** one more nightly read of the pause and resume rows (few per drop). `audit_log` has no index on `action`,
  so it's a scan of `audit_log` by `entity`. Low; the nightly run already reads every bid.
- **B13a:** the new tests use `timedelta`s on a frozen fake clock; `tools.timing_scan` will list them, as B21b's are.

## 6. Plan-gate answers (the owner's standing approval, 27 Nov 2026)
- **Q1, part B: split into B21e (recommended) / keep it as B21d part B.**
  - B21e, because one task is one branch and one merge, so `make board` would show B21d done with part B open.
  - Part B also has its own wait (B20b's 0018, the perf slot), its own gates (a `drops` migration, `make perf
    AB=main`) and perf-path files.
  - The board rows move under "Board changes for the merge" (this session doesn't edit BACKLOG or README).
- **Q2, the read: the resume's time of record (recommended, §1.4) / the audit row's `at`.**
- **Q3, the window: [P, N] inclusive with the max (recommended, §1.3) / (P, N].**
- **Q4, the test's home: `test_b15_clock_step.py` (recommended, §2) / a shared clock rig module.**
