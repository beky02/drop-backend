# B09l — Wallet bounds: what B09c's review found

**Status:** listed from B09c's `concurrency-clock` review (one pass, 23 Nov 2026, on `a071179..task/B09c`).
**Approved 24 Nov 2026** with A on D1–D4 (`plan.md`): findings 1, 3, 4, 5, 7 and 8 are in, finding 6 stays out.
None of the findings breaks a B09c criterion as written. Findings 2 and 5 are defects in B09c's own tests and
are offered to the user as fixes inside B09c (see `docs/tasks/B09c/report.md`). If they aren't fixed there, they
are part of this task. **Finding 2 (criterion 3) is done in B13a (H1):** both chain tests now
require their misses.
**Depends on:** B09c
**Blocks:** `PAID_BIDDING_ENABLED` (finding 3 and the quiet-machine perf A/B), nothing else
**Read first:** CLAUDE.md, `docs/tasks/B09c/report.md` (Review), ADR-015 (A bid never waits for money),
`app/modules/registrations/service.py`, `app/modules/bids/router.py`, `app/shared/ratelimit.py`

## Findings (the reviewer's)

| # | Severity | What | Fix proposed |
|---|---|---|---|
| 1 | Medium | One user's concurrent joins to the same drop with **different** keys all take the drop `FOR SHARE`, then queue on `INSERT … ON CONFLICT DO NOTHING` behind each other's uncommitted insert. With a busy wallet each join waits its 50 ms, 503s and rolls back, and the next one in the queue starts its own 50 ms. The queue wait itself is a fresh wait under the 2 s `lock_timeout`. So the engine's start and the admin commands can wait about N × 55 ms (rate limit 20 per minute: up to about 1.1 s; the lifecycle timeout is 5 s). | A transaction advisory lock on (drop, user) before `lock_for_registration` (as `lock_key` does), or bound the insert the same way. |
| 2 | Low | `test_wallet_chain_never_holds_the_drop` and `test_join_wallet_wait_is_a_true_50_ms_under_a_chain` can pass without ever hitting a wallet miss. The bid test suppresses every outcome, `all([])` is true, the join test doesn't require a 503, and the chain writers suppress their own errors. | Assert the misses: at least one `BUSY` try per trial on average (bid), at least one 503 (join). |
| 3 | Low | A busy-wallet 503 is free and unrecorded, and each request takes the drop up to 3 times. The rate limiter lets the same key be sent again at the per-user bid rate (10/s), so one account can take the drop about 30 times a second with nothing in `bid_attempts`. N colluders make a last-moment honest bid wait about N × 3–5 ms in the queue. ADR-015's "Another bidder's wallet never makes a bid `TOO_LATE`" holds only up to that capacity. | Don't give a 503 the same-request pass, or count each `BUSY` try against the limit. Add per-user `BUSY` metrics or alerts (B12). Soften the ADR wording. |
| 4 | Low | The join test's 75 ms guard (50 + 25) is about 12 ms above the measured maximum (62.6 ms). It can fail under load with nothing wrong, but it can't pass falsely. | Time the hold apart from the 50 ms wait, or report a flake rather than widen the guard silently. |
| 5 | Low | `tests/contract/test_b09j_bodies.py` compares versions as text (`"0.9.0" >= "0.10.0"` is true). | Compare `tuple(map(int, v.split(".")))`. |
| 7 | Info | `BidTimings.tx_ms` / `hold_ms` describe the deciding try only. A busy bidder's earlier tries and pauses (about 70 ms) are left out, so B12 latency dashboards built on `tx_ms` will under-report them. The HTTP metrics show them. | Add the request's total to `BidTimings`, or document it in B12. |
| 8 | Info | `test_a_held_wallet_is_busy_within_the_bound[50]` uses one holder (the chain test covers the per-statement bound). The `statement_timeout` restore is tested with the bid's options, not the join's real ones (savepoint, replay lookup). A miss inside a savepoint is correct by Postgres semantics, but untested. | Add a join-options restore test. |

Finding 6 (criterion 4's perf A/B wasn't on a quiet machine) is in B09c's report as its own follow-up: rerun
`test_bid_tx_p95_under_5ms_at_200_per_s` and `test_bid_http_p95_reported`, `main` against B09c, with Chrome and the
frontend dev server closed, before `PAID_BIDDING_ENABLED`.

## Acceptance criteria (draft, for the plan to confirm)

1. N concurrent joins of one user to one drop, each with a busy wallet, hold the drop for at most about one 50 ms
   bound in total, not N of them (finding 1).
2. A busy wallet's 503 can't be used to take a drop's lock more than a bounded number of times per second per
   account, and ADR-015 states that bound (finding 3).
3. B09c's chain tests fail if no wallet miss happens (finding 2), unless B09c fixed it.
