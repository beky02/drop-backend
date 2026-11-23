# B09f — Finance: close cases, record an exceptional payout

**Depends on:** B09, B09g, B07 (two-admin approvals, ADR-013)
**Blocks:** `TOPUP_ENABLED`
**Read first:** CLAUDE.md, TDD §2.3 and §10.2, ADR-013, ADR-015, ADR-016

## Goal
Finance can end what the code won't decide. DROP never sends money to telebirr (ADR-016), so this records what
finance did by hand. It never calls telebirr.

## Decided
- R8-A: a two-admin command, as its own task. The plan comes first, with an estimate and a time limit to approve.
- G3 (the user, 22 Nov 2026): exceptions (closed or suspended account, long exclusion, legal or regulator order)
  are paid by finance outside DROP. Two admins record the debit. No user button, no automatic payout.

## Scope (the plan details it)
- Record an exceptional payout: an approved negative `ADMIN_ADJUSTMENT`, with the evidence of the outside payment.
- End a payment that can't stop waiting (`WAITING`, ADR-016): paid outside and never credited afterwards. This
  needs a new outcome and a migration, because 0008 allows only WAITING → CREDITED.
- Close or annotate `finance_cases` (append-only), including refunds telebirr made from its side.
- Admin contract, approvals kind, audit rows, and the "payment mismatch" runbook entry per case kind (with B12).
- If a credit adjustment route is part of it: count waiting and open top-ups against the cap.

## Risks known now
- `audit.write` refused data that looked like a phone number, and an ordinary UUID could look like one. **Fixed in
  B14**: a canonical UUID is now checked as an id. Because of that, **never put a UUID the client chose into
  audit `data` unless it matched a row** (B14 review L1). A client could send a UUID whose digits are a phone
  number, and the row is permanent. Client free text goes through `public_text_problem`.

## Acceptance criteria
1. Each stuck state above can be ended by two different admins and by no single one.
2. No resolution pays twice: a payment recorded as paid outside is never credited, and a debit is recorded once.
3. Every resolution is append-only, audited and idempotent.
4. No code path in it calls telebirr.
5. The contract, changelog and runbook cover every case kind.

## How this task runs (agreed 22 Nov 2026, after B09's two review rounds)
- **Failing test first**, starting from a test that shows each stuck state. It must fail on the behaviour, not on a missing name.
- **One reviewer, one pass:** `ledger-money` (the plan may name `security-privacy` instead), on this task's diff. Anything new it finds becomes a listed task, not
  another round. If it shows that a criterion below isn't met, that is reported to the user.
- **Time limit: set by the approved plan.** At the limit, stop and report, done or not.
- Small commits that each pass. Migrations 0006–0008 are never edited: new schema takes the next free number.
