# B21d report — `bid_hash_chain` takes the deadline in force across a pause (part A)

Branch `task/B21d` from main `d1e74db` (contract 0.13.17, migration head 0017), in its own worktree, alongside B20b.
Part A only. Part B (the stored time floor, the cancel on it, migration, perf) is now its own spec, **B21f**
(`docs/tasks/B21f/spec.md`). No migration, contract, golden or perf-path change; no new dependency.

## 1. What changed
- **`app/modules/invariants/service.py`**
  - `_PAUSES_SQL` reads every `drop.paused` / `drop.resumed` audit row in the chain's order (`ORDER BY entity_id,
    id`), after the bids, in the same snapshot. The pure `_pair_resumes(rows)` pairs each resume with its pause.
  - A resume's time is its pause's `pausedAt` + its own `pausedMs`, exactly the time `lifecycle._resume` decided on,
    and its deadline is `deadlineAt`. Every row since B07 carries all three.
  - A resume that can't be read extends nothing (no pause before it; a missing, malformed, naive or out-of-range
    field): its drop can then be flagged, never excused. The parsing never raises (`ValueError`, `OverflowError`), so
    the nightly run goes on.
  - `_deadline_in_force(prev_deadline, prev_accepted, accepted_at, resumes)` is the larger of the previous bid's
    `deadline_after` and the `deadlineAt` of every resume in [previous bid, this bid], both ends inclusive.
  - `_bid_chain` checks `accepted_at < deadline in force` in place of `< previous deadline_after`. Its other link rules
    are unchanged (seq, prev hash, hash, `deadline_after` never down, `accepted_at` never down). Docstring updated.
- **`app/modules/invariants/README.md`**: the `bid_hash_chain` row states the deadline in force.
- **`tests/integration/test_b15_clock_step.py`** (B21d section, on the frozen fake clock)
  - `_paused_past_its_time`: bid at T, pause at T + 1 s (4:59 left), resume at T + 10:00 (deadline R + 5:00), bid at
    R + 1 s. Premise asserts pin each number.
  - The three tests (§2).
- **`tests/unit/test_b21d_bid_chain.py`** (fast, in `make check`): the rule's window and max; `_pair_resumes`' pairing
  and every unreadable-row case, out-of-range ones included.
- **`tests/property/test_b21d_bid_chain_props.py`** (review MINOR 1): random honest histories through `core.clock`.
  - Bids, pauses and resumes, with 0 ms steps, pauses before the first bid and several pauses between two bids.
  - The audit rows are written as `lifecycle` writes them and read back.
  - Each bid's deadline in force is never below the true one, and equals it unless a pause and its resume follow the
    bid in its own millisecond.
- **`tests/integration/test_b23a_winners_api.py::test_winners_are_capped`** (a fold from /pm): a test broken on main
  since `d9f4161` (B21b), found by the owner's `make verify` on `d1e74db` (401 where it wanted 200, every run).
  - It read a LIVE drop's bid log anonymously, which is players-only since B21b. It is a stale test, not a product bug.
  - It now reads a SCHEDULED drop's log, public at any time. That keeps what it checks: a full winners cap never 503s
    the bid log, nor a full log cap the winners.
- **`tests/_db.py`**: `insert_user`'s counter starts at 100, past `tools.seed`'s six users (+251 900 0000NN).
  - `test_invariants.py` run alone failed on main: `test_detects_admin_adjustment_without_a_matching_approval` seeds,
    then takes `insert_user`'s first number, +251900000001, the seed's first user (`users_msisdn_uq`).
  - In a full `make verify` earlier files push the counter past the seed, which is why the owner's run missed it.
  - No test reads `insert_user`'s numbers.
- **Docs**
  - `docs/tasks/B21d/spec.md`: part B cut to a pointer to B21f; corrected: `drop.paused` has carried `pausedAt` /
    `leftMs` since B07, not since B21b.
  - `docs/tasks/B21f/spec.md`: new; part B's text, criteria renumbered 1–4, D1 and D2.
  - The plan, this report.

## 2. Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| 1 | bid → pause longer than the time left → resume → bid → no `bid_hash_chain`; fails on main | `test_a_bid_after_a_pause_longer_than_the_time_left_is_in_time`: passes on the branch; with main's `service.py` (`d1e74db`) swapped in, fails with `assert ['bid_hash_chain'] == []`, plus the rig's teardown error on the same violation (`build/b21d-c1-on-main.log`) |
| 2 | a bid past the deadline in force is still a violation | `test_the_resumes_deadline_is_the_one_in_force[1 ms before it]` → `[]`, `[at it]` → `['bid_hash_chain']`; `test_a_resume_before_the_previous_bid_extends_nothing` → `['bid_hash_chain']`; `test_the_deadline_in_force_is_the_true_one` (property, 100 examples in `make check`, 500 in `make verify`): each bid's deadline in force equals its true deadline, so a bid at or after it is flagged — all pass |
| 3 | `test_invariants.py` and `test_b15_clock_step.py` still pass | the two files with `test_b23a_winners_api.py`: **85 passed** (77 s). `test_invariants.py` alone: 49 passed, after the `insert_user` fix. Before it, alone, 1 failed: a test-isolation bug pre-existing on main (§1, §7) |
| fold | `test_winners_are_capped` green again (broken on main since `d9f4161`) | passes, in the 85 above |
| 4 | time moves on the fake clock or by SQL; real clock reads `perf` or listed | every new integration test runs on `clock.freeze`; the unit and property tests read no clock; `python -m tools.timing_scan` flags none of the new tests (exit 0), `tests/meta/timed_in_verify.py` unchanged, `tests/meta/test_b13_gate.py` in `make check` |

## 3. Runs
- `make check` on `c4f8d9c`: 3,858 passed, 1 skipped, 5 xfailed (76 s). It ran at about 21:18–21:20, inside the
  owner's owed-run block (B21a's `make verify`, from ~21:04), before /pm's hold reached this session. Disclosed to /pm
  and B21a. Nothing else ran during the block.
- After the block (B20b's slot handshake; the owner's `make dev` up again), on `f8e4aaa`, the code as merged:
  - `make check`: **3,862 passed**, 1 skipped, 5 xfailed (108 s). Also green on `795b59d`, before the `_db.py` fix
    (64 s).
  - The three slow files, whole: **85 passed** (77 s; `-o faulthandler_timeout=600`, output to `build/b21d-slow.log`).
  - `test_invariants.py` alone: 49 passed. Before the fix, on this branch, 1 failed and 48 passed. That is main's
    behaviour too: the failure is at `insert_user`, before any invariant code, in a `tests/_db.py` main shares.
  - The criterion 1 test with main's `service.py` swapped in, then restored (`git checkout HEAD --`): 1 failed
    (`assert ['bid_hash_chain'] == []`), 1 error (the rig's teardown on the same violation).
  - Static: `mypy` (strict, every changed Python file, in `make check` and before it), `ruff check` and
    `ruff format --check` (the whole tree), and `python -m tools.timing_scan` (exit 0, nothing unlisted) all clean.
- Merged main (`c6e974d`, board only) into the branch: `395c363`.

## 4. Review
concurrency-clock on `c4f8d9c` (read and grep only after the hold; no tests run): **0 BLOCKER, 0 MAJOR, 2 MINOR, 6
NIT**. It confirmed:
- the audit `id` order is a drop's serial order;
- `pausedAt` + `pausedMs` is the resume's decided time in every version since B07 (it checked `c3bf604`, `703883a`,
  `5e412fd`, `6c745aa`, `25a9b3e`, `f565b4c`);
- the window can't excuse an honest late bid, and the two reads are consistent in `snapshot()`;
- criterion 1's test fails on main, by the code (not run).

Fixed in `eb8be47`:
- **MINOR 1** (no property for the rule): `tests/property/test_b21d_bid_chain_props.py`.
- **MINOR 2** (`OverflowError` from a forged `pausedMs` or `pausedAt` crashed the whole nightly run): caught; two unit
  cases.
- **NIT 1** (the reads' order): bids first, and the docstring says why it's safe even outside the snapshot.
- **NIT 2** (the docstring argued only the lower end): both ends stated.
- **NIT 5** (the plan expected `timed_in_verify.py` entries): corrected.
- **NIT 6** (`asyncio.run` in sync unit tests): the pairing is the pure `_pair_resumes`, tested without a connection.

Left:
- **NIT 3** (pre-B21b data plus a step back between bid P and the pause: still a false error, as on main): plan §1.5,
  no code.
- **NIT 4** (pre-existing: bid 1 has no deadline check at all): a follow-up row (§8).
- The reviewer's note for B21f (the last bid's `seq` in the pause and resume audit rows): added to B21f's spec.

No reviewer re-read the fixes.

## 5. Gates not run, owed
- **`make gate`** (the owner's word, 27 Nov 2026: no `make gate` / `make perf` / `make verify` for now). Expected:
  "perf: no perf path changed"; its slow selection reaches every test that imports `invariants`.
- No `make perf AB=main`: no perf path changed. No load or chaos run.

## 6. Board changes for the merge
For /pm, from the project-lead's read-only close (28 Nov 2026), with B21f in place of the lead's B21e (B21c's spec
proposes B21e for its own part 2). This branch edits neither `docs/tasks/README.md` nor `BACKLOG.md`. It adds
`docs/tasks/B21f/spec.md` (part B's text and the reviewer's `seq`-in-audit note; not approved). `<B21d merge>` is the
merge commit. B20b, in flight on `task/B20b`, brings its own §6. Whichever of the two merges second applies its edits
on top, and the shared `make gate` range ends at that later merge.

**BACKLOG §1, append after the B13g row:**
- [ ] **B21d** — review on `c4f8d9c`: concurrency-clock 0 BLOCKER, 0 MAJOR, 2 MINOR, 6 NIT; ledger-money,
  security-privacy and contract-keeper not run (no money path, no new output, no contract: plan §4). Fix `eb8be47`
  (MINOR 1 and 2, NIT 1, 2, 5 and 6); no reviewer re-read it. Also fixes `test_b23a_winners_api.py::test_winners_are_capped`,
  broken on main since `d9f4161` (B21b's players-only log), found by the owner's `make verify` on `d1e74db`, and
  `insert_user`'s numbers past the seed's (`test_invariants.py` alone failed on main). On `f8e4aaa`: `make check`
  3,862 passed; `test_b15_clock_step.py` + `test_invariants.py` + `test_b23a_winners_api.py` 85 passed; the criterion 1
  test fails on main's `service.py` (`['bid_hash_chain']`); merged `<B21d merge>`; `make gate` owed (§3). No BLOCKER or MAJOR open. Left: NIT 3 (pre-B21b data and a
  step back: plan §1.5, no code), NIT 4 (§4 B12c), the time-placement limit (§4 B21f)

**BACKLOG §1, edits in the B21b row:**
- "(outside it, pre-existing, 1 MAJOR and 1 NIT: §4 B21d)" → "(outside it, pre-existing, 1 MAJOR and 1 NIT: the MAJOR
  done in B21d, `<B21d merge>`; the NIT §4 B21f)"
- "Left: the pre-existing MAJOR and NIT (§4 B21d)" → "Left: the pre-existing NIT (§4 B21f)"

**BACKLOG §2:** nothing (no contract change, no outside wait).

**BACKLOG §3** (main at `c6e974d`: the owed-run block ticked the combined `make gate` row; B21d merges after it, so
it gets a row of its own). Append after the combined row:
- [ ] B21d (merged `<B21d merge>`): `make gate` owed at the owner's word (27 Nov 2026: no `make gate` / `make perf` /
  `make verify` for now). Expected "perf: no perf path changed" (`app/modules/invariants`, tests and docs, no
  migration, none of B13b MAJOR 3's bid-transaction files); not counted (`make gate DRY=1` not run). `make gate
  DIFF=<B21d merge>^1..<B21d merge>`, or inside the next combined range. Ran instead, on `f8e4aaa`: `make check` 3,862
  passed; `test_b15_clock_step.py` + `test_invariants.py` + `test_b23a_winners_api.py` 85 passed; the criterion 1 test
  red on main's `service.py`. `tests/_db.py` changed (`insert_user`'s counter), so the gate's selection is wide: every
  slow test that imports it. An earlier `make check` (3,858 on `c4f8d9c`, ~21:18–21:20) overlapped the owed-run
  block — the block's row already names it — before the next gate that selects `app/modules/invariants`

In the owed-run block's row, "**One real failure**: `test_b23a_winners_api.py::test_winners_are_capped` (§4 No task
yet)" → "**One real failure**: `test_b23a_winners_api.py::test_winners_are_capped` (fixed in B21d, `<B21d merge>`)";
and in the combined row's bold head, "one real failure, `test_winners_are_capped` (§4)" → "one real failure,
`test_winners_are_capped` (fixed in B21d, `<B21d merge>`)".

No perf row: no perf path changed. No load or chaos row.

**BACKLOG §4:**
- `### No task yet`: delete the row "`tests/integration/test_b23a_winners_api.py::test_winners_are_capped` fails on
  `main` since B21b's merge …" (fixed in B21d: a SCHEDULED drop's public log).
- `### B21d`: delete the heading and its three rows. Row 1 is done (this task); rows 2 and 3 move to B21f.
- Add `### B21f` after `### B21c`:
  - [ ] A clock step back after a resume: a bid or a pause takes B15's floor (the last bid, or `started_at`), which a
    resume doesn't move. It can be stamped before the resume and take an earlier phase's reset, and B21d's
    `bid_hash_chain` then misses the resume and flags the drop. Fix: one stored time floor (a `drops` column set by
    every bid, pause and resume), a migration on a bid table (every perf test, B13d) — B21b plan §1.4, report §8,
    ADR-002's B21b amendment ("Left"), B21d plan §1.6 — B21f criterion 1
  - [ ] The cancel's time is the raw clock (`_cancel`'s `now` in `app/modules/lifecycle/service.py`): after a step back
    its `endedAt` can precede the last bid. Take `bid_now(clock, floor)` as the pause does — B21b concurrency-clock NIT
    (pre-existing) — B21f criterion 2
  - [ ] B21d places a resume between two bids by time. A bid whose `accepted_at` is forged (and re-hashed) later than a
    following pause and resume lands after that resume, and the resume's deadline can excuse it. The last bid's `seq`
    in the `drop.paused` / `drop.resumed` audit data (B21f's "Consider") places resumes by position and closes this;
    make it a criterion or say why not — B21d report §7, B21d concurrency-clock note — B21f's plan gate
- `### B12c`, append:
  - [ ] `bid_hash_chain` checks no deadline for a drop's first bid (`_bid_chain`, `app/modules/invariants/service.py`):
    not against `started_at` + the first reset, nor against a resume's deadline before it (B21d's `_deadline_in_force`
    with the start as bid 0 would do it). Pre-existing, detection only — B21d concurrency-clock NIT 4 — with B12c's
    deadline-at-the-last-bid invariant (same file, B12 concurrency L6)
- `### B12c`, in the row "The zero-cost form of the optional `deadline_at` never decreases …": "— or B21d part B (the
  same `_RECORD_BID` / `_MARK_RESUMED` statements and its perf run; its plan gate decides)" → "— or B21f (its D2: the
  same `_RECORD_BID` / `_MARK_RESUMED` statements and its perf run; its plan gate decides)"

**New spec:** `docs/tasks/B21f/spec.md` (committed on this branch; not approved yet). It depends on B21d and B20b.

**README "## Next up", the whole section replaced:**

    ## Next up

    Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
    order, add a line under "Owner's notes" and the agent follows it.

    Updated 28 Nov 2026, main `<B21d merge>` (contract 0.13.17, migration head 0017; B20b takes 0018 and 0.13.18,
    B21f 0019). M1 left: B16b (the sender ID). M2: B21c, B20b, B20c (B26b with V14). M3: B22 → B25; B23b, B23c.

    - **In flight:** [B20b](B20b/spec.md) — implement, own worktree (0018, 0.13.18, perf). [B21d](B21d/report.md)
      merged `<B21d merge>` (the invariant across a pause; gate owed).
    - **Next:** [B21c](B21c/spec.md) part 1 — the bid decision ceiling, `Config.bid`'s mark, the unused `bid_labels`
      (M, ~2 h + gates, perf). Blocks M2 (V5's "Still checking"); after B20b's merge (bid path, contract bump).
    - **Then:** [B21f](B21f/spec.md) — one stored time floor, the cancel on it (0019, perf; after B20b's 0018);
      [B20c](B20c/spec.md) — the safer-play guard, production only; B21c part 2 — 020 (B21e, as its spec proposes).
    - **Alongside, own session:** none — B21c, B21f and B20c all reach the bid path (perf A/B, never two at once),
      and B21c's contract bump follows B20b's 0.13.18.
    - **Your asks:** the owed perf A/Bs (B26a, B20a, B21a, then B21b `AB=bef68ca`), alone, `make dev` stopped; `make gate
      DIFF=12a1bd2..<B21d merge>`; the KYC name copy, (a) or (b) → B12a; `.env`'s `SHARE_URL_TEMPLATE`; B27b's empty `make dev`.
    - **Owed before launch:** §3 — demo: the shared `make gate`, B16's, perf of B16/B16c/B16a/B18a/B19a/B26a/B20a/B21a/B21b,
      a full `make verify`, rule 11; staging: B19a/B23e/B26a deploys, 0017's order; pilot: B18 A/B, B21a's knee, share previews, KYC copy; launch: handles; B12.
    - **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.17 (0.13.15 and 0.13.17 with V5; 0.13.17 told 28 Nov
      2026; request 005 in-contract); V5 → B21's deploy; V14 → B26b, B25; AfroMessage sender ID → B16b; 021 → B22; 022 → B23c.

The README's "Your asks" and "Owed" lines are the lead's, written before the owed-run block ended. Main's
`c6e974d` then settled the owed perf A/Bs and the shared `make gate` range, and added two §4 No task yet findings (the
join-burst guard, the connect cost). /pm reconciles those lines with `c6e974d` when it applies this section.

**The lead's NEXT:** B21c part 1 · M (~2 h + gates, perf) · the owner's order and M2's critical path, after B20b's
merge. **THEN:** B21f (0019, perf), then B20c or B21c part 2 (B21e). **Alongside:** none.

## 7. Decisions, deviations, risks
- **Part B split into B21f** (the owner's standing approval, 27 Nov 2026; plan §6 Q1).
- **The read** is the resume's time of record, not the audit row's `at` (plan §1.4). The lead's brief proposed `at`
  on the premise that the pause row carries `pausedAt` only since B21b. B07 wrote it, so the spec is corrected.
- **The tests' home** is `test_b15_clock_step.py`, where the fake clock is, not `test_invariants.py` as /pm's message
  put it (plan §5).
- **Limits by time placement** (both need B21f or a forge):
  - a step back right after a resume can still raise a false error (plan §1.6, B21f);
  - a bid forged later than a following pause and resume is placed after that resume, and its deadline can excuse
    it. Only a forged `accepted_at` (re-hashed) can do this. B21f's `seq`-in-audit idea would close it.
- **Deviations:**
  - the `make check` that overlapped the owner's block (§3);
  - two test fixes outside the task's files, both broken on main:
    - `test_winners_are_capped`, at /pm's request;
    - `tests/_db.py`'s counter, found by this task's own run of `test_invariants.py` (criterion 3).

    The second widens the owed `make gate`'s selection to every slow test that imports `tests/_db.py`.

## 8. Follow-ups
- **NIT 4** (pre-existing: bid 1 has no deadline check) → BACKLOG §4 B12c, with its deadline invariant in the same file.
- **The time-placement limit** (§7: a forged later `accepted_at` excused by a following resume) → §4 B21f, the
  `seq`-in-audit idea, at its plan gate.
- **A step back right after a resume** (plan §1.6) and **the cancel's raw clock** → §4 B21f (criteria 1 and 2), moved
  from §4 B21d.
- **B12c's "`deadline_at` never decreases"** → B21f's D2.
- **`make gate`** owed at the owner's word → §3, a row of its own (main's combined row was ticked by the owed-run
  block, `c6e974d`). No perf, load or chaos owed.
- **The review fix `eb8be47`**, which no reviewer re-read → §1 row.
- **The `make check` that overlapped the owner's block** (§3, ~21:18–21:20): the block's own row (`c6e974d`) names
  it among the loads and re-ran its timing failures alone.
- **`test_winners_are_capped`**: fixed here; its §4 No task yet row goes.
- **`test_invariants.py` alone** (`insert_user` vs the seed's numbers): fixed here (`tests/_db.py`), no row.
- **The ID:** the split is B21f, not B21e: B21c's spec (line 50) already proposes B21e for its own part 2.
