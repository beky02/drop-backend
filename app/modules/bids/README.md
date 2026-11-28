# modules/bids

The bid transaction (TDD §5.2), idempotent attempts, the private `you` events. Owns `bids` and `bid_attempts`
(both append-only). **Task:** B06 · **Status:** done. Import `app.modules.bids.interface` only.

| Route | What |
|---|---|
| `POST /drops/{dropId}/bids` | `{expectedBidNumber, useFreeToken?}` (exact; `useFreeToken` ignored since B18a) + `Idempotency-Key` → 201 `BidAccepted`, or 409 with the first failing code: `NOT_LIVE`, `TOO_LATE` + `lateByMs`, `ALREADY_LEADING`, `NOT_REGISTERED`, `NO_BIDS_LEFT`, `FEE_CHANGED`, `EXCLUDED`, `ON_BREAK` + `breakUntil`, `INSUFFICIENT_FUNDS` + `shortfallSantim`, `LIMIT_REACHED_DAILY`/`_MONTHLY`. `FLAG_OFF` comes first (pre-check) or at payment. 401/403 (consent), 404, 422, 429, 503. |

**Before any transaction** (`router.py`, then `service.place_bid`):
1. `ConsentedUserDep`; the body and the key (422).
2. Rate limits (ADR-011): 10 bids/s per user across drops, then 1 per 700 ms per user per drop. A retry with the
   same key passes the per-drop rule. 429 writes nothing.
3. `status_cache.FINAL_SEEN`: a drop this process saw CLOSED or later (from a decision under the lock) →
   `NOT_LIVE` without the lock. Only final statuses (`core.bidding.FINAL_STATUSES`) are cached: they never
   change.
4. The 5 s flag cache: `PAID_BIDDING_ENABLED` → `FLAG_OFF`, for every bid (B18a: paid bids only, O36).
5. On a pooled connection: `users.bid_identity` (handle, phone mask if opted in).

**The locked transaction** (`tx()`, `lock_timeout` 2 s). Ten round trips while the drop row is held:
1. The stored answer for (user, key), with the DB clock as `received_at` → replay it, or 422 for another body.
2. `drops.lock_for_bid` (`FOR UPDATE`); 404 for missing/DRAFT.
3. `registrations.lock_for_bid` (`FOR UPDATE`) + the DB clock and the drop's last bid time in the same
   statement. The bid's one `now` is `core.clock.bid_now`: the later of the clock and the last bid's time
   (`started_at` before the first bid; B15, ADR-002), so times along the chain never go down. After a step back
   of the database clock the drop's time stands still (bids carry the last bid's millisecond) until the clock
   catches up; `BidTimings.clock_behind_ms` and a `bids.clock_behind` log line (after the transaction) say by
   how much. Nobody else can hold that registration while the drop is locked, so it never waits.
4. `core.bidding.check_drop`, `check_member`, then `limits.read_for_bid` (one unlocked read of `user_limits`,
   B04 decision 4) and `BidLimits.check_play(now)`.
5. (Until B18a, a token step: gone. Free tokens are never spent; every bid pays its ladder fee.)
6. Balance: `wallet.spend(BID_DEBIT, BID, bid_id, "bid:<bid_id>", now, limits=…, savepoint=False,
   fresh_key=True, wallet_wait_ms=0)`. The drop is held, so the bid never waits for its bidder's wallet (B09c,
   R13 = A): `NOWAIT`, the same one statement. A busy wallet (a top-up landing, a waiting payment credited, a
   bid or join in another drop, a cancel's refunds) is `WalletBusyError`: the transaction rolls back, freeing
   the drop, and `place_bid` tries again after 20 ms and 50 ms (`BID_WALLET_RETRY_PAUSES_MS`), holding nothing
   in between. After the third miss: 503 + `Retry-After`, nothing recorded. Each try reads its own `now` under
   the drop lock, so one that runs after the deadline is `TOO_LATE`; `received_at` stays the first try's.
   Each miss emits `BidTimings(outcome="BUSY")`. **B09l:** each retry first takes another hit of the per-user
   bid limit (`place_bid(may_retry=…)`, which the router passes; between tries, outside any transaction), since
   it takes the drop again. Refused → that 503 at once, the try's timing with reason `RETRY_LIMITED`. So an
   account takes drop locks at most `RATE_LIMIT_BID_USER_COUNT` times per window, busy wallet or not (ADR-015).
   Wallet lock, ledger row, wallet, then both counters in one statement. A DRF01 (flag switched off since the
   pre-check) → `FLAG_OFF`.
7. `core.clock.new_deadline` + `phase_index`, `core.hashchain.hn` (prev = `last_bid_hash` or `genesis_hash`, or
   `h0` of the frozen terms when the start didn't set it; then stored: plan D6).
8. `registrations.record_bid` (`bids_used`; `spent_santim` += the fee),
   `drops.record_bid` (seq, leader, deadline, chain head).
9. One statement: the `bids` row, the outbox `bid` event (`drop.<id>`) and the bidder's `you` (`user.<id>`), and
   the ACCEPTED attempt with its 201 body. COMMIT.

No network calls, logging or audit rows inside it.

**Rejections** roll the whole transaction back, then a separate small transaction records the REJECTED attempt
with its 409 body (`ON CONFLICT DO NOTHING`; on a conflict the stored answer is returned). 401/403/404/422/429/503
are never recorded (plan D2). **A key's first decision is final** (plan D1): a retry returns the stored 201 or
409. Concurrent same-key requests need no lock of their own: the UNIQUE `(user_id, idempotency_key)` decides,
and the loser returns the winner's answer (an accepted loser's transaction rolls back on the unique violation:
never a second charge).

**After commit:** `metrics.emit(BidTimings)` (tx time, lock wait, hold; replays too, after their read-only
transaction; one per try: `try_number` 1–3, and `request_ms`, the request's time so far with earlier tries and
pauses, B09l), then, once the response is on its way (a Starlette background task), the previous leader's `you`
(`you.you_payload`, one small transaction; a failure is logged and never fails the bid).

`interface`: `you_payload` (B08 builds the snapshot's `you` with it), `BidTimings`, `add_observer` /
`remove_observer` (B12: OpenTelemetry).

`you` events carry the bid's `seq`. Two bids committing close together can write them out of order, so a client
applies a `you` only if its `seq` isn't older than the last one it applied (B08 note).

Performance (criterion 5, see `docs/tasks/B06/report.md`): about 4–5 ms of drop-row hold time on this laptop,
which is just under 200 bids/s. The p95 < 5 ms target (lock wait included) is not met here; B12 has the gap plan.

**B07:** `lifecycle.py` gives the engine the winning bid (`winning_bid`: the `seq = last_seq` bid with its hashed
handle) and a cancel the bids to refund (`bids_for_refund`), both under the caller's drop lock. B21b: a pause the
last bid's time (`bid_accepted_at`, one row on `UNIQUE (drop_id, seq)`), the floor of the drop's time. Final statuses
never become LIVE again in the database either (migration 0005 `drops_status_guard`), so the status cache can't
go stale.

**B08:** `feed.recent_bids(conn, drop_id, limit=20)`: the drop's last bids, oldest first (`seq`, `user_id`, the
hashed `handle`, `accepted_at`), for the live snapshot, unlocked, on the UNIQUE `(drop_id, seq)` index. The
gateway builds the snapshot's `you` with `you_payload`, labelled with the snapshot's seq and leader. It forwards
`bid` and `you` outbox payloads unchanged plus `serverTime`, coalescing `bid` per drop (at most one message per
200 ms: `fromSeq` + `recentBids`) and never sending a socket a `you` older than its last.

**B09:** `labels.bid_labels(conn, user_id, bid_ids)`: the drop and number of the user's own bids, for wallet history
labels (read only, unlocked).
