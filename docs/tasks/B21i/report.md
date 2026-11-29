# B21i report — the bid chain places a resume by its `lastSeq` and its time

Branch `task/B21i` from main `1f667b9` (contract 0.13.22, migration head `0020`), in its own worktree, run by /pm
alongside B20c part 1. No migration, no contract change, no golden change, no new dependency, not a perf path.
Plan auto-approved under the owner's standing approval (27 Nov 2026), with D1 = both (position and time) and
D2 = a `resumedAt` mismatch extends nothing (plan §1.2, §1.3).

## 1. What changed
- **`app/modules/invariants/service.py`**
  - `_PAUSES_SQL` also reads `data->>'lastSeq'` (both rows) and `data->>'resumedAt'` (the resume).
  - `Resume` is a `NamedTuple(at, deadline, after_seq)`. `at` and `deadline` keep B21d's read (`pausedAt` +
    `pausedMs`, `deadlineAt`). `after_seq` is the resume's `lastSeq`, or `None` for rows from before B21f.
  - `_position` (new) reads the place:
    - `None` when the pair carries none of B21f's keys;
    - `lastSeq` when both rows carry the same non-negative integer and `resumedAt` is the same instant as
      `pausedAt + pausedMs`;
    - otherwise `ValueError`, which `_pair_resumes` catches, so the pair extends nothing. `_pair_resumes` stays
      total.
  - `_deadline_in_force(…, *, seq)`: a resume with a position counts for bid `lastSeq + 1` only, and, as every
    resume, only inside `[prev_accepted, accepted_at]` (D1 = both). `_bid_chain` passes the bid's `seq`.
    Docstrings: B21d's own-millisecond carve-out now applies only to rows from before B21f.
- **`app/modules/invariants/README.md`**: the `bid_hash_chain` row says how a resume is placed (criterion 5).
- **Tests**
  - `tests/unit/test_b21d_bid_chain.py`:
    - B21d's 17 cases keep their verdicts, with the new row and resume shapes (plan §0);
    - 22 new: 4 `_deadline_in_force` tests, and 3 `_pair_resumes` tests with 18 cases (one parametrized over
      16, five of them from review NIT 5).
  - `tests/property/test_b21d_bid_chain_props.py`: histories draw rows in either shape. On B21f's rows each
    resume's position is asserted, and the bound is exact for every bid (no own-millisecond exception). A
    second property, `test_a_forged_later_time_gains_nothing` (review MINOR 3), forges each bid's time later or
    earlier on B21f's rows.
  - `tests/integration/test_b15_clock_step.py::test_a_pause_that_waited_sees_the_bid_it_waited_for` asserts
    the waited pause's `lastSeq` (review MINOR 2).
  - `tests/integration/test_b15_clock_step.py`: a B21i section, with
    `test_a_bid_forged_past_a_following_resume_is_flagged` and `test_honest_pauses_around_bids_raise_nothing`.
  - `tests/meta/timed_in_verify.py`: unchanged. `python -m tools.timing_scan` exits 0, and the new tests need no
    entry.

## 2. Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| 1 | A bid forged (and re-hashed) past a following pause and resume, on rows with `lastSeq`: flagged, and the test fails on main | `test_a_bid_forged_past_a_following_resume_is_flagged` passes on the branch and **fails on main's `service.py`**: `assert [] == ['bid_hash_chain']`, so main excuses the forge (§3). Unit: `test_a_bid_forged_past_a_following_resume_isnt_excused` (by time the bound is the second resume's deadline, by position the first's) |
| 1 (D1) | position alone would excuse; both doesn't | `test_a_placed_resume_counts_only_in_its_window`, `test_a_placed_resume_counts_for_the_next_bid_only` |
| 2 | Honest drops raise nothing: a resume in a bid's own millisecond, a pause longer than the time left then a bid, two pauses between two bids, a resume before the first bid | `test_honest_pauses_around_bids_raise_nothing`, all four in one drop: `lastSeq` [0, 0, 1, 1, 1, 1, 2, 2], bid 2 after bid 1's deadline, `violations() == []`. Property: 500 examples, both row shapes (36 % with `lastSeq`), exact on B21f's rows; the events cover all four shapes (§3). `test_a_placed_resume_in_a_bids_millisecond_is_the_next_bids` |
| 2 | B21d's and B21f's tests stay green | `test_b15_clock_step.py` (their sections now read by position) and `test_invariants.py`: 73 passed |
| 3 | Rows without `lastSeq` keep B21d's time read | B21d's 17 unit cases, the same verdicts; the property on rows from before B21f keeps its own-millisecond exception; `test_an_unreadable_pair_doesnt_stop_the_next` (drop d2) |
| 4 | Malformed or mismatched `lastSeq`: extends nothing, never raises | `test_an_unreadable_position_extends_nothing`, 16 cases: on one row only, `resumedAt` without `lastSeq` and the reverse, fractional, not a number, negative, signed, a space, an underscore, non-ASCII digits, 5,000 digits, differing, D2's 1 ms off, naive and malformed `resumedAt`. `test_an_unreadable_pair_doesnt_stop_the_next`. "Past the drop's last seq": `test_a_placed_resume_counts_for_the_next_bid_only` (plan §0) |
| 5 | README says how a resume is placed | `app/modules/invariants/README.md`, the `bid_hash_chain` row |

## 3. Runs
At the owner's word (27 Nov 2026), no `make gate`, `make perf` or `make verify`. Output went to files, with
`-o faulthandler_timeout=600`.
- **`make check`** on `250d631`: green. Ruff, mypy, 3,973 passed, 1 skipped, 3 xfailed (69.6 s), and
  import-linter 6 kept, 0 broken.
- **Unit and property** (`test_b21d_bid_chain.py`, `test_b21d_bid_chain_props.py`) on `250d631`: 35 passed. The
  property ran 500 examples, with events: rows from before B21f 54 %, with `lastSeq` 36 %, a pause longer than the
  time left 40 %, two or more resumes between two bids 32 %, a resume before the first bid 30 %, a resume in a
  bid's own millisecond 13 %.
- **Red on main:** the two new database tests, run on main's `service.py` (restored afterwards). The forge test
  FAILED (`assert [] == ['bid_hash_chain']`); the honest one PASSED.
- **Slow, on `250d631`:** `test_b15_clock_step.py` + `test_invariants.py`, 73 of 73 collected passed (exit 0).
  The summary line was hidden by a doubled `-q`, since the repo's `addopts` has one; the collection count and the
  73 dots confirm it.
- **Mutants**, each restored after its run:
  - position ignored (`in_gap = True`): 3 unit tests and the property fail, and on `1a2a818` the new property
    too;
  - agreement check removed: 6 unit cases fail.
- **`python -m tools.timing_scan`:** exit 0, no new entries.
- **Machine:** the Mac was on battery at 8 % (discharging) at `make check`, and back on AC (charging) before the
  slow runs. Load fell from 20 to 5 meanwhile, with 19 GiB disk free. None of these is a `perf` test, and the
  B21i tests run on the frozen fake clock.
- **Final, on `1a2a818`** (the review fixes), after B20c's slow run ended:
  - `make check` green: 3,979 passed, 1 skipped, 3 xfailed (73.1 s); import-linter 6 kept, 0 broken;
  - `test_b15_clock_step.py` + `test_invariants.py`: 73 passed (47.0 s);
  - unit and property: 41 passed. The two properties ran 500 examples each. Every event shows up on both row
    shapes, for example "a resume in a bid's own millisecond": 3.4 % with `lastSeq`, 6.9 % before B21f.
- **Owed:** `make gate` (§7). No `make perf`: not a perf path, no migration.

## 4. Review
**concurrency-clock**, read only, on `250d631`: **0 BLOCKER, 0 MAJOR, 3 MINOR, 5 NIT.** Its answers:
- An honest drop since B21f is never flagged while 0020's between-drops rule holds: every event is stamped on
  the stored floor, so `a_k ≤ pausedAt ≤ resumedAt ≤ a_{k+1}` and both `lastSeq`s agree.
- D1 is the intersection of main's rule and position, so the bound is never above main's.
- `_pair_resumes` is total.
- `_bid_chain`'s claim without the snapshot holds.
- The half-pair rule is acceptable.

Not run: ledger-money, security-privacy and contract-keeper (plan §4).

| Finding | What | Done |
|---|---|---|
| MINOR 1 | Older than B21i. `deadline_after` isn't in the bid hash, so the same forger can also raise bids 1–2's `deadline_after` (it never goes down) and the forged time is excused again | Not code here: a follow-up (§6.4, §4 B12c). B21i's placement makes the fix possible (recompute `deadline_after` from the bid's time and the paused total of the last resume before it) |
| MINOR 2 | No test pins that a pause which waited behind a bid writes that bid's `lastSeq`, which now decides verdicts | `1a2a818`: `test_a_pause_that_waited_sees_the_bid_it_waited_for` asserts `lastSeq == 1` |
| MINOR 3 | The property proved the bound exact at the honest time only | `1a2a818`: `test_a_forged_later_time_gains_nothing` (500 examples, B21f's rows): forged later up to 30 min past the last event, the bound is the true one; forged earlier, never higher. It kills the position-ignored mutant |
| NIT 1 | The half-pair rule buys no protection against forgery | No change (the spec's rule); §6.3 |
| NIT 2 | "comes after every bid read" → "at or after" | `1a2a818`, `_bid_chain`'s docstring |
| NIT 3 | The README row's wording | `1a2a818` |
| NIT 4 | The property's floor note; events not split by shape | `1a2a818`: a docstring line, and each event is prefixed with the rows' shape |
| NIT 5 | `int()` accepts `" 1"`, `"+1"`, `"1_0"` and non-ASCII digits | `1a2a818`: `lastSeq` must match `[0-9]+`. Five unit cases (those four, and 5,000 digits, past `int()`'s limit) |

Below NIT, left: no database test of a cancel while paused on B21f's rows (the unit test's "still paused" is the
same path), none of a `resumedAt` in another UTC offset (the same instant is accepted), and no mixed-shape drop
(impossible under the deploy rule). No reviewer re-read `1a2a818`.

## 5. Decisions, deviations, risks
- **D1 = both, D2 = extends nothing** (plan §1.2, §1.3), the lead's recommendations under the standing approval.
- **Criterion 3's "unchanged"** is read as "every B21d case and verdict kept". The unit and property tests'
  row and resume shapes follow the two new columns (plan §0, the lead's scope).
- **"Past the drop's last seq"** needs no join: a resume placed after bid n counts for bid n + 1, which doesn't
  exist (`test_a_placed_resume_counts_for_the_next_bid_only`).
- **The run handshake with B20c.** I asked before my first slow run. B20c had the message but sat at its plan
  gate on an owner question at the time (since answered), so it couldn't answer. /pm gives B21i the first slot,
  so I said "starting", ran, and said "ended" (§3). The final run waited for B20c's own slow run to end.
- **Not done (plan §1.4):** flagging every position/time disagreement on its own, and reading a half-written
  pair by time (it extends nothing, as the spec says). Both are follow-ups (§6), as is review MINOR 1.

## 6. Follow-ups
All four fold into existing rows (the project-lead's close, §7); there are no new tasks.
1. **Each position/time disagreement flagged on its own** (bid k ≤ its following pause, a resume ≤ bid k + 1). It
   would also catch a bid forged to another time that still meets its bound (harmless to the outcome), and needs
   order checks before the first bid and after the last → §4 B12c, with its first-bid row (plan §1.4).
2. **A warning kind for a `resumedAt` mismatch** (D2's trade-off: today it is silent unless a bid needed that
   resume) → optional, the same §4 B12c row (plan §1.3).
3. **A half-written pair** (`lastSeq` on one row only, from a deploy or rollback while a drop is PAUSED) extends
   nothing, so a pause longer than the time left could raise a false `error`. 0020's between-drops rule prevents
   it. If that rule ever bends, read a half pair by time. → a line in §3's B21f staging-deploy row (plan §1.4).
4. **`deadline_after` isn't in the bid hash** (review MINOR 1, older than B21i). A forger who re-hashes a bid's
   time can also raise the `deadline_after` of the bids before it, which never goes down and changes no hash, and
   get the forgery excused again. Fix: recompute each bid's `deadline_after` as `new_deadline(started,
   paused_total_at_bid, in_force, accepted_at, phases)`. The paused total at bid k + 1 is the `pausedTotalMs` of
   the last resume with `lastSeq ≤ k`, which B21i's placement makes readable. → §4 B12c, with its deadline
   invariants.

## 7. Board changes for the merge
For /pm. This is the project-lead's read-only close (29 Nov 2026). This branch edits neither `docs/tasks/README.md`
nor `BACKLOG.md`. `<B21i merge>` is the merge commit.

**Merge message:** `Merge task/B21i: the bid chain places a resume by its lastSeq and its time (a resume written
since B21f counts for bid lastSeq + 1 only, inside its time window; a pair that can't be read or disagrees extends
nothing; older rows keep B21d's time read), no contract change, no migration (make gate owed at the owner's word)`

**BACKLOG §1, append after B21e's row:**
- [ ] **B21i** — review on `250d631`: concurrency-clock 0 BLOCKER, 0 MAJOR, 3 MINOR, 5 NIT.
  - **Not run:** ledger-money, security-privacy and contract-keeper. There is no money path, the check reads times
    and a seq the role already reads, its violations hold ids only, and there is no contract change (plan §4).
  - **Fixes:** `1a2a818` (MINOR 2 and 3, NIT 2–5). MINOR 1 is older than B21i (`deadline_after` isn't hashed)
    and goes to §4 B12c. NIT 1 needs no change. No reviewer re-read the fixes.
  - **Runs:**
    - `make check`: 3,973 passed on `250d631`, 3,979 on `1a2a818`;
    - unit and property: 41 passed on `1a2a818` (two properties, 500 examples each, both row shapes);
    - `test_b15_clock_step.py` + `test_invariants.py`: 73 passed, on `250d631` and on `1a2a818`;
    - criterion 1's database test fails on main's `service.py` (`assert [] == ['bid_hash_chain']`);
    - three mutants killed; `timing_scan` exit 0.
  - Merged `<B21i merge>`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open.
  - **Left:**
    - each position/time disagreement flagged on its own, a `resumedAt` warning kind, and `deadline_after`
      outside the hash (review MINOR 1, older than B21i) (§4 B12c);
    - a half-written pair (§3, B21f's deploy row).

**BACKLOG §1, edits:**
- **B21d row:** "the time-placement limit (§4 B21i)" → "the time-placement limit (done in B21i, `<B21i merge>`)".
- **B21f row:** in its **Left**, "placement by seq (§4 B21i)" → "placement by seq (done in B21i, `<B21i merge>`)".

**BACKLOG §3, append after B21e's gate row:**
- [ ] **B21i** (merged `<B21i merge>`): `make gate` owed at the owner's word (27 Nov 2026).
  - **Selection:** not counted (`make gate DRY=1` not run). Expected small (assumed): `app/modules/invariants` and
    three test files, no migration, no shared test helper. Expected "perf: no perf path changed" (B13).
  - **Gate command:** `make gate DIFF=<B21i merge>^1..<B21i merge>`, or the combined `make gate
    DIFF=c6e974d..<B21i merge>`. The combined range also covers the rows from B21d's to B21e's, since their
    `c6e974d..d6a4d4b` lies inside it.
  - **Ran instead:** see B21i's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B21i report §3 — before the demo
    (assumed, as B21d's).

**BACKLOG §3, edits:**
- **B21d gate row:** after "or inside the combined range `make gate DIFF=c6e974d..d6a4d4b`" add ", or
  `c6e974d..<B21i merge>` with B21i's (the same `app/modules/invariants`)".
- **B21f staging-deploy row ("0020 refuses (55006)…"), add a sub-bullet after "To undo":**
  - A deploy or rollback while a drop is PAUSED also leaves a half-written pair (`lastSeq` on only one of the two
    rows). B21i's `bid_hash_chain` extends nothing for it, so a pause longer than the time left can raise a false
    `error` at 02:00. The between-drops rule prevents it. If that rule ever bends, read a half pair by time, as
    rows from before B21f — B21i plan §1.4, report §6.

**BACKLOG §4:**
- Delete `### B21i` and its row (done here: criteria 1–4).
- `### B12c`, append after the first-bid row ("`bid_hash_chain` checks no deadline for a drop's first bid…"):
  - [ ] `bid_hash_chain`'s placement, the rest (`app/modules/invariants/service.py`). Flag each disagreement
    between a resume's `lastSeq` and its time on its own: bid k's `accepted_at` ≤ its following pause's `pausedAt`,
    and the resume's time ≤ bid k + 1's `accepted_at`. That also catches a bid forged to another time that still
    meets its bound (harmless to the outcome). It needs order checks before the first bid and after the last, so it
    goes with the row above. Optionally, a warning kind for a pair whose `resumedAt` differs from `pausedAt +
    pausedMs` (D2: today it extends nothing and goes unseen unless a bid needed that resume) — B21i plan §1.3, §1.4,
    report §6 — with B12c's deadline invariants.
  - [ ] `bid_hash_chain` trusts each bid's `deadline_after`, which isn't in the hash. A forger who re-hashes a
    bid's time can also raise the `deadline_after` of the bids before it (it never goes down, no hash changes) and
    get the forgery excused. Recompute it as `new_deadline(started, paused_total_at_bid, in_force, accepted_at,
    phases)`: the paused total at bid k + 1 is the `pausedTotalMs` of the last resume with `lastSeq ≤ k`, which
    B21i's placement makes readable — B21i concurrency-clock MINOR 1 (older than B21i), report §6.4 — with B12c's
    deadline invariants.

**B21i spec:** after the merge, add "Done: merged into main `<B21i merge>` (29 Nov 2026)." on its own line under
Status, as for B21f (`1ce8095`).

**README "## Next up", replace with:**

    ## Next up

    Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
    order, add a line under "Owner's notes" and the agent follows it.

    Updated 29 Nov 2026, main `<B21i merge>` (contract 0.13.22, migration head 0020; B20c takes 0.13.23, next 0021).
    M1 left: B16b (the sender ID). M2: B20c (B26b with V14). M3: B22b, B25 (V14); B23b, B23c.

    - **In flight:** [B20c](B20c/spec.md) part 1 — implementing (D1–D3 the owner's, 29 Nov 2026; contract 0.13.23
      in, `b40dac9`).
    - **Next:** B20d (proposed) — the production guard (perf; B20c's limits and flags files, so after it; before
      any production deploy with paid flags on, B20c D3).
    - **Then:** [B22b](B22b/spec.md) — Me, My drops, request 021 (L: split at its scope; perf); [B21h](B21h/spec.md)
      after D1.
    - **Alongside, own session:** none. B21h, B22b and B23b change the contract (B20c holds 0.13.23), and B16b
      waits on the sender ID.
    - **Your asks:** one quiet slot: `make gate DIFF=c6e974d..<B21i merge>`, then `make perf AB=788b43c` (B21h's
      leave waits on it); B21h's D1; rule 2, PRD wording; `endedAt`; join burst; KYC; `.env`.
    - **Owed before launch:** §3 — demo: the gates B21d…B21i, perf B20b+B21g+B21c+B21f, the full verify, rule 2/11
      and PRD wording, B27/B27b's `make dev`; staging: deploys, 0017, 0020; pilot: B18's A/B, B21a's knee, KYC;
      launch: B12.
    - **Waiting on others:** (keep the current line unchanged)

**The lead's NEXT:** finish B20c part 1, which is open work and comes first. Then B20d, whose spec B20c's close
drafts, then B22b. Nothing runs alongside.

**Drift the lead saw (for /pm, not this task):** BACKLOG §3 has ten ticked rows from the 28 Nov 2026 owed-run
block (lines 445, 480, 567, 582, 592, 733, 740, 746, 751, 757), all of their tasks merged. The nine "Ran 28 Nov 2026
…" rows can go; keep 445, which B21d's open §3 row cites. Check each one for an open part first.
