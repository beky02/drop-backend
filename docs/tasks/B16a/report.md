# B16a report — demo money

**Status:** done: `make gate` green on `0217883` (perf included), four reviews with no BLOCKER or MAJOR, every
MINOR fixed. Branch `task/B16a` in the main checkout, from `main` `d96a5ed`, beside B13f (parallel mode; B13f
merged first, `fdd4adb`). Not pushed.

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
Dev runs on AC power, cleared with B13f first: 215 passed on `2ed0a7f`, then 117 (the changed files) on
`640204d`, and the forced races alone on `0217883`. The gate's numbers are in "Gates".

| Criterion (plan §2) | Evidence |
|---|---|
| 1. The sign-up credit, once per account; a replay, a failure later, 0, production, a database refusal, the bound, a telebirr login | `tests/integration/test_demo_money_api.py` (9: `test_signup_credits_demo_money_once`, `…_label_in_the_ledger`, `…_replay_credits_nothing_again`, `…_credit_off_when_zero`, `…_credit_setting_is_the_amount`, `test_failure_after_the_credit_rolls_it_back`, `test_database_refusal_makes_no_account`, `test_signup_in_production_credits_nothing`, `test_telebirr_login_gets_no_credit`); `tests/integration/test_demo_credit.py` (3); `tests/unit/test_demo_money.py` (the environments, the default and 0, the bound, which refusal is demo money's); `test_signup_api.py::test_signup_makes_account_consent_preference_and_session` (`demoCreditSantim` in `user.signed_up`) |
| 2. "Demo money" | `tests/unit/core/test_ledger_labels.py::test_test_credit_is_demo_money` (red, then green); the ledger label in `test_demo_money_api.py` and `test_admin_users_api.py` |
| 3. The contract, 0.13.5 | `python -m tools.contract_drift`: OK; `python -m tools.contract_marks`: no B16a mark; `tests/contract/test_b17_v2_contract.py::test_no_b16a_mark_left`; `tests/contract/test_b16a_responses_match_contract.py` (search 200 ×2, 401, 403, 422, 429; credit 200, 401, 403, 404, 409 `BALANCE_CAP` and `FLAG_OFF`, 422 ×2; the wallet and ledger after a sign-up); `tests/unit/test_contract_version.py` (the info block's own key, comments, a missing file); `tests/contract/test_contract_valid.py` and `tests/unit/test_api_surface.py` (the app's version is the contract's); `tests/unit/test_contract_drift_cli.py` (its example is B16d's revoke now) |
| 4. The admin test credit | `tests/integration/test_admin_users_api.py`: the credit, its audit and label; the replay; the same key with another body and on another user (422); over the cap (nothing stored, the key evaluated afresh); a fresh sign-up at the cap (409, the owner's confirmation); 404 (no wallet made); the roles; 8 bad bodies; no key; the database's refusal and production's (`FLAG_OFF`); `tests/concurrency/test_admin_credit_races.py` (both forced on a held lock: the same key books once, two keys past the cap give 200 and 409; the loser stores and audits nothing) |
| 5. The admin search | `test_admin_users_api.py`: the four forms of a number, `user: null`, 4 invalid numbers (422 `PHONE_INVALID`, not echoed, not audited), the audit without the number (scanned in every audit row), the per-admin limit (another admin's own bucket, per admin not per number, a 429 not audited), the roles, 6 bad bodies; `tests/integration/test_no_pii_in_logs.py::test_admin_user_routes_log_no_number` (found, none, invalid, a reason with a number, a 429, a credit with its replay and 409: no spelling of a number in any log line or in `audit_log`, `admin_idempotency_keys`, `ledger_entries`, `wallets`) |
| 6. `make test-credit` | `tests/unit/test_demo_credit_tool.py` (dev and test only, `PHONE` from the environment never the command line, whole birr, the two calls and their bodies, the refusals in plain words without the number, the success line, a connect error against a timeout); `test_admin_users_api.py::test_make_test_credit_through_the_api` (the real routes, audited with the tool's reason) |

## Gates
**`make gate` on `0217883`** (AC power, 07:55–08:31, 19 GiB free; B13f idle, /pm's note below): **all passed,
2,149 s.**

| Step | Result |
|---|---|
| ruff, format, mypy, import-linter | ok |
| contract drift, golden | ok (no golden CSV changed) |
| bandit, pip-audit | ok |
| fast tests | ok, 3,110 passed, 1 skipped, 9 xfailed (other tasks' operations), `app/core` 100 %, 178.5 s |
| slow tests | ok, **1,935 passed**, 1 skipped (1,936 of 2,133 selected, 122 of 136 files), 1,622.5 s |
| perf (`make perf AB=main`, the 6 HTTP perf tests) | ok, 340.9 s: every test passed in all four arms |

**The selection** (`make gate DRY=1`, 40 changed paths): almost every slow test, by the routes rule. Every test
that logs in or makes a drop through `tests/_api.py` names an `auth`, `admin`, `users` or `wallet` route. The perf
path is `app/entrypoints/api.py` (the HTTP stack), so the 6 HTTP perf tests ran. The paths that select no slow
test: the READMEs, ADR-018, the plan and spec, `.env.example`, the Makefile, `app/core/ledger_labels.py`, and the
unit and contract-marks tests.

**Perf.** No per-request code on the bid path changed: the version is read once per process, and the new routes
are mounted after the bid route. The numbers are marked **loaded**: other sessions' processes held the load
between 7.5 and 17.7.

| `make gate`'s perf | main r1 L | working r1 L | working r2 L | main r2 L |
|---|---|---|---|---|
| bid HTTP p50 ms | 23.1 | 26.4 | 27.4 | 24.1 |
| bid HTTP p95 ms | 73.4 | 139.1 | 126.2 | 56.6 |
| bid HTTP p99 ms | 150.4 | 186.7 | 251.2 | 186.3 |
| forged / replay flood, honest bid ms | 43.8 / 32.9 | 46.9 / 34.3 | 64.4 / 34.8 | 50.1 / 38.6 |
| wallet wait: busy 503 max / colluding honest / final second ms | 16.4 / 62.0 / 160.2 | 16.3 / 53.8 / 165.5 | 10.9 / 70.3 / 147.3 | 9.7 / 52.0 / 154.1 |
| load (max) | 17.7 | 10.2 | 7.8 | 7.5 |

The working arms' p95 read higher, so perf ran again, alone (~6 min). Load hit 13.7 in its first two arms:
**main** failed 3 of its 6 tests in r1, and the working tree failed the p95 guard in r1 (160 > 150 ms). Both
passed everything in r2 (p95 102.0 working, 77.8 main; p50 24.9 against 25.4).

Every `tools.perf` run orders the arms main, working, working, main, so the working arms always sit in the
middle. That ordering effect was separated by alternating the p95 test alone, working first, at load 6.8–8.7:

| W | M | W | M | W | M |
|---|---|---|---|---|---|
| 3,602.9 (cold) | 445.1 | 69.8 | 57.1 | 71.2 | 272.0 |

After the cold first run, the working tree sits inside main's spread. **Judgment:** no measurable B16a cost; the
gap was the arms' place in the order plus the other sessions' load. A perf run on a quiet machine (load ≤ 4,
which this one didn't reach with the other sessions open) can join BACKLOG §3's owed perf runs, B16c's and
B18a's.

**Not run:** the full `make verify` (the owner's word only), load and chaos (no B12 path).

- **Overlap:** /pm's `make check` after B13f's merge (B13f's worktree, 77 s of unit tests, ~07:55–07:57) ran during
  the gate's first steps (/pm's note). Nothing failed in that window, so nothing needed a re-run.

## Reviews (all four before the gate; none alongside it)
- **ledger-money:** no BLOCKER or MAJOR. MINOR 1 (sign-up's 409 may be `FLAG_OFF`, undeclared) fixed in
  `243f65e`; MINOR 2 (the races didn't force the overlap) fixed in `640204d` (a holder on the advisory key or an
  uncommitted wallet row, both requests seen waiting in `pg_locks`). NITs fixed: the tool's timeout text, the
  route's replayed-entry guard, the same key on another user, `demoCreditSantim` in `user.signed_up`, the plan's
  test names.
- **security-privacy:** no BLOCKER, MAJOR or MINOR. NITs fixed: `DROP_API_URL` (not `API_URL`), `PHONE` from the
  environment (not `--phone`: `ps`), a 429 in the log scan, the tool's success print tested, ADR-018's note on a
  token that keeps its number until the sweep (the sealing row covers it). **D5:** the re-read of `619ced9`
  (B16c's sign-up fixes): they hold (at most 5 digits, the other tokens voided, the Signup-Token redaction, the
  replay before the body checks, the forced races). `3178226` (B16c contract-keeper's fixes) was outside D5 and
  not re-read.
- **contract-keeper:** no BLOCKER or MAJOR; a patch is right. MINOR 1 (sign-up's 409 `FLAG_OFF`) fixed; NITs fixed:
  `status` a `Literal`, `phone` `repr=False`, the CHANGELOG's "Retires" line and `PHONE_INVALID` wording, the
  shape test's `FLAG_OFF`, amount 99 and search 401.
- **concurrency-clock:** no BLOCKER, MAJOR or MINOR (the races had been forced meanwhile). NITs fixed: the races
  assert the loser stored and audited nothing, the full lock order in the router's and sign-up's docstrings, the
  version reader skips comments, the admin README's note (don't credit an account during its LIVE drop: its bids
  answer 503 while the credit holds the wallet). Left: sign-up's two redundant statements on a new wallet (not a
  perf path; `credit()` stays as it is), the `FOR UPDATE` step of the cap race woken by one commit rather than
  held, and the reader living in an `HTTP_STACK` file.

## Deviations
- **One task, not the lead's split** (the owner's D1).
- **Sign-up fails closed when the database refuses demo money** (409 `FLAG_OFF`, nothing made), rather than
  signing up without the credit (plan §3.2; start-up refuses that disagreement anyway).
- **`make test-credit` takes `PHONE` from the environment** (the Makefile passes it so), not a `--phone`
  argument; `AMOUNT` is whole ETB (1..1,000).
- `user.signed_up` gained `demoCreditSantim` (ledger-money NIT 4); the B16c test that pins its data says so.

## Follow-ups
- BACKLOG §1's "B16c's fixes never re-read" row: `619ced9` re-read and holds (this report); `3178226` still
  needs contract-keeper's re-read or the owner's word.
- drop-frontend: sync 0.13.5 (a new account at the cap with "Demo money"; V14's search and test credit).
- The owner may want the cap or the sign-up amount changed after the demo (O11, B16 D4).
