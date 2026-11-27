# B16a plan — demo money

**Status:** approved at the plan gate by the owner (27 Nov 2026, "Approved": every recommendation in §6):
- **D1:** one task (no split; no B16e).
- **D2:** `make gate` in place of the spec's `make verify`.
- **D3:** the contract version out of `api.py` (read from `contracts/openapi.yaml`), folded in.
- **D4:** `make gate` (~30 min, over the 15 min line: yes) and then `make perf AB=main` (~10 min), both on AC power, alone.
- **D5:** security-privacy re-reads `619ced9` (B16c's sign-up fixes) for BACKLOG §1's row.
- **Confirmed:** a fresh account sits at the ETB 1,000 cap; an admin credit to it is 409 `BALANCE_CAP` until it spends (O11).
Branch `task/B16a` in the main checkout, cut from `main` at `d96a5ed`, beside B13f (its own worktree; parallel
mode). Scope brief: the project-lead, mode `scope B16a` (27 Nov 2026): READY TO PLAN yes, size **L** (~2.5–3 h +
gates), no migration, a split proposed (§1).

## 1. Split (the owner's call, D1)

The lead proposes:

| Part | What | Size |
|---|---|---|
| **B16a part 1, the sign-up credit** | ETB 1,000 `TEST_CREDIT` in sign-up's transaction, `SIGNUP_TEST_CREDIT_SANTIM`, the "Demo money" label, the `x-pending` off `POST /auth/signup`, the contract version out of `api.py` (0.13.5) | M-, ~1–1.5 h |
| **B16e (new spec), the admin routes** | `POST /admin/users/search`, `POST /admin/users/{userId}/test-credit`, `make test-credit` (0.13.6) | M, ~1.5 h |

**My recommendation: one task.** The split saves no gate time. Part 1 changes `app/modules/auth`, and part 2
changes `app/modules/admin`, `app/modules/wallet` and `app/shared/config.py`. Each half alone reaches almost every
slow test, because of the routes rule: every test that logs in or makes a drop through `tests/_api.py` names an
`auth` or an `admin` route. B16c's gate touched the same `auth` module and ran 1,898 of 1,901 slow tests in 25 min.
So a split means two ~30 min gates instead of one. Perf is needed once either way, for `api.py` (§5). The admin
routes are already fully written in the contract (B17), so they add code, not design. One plan, one contract
bump, one review panel. If the owner takes the split, §3.3–§3.5 and criteria 4–6 move to B16e's spec, and its
router is mounted from the admin router so that B16e changes no `api.py`.

The plan below is the whole task.

## 2. Acceptance criteria → tests

The spec lists scope and no numbered criteria. These are the criteria, written from its four bullets, the
contract (B17's text for the two admin operations) and ADR-018 Decision 7:

| Criterion | Tests |
|---|---|
| 1. **The sign-up credit.** A new account gets `SIGNUP_TEST_CREDIT_SANTIM` (default ETB 1,000) of `TEST_CREDIT` in sign-up's transaction, after the other tokens are voided and before the audit rows. It is booked once per account: its ledger key `signup:demo-credit` is unique per user, and its ref is the user id. A sign-up replay credits nothing again. A failure later in the transaction rolls the credit back with the account. `0` turns it off. Where demo money isn't allowed (production), sign-up gives no credit and no error. The setting is bounded to 0..ETB 1,000 when the config loads, so it can never make every sign-up hit `BALANCE_CAP`. A telebirr login gets no credit. | `tests/integration/test_demo_money_api.py`: `test_signup_credits_demo_money_once` (201; `GET /wallet` balance 100,000; one `TEST_CREDIT` row with ref `TEST` = the user id, key `signup:demo-credit`, version 1), `test_signup_replay_credits_nothing_again`, `test_signup_credit_off_when_zero` (no wallet row, no ledger row), `test_failure_after_the_credit_rolls_it_back` (the audit write fails → no account, no wallet, no ledger row, the token still live), `test_database_refusal_makes_no_account` (deployment `production` set by the migrator while the app says `test` → 409 `FLAG_OFF`, nothing written, the token still live: §3.2), `test_telebirr_login_gets_no_credit`; `tests/unit/test_demo_money.py`: `test_demo_money_only_outside_production` (dev, test, staging yes; production no), `test_signup_credit_defaults_to_the_cap_and_zero_turns_it_off`, `test_signup_credit_bounded_by_the_cap` (−1 and 100,001 refused), `test_only_the_guards_refusal_is_demo_moneys`; integration also `test_signup_credit_setting_is_the_amount`, `test_signup_in_production_credits_nothing` |
| 2. **"Demo money" in the wallet history.** `TEST_CREDIT`'s English label (and Afaan Oromo, which falls back to English) is "Demo money". | `tests/unit/core/test_ledger_labels.py::test_test_credit_is_demo_money`; `test_demo_money_api.py::test_signup_credit_label_in_the_ledger` (`GET /wallet/ledger`) |
| 3. **The contract.** 0.13.5 is a patch. `POST /auth/signup` loses its `x-pending` and its text says what is credited and where. The two admin operations lose `x-implemented: false` / `x-task: B16a`, so no B16a mark is left. No drift. The bodies validate against their schemas. The API's version is read from `contracts/openapi.yaml`. | `tests/contract/test_routes_match_contract.py` (their xfails become passes); `tests/contract/test_b17_v2_contract.py` (C4 → `here` only, C10 → `here`, new `test_no_b16a_mark_left`); `tests/contract/test_b16a_responses_match_contract.py` (the search 200 with a user and with `null`, the credit 200, and each problem: 403, 404, 409 ×2, 422 ×3, 429); `tests/contract/test_contract_valid.py` and `tests/unit/test_api_surface.py` (the version equals the contract's); `tests/unit/test_contract_version.py` (the reader: the `info` block's version, never another `version:` key); `tests/unit/test_contract_drift_cli.py` (its "declared, not served, not marked" example moves to B16d's revoke); `python -m tools.contract_drift` OK |
| 4. **Admin test credit.** `POST /admin/users/{userId}/test-credit {amountSantim, reason}` with an Idempotency-Key. OPS and FINANCE only, one admin. The answer is 200 `{entryId, balanceAfterSantim}`: a `TEST_CREDIT` entry ("Demo money"), audited last as `user.test_credited` with the admin, the amount, the entry and the reason. A replay with the same key returns the stored answer and writes nothing. The same key with another body is 422. Over the cap: 409 `BALANCE_CAP`, nothing written, not audited. No such user: 404. Production: 409 `FLAG_OFF`, and so is a database refusal. A reason holding personal data, an amount outside 100..100,000, or extra fields: 422. | `tests/integration/test_admin_users_api.py`: `test_credit_books_demo_money_and_audits`, `test_credit_replay_returns_the_stored_answer`, `test_credit_same_key_other_body_is_422`, `test_credit_over_the_cap_is_409_nothing_written`, `test_credit_unknown_user_is_404`, `test_credit_roles` (OPS, FINANCE 200; ADMIN, SUPPORT, COMPLIANCE 403; a user session or no token 401), `test_credit_bad_bodies_are_422` (a reason with a phone number, amount 99 and 100,001, a missing key, an extra field), `test_credit_refused_by_the_database_is_409_flag_off`, `test_credit_in_production_is_409_flag_off` (the route's settings check: the rig built with a production-like settings object, or the check unit-tested; §3.4); `tests/concurrency/test_admin_credit_races.py`: `test_same_key_twice_at_once_books_once`, `test_two_credits_past_the_cap_one_wins` (one 200, one 409 `BALANCE_CAP`; the wallet lock serialises them; both forced to wait on a holder first) |
| 5. **Admin user search.** `POST /admin/users/search {phone, reason}`, OPS and FINANCE only. It takes any form `POST /auth/otp/request` takes and answers 200 `{user}` (`userId`, `handle`, `status`, `createdAt`, `balanceSantim`), or `user: null` when no account holds the number. A number that isn't an Ethiopian mobile is 422 `PHONE_INVALID`. Every search is audited (`user.searched`) with the admin, the reason and the matched user id or none, never the number. It is limited per admin (429), keyed on the admin, never the number. The number is never in the URL, a log line, a problem's `detail` or the audit row. | `test_admin_users_api.py`: `test_search_finds_the_account_in_any_form` (`+2519…`, `2519…`, `09…`, `9…`), `test_search_no_match_is_null`, `test_search_invalid_number_is_422_phone_invalid` (and the body doesn't echo it), `test_search_is_audited_without_the_number`, `test_search_rate_limited_per_admin` (a second admin is not limited; the count is overridden small, no clock), `test_search_roles`, `test_search_bad_bodies_are_422` (a reason with personal data, no reason, an extra field); `tests/integration/test_no_pii_in_logs.py::test_admin_user_routes_log_no_number` (search found / none / invalid / 429 and a credit: no spelling of the number in any log line) |
| 6. **`make test-credit PHONE=… AMOUNT=…`** (a dev tool, `AMOUNT` in ETB). It refuses unless `DROP_ENV` is dev or test, mints a dev OPS token (`tools/admin_token.py`), searches through the admin API, then credits. It prints the user id, the handle and the new balance, never the number. No account, or `BALANCE_CAP`, exits 1 with a plain message. | `tests/unit/test_demo_credit_tool.py`: `test_refuses_outside_dev_and_test`, `test_etb_to_santim` (whole birr only); `test_admin_users_api.py::test_make_test_credit_through_the_api` (the tool's `credit_by_phone` on the rig's client: the search, the credit and its output with no number) |

## 3. Design

### 3.1 Contract 0.13.5 (contract first; contract-keeper confirms the kind)
- `POST /auth/signup`: `x-pending` (B16a) off. "A new account's balance is 0 until B16a…" becomes: where demo money
  is allowed (`GET /config` `money.demo`: every deployment but production), the account starts with ETB 1,000 of
  demo money (a `TEST_CREDIT` entry, "Demo money" in the history), credited once, in this transaction. A replay
  credits nothing again. In production it starts at 0.
- `/admin/users/search`, `/admin/users/{userId}/test-credit`: `x-implemented: false` and `x-task: B16a` off. Their
  text stands as B17 wrote it. The conventions' "B16a:" prefix on the per-admin search limit and the "(B16d,
  B16a)" roles line say only B16d where they are about the revoke.
- `info.version` 0.13.5; CHANGELOG: the credit, the label "Demo money" (was "Test credit"), the two admin
  operations served (V14), a fresh account at the cap (an admin credit is 409 `BALANCE_CAP` until it spends),
  **Frontend:** sync 0.13.5. No schema, `ErrorCode` or WS change; no golden CSV.

### 3.2 The sign-up credit (`app/modules/auth/signup.py`, `_create`)
- After `void_others`, before the audit rows (BACKLOG §4 B16a row 1, where the marker comment sits):
  `if settings.signup_credit_santim: await demo_credit(conn, user_id, Santim(…), ref_id=user_id,
  idem_key="signup:demo-credit")`.
- `Settings.signup_test_credit_santim: int = Field(default=100_000, ge=0, le=BALANCE_CAP_SANTIM)`.
  `Settings.demo_money` is `drop_env in ("dev", "test", "staging")`, the rule `/config`'s `money.demo` already
  uses (`client_config` switches to the property: one rule, one place). `Settings.signup_credit_santim` is the
  setting where `demo_money`, else 0.
- Production decides on the settings, before any insert, so no sign-up there ever reaches the trigger. The
  trigger (0001's `ledger_entries_test_credit_guard`, fail closed) stays the backstop. If the database ever
  disagrees with `DROP_ENV`, which `assert_deployment_env` refuses at start-up, the refusal is 409 `FLAG_OFF` and
  the transaction rolls back: no account, the token still live. It fails closed. **Not chosen:** a savepoint that
  swallows the refusal and signs up without the credit. That adds two round trips to every sign-up for a case
  start-up already refuses, and it would hide a misconfigured database.
- Lock order (the docstring gets it): `signup_tokens` → … → the number's other tokens (`SKIP LOCKED`) →
  **`wallets`** (a new row: insert, then `FOR UPDATE`; nobody else can hold it, since the user isn't committed) →
  `ledger_entries` → `audit_log`. No network call. Sign-up's `now` stays `db_now_ms`. The ledger's `created_at` is
  the database default.
- The replay path (`_replay`) never reaches `_create`, so it credits nothing (tested).

### 3.3 The wallet (`app/modules/wallet`)
- New `demo_credit(conn, user_id, amount, *, ref_id, idem_key) -> LedgerEntry`: `credit(…, TEST_CREDIT, TEST, …)`.
  The 0001 guard's refusal (SQLSTATE 23514 with the guard's own message; other `check_violation` triggers keep
  their 500) becomes 409 `FLAG_OFF`. It is in `interface.py`. It is not named `test_*`, so pytest never collects
  it from an import.
- `insert_entry`, `credit`, `spend` and the bid path are unchanged.

### 3.4 Admin routes (`app/modules/admin/users_router.py`, `schemas.py`)
- **Test credit:**
  1. A role check (OPS, FINANCE).
  2. `settings.demo_money`, else 409 `FLAG_OFF` before any transaction.
  3. `tx`: `lock_key` (admin scope) → `replay` → the user exists (`users.auth_state`, else 404) →
     `demo_credit(ref_id=uuid7(), idem_key=f"test-credit:{ref_id}")`. That is a fresh server key: the admin store
     makes it once per admin key, and the client's key never reaches the ledger.
  4. `store` 200 → `audit_write` last (`user.test_credited`: `amountSantim`, `entryId`, `balanceAfterSantim`,
     `reason`).

  Lock order: the admin key → `wallets FOR UPDATE` (waits up to `lock_timeout`, then 503 Busy, as the contract
  says) → `ledger_entries` → `audit_log`. While it holds a user's wallet, that user's bid answers 503 (`NOWAIT`):
  short, admin-only. A SUSPENDED or CLOSED account may be credited (the contract doesn't refuse it).
- **Search:**
  1. A role check (OPS, FINANCE).
  2. The per-admin limit (`settings_policy(settings, "admin_search")`, subject `admin:<id>`, before the database;
     `app/shared/ratelimit.py` unchanged).
  3. `normalize_msisdn` (422 `PHONE_INVALID`, no echo).
  4. `tx`: `users.lookup_by_msisdn` (new: id, handle, status, created_at) → `wallet.get_balance` → `audit_write`
     (`user.searched`, entity id = the match or null, data `{reason, found}`) → 200.

  New settings: `RATE_LIMIT_ADMIN_SEARCH_COUNT` 30, `_WINDOW_S` 600.
- Bodies are `ApiInput` (exact). Both reasons use `public_text_problem`, like `AdminActionIn`.
- Mounted in `api.py`'s router list beside the other admin routers (`api.py` changes anyway: §3.5).

### 3.5 The contract version out of `api.py` (BACKLOG §4 B16a row 2, D3)
`api.py`'s `version=` reads `info.version` from `contracts/openapi.yaml`. A small line scan of the `info:` block,
read once and cached, is enough: no YAML load at each `create_app`. The image ships `contracts/` (Dockerfile line
19). A file that's missing or holds no version fails start-up. After this, a contract bump changes only
`contracts/`, which `tools/selection.py` maps to `tests/contract` alone, so it selects no HTTP perf test.
`tools/selection.py` stays untouched (it is B13f's).

### 3.6 `make test-credit` (`tools/demo_credit.py`, Makefile)
`make test-credit PHONE=… AMOUNT=…` (ETB, whole birr) → `python -m tools.demo_credit --phone … --amount-etb …`. It
works through the admin API (`API_URL`, default `http://localhost:8000`), because only `modules/wallet` writes the
ledger, so the credit is audited and idempotent like any admin's. It refuses unless `DROP_ENV` is dev or test.

### 3.7 Docs
- `docs/decisions/ADR-018-phone-login.md` "As built" (B16a).
- The auth, wallet, admin and users READMEs.
- `.env.example` (the three settings).
- The spec's Gates line read as `make gate` (BACKLOG §4 row, B13b).

## 4. Files

- **Contract:** `contracts/openapi.yaml`, `contracts/CHANGELOG.md`.
- **App:**
  - `app/modules/auth/signup.py`
  - `app/modules/wallet/{service,repo,interface}.py`
  - `app/modules/admin/{users_router,schemas}.py`
  - `app/modules/users/{service,repo,interface}.py` (`lookup_by_msisdn`)
  - `app/shared/config.py`
  - `app/modules/client_config/service.py` (`demo_money`)
  - `app/core/ledger_labels.py`
  - `app/entrypoints/api.py` (the version, the router)
- **Tools:** `tools/demo_credit.py` (new), `Makefile`.
- **Tests:** as in §2. No migration, no new table (`tests/_db.py` `DATA_TABLES` unchanged), no golden CSV.

## 5. Gates and the review panel

- **`make gate`** (D2), not the spec's `make verify` (B13b; the full verify only at the owner's word). It reaches
  almost every slow test (the `auth` and `admin` routes, `config.py`). I expect **~30 min** (B16c: 1,901 slow tests,
  25 min, plus static and fast tests). That is over the owner's 15 min line, so it needs a yes (D4). It runs on AC
  power, with B13f idle (the handshake), and `make gate DRY=1` first, quoted in the report.
- **`make perf AB=main`:** required (`api.py` is on the HTTP stack): the 6 HTTP perf tests, ~10 min, right after
  the gate, alone. Or owed at the owner's word, as B16c and B18a did (D4).
- **Reviews** (after the gate's green or before it, never alongside):
  - **ledger-money** (the spec names it): the credit in sign-up's transaction, once per account, the cap, the admin
    credit's idempotency and audit.
  - **security-privacy:** the number in the body only, never in the URL, logs, `detail`, audit or limiter key;
    OPS and FINANCE; the reason checks; the dev tool. Optional (D5): re-reading B16c's sign-up fixes `619ced9`
    for the §1 row.
  - **contract-keeper:** 0.13.5, the marks, the CHANGELOG.
  - **concurrency-clock:** the wallet in sign-up's lock order, the admin credit against the bid's `NOWAIT`, the
    version read.
- No load or chaos run. No golden CSV change.

## 6. Owner decisions at the gate

1. **D1 — split or one task.** My recommendation is one task (§1).
2. **D2 — `make gate`** in place of the spec's `make verify`.
3. **D3 — fold the "contract version out of `api.py`" row** (§3.5). Recommended.
4. **D4 — the runs.** `make gate` ~30 min (over 15 min: needs your yes), then `make perf AB=main` ~10 min, both
   alone on AC power. Or the gate now and perf owed like B16c.
5. **D5 — optional:** security-privacy also re-reads `619ced9` (B16c's sign-up fixes) for the §1 row.
6. **Confirm:** a fresh account sits at the ETB 1,000 cap, so an admin credit to it is 409 `BALANCE_CAP` until it
   spends (O11).

The spec has no open D-decisions of its own. The amounts (ETB 1,000, the ETB 1,000 cap) are the owner's (O11).

## 7. Doc conflicts (listed, not resolved silently)

1. The spec's Gates say `make verify`. CLAUDE.md and B13b make `make gate` every task's gate (BACKLOG §4) → D2.
2. The spec's search takes `{phone}`. The contract (B17, later) takes `{phone, reason}`, audits the reason and the
   match without the number, limits per admin and answers `user: null`. → The contract (contract first). The spec
   was written before it.
3. The spec's test credit names only 409 `BALANCE_CAP`. The contract adds 409 `FLAG_OFF`, 404 and 503. ADR-009
   calls TEST_CREDIT's guard an environment guard, not a flag, and the database raises 23514, not `FLAG_OFF`'s
   `DRF01`. → The contract's code. `demo_credit` maps that one refusal (§3.3).
4. "The ledger label 'Demo money'": the served `label` field is changed (`core.ledger_labels`). `group` ("TOPUP")
   and `reference` (`DEMO-…`) stay B24's.
5. Sizes and dependencies differ: the V2 joint plan says S and depends on B16; the spec says B16, B16c; the README
   said M; the scope says L. → Scope's L; B16 and B16c are both merged.

## 8. Risks

- **Money:** a fresh account is at the cap (by design, O11). V14 and the owner should know (CHANGELOG).
- **Money:** a `SIGNUP_TEST_CREDIT_SANTIM` above the cap would break every sign-up. The config bound refuses it at
  start-up.
- **Privacy:** a Pydantic 422 on `phone` must not echo it. The 422 bodies are checked in the tests, and the log
  scan covers the four outcomes.
- **Parallel:** B13f checked: no meta test lists `tools/`, so the new `tools/demo_credit.py` trips nothing. It is not named `test_*` (B13f's naming walk read such a module as a test; B13f fixed that on its branch). I tell B13f
  before it merges. No shared file.
