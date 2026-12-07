# modules/registrations

Owns `registrations`. Join with the entry fee (TDD §5.5), leave, my state in a drop, counts.
**Task:** B05, B20a (join while live), B20b (the entry-fee tick), B23b (bid receipts on `/me`) · **Status:** done. Import `app.modules.registrations.interface` only.

| Route | What |
|---|---|
| `POST /drops/{dropId}/registrations` | Join. Optional body `{acknowledgeNonRefundable: true}` (B20b, `JoinIn`; not hashed). 201 `JoinResult`; a same-key retry replays the stored 201; another key on an existing registration → 200 (`ALREADY_JOINED`, current balance). 409 `FLAG_OFF` / `JOIN_CLOSED` / `EXCLUDED` / `ON_BREAK` + `breakUntil` / `ENTRY_FEE_ACK_REQUIRED` / `INSUFFICIENT_FUNDS` + `shortfallSantim` / `LIMIT_REACHED_*`, in that order; `ON_BREAK` and `LIMIT_REACHED_*` not while safer play is off (B20c). |
| `DELETE /drops/{dropId}/registrations` | Leave while open and unpaid → 204 (also when not registered). Paid or with bids → 409 `CANNOT_LEAVE_PAID`; registration closed → 409 `JOIN_CLOSED`. |
| `GET /drops/{dropId}/me` | `MyDropState`. `spentSantim` = entry + bid fees (`core.fees.gross_spend`, B22g); `nextFeeSantim` from `core.fees.next_fee`. A REFUNDED registration counts as not registered. `bids` (B23b): the caller's own receipts, oldest first (`service.my_drop`, `repo.my_bids`: at most 10 rows by `bids (drop_id, user_id)`), read in the same READ ONLY snapshot as the rest, so it has `bidsUsed` items; `[]` without a query when `bidsUsed` is 0 (not registered, REFUNDED, before the first bid). The WS `you` (`member_state`) carries none. |

**Join while live (B20a, ADR-019 §1):** open while SCHEDULED from `registration_opens_at` (also past `start_at`
until the engine starts the drop) and while LIVE before `deadline_at`; closed while PAUSED, CANCELLED or over
(`core.schedule.join_open`, also `DropSummary.joinOpen`).

**Join, one try per transaction** (`service.join(engine, …, may_retry)`, at most 3 tries). Any rejection rolls
the try back: no registration, ledger entry, counters, outbox event or stored key.
0. **The join gate (B09l):** `repo.try_lock_join`, an advisory lock on (drop, user) that is never waited for,
   the first lock taken. If another join of this user to this drop holds it, whatever its key → 503 +
   `Retry-After: 1` at once: nothing charged or stored, the drop never touched. So one user's joins hold the drop
   for one 50 ms wallet wait, not one each. A same-key one gets the stored answer when it retries.
1. Idempotency-Key replay (after `lock_key`, which orders one key on two drops). The request hash uses the
   concrete path, so one key on two drops → 422.
2. (B20a) The user's registration, unlocked: ACTIVE → 200 `ALREADY_JOINED`, before every 409, as the contract
   orders them (a REFUNDED one goes on to the checks below, which refuse it: its drop is over; the INSERT's
   conflict, REFUNDED → `JOIN_CLOSED` (plan D14), is the backstop). Unlocked, so a stored 200 is the answer as of
   that read: a leave or a cancel's refund committing meanwhile isn't seen, and a replay returns that 200 (both
   orders are valid and no money moves; a share lock here would bring share lockers back onto live drops).
3. Unlocked pre-check (`drops.peek_registration`): a paid entry with `PAID_BIDDING_ENABLED` OFF → `FLAG_OFF`
   (the ADR-009 trigger is the backstop for a flag switched after it), then (B20d) a paid entry where paid play
   isn't allowed → `FLAG_OFF`, then closed → `JOIN_CLOSED`, all without the drop lock, so joins sure to fail (past
   0:00, paused) never queue on the drop row. **The production guard** (B20d, ADR-021 §4): `join(…,
   paid_play_allowed=)` is `Settings.paid_play_allowed`, passed by the router on each request; False (production,
   fail closed, with safer play off) refuses a paid entry here and again on the locked row's fee (step 4), after the
   key's replay and `ALREADY_JOINED`, writing nothing, and logs `paid_play.guard_refused` (route, drop id). A free
   entry goes through.
4. `drops.lock_for_registration`: **`FOR SHARE` before the start time, `FOR UPDATE` from it**
   (`core.schedule.join_exclusive`, B20a D1: a new `FOR SHARE` is granted ahead of a waiting `FOR UPDATE`, so
   share-locking live joins could starve the bids, the close and the start; `FOR UPDATE` requests queue in turn).
   Then the DB clock: exclusive, `repo.join_clock` (the clock and the user's row `FOR KEY SHARE NOWAIT`, one
   statement; `now = core.clock.bid_now` on the drop's time floor, read with the drop lock: B15, B21f; a join
   writes no floor), also for a share lock that found the
   drop LIVE (it peeked just before the start); else `db_now_ms`. Open again under
   the lock: this check decides (O31: a join that lost to the close, or met 0:00, is `JOIN_CLOSED`).
5. `limits.assert_can_play`: `EXCLUDED`, then `ON_BREAK`. **No lock on `user_limits`** (B04 decision 4).
   **Safer play off** (B20c, ADR-021 §3: `join(…, safer_play=)`, the `SAFER_PLAY_ENABLED` setting the router
   passes): this check and step 3's answer `EXCLUDED` only, and the entry fee is counted in `spend_counters`
   without a limit check (never `LIMIT_REACHED_*`).
   (B20b) The tick is checked before the drop lock: an account that hasn't acknowledged once (read unlocked,
   `users.interface.entry_fee_acknowledged`; a set tick never changes) and a join without the body is sure to
   fail, so it is answered there, as step 3's are: `assert_can_play` at the peek's clock (`EXCLUDED`,
   `ON_BREAK` first), then `ENTRY_FEE_ACK_REQUIRED`, a free entry's too, never queueing on the drop row.
6. `INSERT … ON CONFLICT DO NOTHING RETURNING registered_at`, with `registered_at` = the decision time (before
   the drop's `started_at` for a join before the start, before the deadline it beat for a live one). Not ticked:
   `users.interface.acknowledge_entry_fee(…, registered_at)` records it with this registration (the user's row
   `FOR NO KEY UPDATE NOWAIT`, once per account); any later refusal rolls it back, so only a join that registers
   records it (B20b plan D3). A held row is a busy try, retried as below.
7. Fee > 0: `wallet.spend(ENTRY_FEE_DEBIT, REGISTRATION, drop_id, "entry:<drop_id>", now)`. That locks the wallet
   and then the day/month spend counters, so entry fees count toward the limits. Then link the entry
   (`entry_fee_santim`, `entry_ledger_entry_id`). Shared: B09c's true 50 ms wallet wait in a savepoint, then 503.
   Exclusive: `NOWAIT` and no savepoint, as a bid's.
8. Outbox `registered` on `drop.<id>`: `{type, dropId, seq, registeredCount}` (`seq` = the drop's `last_seq` under
   the lock, also while LIVE). The gateway adds `serverTime` (B08). Counts can lag when joins commit at the same
   moment; REST and the snapshot are exact.
9. Store the response.

**A join holding the drop `FOR UPDATE` never waits on anything else** (B20a): a busy wallet or user row (a
rename's `FOR UPDATE`) rolls the whole try back, so the drop is free during the pause, then tries again after
20 ms and 50 ms (the bid path's pauses), each retry first a hit of the join limit (`may_retry`, B09l's rule),
then 503 + `Retry-After: 1`, nothing charged or stored. A late join is still an INSERT whose foreign-key check
takes KEY SHARE on the user's row, so B16e's rename re-read stays final (`modules/users` README, NIT 7); a live
join just doesn't wait for it while it holds the drop.

Lock order: drop (share, or update from the start time) → registration → wallet → spend_counters (CLAUDE.md rule
3); the user's row only ever NOWAIT under the drop (B20a's KEY SHARE, B20b's tick). Before the drop, only
advisory locks: the join gate, which never waits, then `lock_key` (user, key), which does. No audit row: the global
audit lock would serialise joins, and the ledger entry plus the registration are the record. The DB guard
(0003 `registrations_write_guard`) makes the entry fee link write-once and refuses a link to anyone else's
debit.

`interface`: `counts`, `registered_among`, `admin_stats` (ACTIVE count and entry + bid fees per drop),
`entry_key`, and `detail_counts` (B36: the drop detail's ACTIVE count and `joinedLastHour`, the joins in the 60
minutes up to the caller's `db_now_ms`, from one statement).

**Bids** (B06, called by `modules/bids`):
- `lock_for_bid(conn, drop_id, user_id) -> (MemberForBid, clock)`: the registration `FOR UPDATE` and the DB
  clock in one statement, under the caller's drop lock (nobody else can hold the row then, so it never waits).
  The bid's floor (B15: its `now` is never earlier) comes with the drop lock since B21f, the drop's stored time
  floor; this statement no longer reads the last bid. A missing or REFUNDED registration → `registered=False`.
- `record_bid(conn, drop_id, user_id, bid_number, balance_fee)`: `bids_used = bid_number` (only from
  `bid_number - 1`), `spent_santim += balance_fee` (0 for a token bid: the `registration_spent_mismatch`
  invariant counts BALANCE bids only).
- `member_state(conn, drop_id, user_id, ladder)`: `my_state` without re-reading the drop (the `you` events).
- Join and leave share one per-user rate limit (ADR-011), checked before the transaction.

**Cancel** (B07, called by `modules/lifecycle`; the old funding gate's postpone too, until B25a): `lock_for_refund(conn, drop_id)` (ACTIVE rows `FOR
UPDATE` in user-id order, with `registered_at` = when the entry fee was charged to the limits) and
`mark_refunded` (after the entry refund: 0003 guard; `bids_used` / `spent_santim` stay). My drops (B22b, `users/my_drops.py`)
reads a REFUNDED row's `entry_fee_santim + spent_santim` as its refund: mark a row REFUNDED only after all of its
refunds (the lifecycle README, B22b). `count_active` (the old funding gate's count; unused since B25a). A
REFUNDED registration is final.

**B09:** an Idempotency-Key a top-up has claimed is 422 here. **B09c:** a join before the start time waits a true
50 ms in all for its wallet (`JOIN_WALLET_WAIT_MS`, `spend(wallet_wait_ms=50)`): it holds the drop `FOR SHARE`,
which the engine's start and the admin commands wait for. Then 503 + `Retry-After`, nothing charged or stored; the
same key works later. From the start time on (B20a) it never waits: `NOWAIT` and two retries, as above.

`MyDropState.maxBids` and the `you` events' `maxBids` (B20a) are the ladder's length; NO_BIDS_LEFT comes there.

**B10:** `registrant_ids(conn, drop_id, status=ACTIVE|REFUNDED)`: who to remind or tell the result (ACTIVE) and
who gets a postpone / cancel notice (REFUNDED). Reads no PII.
