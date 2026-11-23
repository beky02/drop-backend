# B15 — Bids keep their order when the database clock steps back — report

**Date:** 23 Nov 2026 · **Branch:** `task/B15` from `main` 396db4a · **No contract, golden, migration or dependency
change.** · **Time:** plan approved 22:07, limit 23:37 (1.5 h). · **No PR:** no remote. Merged to local `main`.

**Status: done.** All six criteria are met. `make verify` exited 0 at 1ca0822 (all 8 steps green). `make perf
AB=main` ran on AC power: the bid path's timings are the same as `main` or better. One tight timing test
failed once on the branch, and failed as often on `main` when the two were alternated (below). The concurrency-clock review found nothing critical or high; its two
mediums are older than B15 and are proposed as a follow-up.

## In plain words
- When the database host's clock stepped back during a drop, the next bid got an earlier time than the bid
  before it. The chain still linked, but the public log showed a later bid with an earlier time, and the
  `bid_hash_chain` invariant failed (seen in B09g at 200 bids/s).
- Now a drop's time never goes back (D1 = A). Under the drop lock, a bid's time is the later of the database
  clock and the drop's last bid (its start before the first bid). During a step back the drop's time stands
  still: bids carry the last bid's millisecond, none is refused, and the order stays true.
- The step is counted (`BidTimings.clock_behind_ms`) and logged (`bids.clock_behind`, with `behind_ms`), after
  the transaction. The bid path still has 14 statements.

## What changed
| File | Change |
|---|---|
| `app/core/clock.py` | `bid_now(clock, floor) -> (now, behind_ms)`; the "one `now`" rule says a bid's `now` never goes back |
| `app/modules/registrations/repo.py`, `service.py`, `README.md` | the bid's registration lock statement (which already read the clock) also returns the drop's last `accepted_at`: one backward probe of `UNIQUE (drop_id, seq)`. `lock_for_bid` returns `(member, clock, last_bid_at)` |
| `app/modules/bids/service.py`, `metrics.py`, `README.md` | `now = bid_now(clock, last_bid_at or started_at)`, used for every check, `accepted_at`, phase and deadline; `clock_behind_ms` on every outcome; the log line in `timings()`, after the transaction |
| `CLAUDE.md` rule 2, `docs/decisions/ADR-002-db-clock.md` (amendment), `docs/tdd.md` §0 row 12, §5.1, §5.2, §8.1 | what D1 = A decides |
| `infra/README.md` | "Database host clock": chrony, `makestep` at boot only, one leap policy, VM migrations, alerts on a step and on `bids.clock_behind` |
| `tests/unit/core/test_bid_now.py`, `tests/integration/test_b15_clock_step.py` | new |

**Why the last bid is read in the registration statement, not the drop's `FOR UPDATE`:** after waiting for a
row lock, Postgres re-reads the locked row but runs a subquery with the snapshot from before the wait, so it would
miss the bid it waited for. The registration statement starts after the drop lock is granted, so its snapshot has
every committed bid. The review confirmed both, and `test_a_bid_that_waited_sees_the_bid_it_waited_for` proves
it: with the read moved into the drop's statement, that test fails (the waiting bid lands 1 ms before the first).

**The fake clock** (spec criterion 1): a schema `b15clock` with its own `clock_timestamp()`, first on the test
engine's `search_path`. Confirmed with a probe before the plan and by `test_fake_clock_shadows_clock_timestamp`:
one statement, prepared once through SQLAlchemy's asyncpg cache, follows every change; other engines keep the real
clock. It can freeze, skew, or fall 1 ms on every read.

## Criteria and evidence
| # | Criterion | Evidence | Before the fix | Result |
|---|---|---|---|---|
| 1 | 300 ms step back mid-bidding: chain verifies, `bid_hash_chain` clean, bids accepted, times non-decreasing | `test_bids_stay_in_time_order_across_a_step_back` (5 bids, 201 each; bids 2–4 carry bid 1's millisecond; `check_all` clean); `test_first_bid_never_before_the_start`; `test_a_bid_that_waited_sees_the_bid_it_waited_for` (review L1); `test_fake_clock_shadows_clock_timestamp` (the rig) | bid 2 was 300 ms before bid 1; bid 1 was 300 ms before `started_at` | Met |
| 2 | Deadline and phase use `accepted_at`; `deadline_after` never goes down | `test_deadline_and_phase_use_the_bid_time`: each bid's `deadline_after` = `new_deadline` at its own `accepted_at`, its `phaseIndex` = `phase_index` at it, the event and the 201 agree, non-decreasing | (guard, passed before) | Met |
| 3 | No extra round trip; `make perf AB=main` on AC | `test_accepted_bid_statement_count` unchanged (14 statements); perf below | — | Met |
| 4 | Logged and counted, with its size | `test_step_back_is_logged_and_counted` (`clock_behind_ms` 0, 300, 300, 300, 0; three `bids.clock_behind` lines with `behind_ms=300`); `test_a_rejection_in_a_step_back_takes_the_drop_time` (an ALREADY_LEADING during the step: `decided_at` = the floor, counted and logged as REJECTED) | no `clock_behind_ms`, no log | Met |
| 5 | CLAUDE.md rule 2, ADR-002, TDD §8.1 say what D1 decides; golden untouched | the diffs; `git diff main -- contracts/` is empty. `bid_now` has no golden rows (the frontend never computes a bid's time), so drop-frontend has nothing to update | — | Met |
| 6 | `infra/README.md`: the database host's clock | "Database host clock (B15, ADR-002)" | — | Met |

Tests first: 393d58d (3 strict xfails on the behaviour, 6 for the missing `bid_now`; 2 guards passed). The fix is
71360b2.

## Verification
| Run | Result |
|---|---|
| New tests before the fix (393d58d) | 9 xfailed (order 300 ms back; start 300 ms back; no `clock_behind_ms`; no `bid_now`), 2 passed |
| After the fix: B15 tests and `test_bid_round_trips.py` | 12 passed |
| `make check` | 1,773 passed, 11 xfailed; import-linter 6 of 6 |
| `make verify` at 1ca0822, 22:13–22:33, AC power, load 2–4 | **Exit 0, all 8 steps green.** 3,209 passed, 1 skipped, 15 deselected (`perf`), 11 xfailed; `app/core` 100% |
| The two review tests (fec3b55, added while `make verify` ran; it had collected the file before) | `test_b15_clock_step.py`: 7 passed. With the last-bid read moved into the drop's `FOR UPDATE` (mutation, reverted): the waiting-bid test fails, the other 6 pass |
| `make perf AB=main` (ROUNDS=2), 22:34–22:47, AC power, load 3.5 (not marked loaded) | `main` 14 passed both rounds. Branch: round 1 failed `test_wallet_chain_never_holds_the_drop_tight` (one BUSY attempt held the drop ≥ 25 ms), round 2 14 passed. Numbers below |
| That test alone, alternating a `main` worktree and the branch, 6 times each, 22:49–22:51, load 3–7 | **`main` failed 5 of 6, the branch 4 of 6** (holds of 37–82 ms on both). Before that, the branch alone: 4 of 8 failed. The test is load-sensitive on both; B15 doesn't change it |

### `make perf AB=main` (ms)
| Metric | main r1 | branch r1 | main r2 | branch r2 |
|---|---|---|---|---|
| bid hold p50 / p95 / p99 | 5.7 / 8.3 / 11.5 | 5.6 / 7.3 / 9.7 | 5.6 / 8.0 / 11.5 | 5.4 / 7.1 / 9.9 |
| bid lock wait p95 | 157.5 | 146.3 | 151.3 | 143.9 |
| bid tx p95 (200 bids/s) | 2,734.6 | 2,030.5 | 2,335.0 | 1,484.1 |
| bid HTTP p50 / p95 | 25.8 / 50.1 | 24.2 / 45.7 | 24.3 / 51.5 | 24.5 / 43.4 |
| close latency, spread p95 | 76 | 71 | 75 | 76 |
| gateway fan-out latency p95 | 405 | 393 | 378 | 321 |
| exit | 0 | 1 (the wallet-wait test above) | 0 | 0 |

The hold time (the drop row held, where the new subquery runs) is no worse: p95 7.1–7.3 ms against 8.0–8.3 ms.
The 200 bids/s `tx_ms` includes queueing for the drop and moves a lot between rounds on both.

## Review (concurrency-clock)
Nothing critical or high. Both Postgres claims (the registration statement's snapshot sees every committed bid; a
subquery in the drop's `FOR UPDATE` keeps the pre-wait snapshot) hold. The floor is always before the deadline
(start, bids and resume all leave the deadline later than the last bid), so a floored bid and the engine's close
always agree; lock order unchanged; logging only after the transaction; `_bid_chain` (ties allowed) matches.

| # | Finding | What I did |
|---|---|---|
| M1 | `bid_hash_chain` reports a false error after a pause longer than the time left: bid 2 arrives after bid 1's `deadline_after`, legitimately, because the resume moved the deadline. Older than B15 | Follow-up (proposed task) |
| M2 | Resume uses the raw clock: a step back during a pause makes `now < paused_at`, `resume_deadline` raises, and the approved resume is a 500 until the clock catches up. Older than B15 | Follow-up (same task) |
| L1 | No test told the registration statement from the drop's `FOR UPDATE`; also untested: a floored rejection | Added both tests (fec3b55); the mutation proves the first |
| L2 | The floored `now` moves time edges up to Δ early: a limit raise or a break end, the Addis day boundary, and a free token that expires between the raw clock and the floor (the bid then falls back to the balance, as for any token that is no longer usable) | Kept: it is plan reading 4 (the bid's one `now`), bounded by Δ, and the drop's time is what the bid is judged by. Noted here |
| L3 | The gateway snapshot and `phase.soon` use the raw clock: for up to Δ a bid's `at` can be later than the snapshot's server time | Kept (cosmetic, up to Δ); clients already render from `deadlineAt` |
| L4 | `registrations/repo.py` reads `bids` in SQL; import-linter can't see it | Plan reading 1, kept; commented in the repo |
| L5 | The plan named the unit test file wrongly | Fixed |

## Deviations
- The fake clock also **freezes** (and falls), not only skews: frozen times keep the numbers exact on a slow
  machine. The spec's 300 ms step is the same.
- Two tests beyond the plan, from the review (L1).

## Follow-ups
- **Pauses and the clock** (review M1, M2): the chain invariant's "before the previous deadline" rule needs the
  deadline as it stood at each bid (or to allow for pauses between bids), and resume should take
  `max(clock, paused_at)` as B15 does for bids.
- B12: export `BidTimings.clock_behind_ms` and alert on `bids.clock_behind` (infra/README).
- B13a: `test_wallet_chain_never_holds_the_drop_tight` fails on `main` at a load of 3–7 (5 of 6 here): a BUSY
  attempt's hold of 37–82 ms against the 25 ms guard. `make perf` doesn't mark a load under 4, so this one can
  go red on a quiet-looking machine.
