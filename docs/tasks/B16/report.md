# B16 report — phone login, part 1: signing in with an SMS code

**Status:** DRAFT — the gate, perf and reviews below are filled in as they finish. Branch `task/B16` (worktree
`b16-aae529`), cut from `main` at `cdee4fc`. Not merged, not pushed.

## What changed
The owner split B16 at its plan gate (26 Nov 2026): **B16** serves the code; **B16c** serves sign-up, handles,
the rename and the admin session revoke (its spec: `docs/tasks/B16c/spec.md`, written at close).

- **Contract 0.13.3** (patch): `POST /auth/otp/request`, `POST /auth/otp/verify` and `POST /auth/logout` are
  served; their marks, `OtpVerifyResult`, `Problem.triesLeft` / `lockedUntil`, four `ErrorCode` values and the
  `PHONE_INVALID` reason are unmarked; two `x-pending` B16 entries are gone (the 30/90 sessions, `locale` en);
  every other B16 mark now says **B16c**. Verify's Idempotency-Key must be a UUIDv4; the request's caps are
  written as built; `POST /auth/telebirr` gains its 404 (the mock's sign-in outside dev and test) and a 403 line
  (telebirr's number belongs to another account). CHANGELOG 0.13.3.
- **Migration 0014** (`0014_phone_login`): `users.msisdn` unique, `telebirr_open_id` and `display_name` nullable,
  `locale` default `en`, handles unique ignoring case, `handle_changed_at` (B16c); `REPLAYED` revoke reason; new
  `otp_numbers`, `otp_sends`, `signup_tokens` (HMACs only, but the sign-up token's `msisdn` until it expires);
  `drop_app` only.
- **`app/core/otp.py`** (pure, tests first, 100 %): the code, the SMS text (am/en/om, ≤ 70, the WebOTP line), the
  rolling caps per number and network with a per-number ceiling, the lock.
- **`app/modules/auth`:** `otp.py` (request, verify, the replay, the sweep), `otp_repo.py`, `hashing.py`
  (HMAC-SHA256, a domain per use), the three routes, `logout`, `start_session` shared with the telebirr login.
- **`app/modules/users`:** `account_for_msisdn`; `upsert_from_telebirr` never matches on the number and refuses
  (403) a number another account holds (ADR-018 Decision 1).
- **Settings:** `OTP_LOGIN_ENABLED` (on), `AUTH_HASH_SECRET` (required outside dev and test), the caps, the per-IP
  policies, `REFRESH_TOKEN_TTL_S` 30 d, `SESSION_MAX_AGE_S` 90 d, `mock_login_served`, `WEB_HOST` ≤ 30 (the SMS).
- **API process:** `AppResources.sms` (`build_sms`), closed at shutdown. **Worker:** `purge_auth_secrets` every
  minute.
- **Docs:** ADR-018 "As built", TDD §2.1 rewritten, the auth, users and core READMEs.

## Criteria ↔ evidence
(filled in after the gate)

## Gates
(filled in: `make gate` after B13d's merge, `make perf AB=main` — the owner said run it)

## Reviews
(filled in)

## Deviations from the plan
- Plan §2 named `tests/contract/test_b16_contract.py`: the marks left are checked by B17's own item rows
  (`tests/contract/test_b17_v2_contract.py`, C2–C12 updated), and the bodies by
  `tests/contract/test_b16_responses_match_contract.py`.

## Follow-ups
(filled in at close)

## Board changes for the merge
(filled in at close: /pm applies them after merging; B13d's session keeps `docs/tasks/README.md` and
`BACKLOG.md` meanwhile)
