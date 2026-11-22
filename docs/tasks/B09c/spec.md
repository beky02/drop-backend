# B09c — A bid never stalls a drop for its bidder's wallet

> **B09g (22 Nov 2026):** there are no returns. What holds a bidder's wallet is a top-up, a waiting payment's
> credit or a drop's refunds.

**Depends on:** B09
**Blocks:** `PAID_BIDDING_ENABLED`
**Read first:** CLAUDE.md, TDD §5.2, ADR-002, ADR-015, `docs/tasks/B09/review-2.md`, the bids and wallet READMEs

## Goal
Nobody can decide an auction by keeping their own wallet busy while their bid holds the drop.

## The bug
`lock_wallet(wait_ms=50)` bounds each lock wait, not the statement. A chain of writers on the wallet gives every
wait a fresh 50 ms: reproduced at f1f63be, 224–275 ms in 20 of 20 trials. The reviewer turned it into an honest
TOO_LATE in 2 of 12 runs.

## Decision for the user: R13
A true 50 ms still lets ten colluding accounts hold a drop for about half a second.
- **A (recommended):** never wait while holding the drop (`NOWAIT`). On a miss release the drop, retry twice
  after short pauses, then 503. A join gets a true 50 ms bound.
- **B:** a true 50 ms wall-clock bound in one round trip (a database function). Joins unchanged.

## Scope
- The bid's wallet wait (K2-3), as R13 decides.
- The join's wallet wait while it holds the drop `FOR SHARE` (K2-9), as R13 decides.
- ADR-015 states the trade-off: a big cancel holds its registrants' wallets, so their bids elsewhere get 503.
- Contract wording of the bid 503 if R13 changes it.

## Acceptance criteria
1. Under a chain of at least six writers on the bidder's wallet, the time the bid holds the drop for it is within
   R13's bound in every trial (not "under 1 s").
2. An honest bid sent before the deadline is never TOO_LATE because of another bidder's busy wallet, with several
   colluding accounts as far as R13 allows.
3. A busy wallet gives 503 + `Retry-After`, records nothing, and the same key works afterwards.
4. The hot path gains no round trip. `test_bid_tx_p95_under_5ms_at_200_per_s` and the bid HTTP guard are compared
   with `main` on a quiet machine, numbers in the report.
5. Joins behave as R13 decides.

## How this task runs (agreed 22 Nov 2026, after B09's two review rounds)
- **Decision first:** R13 is asked in this task's plan, alone, before any code that depends on it.
- **Failing test first**, starting from `test_n3_*` in `docs/tasks/B09/probes/concurrency.py.txt`. It must fail on the behaviour, not on a missing name.
- **One reviewer, one pass:** `concurrency-clock`, on this task's diff. Anything new it finds becomes a listed task, not
  another round. If it shows that a criterion below isn't met, that is reported to the user.
- **Time limit: 1 h.** At the limit, stop and report, done or not.
- Small commits that each pass. Migrations 0006 and 0007 are never edited: new schema takes the next free number.
  B09's six fixes share files, so they run one at a time.
