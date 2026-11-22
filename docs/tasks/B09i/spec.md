# B09i — An order with a flagged payment or refund: no failure, no new sheet

**Status:** listed by B09h (22 Nov 2026, its decision D3 = A). Not approved, not started.
**Depends on:** B09h
**Blocks:** `TOPUP_ENABLED` (not the contract sync)
**Read first:** CLAUDE.md, TDD §2.2–2.3, ADR-015, ADR-016, `docs/tasks/B09h/plan.md` (D3), `app/modules/topups/README.md`

## Goal
Once telebirr told us of money on an order that we can't apply, or of a refund of it, the user isn't told that it
failed and isn't invited to pay it again.

## The bugs (reproduced at e8822dd, against our mock)
"Flagged" is a PENDING order with a case for another amount paid or another order's trade number.

| Id | Bug | Reproduced with |
|---|---|---|
| P1 | A flagged order becomes FAILED or EXPIRED by a later fresh notify, or EXPIRED when an old notify or settlement makes us ask and the answer is "pending" after 24 h. `payments.settle`'s comment and `test_amount_mismatch_case_no_credit` say that it never expires as unpaid | amount, trade number |
| P2 | Until `payableUntil`, the create's replay hands out a flagged order's payment sheet again: the user can pay twice | amount, trade number |
| P3 | The same for an order that telebirr reported refunded. **A payment on that sheet is never credited:** it waits for finance, and no tool can settle it until B09f | refund notify |

Whether real telebirr takes the second payment is unknown (`docs/telebirr.md` Q2b, Q4).

## Decision for the user: R14
What such an order shows until finance settles it (B09f). To be asked in this task's plan.
- **A (recommended):** it stays PENDING, and only a valid PAID changes it. It gets no sheet. No schema change.
- **B:** a new status or reason that says "being checked". A breaking contract change and new frontend copy.

## Scope
- Every path that closes an order (a fresh notify, a query's answer, giving up after 24 h).
- Every path that hands out a sheet (the replay, and a retry that continues an order, before and after the call).
- The room such an order holds, and when the server stops asking about it, as R14 decides.
- Contract: the Crediting paragraph, `TopupOrder.status`, and the replay's null. B09h pinned today's behaviour in
  `tests/contract/test_b09h_statements.py` (`test_unapplied_payment_can_still_close`): that pin flips.

## Acceptance criteria
1. No notify, query answer or worker run makes a flagged order FAILED or EXPIRED. A valid PAID still credits it.
2. Neither a flagged order nor one reported refunded ever gets a payment sheet, also when the report arrives
   during the create call.
3. An order without such a case behaves as before.
4. The contract says what R14 decided. `make verify` is green.

## How this task runs
- **Decision first:** R14 is asked in the plan, before any code that depends on it.
- **Failing test first.** It must fail on the behaviour, not on a missing name.
- It changes the settle and create paths: a `ledger-money` review. Its time limit is set by the approved plan.
