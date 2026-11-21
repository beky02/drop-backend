# modules/wallet

The **only** writer of `wallets` and `ledger_entries` (CLAUDE.md boundaries). **Task:** B03 · **Status:** done.

Import `app.modules.wallet.interface` only.

```python
async with tx() as conn:  # caller owns the transaction; wallet never commits
    entry = await debit(conn, user_id, fee, LedgerType.BID_DEBIT, RefType.BID, bid_id, f"bid:{bid_id}")
    await charge_counters(conn, user_id, fee, now)  # limits are separate; call after the debit
```

Rules:
- Lock order: drop → registration → **wallet** (`FOR UPDATE` here) → spend_counters → audit.
- `amount` is a positive `int` santim; the sign comes from `debit`/`credit`. Types are checked per direction
  (`DEBIT_TYPES`, `CREDIT_TYPES`; `ADMIN_ADJUSTMENT` is in both).
- Never negative: `INSUFFICIENT_FUNDS` (409) with `shortfallSantim`.
- Cap (plan K1): `TOPUP_CREDIT`, `TEST_CREDIT` and credit `ADMIN_ADJUSTMENT` may not take a balance above
  ETB 1,000 (`BALANCE_CAP`, 409). Refunds and reversals may, up to the ETB 2,000 hard ceiling (also a DB CHECK).
- Idempotent on `(user_id, idem_key)`: a replay returns the stored entry with `replayed=True` and writes
  nothing; the same key for a different type/amount/ref raises `LedgerIdempotencyError` (a caller bug).
- Refs (plan K3): `BID` → bid id, `REGISTRATION` → drop id, `TOPUP_ORDER` → order id, `DROP` → drop id.
- `TEST_CREDIT` is rejected by a DB trigger unless `deployment.env` is dev/test/staging (plan K6).
- Every `BID_DEBIT` must have exactly one bid (`modules/invariants` checks it nightly).
