# B09 — Top-up, notify webhook, reconciliation, return to telebirr

> **Changed by [B09g](../B09g/spec.md) (22 Nov 2026):** no returns to telebirr. Criteria 4 and 5 and the returns in
> the scope no longer apply.

**Depends on:** B03 B04  
**Read first:** CLAUDE.md, docs/tdd.md (sections named below), contracts/

## Goal
Real money in and out through telebirr, provably correct.

## Scope (TDD §2.2–2.3)
- `POST /wallet/topups`, `GET /wallet/topups/{id}`, `GET /wallet`, `GET /wallet/ledger` (localised labels).
- Webhook `POST /webhooks/telebirr/payment`: verify signature, store raw in `payment_events`, idempotent on merch order id, credit via wallet interface in one tx; 200 only after commit.
- Reconciliation worker: query PENDING > 2 min every 5 min; daily settlement reconcile → finance case on mismatch.
- `POST /wallet/returns`: allocate with `core.refunds.allocate_return` (newest first), call telebirr refund per order, `RETURN_TO_TELEBIRR_DEBIT` immediately, `RETURN_REVERSAL` if refund fails.
- Flag `TOPUP_ENABLED`; balance cap ETB 1,000.

## Acceptance criteria
1. Duplicate notify (same body ×3) → one credit.
2. Forged signature → stored with `signature_valid=false`, no credit, 400.
3. Notify lost → reconciliation credits within 5 min (mock).
4. Return 130 ETB from top-ups [100 newest, 50] → refund(100) + refund(30) (`refund_alloc_cases.csv`).
5. Refund failure → reversal restores balance; invariants hold.
