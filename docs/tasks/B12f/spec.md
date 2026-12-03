# B12f — Cancel and admin lifecycle at launch size

**Status:** split from B12c at its plan gate (3 Dec 2026, the project-lead's split, the owner's standing approval
of 27 Nov 2026; B12c's plan §0). Not started. **Needs the owner** before its plan: the S4 run (over 15 minutes),
the cancel bound for launch, and the ETB 2,000 ceiling (money policy).
**Depends on:** best after B12e, so S4 measures the final set of triggers once (0024's and 0025's).
**Read first:** CLAUDE.md, docs/tdd.md §5.3, ADR-015, the B07 report (plan D14), `docs/tasks/B12/report.md`
(S4's design and its one small run), the B22b, B25 and B25d reports, `docs/runbooks/cancel-a-drop.md`,
`tests/load/test_load.py` (S4)

## Goal
A cancel, a postpone and a join hold up at launch size: measured, bounded in writing, batched only if the numbers
say so, and the refund ceiling decided.

## Scope
- **S4 at size** (B12's `make load SCENARIO=s4`: one cancel of a drop with 5,000 registrations and about 10,000
  bids in one transaction; the time and what other drops' bids saw). The only run so far was 200 registrations
  (0.9 s). Count 0024's trigger (each `ENTRY_FEE_REFUND` / `DROP_CANCEL_REFUND` pays up to three index lookups,
  B25d concurrency-clock). B12c's criterion 5 half: `make invariants` green after S4 (S4 counts the spend
  counters with the invariant's own SQL since B12c).
- **A batched cancel, only if S4 misses the written bound** (B07 plan D14): CANCELLED first, then refunds per user
  batch, idempotent per debit, the invariants unchanged; each registration's refunds and its REFUNDED mark in one
  transaction (My drops, B22b `users/my_drops.py`, reports a REFUNDED row's entry + `spent_santim` as its refund;
  a dispute refund booked before a cancel would break it and the cancel's `UNIQUE (reverses_entry_id)`, B22b
  ledger-money MINOR 3). If needed, its own spec (L), with crash-between-batches tests.
- **The ETB 2,000 refund ceiling** (B07, ADR-015): a cancel answers 409 `BALANCE_CAP` when one refund would pass
  the hard ceiling (the postpone half is moot since B25a). Decide: leave it (very rare: new money is capped at ETB
  1,000, so only refunds of spends get there), or book the excess somewhere a human settles. **Money policy: the
  owner's call**, written in an ADR.
- **The join `FOR SHARE` capacity line** (B09l review I6): many accounts' joins, each with a busy wallet,
  overlapping their `FOR SHARE` on one SCHEDULED drop can starve a postpone or cancel (a new `FOR SHARE` doesn't
  queue behind a waiting `FOR UPDATE`; about 50 such accounts at once). Measure it; bound it if real.
- **The postpone approval's hold** (B25 concurrency-clock MINOR 2): a `perf` test at 5,000 and 20,000 ACTIVE
  registrants (the hold, and a join's wait behind it). If long, move the notices to the worker with a fan-out
  mark, as the reminder does.
- **Race tests** (B25 concurrency-clock MINOR 4, `tests/concurrency/`): the postpone's approval against the
  engine's start (the old start falls due while the approval holds the drop row) and against a join (`FOR SHARE`
  before the start). Optional: a SCHEDULED leg in `test_engine_failover.py::test_two_engines_one_award_per_drop`
  (two real engines start one drop once; B25a concurrency-clock NIT 4).
- **One saturated drop drains a process's pool** (B12 concurrency review Q3): measured in S4 (the S1 half stays
  with BACKLOG §3's load runs); bound the bids that may wait on one drop if real.
- Optional: the paid-join burst timing with its own bound (B22e concurrency-clock MINOR 2, BACKLOG §4 No task
  yet's row "or B12c").

## Acceptance criteria
1. S4 ran at the size above on AC power; its numbers are in the report; a cancel either fits a written bound, or
   is batched with tests for a crash between batches (resumed, nothing refunded twice).
2. The ETB 2,000 ceiling decision is written in an ADR, with a test of whatever it decides.
3. The `FOR SHARE` line and the postpone hold are measured, and bounded or documented.
4. The race tests exist and pass (`tests/concurrency/`).
5. `make invariants` is green after `make load SCENARIO=s4` (B12c criterion 5's S4 half).

**Size:** L; split at its scope: part A = S4 at size, the written bound, the `FOR SHARE` measurement, the ceiling
ADR and the race tests (M–L); the batched cancel only if S4 misses the bound (L, its own spec). Perf required
(lifecycle, registrations). **Panel:** ledger-money, concurrency-clock. **Owner decisions:** the S4 run; the
cancel bound; the ETB 2,000 ceiling. Before launch; the race tests before the pilot.
