# ADR-015 — telebirr payments: top-ups, reconciliation, returns as refunds

Nov 22, 2026 · B09 (plan D1–D26, revised by the reviews: `docs/tasks/B09/review.md` R1–R8, plan §10) ·
Status: accepted, **not yet true of the code**: the second review (`docs/tasks/B09/review-2.md`) found that the
reversal rule, fair claims, the 50 ms bid bound, "no work" for replays and the capacity figure below don't hold
at f1f63be. Five decisions (R9–R13) are open: each is asked by its task, `docs/tasks/B09a` to `B09e`.

## Context
TDD §2.2–2.3 and ADR-007: money comes in through telebirr orders confirmed by a signed notify, and goes back only
as refunds of the user's own orders. The details the TDD left open decide whether money can be lost, stuck or
paid twice: lost notifies, payments over the cap, refunds whose outcome is unknown, partial failures. The first
design was reviewed adversarially and was wrong in places (money created by reversals, a return able to stall a
drop, criterion 3 missed after one failed query). This is the corrected decision.

## Decision

**One settle path.** A notify and a reconciliation query end in the same transaction: wallet → order →
`core.payments.decide_payment` → PAID with its evidence, plus the credit or the over-cap refund, or nothing (0007
checks it at commit). PAID is final. FAILED and EXPIRED give way to a late PAID. A message that contradicts a PAID
order opens a case. `TOPUP_ENABLED` stops new orders and new payment sheets only (ADR-009).

**A payment sheet** (R5). Every order carries a 15-minute expiry to telebirr (`payableUntil`). Creating an order,
and any retry that would hand out a sheet, runs every check (flag, break, exclusion, final phase, cap) before the
telebirr call and again after it. The key is bound to the order before the call (`idempotency_claims`). A stored
201 replays word for word (rule 5): its sheet was already out, and dies at its expiry.

**Per-user limits on new orders** (R4): 5 in 15 minutes and 20 in an Addis day, counted in the database.

**A lost notify** (D1, R4, X1). The worker runs every minute. Orders are asked about from 2 minutes old: each
minute until 15 minutes, then every 3 minutes until 24 h. That includes FAILED and EXPIRED orders (D30).

- Claims are fair per user and go through a rolling pool (`RECONCILE_CONCURRENCY`).
- A claim writes only a lease, which ends before the next tick, so a failed query is asked again then. One
  failure still means at most about 4 minutes between two answers.
- An applied answer schedules the next check from the start of the run, only if the lease is still there: a
  notify that made the order due in between wins.
- An order expires only on telebirr's answer, judged as of when it was asked.
- An order due for more than 2 minutes alerts: we are over capacity, and criterion 3 is at risk.

**The cap** (D2, R2). Money on its way out still fills it: the check is `balance + unfinished returns + amount ≤
ETB 1,000`, at creation (without reserving) and again at payment. A reversal can therefore only restore what had
room. A payment that doesn't fit is never credited: it is refunded whole, with a case.

**Returns** (D3, D13, D14, R3, R7).

- The newest 20 credited top-ups with room, newest payment first.
- One refund **and one ledger debit per order**, written in the request as two batches. The refund's id is the
  debit's `ref_id` and the request id at telebirr.
- The room of an order is `amount − refunds that didn't certainly fail`. An order telebirr refused to refund
  takes no more returns until finance clears it.
- Under ETB 1 only exactly the last refundable remainder.
- The worker makes the calls.

**A refund is reversed only when failure is certain** (R1):

| What happened | Refund | Money |
|---|---|---|
| success (answer or fresh notify) | SUCCEEDED | stays out |
| processing | SENT, waits for the notify, never sent again | stays out |
| timeout, 5xx, unreadable, unsigned or answering another question | SENT, retried with the same id | stays out |
| a known final code (answer or fresh notify) for the only attempt, while SENT, and no success ever seen | FAILED, case, the top-up leaves the pool | `RETURN_REVERSAL` of that debit |
| any other refusal: unknown code, window expired, a later attempt, 404 | REVIEW, case | debit stands |
| a refusal while in REVIEW | unchanged | debit stands |
| a success report that can't decide: old notify, other amount, wrong URL, settlement report | SENT → REVIEW, case; never sent or reversed | debit stands |
| no end after 24 h, sent | REVIEW, case | debit stands |
| any change after SUCCEEDED or FAILED | unchanged, case | never moves |

`reported_paid_at` is the one "maybe paid" fact. Any signed word of success sets it, for good. It blocks a
reversal, also one waiting for room, and keeps the order's room used. The attempt is counted before the call and
read again when the answer is applied. An answer is stored with the refund before it is applied, so a crash or a
busy wallet means applying it again, never asking again.

**A bid never waits for money** (R3). While it holds the drop, a bid waits at most 50 ms for its bidder's wallet,
then answers 503 with `Retry-After` and records nothing. The timeout is set and put back inside the locking
statement, so there is no extra round trip.

**Webhooks** (D16–D18, R6, X10). Verify first, on a bounded body with a read deadline.

- What isn't a notify of ours for that URL counts as unverified: forged, too large, another merchant, no notify
  type, or the other URL's kind. It is limited per address, per IPv6 /48 and overall, and only its first KiB is
  kept, with size and hash.
- (Intended; not yet true for misdirected messages or for the work per copy: B09d.)
- A signed message is stored at most 3 times, whatever bytes carry it. Later copies of a processed one do no
  work. A copy of one whose processing failed is processed from the first stored copy.
- A payment notify that is old, future-dated or undated doesn't decide: the order is queried.

**Evidence** (X5, X6). Every message we act on is committed to `payment_events` first, with what it reported.
Every answer that can cause a transition is stored, signed 404s included. Query answers that change nothing
aren't stored (hundreds a day per order). PAID needs a verified event that reported PAID for that amount.

**telebirr's word** (D8, X7). An answer counts only if telebirr signed it as the answer to that request (response
type, our nonce, merchant, what we asked). A 404 counts only as a signed not-found. Our requests sign their
operation. A message has one reading (strict UTF-8, no key twice).

**Settlement** (D20, X3) never credits or finishes anything. It opens cases for mismatches, second movements
(a movement's identity includes the trade number) and missing money.

**Lock order** (D15): idempotency key → wallet → `topup_orders` → `return_refunds`, after the existing
drop → registration → wallet → spend_counters. Claims (`FOR UPDATE SKIP LOCKED`) take their own rows only and
never the wallet afterwards. No telebirr call happens inside a transaction.

**Database guards** (D12, X5; migrations 0006 and 0007). None is flag-gated. Nightly invariants check the same,
and more.

- Orders start PENDING. PAID needs its evidence. Only CREDITED orders are credited.
- At commit, a credited order has its credit, an over-cap one its refund, a return refund its debit.
- Refunds never pass their order and are inserted in READ COMMITTED only.
- Refunds only move forward: FAILED only from SENT on the first attempt and never once reported paid; REVIEW
  leaves only to SUCCEEDED; codes and the paid report are sticky; an over-cap refund never fails.
- No reversal of a refund reported paid.

**A person decides** what the code can't (`finance_cases`, one per kind and subject, alerted after commit).
Closing one is a separate, two-admin task (R8), a launch blocker for `TOPUP_ENABLED`.

**Personal data** (D11, X13). Bodies are never logged. `drop_readonly`, the gateway's role, has column grants
without bodies, trade and refund numbers, and stored responses (they hold payment payloads). Failure codes are
kept only from a list we know. The worker's queue is JSON, because it holds telebirr's keys (X8).

## Consequences
- More refunds wait for finance, and stay PENDING for the user until the R8 command exists.
- A user can't refill while a large return is unfinished.
- A return over more than 20 top-ups takes several requests and shows as several history lines.
- A bid can get a 503 from its own wallet (a top-up landing, a return).
- A reversal that would pass the ETB 2,000 ceiling still waits, with a case. Since R2 only refunds of spends can
  take a balance there (B07's known case; B12).
- Criterion 3 depends on capacity: `RECONCILE_CONCURRENCY` × 45 s ÷ telebirr's latency queries per minute. Over
  that the backlog alert fires.
- Everything rests on **our mock's** semantics. `docs/telebirr.md` Q2b (telebirr honours the order expiry), Q4a
  (refund idempotency) and Q4b (final codes) are launch blockers: without idempotency even a retry could pay
  twice.
- With Redis down the worker stops. Rows wait in Postgres and catch up.

## Rejected
- One debit per return with partial reversals (weakens the 0002 mirror guard).
- Reserving on `refunded_santim` (it can't shrink).
- Crediting above the cap (B03 K1).
- Reversing on a signed FAILED whatever the attempt (paid twice: M-H1).
- Re-sending a refund telebirr is processing (makes every asynchronous failure ambiguous).
- Crediting from the settlement report.
- No automatic reversal at all (R1-B: criterion 5 unmet).
