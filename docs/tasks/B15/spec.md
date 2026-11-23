# B15 — Bids keep their order when the database clock steps back

**Status:** proposed 23 Nov 2026, third in the order the user accepted (B13, B14, this). **Spec approved 23 Nov 2026 with D1 = A.**
Found in B09g (its report: "The failures before the fix: the laptop's clock steps back"). The bug is on `main`.
**Depends on:** nothing
**Blocks:** a pilot. The public bid log is what users and regulators verify (TDD §8.1).
**Read first:** CLAUDE.md (rule 2), ADR-002, TDD §8.1, `app/modules/bids/service.py` and `repo.py`,
`app/core/clock.py` (`new_deadline`), `app/modules/invariants/service.py` (`_bid_chain`),
`docs/tasks/B09g/report.md`

## The bug
Each bid reads `clock_timestamp()` under the drop lock and stores it as `accepted_at`, which the hash chain
includes. ADR-002 and the `bid_hash_chain` invariant say that accepted bids are in time order: each bid's
`accepted_at` is no earlier than the one before it.

When the database host's clock steps **back** during a drop, the next bid gets an earlier time than the bid
before it. The chain still links, but the invariant fails, and the public log shows a later bid with an earlier
time.

- **Seen:** on 22 Nov 2026 macOS stepped its clock back 120–330 ms four times in one evening, and Docker's VM
  followed. A run of bids at 200/s then failed `bid_hash_chain`. A probe on `main` gives exactly that failure for a
  −121 ms step and nothing without one (B09g).
- **Already safe:** the deadline. `new_deadline` takes the max of the current deadline and now plus the reset, so
  it never goes down.
- **In production** a step back is rarer: chrony slews, and steps only at boot by default. But a VM migration, a
  leap smear or a misconfigured NTP can still step it, and the log is public and permanent.

## Decision for the user: D1 · what a bid's time is after a step back (A is recommended)
- **A: a drop's time never goes back.** Under the drop lock, a bid's time is the later of the database clock and
  the drop's last bid time. The same millisecond is allowed: the chain and the invariant already accept ties.
  - Every check in that bid (the deadline, the phase, `deadline_after`) uses that same time.
  - During a step back of Δ, the drop's time stands still for up to Δ (bids carry the last bid's millisecond). No
    bid is refused, and the order and the public log stay monotonic.
  - Read inside the existing lock statement, so no extra round trip on the hot path.
  - CLAUDE.md rule 2 and ADR-002 change wording: "the database clock, never earlier than the drop's last bid".
    Approving A approves that edit.
- **B: refuse while the clock is behind.** While the database clock is earlier than the drop's last bid, a bid gets
  503 + `Retry-After` and records nothing, until the clock passes it (at most Δ). The times stay true, but bids
  are refused for that moment, perhaps in the final second.
- **C: accept the backward time.** The invariant checks order by `seq` only, and ADR-002 says times can go back by
  a step. Nothing changes for bidders, but the public log can show a later bid with an earlier time, and anyone
  verifying it has to be told why.

Either way: a log line and a metric when the clock is behind the drop's last bid (by how many ms), and
`infra/README.md` guidance for the database host (slew, don't step; alert on a step).

## Acceptance criteria
1. With the database clock stepped back 300 ms in the middle of a drop's bidding, the chain verifies and
   `bid_hash_chain` is clean. The bids behave as D1 decides (A: accepted, times non-decreasing). Failing test
   first: it fails today. The test steps a fake `clock_timestamp()`: a test schema placed before `pg_catalog` in the
   test connection's `search_path`. The plan confirms that shadowing works with asyncpg's prepared statements.
2. The deadline and the phase in a bid use the same time as its `accepted_at`, and `deadline_after` never goes
   down (unchanged).
3. No extra round trip on the bid path: B09c's `test_accepted_bid_statement_count` is unchanged. `make perf
   AB=main` runs on AC power, because the bid path is touched (D2 of B13).
4. The step back is logged and counted, with its size.
5. CLAUDE.md rule 2, ADR-002 and TDD §8.1 say what D1 decides. `contracts/golden/` is untouched. If a core
   function gets golden rows, they're regenerated with `tools/gen_golden.py`, and drop-frontend is told.
6. `infra/README.md` says how the production database host's clock must behave.

## How this task runs
- Spec first (D1). Then `/task B15`.
- Failing test first.
- One review: `concurrency-clock`.
- **Time limit: 1.5 h.**
