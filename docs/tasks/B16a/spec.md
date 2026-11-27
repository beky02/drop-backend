# B16a — Demo money

**Status:** proposed 25 Nov 2026 by the V2 joint plan (`docs/v2-joint-plan.md`), whose owner decisions (§3) it follows. Approved at its plan gate. It is B16's former part 2.
**Depends on:** B16, B16c (its credit goes in B16c's sign-up transaction; B16's split, 26 Nov 2026)
**Read first:** `docs/tasks/B16/spec.md` (history), `docs/v2-joint-plan.md` §5 (B16a); `app/modules/wallet`, migration 0001's
TEST_CREDIT guard, ADR-010

## Goal
Every new account in a test environment gets ETB 1,000 of demo money, and admins can add more. Production can
never hold demo money (the database already refuses TEST_CREDIT outside dev/test/staging).

## Scope
- The sign-up credit: ETB 1,000 `TEST_CREDIT` in the sign-up transaction, once per account, idempotent on the user
  id (`SIGNUP_TEST_CREDIT_SANTIM`, 0 turns it off). Where test credit isn't allowed: no credit, no error.
- `POST /admin/users/{userId}/test-credit {amountSantim, reason}` + Idempotency-Key (OPS, FINANCE; one admin;
  audited; 409 BALANCE_CAP over the cap) and `POST /admin/users/search {phone}` (the number in the body, never the
  URL or logs).
- The ledger label "Demo money"; the cap stays ETB 1,000 for the demo (O11: revisited after the demo).
- `make test-credit PHONE=… AMOUNT=…` (dev tool).

## Gates
`make gate` (B13b; the owner, 27 Nov 2026, at the plan gate: the full `make verify` only at the owner's word),
then `make perf AB=main` (`api.py`); ledger-money, security-privacy, contract-keeper and concurrency-clock
reviews.
