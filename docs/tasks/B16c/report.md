# B16c report — phone login, part 2: making the account

**Status:** built and reviewed; GATE_STATUS. Branch `task/B16c` (worktree `b16c-2547eb`), from `main` `bfcbfe7`.
Not merged, not pushed. No BLOCKER or MAJOR open.

## What changed
The owner split B16c at its plan gate (26 Nov 2026): **B16c** makes the account; **B16d** changes it (the rename,
support's session revoke). The owner's answers: D1 no blocked words for the demo; D2 the first rename may come
right after sign-up; after the security review, **at most 5 digits in a handle** in all; `make gate` now,
`make perf AB=main` owed.

- **Contract 0.13.4** (patch, contract-keeper confirmed): `POST /auth/signup`, `GET /handles/check`,
  `GET /handles/suggest` served; `SIGNUP_TOKEN_INVALID`, `HANDLE_TAKEN`, `HANDLE_INVALID` and the five
  `Problem.reason` values unmarked; sign-up's key tightened to `IdempotencyKeyV4`, its 404 and 503 written out, an
  `x-pending` for B16a's demo credit (a new account starts at 0); 403 on `/handles/*` for a suspended or closed
  account's session; `flags.otpLogin` described as served; `PATCH /me/handle`, the admin revoke,
  `HANDLE_CHANGE_TOO_SOON`, `HANDLE_LOCKED_LIVE` and `Problem.nextChangeAt` retagged **B16d**. `GET /config`'s
  `handle` pattern now refuses a 6th digit anywhere, and both text patterns list only assigned Ethiopic letters.
- **`app/core`** (tests first, 100 %): `handles.handle_reason` (the O13 rule in the contract's order, at most 5
  digits), `SUGGESTION_WORDS` / `suggestion` / `suggestion_number_range`; `blocked_handles.BLOCKED_HANDLE_WORDS`
  (empty, D1); `text_rules`: `ETHIOPIC_LETTERS` = the assigned letters of the four Ethiopic blocks (the old ranges
  let 51 unassigned code points through, which `hashchain.is_canonical_handle` refuses: such a handle could never
  bid) and `HANDLE_RULE`'s digit lookahead `(?!(?:[^0-9]*[0-9]){6})`.
- **`app/modules/auth`:** `signup.py` (one transaction: the token `FOR UPDATE NOWAIT`, the 15-minute replay, then
  the handle and consent checks, the account, the session, the token used with its number dropped, the number's
  other live tokens voided `SKIP LOCKED`, the audit rows `user.consent_accepted` and `user.signed_up` last),
  `signup_repo.py`, `hashing.py` (`signup_key`, `signup_body`), the route, `SignupIn`, `deps.handle_caller` (a
  `Signup-Token` header or a session, per IP then per token or user), `settings_policy`;
  `otp.audit_replay(..., action=)`.
- **`app/modules/users`:** `create_phone_account`, `handle_taken`, `suggest_handles`, the `/handles/*` routes;
  `ClaimIdentity.display_name` and `NotifyContact.open_id` are `None` for an account made by phone (they were the
  text "None").
- **Others:** `/config` `otpLogin = otp_login_served`; claims: confirming without a name answers 422 (until B23);
  notifications: a PUSH notice without an open id is skipped `NO_CHANNEL`; `ErrorCode` +3; the `Signup-Token`
  header redacted in Sentry; settings `RATE_LIMIT_SIGNUP_IP_*`, `RATE_LIMIT_HANDLES_IP_*`, `RATE_LIMIT_HANDLES_*`;
  `api.py`'s version `0.13.4`.
- **Docs:** PRD §1.1, §5.1, §7.1, §7.2 and TDD §8.3, §11 rewritten to ADR-018; ADR-018 "As built" for B16c; the
  auth, users and core READMEs; `.env.example`; CHANGELOG 0.13.4.
- **No migration** (0014 holds every column). `tools/selection.py`, `docs/tasks/README.md` and `BACKLOG.md` untouched.

## Criteria ↔ evidence
| Criterion (B16c's share) | Evidence |
|---|---|
| 1. The operations as described, no B16c mark left, the B17 xfails pass, no drift | `tools.contract_drift`: OK; `tests/contract/test_routes_match_contract.py` (3 xfails now pass), `test_b17_v2_contract.py` (C4 here + pending B16a, C5, C6 here; C7, C9 B16d; C11; `test_no_b16c_mark_left`), `test_b09e_schema.py`, `test_contract_valid.py` in `make check`; `tests/contract/test_b16c_responses_match_contract.py` (every body against its schema, the five reasons asserted) SLOW_CONTRACT |
| 2. Tests first for the rule, both scripts, mixed, the digits, the blocked list, the property against `HANDLE_RULE`, 100 % | `tests/unit/core/test_handle_rule.py` (written before the rule: they failed on import first), `test_blocked_handles.py`, `test_text_rules.py` (`test_ethiopic_letters_are_exactly_the_assigned_letters`); `app/core` 100 % in the fast-test coverage run |
| 3. Sign-up and its replay (integration) | `tests/integration/test_signup_api.py`: 30 cases (account + consent + preference + session; a failure in the last step leaves nothing and the token live; used/voided/expired/unknown → 400; taken in any case → 409 with the token usable; reasons → 422; bad bodies; the number NULL once used; non-v4 keys; the number taken meanwhile; other live tokens voided; 404; the per-IP limit; the replay mints and revokes `REPLAYED`, is audited, ends after the window, after logout, for an inactive account; another body → 422; another key → 400; a failed key retried; the replay across a consent bump; the sweep keeps a used token through its window) SLOW_SIGNUP |
| 4. Concurrency (B16c's half) | `tests/concurrency/test_signup_races.py`, forced with a holder connection and `pg_locks`: one token twice (503 at once, then one account), the same key in parallel, one handle in any case (held insert → 409, the loser's token usable), two tokens of one number (held insert → 400; rollback → 201), the replay waiting on a logout (400) and on a held session (mints, the first family 401), the sweep against a token used at its expiry (kept; rollback → deleted); `tests/unit/auth/test_signup_repo.py` pins `FOR UPDATE NOWAIT` and `SKIP LOCKED` SLOW_RACES |
| 5. Check and suggest (B16c's half) | `tests/integration/test_handles_api.py`: a token or a session, 401 without, a bad session 401 whatever the token, used/expired/voided/unknown/too long → 401, a token in the query → 401, the reasons, taken in any case, your own handle exact vs a case change, the rule before taken, checking doesn't use the token up, 422 bounds, limits per token, per user and per IP; suggest gives three free valid handles, with a session, 401 without, skips taken ones SLOW_HANDLES |
| 7. `otpLogin` where `otp_login_served`; no "None" | `tests/unit/test_client_config.py::test_otp_login_follows_otp_login_served` (7 cases); `tests/integration/test_phone_account_identity.py` (claim identity and contacts None, the claim view's `recipientName` null, confirming → 422 with nothing written); `tests/unit/test_notification_open_id.py` |
| 8. No number, sign-up token or key in a log line | `tests/integration/test_no_pii_in_logs.py::test_phone_login_logs_contain_no_pii` (+ sign-up 422/409/201, its replay, another body, check and suggest with the header, a token in a query; no plain token, key or refresh token stored; the used token's row keeps no number) SLOW_PII |
| 9. PRD, TDD §8.3 and §11, ADR-018, the READMEs as built | `docs/prd.md`, `docs/tdd.md`, `docs/decisions/ADR-018-phone-login.md`, `app/modules/{auth,users}/README.md`, `app/core/README.md` |

Criteria 4 (the rename, the revoke), 5 (the rename) and 6 are B16d's (the split).

## Runs
RUNS

## Gates
GATES

## Reviews (on `98ea306`; every finding addressed by `619ced9`, none re-read by a reviewer)
- **contract-keeper:** 0.13.4 as a patch confirmed. MAJOR 1: sign-up promised B16a's demo credit → an `x-pending`
  (B16a), the text and the CHANGELOG say a new account starts at 0. MINOR 2 (403 on `/handles/*`), 3 (the five
  reasons asserted), 4 (suggestions are 2–4 digits), 5 (staging on the mock waits for B16b, not B16c): fixed. NITs
  6–11: fixed.
- **security-privacy:** 0 BLOCKER, 0 MAJOR. MINOR 1: one `_` let a 10-digit number into a handle → **at most 5
  digits in all** (the owner, 26 Nov 2026), in the server and the served pattern. MINOR 2: sealing's cost was
  overstated (no new secret: a key derived from the token; but a `bytea` column, migration 0015) → ADR-018
  reworded, a BACKLOG row; the number's other live tokens are now voided at sign-up. MINOR 3: the ingress
  allowlist → a BACKLOG row for B16b. NIT 1 (impersonation, look-alikes): the owner's, a follow-up. NIT 2
  (`signup-token` in Sentry's header list): fixed. NIT 3 (the replay before the body checks; a
  `user.consent_accepted` row): fixed.
- **concurrency-clock:** 0 BLOCKER, 0 MAJOR. MINOR 1 (the sweep race didn't force anything), 2 (NOWAIT unproven),
  3 (no forced replay-session race), 4 (the two-tokens race not forced): forced tests added (above). MINOR 5 (the
  plan said no perf path, but `api.py`'s version is one): the plan corrected; the owner chose perf owed. NITs
  (the lock-order wording, a test docstring, the replay before the body checks): fixed.

## Deviations from the plan
- Plan §2's files: the sweep test is in `test_signup_api.py` (not `test_otp_sweep.py`); the identity tests in
  `test_phone_account_identity.py` (not `test_users.py` / `test_claims_api.py`); the push test in
  `tests/unit/test_notification_open_id.py`. `tests/_signup.py` holds the shared sign-up helpers.
- After the reviews: the handle and consent checks moved from the route into the transaction, after the replay;
  sign-up writes `user.consent_accepted` too, and voids the number's other live tokens; at most 5 digits (the
  owner).
- `GET /config`'s Ethiopic letters narrowed to assigned code points (found while writing the property test; plan
  §8's "Ethiopic range" risk).
- `api.py` changed (its version string): the plan said it wouldn't, so perf became required (owed, the owner).

## Follow-ups
- `make perf AB=main` on the 6 HTTP perf tests, owed at the owner's word (only `api.py`'s version string changed).
- B16d: the rename and support's revoke (plan §4's design; the users README's note that a handle UPDATE is a key
  update).
- Seal the sign-up token's number (the token-derived key, a `bytea` column in 0015), before launch.
- The public ingress allowlist: `/v1/auth/otp/*`, `/v1/auth/logout`, `/v1/auth/signup`, `/v1/handles/*`, with its
  ingress tests, before any hosted phone login (B16b).
- Impersonation: a reserved-brand list (`DROP_Support`, `Telebirr`, `Admin`, `Official`) apart from the offensive
  words, and look-alike handles (`SeIam_42` beside `Selam_42`: a skeleton index) — the owner's, before launch.
- Push for accounts without an open id (phase 2): a NEW_DROP alert queued as PUSH is skipped `NO_CHANNEL`, not
  sent by SMS instead.
- The contract version out of `app/entrypoints/api.py`, so a contract bump doesn't select perf tests.
- drop-frontend: sync 0.13.4.

## Board changes for the merge
BOARD
