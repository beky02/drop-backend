# B12d — `bid_hash_chain`'s deadlines in full

**Status:** split from B12c at its plan gate (3 Dec 2026, the project-lead's split, the owner's standing approval
of 27 Nov 2026; B12c's plan §0). Done in part: merged into main `9a8326f` (3 Dec 2026), part A: criteria 1, 3, 4
and 5 (part A's reach). The first bid is checked against its ENGINE `drop.started` row (D1; outside dev and test a
drop with bids must have one); each `deadline_after` is recomputed and must equal the stored value (D2, D3);
`deadline_not_last_bid` compares with the recomputed tail; the clock audit rows are read once (B12c concurrency
NIT 1). No contract, migration, golden or perf-path change. Moved to B12i: criterion 2 (the placement's order
checks, the optional warning kind), the optional index check, the optional count and sum of the old gate's
refunds, and the start-row invariant.
**Depends on:** B12c part A (same file and functions: `app/modules/invariants/service.py`, its
`deadline_not_last_bid` and `_deadline_now`).
**Read first:** CLAUDE.md, `app/modules/invariants/README.md` (`bid_hash_chain`, `deadline_not_last_bid`), the
B21d, B21f and B21i reports (the resume's placement), `app/core/clock.py` (`start_deadline`, `new_deadline`,
`resume_deadline`), `tests/property/test_b21d_bid_chain_props.py`

## Goal
The nightly bid chain checks every bid's deadline from the drop's own terms and history, not from values a forger
can raise: the first bid against the start, each `deadline_after` recomputed, and a resume's place and time each
checked on its own. Detection only (no migration, no contract, no perf path).

## Scope
- **The first bid's deadline** (B21d concurrency-clock NIT 4): `_bid_chain` checks none for seq 1. Check it
  against `started_at` + the first reset, or a resume's deadline before it (`_deadline_in_force` with the start as
  bid 0 would do it).
- **The placement, the rest** (B21i plan §1.3–§1.4, report §6): flag each disagreement between a resume's
  `lastSeq` and its time on its own: bid k's `accepted_at` ≤ its following pause's `pausedAt`, and the resume's time
  ≤ bid k + 1's `accepted_at`. That also catches a bid forged to another time that still meets its bound (harmless
  to the outcome). It needs order checks before the first bid and after the last. Optionally, a warning kind for a
  pair whose `resumedAt` differs from `pausedAt + pausedMs` (D2 of B21i: today it extends nothing and goes unseen
  unless a bid needed that resume).
- **`deadline_after` recomputed** (B21i concurrency-clock MINOR 1, report §6.4): `bid_hash_chain` trusts each
  bid's `deadline_after`, which isn't in the hash. A forger who re-hashes a bid's time can also raise the
  `deadline_after` of the bids before it (it never goes down, no hash changes) and get the forgery excused.
  Recompute it as `new_deadline(started, paused_total_at_bid, in_force, accepted_at, phases)`: the paused total at
  bid k + 1 is the `pausedTotalMs` of the last resume with `lastSeq ≤ k`, which B21i's placement makes readable.
  `deadline_not_last_bid` (B12c) then compares `deadline_at` with a recomputed value too.
- **Optional:** an invariant (or a start-up check) that `registrations_user_drop_idx` exists and is valid and
  ready at head (`pg_index.indisvalid`, `indisready`) — B22e concurrency-clock review.

## Acceptance criteria
1. A first bid accepted at or after its deadline in force (the start's, or a resume's before it) is flagged; an
   honest first bid never is (the property file's histories).
2. A resume whose `lastSeq` and time disagree is flagged as such (its own kind or `bid_hash_chain`, the plan
   decides), including before the first bid and after the last.
3. A raised `deadline_after` on an earlier bid no longer excuses a re-hashed later bid: a test of that forgery.
4. The property tests stay exact on honest histories (B21d's and B21i's, and B12c's `deadline_now`), on B21f's
   rows and on rows from before B21f.
5. `make invariants` is green on the seed, on `make seed-drop`'s data and on the B15/B21 clock-step suites'
   states.

**Size:** M–L (~2–3 h). If L at its scope: the first bid and the recompute first, then the order checks and the
warning kind. **Panel:** concurrency-clock. **Owner decisions:** none expected.
