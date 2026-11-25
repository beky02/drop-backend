# B16 — Login with a phone number and an SMS code, and demo money

**Status:** proposed 25 Nov 2026, rewritten twice that day after the user's direction. Not approved yet: D1, D2 and D4
are the user's; D3 is decided.
**Decided by the user (25 Nov 2026):**
- Phone-number login is a **permanent** way in, in **production** too. It is not a demo shortcut.
- The SMS provider is **replaceable**: start with a local provider, switch (for example to telebirr's or Ethio
  Telecom's SMS) if the product succeeds. The code depends only on `SmsPort`.
- **Telebirr payments are phase 2**, after Ethio Telecom accepts the proposal and the demo.
- **For the demo**, every new account gets **ETB 1,000** of demo money, and admins can add more.

**Depends on:** nothing. **Blocks:** the demo, and every hosted build (today the only login needs a telebirr auth
code). drop-frontend needs a login screen and a "demo money" label: a contract request follows this spec.
**Read first:** CLAUDE.md (rules 1, 4, 5, 9, 11), PRD "Zero sign-up" and the channel table, TDD §2.1, §2.4, §3.4
and §11.1–11.2, ADR-009, ADR-010, ADR-011, `app/modules/auth/README.md`, `app/modules/users/service.py` and
`repo.py`, `app/modules/wallet/service.py`, `app/core/eligibility.py`, `app/core/money.py`, `app/core/limits.py`,
`app/adapters/sms/README.md`, `app/shared/config.py`, `tools/seed.py`, migration 0001's TEST_CREDIT guard.

## Doc change (approving this spec approves it)
PRD ("Zero sign-up… No OTP, password or form", "Standalone web + OTP" out of scope) and TDD §2.1 ("Login (no OTP,
no password)") say the opposite. A new **ADR-018 (phone login, demo money)** replaces that: the account is the
phone number, proved by an SMS code; telebirr login, when it comes, signs in to the same account; until phase 2
the only money is demo money, which the database refuses in production. TDD §2.1, §11 and the PRD lines are
rewritten to match.

## Part 1 · Phone login
1. `POST /v1/auth/otp/request {phone}`: normalises the number (`2519…` Ethio Telecom, `2517…` Safaricom), stores a
   hashed 6-digit code and queues the SMS through `SmsPort`. Same answer whether or not the number has an account.
2. `POST /v1/auth/otp/verify {phone, code}`: the right code in time returns the same `Session` as today (15-min
   access JWT, refresh token, rotation, reuse detection, the consent gate).
3. A number with no account yet also sends a **name and date of birth** on its first verify (`409
   PROFILE_REQUIRED` until it does). The name makes the handle; the DOB goes through the existing `age_gate`
   (under 18 refused, no row created).
4. A real SMS adapter replaces the `gateway.py` placeholder, so the same provider also sends B10's reminders,
   results and the claim SMS.

**Part of the feature, because every SMS costs money** (not B12b hardening): a code lives 5 minutes and allows 5
tries; a resend waits 60 s; at most 5 codes per number an hour and 10 a day, plus a per-IP limit. Codes are stored
hashed. Logs never carry the number or the code (rule 11).

## Part 2 · Demo money
The money is the existing `TEST_CREDIT` ledger type, written only by `modules/wallet`. Migration 0001's trigger
already refuses it outside `dev`/`test`/`staging`, so **production can never hold demo money**: no change there.
Entry fees and bids spend it exactly like real money (same ladder, limits, refunds, ledger and invariants).

1. **Sign-up credit:** when a new account is created (by phone or later by telebirr) in an environment that allows
   test credit, its wallet gets ETB 1,000 `TEST_CREDIT` in the same transaction. Once per account, idempotent on the
   user id. Where test credit isn't allowed, no credit and no error. Amount in config
   (`SIGNUP_TEST_CREDIT_SANTIM`, default 100 000; 0 turns it off).
2. **Admin top-up:** `POST /v1/admin/users/{userId}/test-credit {amountSantim, reason}` with an `Idempotency-Key`.
   Roles OPS and FINANCE (ADR-010). One admin is enough, because it isn't real money (real adjustments keep their two
   approvals, B09f). Each one is an `audit_log` row. Refused with 409 `BALANCE_CAP` if it would go over the cap (D4),
   and by the database outside the test environments.
3. **Finding the user:** `POST /v1/admin/users/search {phone}` (OPS, FINANCE, SUPPORT) → id, handle, balance. The
   number goes in the body, never the URL or the logs.
4. **No admin screen in this task:** a `make test-credit PHONE=… AMOUNT=…` dev tool calls the endpoint with
   `make admin-token`. A button in the admin console is drop-frontend's.
5. Top-ups through telebirr stay off (`TOPUP_ENABLED` OFF) until phase 2.

## Decisions for the user (A is recommended for each)

### D1 · What an account is keyed on
Today every user is keyed on `telebirr_open_id` (`NOT NULL`, migration 0001; about 26 places read it).
- **A: the phone number is the account.** A new migration makes `msisdn` unique and `telebirr_open_id` nullable
  (still unique). When telebirr login arrives, telebirr gives a verified number, so it signs in to the same
  account and fills in the open id. One person, one account, whichever way in.
- **B: a separate `user_identities` table** (provider + subject → user). More general, more work, no gain now.

Known risk with either: operators recycle numbers, so a new owner of an old number would get the old account.
Noted in ADR-018; handled later.

### D2 · The SMS provider to start with
- **A: AfroMessage.** Local, on Ethio Telecom and Safaricom, has a developer API. We generate and check codes
  ourselves and only send text through it, so switching later is one new adapter file.
- **B: another provider you prefer** (SMS.to, HahuCloud, …). Same design.

Either way **you open the account and register the sender ID** (it can take days). Dev and tests keep the SMS sink.

### D3 · Where the demo runs — decided by the user (25 Nov 2026): the dev server
The demo runs on `make dev` (`DROP_ENV=dev`): test credit, the telebirr mock and `make flags-on` already work
there. No new environment; staging and production are untouched. The plan checks that a dev server reached from
phones on the same network (not localhost) works: the API and gateway addresses, CORS, and the SMS provider used
instead of the sink for the demo.

### D4 · The balance cap
The wallet cap is ETB 1,000 (`BALANCE_CAP_SANTIM`), so the sign-up credit fills it. The daily spend limit is
ETB 300 and the monthly ETB 2,000 (`user_limits` defaults).
- **A: keep the launch rules.** ETB 1,000 at sign-up; an admin top-up only fills back up to ETB 1,000. The demo shows
  the real limits, and nothing changes in `app/core` or the golden files.
- **B: a higher cap in staging only.** Admins could add beyond ETB 1,000, but the cap becomes per environment and
  the frontend's copy for `BALANCE_CAP` differs from launch.

## Acceptance criteria
1. Contract first: the four new operations, their errors (400, 401 `INVALID_CODE`, 403 `AGE_RESTRICTED`, 409
   `PROFILE_REQUIRED` / `BALANCE_CAP`, 429 `RATE_LIMITED` with `Retry-After`) and `Session` in
   `contracts/openapi.yaml`; minor bump in `contracts/CHANGELOG.md` with a **Frontend** note. No drift.
2. Tests first (money and auth): a right code logs in; a wrong, expired, reused or 6th try fails; the limits hold;
   `PROFILE_REQUIRED` for a new number; under 18 refused with no row and no credit; the session refreshes and is
   revoked like today's.
3. A new account in staging/test has exactly one ETB 1,000 `TEST_CREDIT` entry, also under concurrent first logins
   of the same number; in production config it has none and sign-up still works.
4. An admin top-up credits once per `Idempotency-Key`, writes one `audit_log` row, respects the cap, and is refused
   for other roles and in production. Invariants (`make verify`) stay clean after demo drops.
5. D1 = A: existing telebirr users and tests still pass; a number that logs in by phone and later by telebirr is
   one account.
6. The SMS adapter sends through `SmsPort` with fixed error messages; a failed send retries through the
   notifications worker; the sink still works in dev.
7. `OTP_LOGIN_ENABLED` is a server-side flag, ON by default (it moves no money); OFF makes the OTP routes 404.
8. No number, code or token in any log line (the PII log test covers the new routes).
9. ADR-018, PRD, TDD §2.1 and §11, and the auth, users, wallet and sms READMEs updated. `make verify` green. No bid
   path, engine or gateway change, so no `make perf`.

## Not in this task
The frontend login screen and admin button (drop-frontend's tasks from this contract), telebirr login and
payments (phase 2), B12b hardening beyond the limits above. For later: a self-given DOB is weaker than telebirr's
KYC; whether it's enough for paid drops in production is a legal question for phase 2.
