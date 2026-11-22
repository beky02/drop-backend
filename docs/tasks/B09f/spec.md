# B09f — Finance resolution: close stuck refunds and cases

**Depends on:** B09, B09a, B07 (two-admin approvals, ADR-013)
**Blocks:** `TOPUP_ENABLED`
**Read first:** CLAUDE.md, TDD §2.3 and §10.2, ADR-013, ADR-015, `docs/tasks/B09/review.md` R8, `docs/tasks/B09/review-2.md`

## Goal
Finance can end what the code refuses to decide. Today nothing can close a case, so one refused refund can leave
a user's whole balance non-returnable for good.

## Decided
R8-A (22 Nov 2026): a two-admin finance resolution command, as its own task. No estimate yet: **the plan comes
first**, with an estimate and a time limit for the user to approve.

## Scope (the plan details it)
- Resolve a REVIEW refund as paid outside, or as failed and given back, each with evidence and two admins.
- Resolve a QUEUED refund that was reported paid before it was sent (B09 plan D34), an overdue one, and an
  over-cap refund in REVIEW.
- Clear `topup_orders.refunds_blocked_at`.
- Settle a blocked reversal and close or annotate `finance_cases` (append-only).
- A migration: 0007's guards refuse REVIEW → FAILED and any reversal of a refund reported paid, on purpose.
- Admin contract, approvals kind, audit rows, and the "payment mismatch" runbook entry per case kind (with B12).
- If a credit adjustment route is part of it: count unfinished returns against the cap (review R2).

## Risks known now
- `audit.write` refuses data that looks like a phone number, and an ordinary UUID can look like one (a bug on
  `main`, found during B09). These commands write ids to audit rows, so that bug must be fixed first.

## Acceptance criteria
1. Each stuck state above can be resolved by two different admins and by no single one.
2. No resolution can pay a user twice: a refund reported paid is never also credited without the recorded
   two-admin decision, and the invariants show it.
3. Every resolution is append-only, audited and idempotent.
4. A resolved order is returnable again where the decision says so.
5. The contract, changelog and runbook cover every case kind.

## How this task runs (agreed 22 Nov 2026, after B09's two review rounds)
- **Failing test first**, starting from a test that shows each stuck state. It must fail on the behaviour, not on a missing name.
- **One reviewer, one pass:** `ledger-money` (the plan may name `security-privacy` instead), on this task's diff. Anything new it finds becomes a listed task, not
  another round. If it shows that a criterion below isn't met, that is reported to the user.
- **Time limit: set by the approved plan.** At the limit, stop and report, done or not.
- Small commits that each pass. Migrations 0006 and 0007 are never edited: new schema takes the next free number.
  B09's six fixes share files, so they run one at a time.
