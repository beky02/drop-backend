# ADR-015 — telebirr payments: top-ups, reconciliation, returns as refunds

Nov 22, 2026 · B09 (plan D1–D26) · Status: accepted

## Context
TDD §2.2–2.3 and ADR-007: money comes in through telebirr orders confirmed by a signed notify, and goes back only
as refunds of the user's own orders. The details the TDD left open decide whether money can be lost, stuck or
paid twice: lost notifies, payments over the cap, refunds whose outcome is unknown, partial failures.

## Decision

**One settle path.** A notify and a reconciliation query end in the same transaction: wallet → order →
`core.payments.decide_payment` → PAID with its evidence, plus the credit or the over-cap refund. PAID is final.
FAILED and EXPIRED give way to a late PAID. `TOPUP_ENABLED` stops new orders only (ADR-009).

**Evidence.** Every notify (forged ones too, up to the size and rate limits), and every answer to our calls that
can change money or state, is committed to `payment_events` before anything acts on it. Answers that change nothing
aren't stored: "still unpaid" and "still closed" query answers (hundreds a day per order) and signed 404s. An
order becomes PAID only with the id of a verified event about it (DB trigger). Query, refund and settlement
answers count only when signed by telebirr and naming what was asked; anything else is "outcome unknown".

**A lost notify** (D1). The worker runs every minute: orders are asked about from 2 min old, each minute until
15 min, then every 4 min until 24 h. That includes FAILED and EXPIRED orders (D30): they can still be paid and
that notify lost. An order expires only on telebirr's answer, never because we couldn't ask.

**Over the cap** (D2). The cap is checked at creation without reserving (an abandoned sheet must not lock the user
out) and again at payment. A payment that doesn't fit is never credited: it is refunded whole, with a case.

**Returns** (D3, D13, D14). Credited top-ups, newest payment first. One refund **and one ledger debit per order**,
booked in the request. The refund's id is the debit's `ref_id` and the request id at telebirr. The room of an
order is `amount − refunds not FAILED`; `refunded_santim` only grows, on success. The worker makes the calls.

**A refund fails only when that is certain** (D4, D5):

| telebirr said | Refund | Money |
|---|---|---|
| success | SUCCEEDED | stays out |
| processing, timeout, 5xx, unreadable or unsigned | SENT, retried with the same id | stays out |
| a known final code, on the first attempt | FAILED | `RETURN_REVERSAL` of that debit |
| signed notify: FAILED | FAILED | `RETURN_REVERSAL` of that debit |
| refund window expired; an unknown code; a refusal after an earlier attempt | REVIEW + case | debit stands |
| any change after SUCCEEDED or FAILED | unchanged + case | never moves |

The attempt is counted before the call and read again when the answer is applied, so a crashed or overtaken
attempt always makes a later refusal ambiguous.

**Lock order** (D15): idempotency key → wallet → `topup_orders` → `return_refunds`, after the existing
drop → registration → wallet → spend_counters. Claims (`FOR UPDATE SKIP LOCKED`) take their own row only and never
the wallet afterwards. No telebirr call happens inside a transaction.

**Database guards** (D12, migration 0006): orders start PENDING; PAID needs evidence and an outcome; only CREDITED
orders are credited; refunds never pass their order and only move forward; a return debit needs its queued
refund; a reversal needs that refund FAILED. None is flag-gated. Nightly invariants check the same, and more.

**A person decides** what the code can't (`finance_cases`, one per kind and subject, alerted after commit):
mismatches, reviews, overdue refunds, blocked reversals, settlement differences.

**Personal data** (D11): bodies are never logged, and `drop_readonly`, the gateway's role, has column grants on
`payment_events` without the two body columns.

## Consequences
- A return over two top-ups shows as two history lines, and a failed part comes back as its own line.
- A REVIEW refund leaves the return PENDING until finance settles it. There is no console for that yet.
- A reversal that would pass the ETB 2,000 ceiling waits, with a case, until it fits.
- Everything rests on **our mock's** semantics. `docs/telebirr.md` Q4a (refund idempotency) and Q4b (final codes)
  are launch blockers: without idempotency even a retry could pay twice.
- With Redis down the worker stops; rows wait in Postgres and catch up.
- Rejected: one debit per return with partial reversals (weakens the 0002 mirror guard), reserving on
  `refunded_santim` (it can never shrink, so a failed refund's room would be lost), crediting above the cap
  (B03 K1), reversing on any refusal (double payment), crediting from the settlement report.
