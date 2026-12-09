# B38 report — each bid's clock in the bid log

Branch `task/B38` (worktree `.claude/worktrees/b38-bid-clocks-f66bcd`), from main `0e9f8c8`. Contract **0.13.47**
(patch, additive). **No migration** (head stays 0028), no money moves, no flag, no WS event, no golden.

## 1. What changed

- **`PublicBid`** (`GET /drops/{dropId}/bids`, the players' log while LIVE/PAUSED and the public one) gains two
  required, nullable members:
  - `resetS`: the clock right after the bid, in whole seconds rounded up. It is the phase's reset whenever the
    reset set the deadline. When the deadline in force was already later, it is the clock as it stood.
  - `clockLeftMs`: the deadline in force when the bid was accepted, minus its time. The deadline in force is:
    - the deadline of a resume with `lastSeq = seq − 1`;
    - else the previous bid's `deadline_after`;
    - else, for bid 1, the deadline in the engine's `drop.started` audit row.
- **Option (a), worked out at read time:** only three writers move `drops.deadline_at` (start, bid, resume), and each
  stores the value it set. So there's no pause arithmetic and no new column. Old drops get the fields too.
- **Null, never a guess**, for:
  - every bid of a drop with a resume row from before B21f (no `lastSeq`), or one not written by the admin command;
  - bid 1 of a drop the engine didn't start (`make seed`, `make seed-drop`, test stand-ins), unless a resume came
    before it;
  - a missing previous bid, when no resume falls in that gap;
  - a result below 0;
  - `resetS` only, for a deadline not after the bid.
- **Code:**
  - new pure `app/core/bidlog.py`;
  - `public_log/repo.py`: the page joins each bid to its previous one on `UNIQUE (drop_id, seq)`, and one
    `_CLOCK_MARKS` read takes `lastSeq` / `deadlineAt` (and each resume row's writer) only;
  - `public_log/service.py` `bids_page`;
  - both READMEs.
- **Tests:**
  - new: unit (33), property (500 histories), integration (5, on a frozen database clock);
  - `test_public_log_api.py`: the key set gains the two members;
  - B15's `FakeClock` moved to `tests/_fake_clock.py`, and `test_b15_clock_step.py` imports it;
  - `tests/meta/timed_in_verify.py`: the moved module entry, and one new `data` entry.

## 2. Acceptance ↔ evidence

| Criterion | Evidence |
|---|---|
| `resetS` matches the phase in force in each phase, the LAST phase's 10 s | unit `test_reset_is_the_phase_reset_in_each_phase` (7 cases, 9000 s too), `test_reset_when_the_earlier_deadline_stands`; property `test_derived_clocks_match_the_engine` (500 examples, "the earlier deadline stood" in 7.5 %); integration bids 1–3 (60), 7–8 (30), 10 (10), 4/5/9 (the deadline stood: 58, 47, 13) |
| `clockLeftMs` for bid 1, bid n, back to back | unit `test_clock_left_first_bid_from_the_start`, `test_clock_left_bid_n_and_back_to_back`; integration bid 1 = 3,412 (engine start 2 s late), bid 2 = 60,000 (same ms), bid 3 = 17,588 |
| … after a pause and resume (the pause isn't time used) | unit `test_clock_left_after_a_resume`, `test_two_pauses_in_one_gap_take_the_last`, `test_a_pause_before_the_first_bid`; property (two or more resumes in one gap in 44 %, a resume before bid 1 in 22 %); integration bid 5 = 46,766 after a 5-minute pause; `test_resumes_before_bid_one_and_two_in_one_gap` (30,000 / 50,000 / 55,000) |
| … at the very edge (the time floor): 0 or small, never negative | unit `test_clock_left_at_the_floor_edge`; property (bids 1 ms before the deadline; `left >= 1` asserted); integration bid 6 on the floor after a 300 ms step back (46,766, `acceptedAt` = bid 5's), bid 7 = 1 ms |
| Null only where the plan says, tested | unit `test_null_*` (4), `test_reset_null_for_a_broken_row`, `test_read_resumes_any_unreadable_row_nulls_the_drop` (8 rows), `test_read_start_deadline`; integration `test_stand_in_start_gives_null_for_bid_one`, `test_an_unreadable_resume_row_nulls_every_clock` (a pre-B21f row, a non-admin row) |
| The log's tests, CSV and hash chain unchanged | `test_public_log_api.py` passed (only the key set changed); `test_csv_equals_paged_json`, `test_verifier_*` unchanged and passing; `log.csv`, `_ALL_BIDS`, `tools/verify_hash_chain.py`, `contracts/golden/` untouched |
| Contract + CHANGELOG, `make openapi` clean | `make openapi`: "contract drift: OK"; live bodies validated against `PublicBid` in the integration file and `test_b11_responses_match_contract.py` |
| Privacy | `_CLOCK_MARKS` selects `lastSeq` and `deadlineAt` only; the integration test asserts that the admins' reason, note and ids never appear in the body |

## 3. Runs

On battery (33 %) at load 20–33 from other sessions: no timing judged here.
- `uv run pytest tests/unit/test_b38_bid_clock.py --cov=app.core.bidlog`: 32 passed, **100 %** lines and branches
  (33 after the review's extra case).
- `tests/property/test_b38_bid_clock_props.py`: 500 examples passed.
- Slow, related: `test_public_log_api.py`, `test_b15_clock_step.py` (after the fixture move),
  `test_b11_responses_match_contract.py`, `test_b19b_results_api.py`, `test_b38_bid_clocks_api.py`: 80 passed (exit
  0) on `6d66902`. `test_b38_bid_clocks_api.py` passed again after the review fixes.
- `tests/meta`, `tests/contract -m "not slow"`, the B38 unit and property tests, `test_b19b_public_log_rules.py`:
  all passed.
- `python -m tools.timing_scan`: nothing unlisted, nothing stale.
- `make openapi`: drift OK.
- After the review fixes: the B38 unit, property and integration tests, 39 passed (5 integration). `make check`
  green on `e0aa103`: ruff, format, mypy, import-linter (all KEPT), 5,505 passed, 1 skipped.

**Owed (BACKLOG §3, the standing rule):** `make gate`. `make perf AB=main` is **not** required: no perf path
(`public_log`, `app/core/bidlog.py` and tests only), no migration.

## 4. Deviations and differences from request 029

- `clockLeftMs` is integer|null (029: integer).
- `resetS` is integer|null, and its meaning is pinned: the clock after the bid. That's the phase's reset except
  when the bid didn't move the deadline.
- Both members are required.
- The spec's "moved by any pause" and "deadline_after − accepted_at is whole seconds" don't match the code (plan §6).
- `test_public_log_api.py`'s key-set assertion changed (two new keys). The acceptance criterion said the log's tests
  stay unchanged; the other tests did.
- Plan D4: the audit read sits in `public_log/repo.py`, as `_CANCELLED_AT` does, not in `audit/interface.py` (the
  lead's suggestion).

## 5. Reviews

Counts are BLOCKER/MAJOR/MINOR/NIT. Run on `6d66902`, after the slow tests, never alongside them. The fixes were not re-read by
the reviewers.
- **concurrency-clock 0/0/1/4.** The derivation is exact: there are exactly three writers of `drops.deadline_at`,
  and each stores the value it set in the same transaction. A resume is placed by `lastSeq` (lock order), so ties in
  one millisecond are exact. The page and both reads share one snapshot.
  - MINOR 1, integration coverage: added `test_resumes_before_bid_one_and_two_in_one_gap` and
    `test_an_unreadable_resume_row_nulls_every_clock`. The second covers a pre-B21f row and a row not written by the
    admin command, through the real SQL.
  - NIT 1, an actor filter would fail open: resume rows are read whatever their writer, and one not written by
    ADMIN nulls the drop's clocks. This settles security-privacy's NIT 2 the other way.
  - NIT 2: plan §1 case 3 reworded, and `test_a_resume_in_the_gap_needs_no_previous_bid` added.
  - NIT 3, the property never steps the clock back: left. It is cosmetic: `bid_now` returns the floor either way,
    and integration bid 6 covers it.
  - NIT 4: the admin ids are collected per test.
- **contract-keeper 0/0/3/1, all fixed.**
  - MINOR 1: the null list names `make seed` (its LIVE and AWARDED drops) and `make seed-drop`, "unless a resume came
    before it".
  - MINOR 2: the sync note says staging answers 0.13.46 until redeployed.
  - MINOR 3: the plan §2 table names the real tests.
  - NIT 4: "Pauses are accounted for: a pause uses none of it".
- **security-privacy 0/0/0/3.**
  - NIT 1, no `LIMIT` on the audit read: left. Resumes need a pause and two admins, and the README says so.
  - NIT 2: superseded by the fail-closed rule above.
  - NIT 3: the integration test also asserts that the six admin ids never appear in the body.
- **ledger-money:** not run. No money moves.

**Pre-existing, found by concurrency-clock and not caused by B38:**
`test_b15_clock_step.py::test_a_bid_forged_past_a_following_resume_is_flagged` fails with an extra
`spend_counter_mismatch` when run near Addis midnight (it forges a bid about 20 minutes later). It fails the same way
on main: a time-of-day flake in B21i's test. It passed in this session's run (§3), which was not near midnight. A
BACKLOG row is in §6.

## 6. Follow-ups

- Tell drop-frontend at the 029 sync: 0.13.47, the three differences. Its local `make seed` AWARDED drop shows bid
  1's `clockLeftMs` as null (no engine start). Staging needs a redeploy before it answers 0.13.47.
- `make gate` on the merged main (BACKLOG §3).
- The B21i test's time-of-day flake (§5), a BACKLOG row.
