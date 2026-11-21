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
- From B05 (migration 0003): `registrations.bids_used` and `spent_santim` may only grow (the bid path only adds
  to them), and a published drop's ladder is frozen, so `fee_ladder_santim[bid_no]` can't change under a drop.
- Play gate: bid calls `limits.assert_can_play` in its transaction and takes **no lock on `user_limits`** (B04 decision 4).
- Rate limits beyond bids (B04 decision 2), on the same Redis limiter. Contract first: 429 `RATE_LIMITED` with `Retry-After` on these routes, plus a CHANGELOG entry.
  - `POST /auth/telebirr`: a generous per-IP limit (carrier NAT puts many users behind one IP), plus a per-process cap on telebirr exchanges in flight, checked before the exchange (over the cap → 503 + `Retry-After`).
  - `POST /auth/refresh`: per session.
  - `/me/*` writes: per user.
  - `POST`/`DELETE /drops/{id}/registrations` (from B05, security review M2): per user. A leave/join loop on a
    free drop moves no money, but each cycle commits two `registered` events that B08 fans out to every socket
    on the drop. **Launch blocker** (B12).
  - Limits come from settings. The client IP is read only from the trusted proxy's forwarded header. If Redis is down, each process falls back to its own in-memory limit: never unlimited, never a 500.

## Acceptance criteria
1. Concurrency test: 500 virtual users × random bids on one drop for 60 s → invariants hold: seq contiguous, no user > 10 bids, each BALANCE bid has exactly one ledger debit, spend ≤ ladder total + entry, deadline never decreases.
2. Bid vs closer race (B07 stub closer): with deadline at T, bids at T−5 ms all succeed or are TOO_LATE consistently; never both "accepted" and "closed before it".
3. `expectedBidNumber` mismatch → `FEE_CHANGED`, not charged.
4. Leader bidding again → `ALREADY_LEADING`.
5. p95 transaction time < 5 ms on a laptop with 200 bids/s (report numbers).
6. Rate limits: going over each limit above returns 429 `RATE_LIMITED` with `Retry-After` and writes nothing. Another IP, session or user is unaffected. A forwarded header from an untrusted peer doesn't change the key. With Redis stopped, the fallback still limits.
