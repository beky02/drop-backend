# No returns to telebirr

**Status:** accepted · 22 Nov 2026 (the user's decision, B09g) · supersedes ADR-007 and the refund parts of ADR-015

## Decision
- **DROP never sends money to telebirr.** There is no return, no refund call, no refund webhook and no automatic
  payout. The balance is spent on drops and doesn't expire.
- Refunds of cancelled or postponed drops and of disputes go into the DROP balance, as before.
- **A payment over the ETB 1,000 limit waits:** the order is PAID and `WAITING`. It is never credited above the
  limit and never in part. The worker credits it once the balance has room (normally within 10 s of that).
  Crediting is never flag-gated (ADR-009).
- **Open top-ups reserve room** while PENDING and under 20 minutes old, so a payment rarely has to wait.
- **Exceptions are finance's, by hand** (B09f, not built): closed or suspended accounts, long exclusions, legal
  or regulator orders, payments that can't stop waiting. Finance pays outside DROP and two admins record it.

## Why
The product owner decided it. It also removes the hardest money risk found in B09: paying out at telebirr and
crediting the same money back.

## Consequences
- Users must be told before they pay that a top-up can't be returned. Changed terms need a new consent version.
- Stored value with no way out needs a legal check and telebirr's agreement before `TOPUP_ENABLED`.
- A waiting payment can stay waiting until B09f exists. It always has a finance case.
- An abandoned payment sheet holds its room for up to 20 minutes.
- telebirr can still refund from its own side (its portal, a dispute). Settlement turns every such row into a
  finance case. The code never moves a balance for one. A **waiting** payment that such a row names (by our
  order id) is never credited afterwards. If telebirr's rows don't carry our order id (Q4), only the case
  protects it.
- `wallet_returns`, `return_refunds`, `topup_orders.refunded_santim` and `refunds_blocked_at` stay in the schema,
  empty and unwritable (migration 0008), because applied migrations aren't rewritten.

## Rejected
- Switching returns off but keeping the code: the payout risk and its upkeep stay.
- Refunding only payments over the limit: the same risk for one rare case.
- Holding those for finance: the user's money would wait for a person.
- Crediting above the limit: a balance could then reach ETB 2,000 and jam a drop's refunds (B09 M-B1).
