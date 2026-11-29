# B21f report — one stored time floor for bids, pauses and resumes; the cancel on it

Branch `task/B21f` from main `776fef2` (contract 0.13.21, migration head `0019`), in its own worktree, run by /pm
alongside B21e part 1. **Migration `0020_drop_time_floor`** on `0019`. No contract change, no golden change, no new
dependency. Plan auto-approved under the owner's standing approval (27 Nov 2026); its D1–D5 are recorded there.

## 1. What changed
- **`migrations/versions/0020_drop_time_floor.py`** adds `drops.time_floor_at timestamptz NULL`, the drop's time
  floor: the time of its latest start, bid, pause or resume.
  - Two named CHECKs: `drops_time_floor_ms` (ms-aligned, 0001's rule for clock columns) and
    `drops_time_floor_after_start` (`>= started_at`). It also adds a column comment.
  - It refuses with 55006 while a drop is LIVE or PAUSED, both ways, under `lock_timeout` 2 s and an ACCESS
    EXCLUSIVE lock taken first (as 0015 and 0016). There is no backfill: the floor is read only while a drop runs.
- **`app/modules/drops`**
  - Writers: `_MARK_LIVE` (= the start), `_RECORD_BID` (= the bid's `accepted_at`, new `at` parameter),
    `_MARK_PAUSED` (= the pause) and `_MARK_RESUMED` (= the resume, new `at`) set the floor in their own UPDATE.
  - Guards (D2), in the same statements: `AND deadline_at <= :dl` in the bid's and the resume's UPDATE, and
    `AND (time_floor_at IS NULL OR time_floor_at <= :at)` in the bid's, the pause's and the resume's. A miss raises
    the existing caller-bug `RuntimeError`.
  - Readers: `_LOCK_BID`, `_LOCK_LIFECYCLE` and `_JOIN_COLS` select `greatest(time_floor_at, started_at) AS
    floor_at`, which becomes `DropForBid` / `DropForLifecycle` / `DropForJoin.floor_at`.
  - README: a "time floor" section.
- **`app/modules/bids`**: the bid's `now = bid_now(clock, drop.floor_at)`, and `record_drop_bid(…, at=now)`.
  `bid_accepted_at` is gone (its only caller was the pause). Docstring and README updated.
- **`app/modules/registrations`**: `_LOCK_FOR_BID` and `_JOIN_CLOCK` lose the B15 last-bid subquery, so a bid's
  transaction makes one probe of `UNIQUE (drop_id, seq)` fewer. `lock_for_bid` returns `(member, clock)` and
  `join_clock` the clock. The live join's `_decision_time` floors on `drop.floor_at` and sets no floor.
- **`app/modules/lifecycle`**:
  - `_drop_time(drop, now, command)` replaces `_pause_floor` and logs `lifecycle.clock_behind`.
    `apply_command` takes it once for a pause or a cancel. The 409 check and the UPDATE both decide on that one
    time (review NIT 7).
  - The resume keeps `bid_now(clock, paused_at)` and B21b's 503. While PAUSED the floor is `paused_at`. It passes
    `at` to move the floor.
  - Audit data (D3, D4): `drop.paused` gets `lastSeq`; `drop.resumed` gets `resumedAt` and `lastSeq`;
    `drop.cancelled` gets `cancelledAt`, the floored time.
- **`tools/seed.py`**: the dev seed's started drops and seed bids set the floor as the start and a bid do.
- **Docs**:
  - `docs/decisions/ADR-002-db-clock.md` gets the B21f amendment, which closes "Left".
  - `docs/tdd.md` §5.1 and §5.2: `now = max(clock_timestamp(), drops.time_floor_at)`.
  - The `app/core/clock.py` docstring changed; it has no code change.
- **Tests**:
  - `tests/integration/test_b15_clock_step.py` gets a B21f section of six tests.
  - `tests/integration/test_b21f_migration.py` is new.
  - `tests/integration/test_migrations.py`: the column list.
  - `tests/integration/test_b27b_dev_data.py`: the seeded LIVE drop's floor.
  - `tests/meta/timed_in_verify.py`: four "data" entries (B13a).

## 2. Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| 1 | A step back after a resume: the next bid is no earlier than the resume, its phase comes from the true live time, and `check_all` finds no `bid_hash_chain` | `test_a_bid_in_a_step_back_after_a_resume_takes_the_resume_time`: the bid is at R, phase 1, reset 3:00, deadline R + 3:00, `violations() == []`; on main it fails (§3) |
| 1 | …no pause before the resume | `test_a_pause_in_a_step_back_after_a_resume_takes_the_resume_time` |
| 1 | the writers | `test_every_event_sets_the_drops_time_floor` covers the engine's start, a bid, a pause and a resume |
| 1 | the floor is current after a lock wait | `test_a_bid_that_waited_sees_the_bid_it_waited_for` and `test_a_pause_that_waited_sees_the_bid_it_waited_for` are unchanged and green, now through the lock statement's floor |
| 1 | the live join | `test_a_live_join_in_a_step_back_after_a_resume_takes_the_resume_time`; after a lock wait: `test_a_live_join_that_waited_sees_the_bid_it_waited_for` (review NIT 4) |
| 2 (restated, plan §0 / D3) | a cancel in a step back | `test_a_cancel_in_a_step_back_takes_the_drop_time`: `lifecycle.clock_behind` ("cancel", 300), `cancelledAt` = the last bid's time, no floor written, `violations() == []` |
| 3 | migration 0020 up and down, its test | `test_b21f_migration.py`: column, CHECKs and comment at head; LIVE and PAUSED refusals both ways; up, down, up; `test_migrations.py` (round trip, column list) |
| D2 | no writer lowers the deadline or the floor | `test_no_writer_lowers_the_deadline_or_the_floor` |
| 4 | `make perf AB=main` | **owed** (§5) |

## 3. Runs
On AC power. `-o faulthandler_timeout=600`, output to files. The slow runs went one session at a time with
B21e part 1, using the "starting / ended" handshake.

- **`make check`:**
  - 3,950 passed, 1 skipped, 3 xfailed on `eedcba8` (69 s);
  - again on `0b98cd2`, after the review fixes (3,950 passed, 121 s, the machine shared);
  - ruff, mypy, golden and import-linter (6 contracts kept) all green.
- **Slow batch on `18ead49`: 19 files, 350 passed in 6:54.**
  - Integration: `test_b21f_migration`, `test_b15_clock_step`, `test_migrations`, `test_admin_lifecycle_api`,
    `test_engine_lifecycle`, `test_join_live`, `test_join_api`, `test_cancel_refunds`, `test_bids_api`,
    `test_b06_db_guards`, `test_b07_db_guards`, `test_invariants`, `test_bid_round_trips`, `test_b27b_dev_data`.
  - Concurrency: `test_bid_vs_closer`, `test_cancel_concurrency`, `test_engine_locks`, `test_join_live_races`,
    `test_bid_concurrency`.
- **On main's app code** (`git checkout main -- app/` for one run, then restored), the four new step-back tests
  fail, each for its own reason:
  - the bid is stamped at R − 300 ms (`…09.432Z` against `…09.732Z`), and the rig's teardown finds the
    `bid_hash_chain` violation;
  - the pause logs no `lifecycle.clock_behind` (it was stamped before the resume);
  - the join registers at R − 300 ms;
  - the cancel logs nothing.
- **After the review fixes, on `0b98cd2`:** `test_b15_clock_step`, `test_b21f_migration`, `test_admin_lifecycle_api`,
  `test_join_live`, `test_cancel_refunds` and `test_cancel_concurrency`: 95 passed in 2:14.
- **Seen by B21e, not here:** in B21e's batch, `test_admin_lifecycle_api.py::test_resume_needs_a_second_admin` once
  answered 503. That is B21b's resume guard: `lifecycle.clock_behind`, the DB clock 11 ms behind the pause, likely a
  container clock step under load. It is pre-existing on main's code (B21e doesn't touch lifecycle), and B21f keeps
  the guard unchanged. It passed in both of B21f's runs of that file. If it recurs, it is a flaky-test row for the
  board: the test can't control the container's clock.

## 4. Review
**concurrency-clock** on `dd19302`: 0 BLOCKER, 0 MAJOR, 2 MINOR, 9 NIT. All but NIT 9 are fixed in `0b98cd2`, except
NIT 6 (`18ead49`, before the review finished). No reviewer re-read them.

**MINOR**
- **MINOR 1, mixed versions.** Old code started or bid on a drop and left its floor behind its bids, and nothing
  catches it before harm.
  - Fixed by the rule in 0020's docstring and ADR-002: migrate and deploy between drops, with no drop starting in
    between; roll the code back or forward only between drops.
  - The nightly `bid_hash_chain` (time order) still flags the outcome.
  - The reviewer's other fixes were not taken:
    - a `drop_time_floor_behind` invariant would flag every test stand-in drop, and B21d's forged-time test;
    - a fallback to B15's last-bid read would bring back a bid-path statement for a deploy window that the rule
      closes.
- **MINOR 2, the ID clash.** B21h is B21e's split, so the follow-up is **B21i**. B21e was told.

**NITs**
- **NIT 1:** the waited-for tests' docstrings now state the EvalPlanQual re-read.
- **NIT 2:** no dangling `repo._FLOOR`.
- **NIT 3:** the criterion 1 test asserts the behaviour before the new column, so on main it fails on the stamp.
- **NIT 4:** a waited-for live-join test.
- **NIT 5:** TDD §5.2's `UPDATE drops` writes the floor, with the guards.
- **NIT 6:** the dev seed sets the floor.
- **NIT 7:** one decision time for a pause and a cancel.
- **NIT 8:** the downgrade order: roll the code back first.
- **NIT 9:** informational. The hard stop is gone since ADR-020; "never decreases" holds.

**The reviewer's answers:**
- **The reads are current.** The floor read in each lock statement (`FOR UPDATE` / `FOR SHARE`) is current after
  a wait, and also after a commit between the snapshot and the lock. Every path's lock statement is its first
  statement on `drops`.
- **The writers.** The only writers are the start, a bid, a pause and a resume.
- **The guards.** They never refuse a legitimate write.
- **The resume and the cancel.** Keeping the resume on `paused_at` is sound, and the cancel's cases are right.
- **B21d's placement.** It is now exact.
- **The migration.** Taking the lock before the check means no drop starts in between.
- **The tests.** The two waited-for tests are still a valid proof: a stale read would give the stand-in's start.

Not run: ledger-money (the refunds are unchanged), security-privacy (the audit data holds times and a seq only),
contract-keeper (no contract change). This follows plan §4.

## 5. Gates not run, owed
- **`make perf AB=main`**, every perf test, on AC power. It is required: 0020 is a migration on a bid-transaction
  table (B13d), and lifecycle and bids are perf paths. Criterion 4 names `test_bid_tx_p95_under_5ms_at_200_per_s`
  and `test_bid_http_p95_reported` (`tests/concurrency/test_bid_perf.py`). Expect neutral: `_RECORD_BID` writes one
  more unindexed column and has three more comparisons, and `_LOCK_FOR_BID` loses a probe.
- **`make gate`** (the owner's word, 27 Nov 2026: no `make gate` / `make perf` / `make verify` for now).
  `make gate DRY=1` on `eedcba8`: 137 of 166 slow files, 2,347 of 2,656 slow tests. The new migration names `drops`,
  so every test of the code naming `drops`, `registrations` and `free_tokens` is in.

## 6. Board changes for the merge
For /pm. This is the project-lead's read-only close (29 Nov 2026). This branch edits neither `docs/tasks/README.md`
nor `BACKLOG.md`. It adds `docs/tasks/B21i/spec.md` (S, not approved). `<B21f merge>` is the merge commit.

**Merge message:** `Merge task/B21f: the drop's stored time floor (0020, drops.time_floor_at), read by bids, pauses,
resumes, cancels and live joins; no writer lowers the deadline or the floor; no contract change (make gate and make
perf AB=main owed at the owner's word)`

**BACKLOG §1, append after B22c's row:**
- [ ] **B21f** — review on `dd19302`: concurrency-clock 0 BLOCKER, 0 MAJOR, 2 MINOR, 9 NIT.
  - **Not run:** ledger-money, security-privacy and contract-keeper. The refunds are unchanged, the audit data holds
    only times and a seq, and there is no contract change (plan §4).
  - **Fixes:** `0b98cd2` (MINOR 1–2, NIT 1–5, 7 and 8) and `18ead49` (NIT 6); NIT 9 is informational. MINOR 1 (mixed
    versions) is closed by a rule, not by code: migrate, deploy and roll back only between drops (§3 deploy row). No
    reviewer re-read the fixes.
  - **Runs:**
    - `make check`: 3,950 passed on `eedcba8` and on `0b98cd2`;
    - slow batch on `18ead49`: 19 files, 350 passed;
    - the changed six slow files on `0b98cd2`: 95 passed;
    - the four step-back tests fail on main's `app/`.
  - Merged `<B21f merge>`; `make gate` and perf owed (§3). No BLOCKER or MAJOR open.
  - **Left:** placement by seq (§4 B21i), `endedAt` for a cancel (§4 No task yet), CLAUDE.md rule 2 (§3).

**BACKLOG §1, edits:**
- **B21b row:**
  - "the NIT §4 B21f" → "the NIT done in B21f, `<B21f merge>`";
  - drop "the pre-existing NIT (§4 B21f);" from its Left.
- **B21d row:** "the time-placement limit (§4 B21f)" → "the time-placement limit (§4 B21i)".

**BACKLOG §3, append after B22c's gate row:**
- [ ] **B21f** (merged `<B21f merge>`): `make gate` and `make perf AB=main` owed at the owner's word (27 Nov 2026).
  - **Selection:** `make gate DRY=1` on `eedcba8` picked 137 of 166 slow files, 2,347 of 2,656 slow tests (0020 names
    `drops`, B13d).
  - **Gate command:** `make gate DIFF=<B21f merge>^1..<B21f merge>`, or the combined `make gate
    DIFF=c6e974d..<B21f merge>`, which covers B21d's, B20b's, B21g's, B22a's, B21c's and B22c's rows too.
  - **Perf is required, every perf test:** 0020 is on a bid-transaction table (B13d), and lifecycle and bids are
    perf paths. Quote `test_bid_tx_p95_under_5ms_at_200_per_s` and `test_bid_http_p95_reported` (criterion 4).
    Expected neutral; not measured.
  - **Reusing the A/B:** the B20b + B21g row's `make perf AB=788b43c` on main after `<B21f merge>` measures B21f
    too, and a neutral result closes all four rows. Otherwise run `make perf AB=<B21f merge>^1`.
  - **Conditions:** AC power, `make dev` stopped, alone, after the gate — B21f report §3, §5 — before the demo
    (assumed).
- [ ] **B21f, at its first staging deploy:** 0020 refuses (55006) while a drop is LIVE or PAUSED, both ways.
  - Apply it between drops, then deploy the server, with no drop starting in between.
  - To undo: roll the code back first, then 0020, only between drops (concurrency-clock MINOR 1).
  - It goes into `docs/runbooks/` with the owner's runbook review (B12 criterion 3) — 0020's docstring, ADR-002's
    B21f amendment — before B21f reaches staging.

**BACKLOG §3, edits:**
- **B20b + B21g perf row:** after "neutral closes B21c's perf too" add "and B21f's (its row above)".
- **CLAUDE.md wording row:** after "B22c plan §6 C1, C2 — before the demo (assumed)" add ". B21f's, the owner's:
  rule 2 → 'A bid's time is the database clock, never earlier than the drop's time floor (`drops.time_floor_at`: its
  latest start, bid, pause or resume): `core.clock.bid_now` (B15, B21f, ADR-002).' — B21f report §8.3 — before the
  demo (assumed)".

**BACKLOG §4:**
- Delete `### B21f` and its three rows. Rows 1 and 2 are done here: criterion 2 was restated, so the cancel
  decides, logs and writes `cancelledAt` on the floored time, and `endedAt` keeps the audit `at`. Row 3 moves to
  B21i.
- `### B12c`: delete the "zero-cost form of the optional `deadline_at` never decreases" row (done by **B21f**, D2;
  `test_no_writer_lowers_the_deadline_or_the_floor`).
- Add `### B21i` where `### B21f` was:
  - [ ] B21d places a resume between bids by time, so a bid forged (and re-hashed) to a time after a following pause
    and resume can be excused by that resume's deadline. Since B21f, `drop.paused` and `drop.resumed` carry
    `lastSeq`, and `drop.resumed` also carries `resumedAt`. Place resumes by `lastSeq`; older rows keep the time
    read — B21d report §7, B21f plan D4 — B21i criteria 1–4
- `### No task yet`, append:
  - [ ] `endedAt` for a cancel: `DropResult.endedAt`, the daily roots (`_ENDED_IN`) and the monthly report read the
    `drop.cancelled` row's own `at`. Since B21f the row also carries `cancelledAt`, the floored time. Read that
    instead, with older rows keeping `at`. This is a public, root-hashed rule and needs a contract note — B21f plan
    D3, report §8.2 — the owner's call (assumed: before the pilot)

**README "## Next up", replace with:**

    ## Next up

    Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
    order, add a line under "Owner's notes" and the agent follows it.

    Updated 29 Nov 2026, main `<B21f merge>` (contract 0.13.21, migration head 0020; B21e takes 0.13.22). M1
    left: B16b (the sender ID). M2: B20c (B26b with V14). M3: B22b, B25 (V14); B23b, B23c.

    - **In flight:** [B21e](B21e/spec.md) part 1 — review fixes in (`0bac28a`), report next.
    - **Next:** [B20c](B20c/spec.md) — the production guard (perf; B22c's nudge and limits rows), after B21e part 1.
    - **Then:** [B22b](B22b/spec.md) — Me, My drops, request 021 (perf); [B21i](B21i/spec.md) — resumes by `lastSeq`.
    - **Alongside, own session:** [B21i](B21i/spec.md) — S, `app/modules/invariants` only, no migration, no perf
      path; shares no file with B21e, B20c or B22b, and its slow tests run before or after theirs.
    - **Your asks:** restart `make dev` (0020); one quiet slot: `make gate DIFF=c6e974d..<B21f merge>`, then `make
      perf AB=788b43c`; CLAUDE.md rule 2, PRD wording (B22a, B22c §5.4); `endedAt` for a cancel; join burst; KYC; `.env`.
    - **Owed before launch:** §3 — demo: B21d…B22c and B21f's gate, B20b+B21g+B21c+B21f's perf, the full verify,
      the rule 2/11 and PRD wording, B27/B27b's `make dev`; staging: deploys, 0017, 0020; pilot: B18's A/B, B21a's knee, KYC; launch: B12.
    - **Waiting on others:** (keep the current line unchanged)

**The lead's NEXT:** finish B21e part 1 first (open work comes first; its report is next), then B20c (the owner's
order). B21i can run alongside.

## 7. Decisions, deviations, risks
- D1–D5 as in plan §6, taken under the owner's standing approval (27 Nov 2026).
- **Deviation: criterion 2 restated** (plan §0). `endedAt` is the `drop.cancelled` audit row's own `at`, not
  `_cancel`'s `now`. The cancel now decides, logs and writes `cancelledAt` on the drop's time, and `endedAt` keeps
  its source (Follow-ups 2).
- **Split: B21i**, not the lead's "B21g" (the connect storm has it) nor B21h (B21e's split, on `task/B21e`:
  review MINOR 2; B21e told).
- **The dev seed** (`tools/seed.py`) writes LIVE drops and bids by SQL. It now sets the floor too, so a seeded drop
  looks as the engine leaves it. Not in the plan's file list; found while checking every writer.
- **Risks:** see plan §5.
  - **`make dev`:** after the merge, `make dev` migrates the dev database to 0020 first and refuses while a dev drop
    is LIVE or PAUSED. A LIVE seed drop ends on its own; a PAUSED one needs a cancel.
  - **The api's reload:** the owner's running `make dev` reloads the api with the new SQL while the dev database is
    still at 0019, so restart `make dev` after the merge.

## 8. Follow-ups
1. **B21i** (S, a new spec): `bid_hash_chain` places a resume between bids by its `lastSeq` (written since B21f),
   with older rows keeping the time read. `app/modules/invariants` only, no migration, not a perf path. It closes
   BACKLOG §4 B21f row 3.
2. **`endedAt` for a cancel** (the owner's call; §4 row): read the floored `cancelledAt` (written since B21f) for
   `DropResult.endedAt`, the daily roots (`_ENDED_IN`) and the monthly report, instead of the audit row's own `at`.
   Older rows keep `at`. It is a public, root-hashed rule, so it needs a contract note.
3. **CLAUDE.md rule 2** (the owner's file; §3 row above). Suggested wording: "A bid's time is the database clock, never earlier
   than the drop's time floor (`drops.time_floor_at`: its latest start, bid, pause or resume): `core.clock.bid_now`
   (B15, B21f, ADR-002)."
