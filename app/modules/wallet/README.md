# modules/wallet

The **only** writer of `wallets` and `ledger_entries` (CLAUDE.md boundaries). **Task:** B03 · **Status:** done.
B09 adds `router.py` (`GET /wallet`, `GET /wallet/ledger`), `lock_for_update`, `entry_for_key`, `ledger_page`,
`debit_many` and `spend(lock_wait_ms=…)`.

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
- `debit()` is for flows without spend limits (admin adjustments); `credit()` for money in. `debit_many()` is
  several such debits of one wallet in two batches, for keys made in this transaction only (returns).
- `spend(lock_wait_ms=…)` bounds the wait for the wallet alone, in the locking statement (B09 review R3: the bid
  path passes 50 ms). When it runs out, 55P03 aborts the transaction (→ 503 + `Retry-After`). It is per lock
  wait, not per statement: a chain of writers makes it longer (B09c).
- Lock order: drop → registration → **wallet** (`FOR UPDATE` here) → spend_counters → audit. Payments (ADR-015):
  **wallet** → topup_orders → return_refunds: call `lock_for_update` before locking an order.
- `amount` is a positive `int` santim; the sign comes from the function. Types are checked per direction,
  and each type must carry its ref (`REF_FOR_TYPE`, also a DB CHECK): `BID_DEBIT`/`DROP_CANCEL_REFUND` →
  bid id, `ENTRY_FEE_*` → `REGISTRATION` + drop id (plan K3), `TOPUP_CREDIT` → order id, `RETURN_*` →
  the refund's id (B09: one per top-up used; the 0006 triggers check it), `DISPUTE_REFUND` → dispute id,
  `ADMIN_ADJUSTMENT` → `ADMIN`, `TEST_CREDIT` → `TEST`.
- Never negative: `INSUFFICIENT_FUNDS` (409) with `shortfallSantim`.
- Cap (plan K1): `TOPUP_CREDIT`, `TEST_CREDIT` and credit `ADMIN_ADJUSTMENT` may not take a balance above
  ETB 1,000 (`BALANCE_CAP`, 409). Refunds and reversals may, up to the ETB 2,000 hard ceiling (DB CHECK).
- **Refunds name the debit they give back**: `credit(..., reverses=<ledger id>)` for `ENTRY_FEE_REFUND`,
  `DROP_CANCEL_REFUND`, `DISPUTE_REFUND`, `RETURN_REVERSAL`: same user, exact amount, matching debit type,
  at most once (`UNIQUE reverses_entry_id`).
- Idempotent on `(user_id, idem_key)`: a replay returns the stored entry with `replayed=True` and writes
  nothing; the same key for a different booking raises `LedgerIdempotencyError` (a caller bug → 500).
  **Derive keys on the server** (`bid:<bid_id>`, `entry:<drop_id>`, `refund:<entry_id>`), never pass a
  client's raw Idempotency-Key: the namespace is shared by every type.
- Each entry carries `wallet_version` (1, 2, 3 … per user = `wallets.version` after it): the ledger order,
  independent of the wall clock.
- `TEST_CREDIT` is rejected by a DB trigger unless `deployment.env` is dev/test/staging (plan K6).
- Every `BID_DEBIT` must have exactly one bid; `modules/invariants` checks this and the rest nightly.
- `registrations.spent_santim` holds **bid fees only**; the contract's `spentSantim` is
  `entry_fee_santim + spent_santim`.
- **B07 refunds of a spend:** `refund_spend(conn, user, amount, ENTRY_FEE_REFUND | DROP_CANCEL_REFUND, ref_type,
  ref_id, "refund:<debit id>", reverses=<debit id>, charged_at=…)` books the reversal (`credit(..., reverses=)`:
  same user, exact amount, matching type, once) **and** gives the spend-limit room back on the day and month of
  `charged_at` (plan D4; `limits.give_back_counters`). A replay books nothing and gives nothing back twice. No
  savepoint: for transactions that roll back on any error (cancel, postpone).
- **B07 `ADMIN_ADJUSTMENT`:** needs an APPROVED approval (`modules/approvals`) for the same user and signed amount,
  approved by another admin, as `ref_id` (`ref_type ADMIN`); one entry per approval (migration 0005 trigger and
  unique index). Still never flag-gated.
