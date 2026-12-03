# modules/wallet

The **only** writer of `wallets` and `ledger_entries` (CLAUDE.md boundaries). **Task:** B03 · **Status:** done.
B09 adds `router.py` (`GET /wallet`, `GET /wallet/ledger`), `lock_for_update`, `entry_for_key`, `ledger_page`
and `spend(lock_wait_ms=…)`.

Import `app.modules.wallet.interface` only.

```python
async with tx() as conn:  # caller owns the transaction; wallet never commits
    now = await db_now(conn)
    paid = await spend(conn, user_id, fee, LedgerType.BID_DEBIT, RefType.BID, bid_id, f"bid:{bid_id}", now)
    # paid.entry (LedgerEntry), paid.limits (SpendSnapshot for the `you` event; None on a replay)
```

Rules:
- **Bids and entry fees use `spend()`**: debit + `limits.charge_counters` inside one savepoint. A rejection
  (INSUFFICIENT_FUNDS, LIMIT_REACHED_*) undoes both before it propagates, so a caller that catches it and
  commits (to store a rejected attempt) never charges the user. A replay skips the counters.
- **B06 options, for the bid path only** (they keep round trips out of the locked transaction):
  `limits=` (effective limits already read), `savepoint=False` (only for a caller whose transaction rolls back
  on any error raised here: without the savepoint a LIMIT_REACHED_* leaves the debit in the transaction until
  it rolls back), `fresh_key=True` (the key holds an id made in this transaction, `bid:<uuid7>`: no replay
  lookup; a collision fails on UNIQUE `(user_id, idempotency_key)`, never a second charge).
- **`safer_play=` (B20c, ADR-021 §3):** the `SAFER_PLAY_ENABLED` setting, which the join and the bid pass from
  their routers (default True). False: the counters are charged the same, and no LIMIT_REACHED_* refuses it.
- `debit()` is for flows without spend limits (admin adjustments); `credit()` for money in. Nothing here
  pays out to telebirr (ADR-016): 0008 refuses a return entry.
- `spend(wallet_wait_ms=…)` bounds the wait for the wallet alone, for callers that hold a drop (B09c, R13 = A).
  `0`: `FOR UPDATE NOWAIT`, the same one statement (the bid: no extra round trip). `n > 0`: at most n ms in all,
  however many writers queue (`statement_timeout` on the lock statement, set by one statement before it and put
  back inside it; the join passes 50). A miss raises `WalletBusyError` (503 + `Retry-After`) with the
  transaction aborted. `None`: the transaction's `lock_timeout`, which counts each lock wait on its own.
- Lock order: drop → registration → **wallet** (`FOR UPDATE` here) → spend_counters → audit. Payments (ADR-015):
  **wallet** → topup_orders: call `lock_for_update` before locking an order.
- `amount` is a positive `int` santim; the sign comes from the function. Types are checked per direction,
  and each type must carry its ref (`REF_FOR_TYPE`, also a DB CHECK): `BID_DEBIT`/`DROP_CANCEL_REFUND` →
  bid id, `ENTRY_FEE_*` → `REGISTRATION` + drop id (plan K3), `TOPUP_CREDIT` → order id,
  `DISPUTE_REFUND` → dispute id,
  `ADMIN_ADJUSTMENT` → `ADMIN`, `TEST_CREDIT` → `TEST`.
- Never negative: `INSUFFICIENT_FUNDS` (409) with `shortfallSantim`.
- Cap (plan K1): `TOPUP_CREDIT`, `TEST_CREDIT` and credit `ADMIN_ADJUSTMENT` may not take a balance above
  ETB 1,000 (`BALANCE_CAP`, 409). Refunds may, up to the ETB 2,000 hard ceiling (DB CHECK).
- **Refunds name the debit they give back**: `credit(..., reverses=<ledger id>)` for `ENTRY_FEE_REFUND`,
  `DROP_CANCEL_REFUND`, `DISPUTE_REFUND`: same user, exact amount, matching debit type,
  at most once (`UNIQUE reverses_entry_id`).
- Idempotent on `(user_id, idem_key)`: a replay returns the stored entry with `replayed=True` and writes
  nothing; the same key for a different booking raises `LedgerIdempotencyError` (a caller bug → 500).
  **Derive keys on the server** (`bid:<bid_id>`, `entry:<drop_id>`, `refund:<entry_id>`), never pass a
  client's raw Idempotency-Key: the namespace is shared by every type.
- Each entry carries `wallet_version` (1, 2, 3 … per user = `wallets.version` after it): the ledger order,
  independent of the wall clock.
- `TEST_CREDIT` is rejected by a DB trigger unless `deployment.env` is dev/test/staging (plan K6).
- **B16a `demo_credit(conn, user, amount, ref_id=…, idem_key=…)`**: demo money, the one way a `TEST_CREDIT` goes
  in outside tests and the seed (ref `TEST`, capped). Sign-up books `signup:demo-credit` (ref the user: once per
  account), the admin test credit `test-credit:<fresh ref>`. The guard's refusal (`repo.is_demo_money_refusal`:
  `check_violation` with the guard's own message) is 409 `FLAG_OFF`, the transaction aborted; callers check
  `Settings.demo_money` first.
- Every `BID_DEBIT` must have exactly one bid; `modules/invariants` checks this and the rest nightly.
- `registrations.spent_santim` holds **bid fees only**; the contract's `spentSantim` is
  `entry_fee_santim + spent_santim`.
- **B07 refunds of a spend:** `refund_spend(conn, user, amount, ENTRY_FEE_REFUND | DROP_CANCEL_REFUND, ref_type,
  ref_id, "refund:<debit id>", reverses=<debit id>, charged_at=…)` books the reversal (`credit(..., reverses=)`:
  same user, exact amount, matching type, once) **and** gives the spend-limit room back on the day and month of
  `charged_at` (plan D4; `limits.give_back_counters`). A replay books nothing and gives nothing back twice. No
  savepoint: for transactions that roll back on any error (the cancel: B25a removed the gate's postpone).
  **B25d (0024):** the database books either refund only for a CANCELLED drop: the drop of the debit it gives
  back (an entry fee's `ref_id`; a bid fee's bid row, `bids.ledger_entry_id`), with the refund's own `ref_id`
  that debit's (the drop, the bid); anything else is 23514 (`ledger_entries_refund_needs_cancel`). Cancel first,
  then refund, in one transaction (the cancel does). A test that books a refund for another rule uses a CANCELLED
  drop (`tests._drops.cancelled_drop`, `insert_bid_row`).
- **B07 `ADMIN_ADJUSTMENT`:** needs an APPROVED approval (`modules/approvals`) for the same user and signed amount,
  approved by another admin, as `ref_id` (`ref_type ADMIN`); one entry per approval (migration 0005 trigger and
  unique index). Still never flag-gated.

**B10:** `drop_refunds(conn, drop_id, user_ids, bid_ids)`: read only, Σ `ENTRY_FEE_REFUND` (ref the drop) +
`DROP_CANCEL_REFUND` (ref one of the drop's bids) per user: the amount a refund notice names.

**B24 `ledger_page(conn, user, before_version=…, types=…, prefix=…)`** returns `LedgerLine`s: the entry and what it
is about (`drop_id`, `drop_code`, `product_name`, `bid_number`, `reference`). One page statement
(`repo._PAGE_HEAD`, four fixed variants) reads them with primary-key LEFT JOINs on `bids` (the line's own user's
only), `drops` and `products`, and builds `reference` in SQL, so `?q=` filters the same column the history shows
(`starts_with`, never LIKE). A line is about its own ref; a refund is about the debit it gives back (its
`reverses`, the same user's), so it carries that debit's reference. A line with no reference (only with the
guards off) fails the page with a 500 and logs `wallet.ledger_line_unreadable` with its entry id.
`types` (`?group=`, from `core.ledger_labels.group_types`) and `prefix` (`core.ledger_labels.reference_prefix`)
page on the same `wallet_version` cursor. Read only, no index beyond `UNIQUE (user_id, wallet_version)`.
