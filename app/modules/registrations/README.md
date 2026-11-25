# modules/registrations

Owns `registrations`. Join with the entry fee (TDD §5.5), leave, my state in a drop, counts.
**Task:** B05 · **Status:** done. Import `app.modules.registrations.interface` only.

| Route | What |
|---|---|
| `POST /drops/{dropId}/registrations` | Join. 201 `JoinResult`; a same-key retry replays the stored 201; another key on an existing registration → 200 (`ALREADY_JOINED`, current balance). 409 `JOIN_CLOSED` / `INSUFFICIENT_FUNDS` + `shortfallSantim` / `LIMIT_REACHED_*` / `EXCLUDED` / `ON_BREAK` + `breakUntil` / `FLAG_OFF`. |
| `DELETE /drops/{dropId}/registrations` | Leave while open and unpaid → 204 (also when not registered). Paid or with bids → 409 `CANNOT_LEAVE_PAID`; registration closed → 409 `JOIN_CLOSED`. |
| `GET /drops/{dropId}/me` | `MyDropState`. `spentSantim` = entry + bid fees; `nextFeeSantim` from `core.fees.next_fee`. A REFUNDED registration counts as not registered. |

**Join, in one transaction** (`service.join`). Any rejection rolls everything back: no registration, ledger
entry, counters, outbox event or stored key.
0. **The join gate (B09l):** `repo.try_lock_join`, an advisory lock on (drop, user) that is never waited for,
   the first lock taken. If another join of this user to this drop holds it, whatever its key → 503 +
   `Retry-After: 1` at once: nothing charged or stored, the drop never touched. So one user's joins hold the drop
   for one 50 ms wallet wait, not one each. A same-key one gets the stored answer when it retries.
1. Idempotency-Key replay (after `lock_key`, which orders one key on two drops). The request hash uses the
   concrete path, so one key on two drops → 422.
2. Unlocked pre-check (`drops.peek_registration`): already closed → `JOIN_CLOSED` with no lock.
3. `drops.lock_for_registration` (`FOR SHARE`), then the DB clock. Open = SCHEDULED and
   `registration_opens_at <= now < start_at` (`core.schedule.registration_open`); this check decides.
4. Paid entry with `PAID_BIDDING_ENABLED` OFF → `FLAG_OFF`. The ADR-009 trigger is the backstop for a stale read.
5. `limits.assert_can_play`: `EXCLUDED`, then `ON_BREAK`. **No lock on `user_limits`** (B04 decision 4).
6. `INSERT … ON CONFLICT DO NOTHING`, with `registered_at` = the decision time (so every row has
   `registered_at < start_at`). On a conflict: replay again (a same-key retry we just waited for), a REFUNDED row
   → `JOIN_CLOSED` (plan D14), else 200.
7. Fee > 0: `wallet.spend(ENTRY_FEE_DEBIT, REGISTRATION, drop_id, "entry:<drop_id>", now)`. That locks the wallet
   and then the day/month spend counters, so entry fees count toward the limits. Then link the entry
   (`entry_fee_santim`, `entry_ledger_entry_id`).
8. Outbox `registered` on `drop.<id>`: `{type, dropId, seq, registeredCount}`. The gateway adds `serverTime`
   (B08). Counts can lag when joins commit at the same moment; REST and the snapshot are exact.
9. Store the response.

Lock order: drop (share) → registration → wallet → spend_counters (CLAUDE.md rule 3). Before the drop, only
advisory locks: the join gate, which never waits, then `lock_key` (user, key), which does. No audit row: the global
audit lock would serialise joins, and the ledger entry plus the registration are the record. The DB guard
(0003 `registrations_write_guard`) makes the entry fee link write-once and refuses a link to anyone else's
debit.

`interface`: `counts`, `registered_among`, `admin_stats` (ACTIVE count and entry + bid fees per drop) and
`entry_key`.

**Bids** (B06, called by `modules/bids`):
- `lock_for_bid(conn, drop_id, user_id) -> (MemberForBid, clock, last_bid_at)`: the registration `FOR UPDATE`,
  the DB clock and the drop's last bid time (B15: the bid's `now` is never earlier) in one statement, under the
  caller's drop lock (nobody else can hold the row then, so it never waits). The statement starts after the
  drop lock was granted, so its snapshot has every committed bid. A missing or REFUNDED registration →
  `registered=False`.
- `record_bid(conn, drop_id, user_id, bid_number, balance_fee)`: `bids_used = bid_number` (only from
  `bid_number - 1`), `spent_santim += balance_fee` (0 for a token bid: the `registration_spent_mismatch`
  invariant counts BALANCE bids only).
- `member_state(conn, drop_id, user_id, ladder)`: `my_state` without re-reading the drop (the `you` events).
- Join and leave share one per-user rate limit (ADR-011), checked before the transaction.

**Postpone / cancel** (B07, called by `modules/lifecycle`): `lock_for_refund(conn, drop_id)` (ACTIVE rows `FOR
UPDATE` in user-id order, with `registered_at` = when the entry fee was charged to the limits) and
`mark_refunded` (after the entry refund: 0003 guard; `bids_used` / `spent_santim` stay). `count_active` for the
funding gate. A REFUNDED registration is final, and the drop never reopens: a new date is a new drop.

**B09:** an Idempotency-Key a top-up has claimed is 422 here. **B09c:** a join waits a true 50 ms in all for its
wallet (`JOIN_WALLET_WAIT_MS`, `spend(wallet_wait_ms=50)`): it holds the drop `FOR SHARE`, which the engine's start
and the admin commands wait for. Then 503 + `Retry-After`, nothing charged or stored; the same key works later.

**B10:** `registrant_ids(conn, drop_id, status=ACTIVE|REFUNDED)`: who to remind or tell the result (ACTIVE) and
who gets a postpone / cancel notice (REFUNDED). Reads no PII.
