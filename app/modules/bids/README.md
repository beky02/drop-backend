# modules/bids

The bid transaction (TDD §5.2), idempotent attempts, the private `you` events. Owns `bids` and `bid_attempts`
(both append-only). **Task:** B06 · **Status:** done. Import `app.modules.bids.interface` only.

| Route | What |
|---|---|
| `POST /drops/{dropId}/bids` | `{expectedBidNumber, useFreeToken?}` (exact; `useFreeToken` ignored since B18a) + `Idempotency-Key` → 201 `BidAccepted`, or 409 with the first failing code: `NOT_LIVE`, `TOO_LATE` + `lateByMs`, `ALREADY_LEADING`, `NOT_REGISTERED`, `NO_BIDS_LEFT`, `FEE_CHANGED`, `EXCLUDED`, `ON_BREAK` + `breakUntil`, `INSUFFICIENT_FUNDS` + `shortfallSantim`, `LIMIT_REACHED_DAILY`/`_MONTHLY` (`ON_BREAK` and `LIMIT_REACHED_*` not while safer play is off, B20c). `FLAG_OFF` comes first (pre-check) or at payment. 401/403 (consent), 404, 422, 429, 503. |

**Before any transaction** (`router.py`, then `service.place_bid`):
1. `ConsentedUserDep`; the body and the key (422).
2. Rate limits (ADR-011): 10 bids/s per user across drops, then 1 per 700 ms per user per drop. A retry with the
   same key passes the per-drop rule. 429 writes nothing.
3. `status_cache.FINAL_SEEN`: a drop this process saw CLOSED or later (from a decision under the lock) →
   `NOT_LIVE` without the lock. Only final statuses (`core.bidding.FINAL_STATUSES`) are cached: they never
   change.
4. The 5 s flag cache: `PAID_BIDDING_ENABLED` → `FLAG_OFF`, for every bid (B18a: paid bids only, O36). Then
   **the production guard** (B20d, ADR-021 §4): `BidCommand.paid_play_allowed` (`Settings.paid_play_allowed`, the
   router passes it on each request) False, production (fail closed) with safer play off → `FLAG_OFF` too,
   whatever the flag row says, recorded under the key as the flag's refusal is (a key's stored decision replays),
   and logged `paid_play.guard_refused` (route, drop id). Every `BidCommand` in `app/` passes it (a structural test).
5. On a pooled connection: `users.bid_identity` (handle, phone mask if opted in).

**The locked transaction** (`tx()`, `lock_timeout` 2 s). Ten round trips while the drop row is held:
1. The stored answer for (user, key), with the DB clock as `received_at` → replay it, or 422 for another body.
2. `drops.lock_for_bid` (`FOR UPDATE`) with the drop's time floor (B21f: `drops.time_floor_at`, the time of its
   latest start, bid, pause or resume; current after a lock wait, as `last_seq` is); 404 for missing/DRAFT.
3. `registrations.lock_for_bid` (`FOR UPDATE`) + the DB clock in the same statement. The bid's one `now` is
   `core.clock.bid_now`: the later of the clock and that floor (B15, B21f, ADR-002), so times along the chain
   never go down, and never back across a resume. After a step back of the database clock the drop's time
   stands still (bids carry the floor's millisecond) until the clock catches up; the bid moves the floor to
   `now`; `BidTimings.clock_behind_ms` and a `bids.clock_behind` log line (after the transaction) say by
   how much. Nobody else can hold that registration while the drop is locked, so it never waits.
4. `core.bidding.check_drop`, `check_member`, then `limits.read_for_bid` (one unlocked read of `user_limits`,
   B04 decision 4) and `BidLimits.check_play(now, safer_play=…)`. **Safer play off** (B20c, ADR-021 §3:
   `BidCommand.safer_play`, the `SAFER_PLAY_ENABLED` setting the router passes): no `ON_BREAK` (`EXCLUDED` still
   answers), and step 6 counts the fee without a limit check (never `LIMIT_REACHED_*`); the bidder's `you` shows a
   break still running (`BidLimits.break_at`), as `/me` does.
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

**The decision ceiling (B21c, contract 0.13.20).** A bid is decided within `bid.decisionCeilingMs` (3000,
`settings.bid_decision_ceiling_ms`) of being taken up, or answered 503 `INTERNAL` + `Retry-After: 1` with nothing
stored (no attempt, bid, ledger row or projection change: the transaction rolled back), so its retry with the same
key is decided afresh. `service.Ceiling` comes from the route's first dependency (`router._ceiling`: FastAPI solves
dependencies in declaration order, so it starts before the session's check and its pool checkout; only the body's
read comes first), on the process's monotonic clock: it bounds the work and decides nothing (every deadline stays
on the database clock).
- Each try's transaction, once its connection is checked out, takes the time left: none → the 503 at once; else
  step 1's query also runs `set_config('statement_timeout', '<left>ms', true)` (`repo.find`'s bounded form, a bind
  parameter, so one prepared statement: no round trip of its own), so every later statement, the drop row's wait
  above all, ends by the ceiling. A 57014 is that 503 (never the shared handler's 500), with
  `BidTimings(outcome="BUSY", reason="CEILING")`. While more than 2 s are left, the 2 s `lock_timeout` fires
  first: the shared handler's 503, now with reason `LOCK_TIMEOUT`.
- In-process checks, free: no COMMIT begins after the ceiling (the last step inside the transaction rolls it back),
  a rejection isn't recorded after it (checked before its transaction, after the checkout and before COMMIT),
  and a busy wallet's retry isn't tried when its pause would end past it (before the B09l gate: no rate-limit hit
  spent). The rejection's own transaction keeps the 2 s `lock_timeout` (its one wait, a same-key insert in flight,
  ends in a replay of that request's answer): one from the time left would be a new SQL text, so a new prepared
  statement, per value.
- **Limits:** the timeout is per statement, not per transaction: every statement after the key lookup gets the
  full `left` read there (the COMMIT too). So no decision is begun after the ceiling, but its answer can end after
  it: a COMMIT that began in time, a rejection's insert (it waits at most the 2 s `lock_timeout`, then the record
  is rolled back if the ceiling passed), any slow statement (an I/O or CPU stall, up to `left` each), a second wait
  inside the locked part (only a key reused on another drop at that moment: the `bid_attempts` unique index; the
  registration never waits, every writer takes the drop first; the wallet is NOWAIT; `spend_counters` writers hold
  the wallet), and pool checkouts (bounded by `DB_POOL_TIMEOUT_S`, 2 s, B12; not cut mid-wait, the time left is
  read after them). The contract says so (0.13.20). A bid that gets the drop row with its ceiling passed lets it go
  at once; a try with under `MIN_TRY_MS` (10 ms) left isn't started.
- **A same-key repeat while the first runs** gets the first's decision once it commits (the UNIQUE key: its
  `ALREADY_LEADING`'s record conflicts, or its insert does, and both replay), or is decided afresh if the first
  timed out (it stored nothing). `tests/concurrency/test_bid_ceiling.py` forces both.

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
handle) and a cancel the bids to refund (`bids_for_refund`), both under the caller's drop lock. (B21b gave a pause
the last bid's time, `bid_accepted_at`; B21f removed it: the drop's stored time floor comes with the drop lock.) Final statuses
never become LIVE again in the database either (migration 0005 `drops_status_guard`), so the status cache can't
go stale.

**B08:** `feed.recent_bids(conn, drop_id, limit=20)`: the drop's last bids, oldest first (`seq`, `user_id`, the
hashed `handle`, `accepted_at`), for the live snapshot, unlocked, on the UNIQUE `(drop_id, seq)` index. The
gateway builds the snapshot's `you` with `you_payload`, labelled with the snapshot's seq and leader. It forwards
`bid` and `you` outbox payloads unchanged plus `serverTime`, coalescing `bid` per drop (at most one message per
200 ms: `fromSeq` + `recentBids`) and never sending a socket a `you` older than its last.
