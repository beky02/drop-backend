# Entry fee is configurable per drop

**Status:** accepted · 19 Nov 2026

## Decision
drops.entry_fee_santim (0–5000). Default config ETB 10 per the design; 0 = free join per PRD v2.0.

## Why
The business decision is pending; building both avoids rework.

## Consequences
Join becomes a money transaction with refunds on postpone/cancel.

## Amendment — the entry-fee tick (B20b, 28 Nov 2026)
V2 joint plan §7 and A4 (O3; ADR-019 §2), built under the owner's standing approval (27 Nov 2026).
- **An account acknowledges once that entry fees aren't refunded.** Until it has, every join answers 409
  `ENTRY_FEE_ACK_REQUIRED` unless it carries `{acknowledgeNonRefundable: true}`, a free entry's too (the tick is
  about entry fees in general; a free join still charges nothing). The check comes after FLAG_OFF, JOIN_CLOSED,
  EXCLUDED and ON_BREAK and before INSUFFICIENT_FUNDS and the limits.
- **Stored on the account** (`users.entry_fee_ack_at`, migration 0018), **only by a join that registers**, at its
  `registered_at`: a refused join records nothing (its retry sends the body again), and a database guard keeps the
  time once set. Accounts from before B20b start un-ticked. Shown as `Me.entryFeeAcknowledged`.
- The body isn't part of the join's request for the Idempotency-Key: the tick is the account's, not the join's.
- Not changed here: "refunds on postpone/cancel" above. Cancel still refunds every fee; a postpone carries entries
  over without a refund since ADR-020 (B25 rewrites that part of this record).

