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

## Amendment — only a cancel refunds (B25a, 3 Dec 2026)
The owner's O6 (25 Nov 2026; approved for the money path 1 Dec 2026, B25 plan §3.1), built by B25a (contract
0.13.34) on ADR-020 §4. **"Refunds on postpone/cancel" above is replaced:** an entry fee is refunded only when the
drop is **cancelled** (with every bid fee paid from the balance, as before). The engine's T−30 funding gate, which
postponed a drop with too few registrations and refunded every entry fee, is gone: a drop starts at its time
whatever its registrations and keeps its entry fees. A **NO_WINNER** drop (it ended with no bid) refunds nothing,
and an admin's **postpone** (B25) refunds nothing: the entry carries over to the new start. A start the engine
missed (an outage) still happens, late (B07 plan D17), with no cap on how late: where the gate used to stop and
refund an under-joined drop, it now starts, and with no bid it ends NO_WINNER with the entries kept (an admin can
cancel it, which refunds everything). Drops the old gate
postponed keep their refunds (history; the ledger is append-only). A database trigger that books an
`ENTRY_FEE_REFUND` only for a CANCELLED drop is proposed as B25d. **Built by B25d (migration 0024, 3 Dec 2026):**
the database refuses an `ENTRY_FEE_REFUND` or a `DROP_CANCEL_REFUND` unless the drop of the debit it gives back is
CANCELLED and the refund names that drop (or bid); SCHEDULED → POSTPONED is no transition any more. Old rows stay
(the trigger sees new rows only).
