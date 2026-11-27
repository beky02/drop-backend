# B16a report — demo money

**Status:** DRAFT: built, dev-tested (215 passed); reviews, `make gate` and `make perf AB=main` to come.
Branch `task/B16a` in the main checkout, from `main` `d96a5ed`, beside B13f (parallel mode). Not merged, not
pushed.

## What changed
The owner approved the plan at its gate (27 Nov 2026, "Approved", every recommendation): one task (no B16e
split), `make gate` for the spec's `make verify`, the contract version out of `api.py`, `make gate` (~30 min)
then `make perf AB=main` (~10 min), security-privacy re-reads `619ced9`, and a fresh account at the cap confirmed.

- **Contract 0.13.5** (patch): `POST /auth/signup` loses its `x-pending` (B16a), and its text says the demo credit
  (where `money.demo`; the amount a server setting, ETB 1,000 by default = the cap; 0 in production). The two
  admin operations `/admin/users/search` and `/admin/users/{userId}/test-credit` are served, their marks off; the
  conventions' B16a prefixes go; the test credit says a fresh account is at the cap. CHANGELOG 0.13.5 (the
  mini-app's new balance and label, V14's two operations). No schema, `ErrorCode` or WS change; no golden CSV.
- **The sign-up credit** (`app/modules/auth/signup.py`, `_create`): `wallet.demo_credit` books
  `Settings.signup_credit_santim` (`SIGNUP_TEST_CREDIT_SANTIM`, default 100,000, bounded 0..the cap; 0 in
  production by `Settings.demo_money`) as a `TEST_CREDIT`, key `signup:demo-credit`, ref the user, after the
  other tokens are voided and before the audit rows. The lock order in the docstring gains the wallet.
- **`app/modules/wallet`:** `demo_credit` (a `TEST_CREDIT` through `credit()`; 0001's guard's refusal, told apart
  by its own message, is 409 `FLAG_OFF`) and `repo.is_demo_money_refusal`. `credit`, `spend`, `insert_entry` and
  the bid path are unchanged.
- **`app/modules/admin/users_router.py`** (new) and `schemas.py`: the search (`{phone, reason}`, any form the login
  takes, per-admin limit `RATE_LIMIT_ADMIN_SEARCH_*` 30 / 10 min, audited `user.searched` with the reason and the
  match's id, never the number) and the test credit (`{amountSantim, reason}` + Idempotency-Key; `demo_money`
  else 409 `FLAG_OFF`; 404; a fresh server ledger key `test-credit:<uuid7>`; stored; audited
  `user.test_credited` last). `audited_reason` now serves `AdminActionIn` too.
- **`app/modules/users`:** `lookup_by_msisdn` (`UserLookup`: id, handle, status, created).
- **`app/shared/config.py`:** `signup_test_credit_santim`, `demo_money`, `signup_credit_santim`,
  `rate_limit_admin_search_*`; `client_config`'s `money.demo` reads `demo_money`.
- **`app/core/ledger_labels.py`:** `TEST_CREDIT` is "Demo money" (en, om); the Amharic stays for the copy review.
- **`app/entrypoints/api.py`:** the version is `contract_version()` (the contract's `info.version`, a line scan,
  read once); the users router is mounted.
- **`make test-credit PHONE=… AMOUNT=…`** (`tools/demo_credit.py`, dev and test only): a dev OPS token, the search,
  then the credit, through the admin API. It is not named `test_*` (B13f's naming walk).
- **Docs:** ADR-018 "As built" (B16a); the wallet, admin, auth and users READMEs; `.env.example`; the spec's Gates
  read as `make gate`.
- **No migration** (head 0014): once per account is `UNIQUE (user_id, idempotency_key)`; production's refusal is
  0001's guard. No new table (`tests/_db.py` unchanged).

## Criteria ↔ evidence
(to fill from the gate)

## Gates
(to fill)

## Reviews
(to fill)

## Deviations

## Follow-ups
