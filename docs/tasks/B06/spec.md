# B06 — Bid transaction

**Depends on:** B05  
**Read first:** CLAUDE.md, docs/tdd.md (sections named below), contracts/

## Goal
The hot path from TDD §5.2: correct under heavy concurrency, never double-charges, never accepts late bids.

## Scope
- `POST /drops/{id}/bids` with pre-checks outside the tx (JWT, flags, Redis rate limit 1 bid/user/drop/700 ms, cached LIVE status) and the locked transaction exactly as TDD §5.2 (drop → registration → free_token/wallet → spend_counters), using `core.clock.new_deadline` with DB `clock_timestamp()`.
- Reject codes per contract; rejections recorded in `bid_attempts` in their own small tx; `TOO_LATE` includes `lateByMs`.
- Hash chain: `bids.hash = core.hashchain.hn(...)`; `drops.last_bid_hash` updated.
- Outbox `bid` event (+ private `you` for bidder and the previous leader).

## Acceptance criteria
1. Concurrency test: 500 virtual users × random bids on one drop for 60 s → invariants hold: seq contiguous, no user > 10 bids, each BALANCE bid has exactly one ledger debit, spend ≤ ladder total + entry, deadline never decreases.
2. Bid vs closer race (B07 stub closer): with deadline at T, bids at T−5 ms all succeed or are TOO_LATE consistently; never both "accepted" and "closed before it".
3. `expectedBidNumber` mismatch → `FEE_CHANGED`, not charged.
4. Leader bidding again → `ALREADY_LEADING`.
5. p95 transaction time < 5 ms on a laptop with 200 bids/s (report numbers).
