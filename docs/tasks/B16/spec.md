# B16 — Login with a phone number and an SMS code

**Status:** rewritten 25 Nov 2026 (third time) to the V2 joint plan (`docs/v2-joint-plan.md`), whose owner decisions
it follows; approved at its plan gate. Demo money moved to its own task, B16a, and the real SMS adapter to B16b.
**Decided by the user (25 Nov 2026):**
- Phone-number login is a **permanent** way in, in **production** too. It is not a demo shortcut.
- The SMS provider is **replaceable** behind `SmsPort`; the first one is **AfroMessage** (comparison in
  `docs/sms-providers.md`).
- **Telebirr payments are phase 2**, after Ethio Telecom accepts the proposal and the demo.
- **For the demo**, every new account gets **ETB 1,000** of demo money, and admins can add more (B16a).
- From the plan (§3): the **18+ tick** at sign-up, no date of birth (O9); **3 wrong tries, then the number is locked
  10 minutes** (O10); user-chosen nicknames in **Amharic or English** (O13); **English** by default (O8); a 30-day
  sliding session with a 90-day cap (O34); no voice codes in phase 1 (O35).
- **After the demo** (O11): how a telebirr login links to a phone account (old D1) and the balance cap (old D4).
  This task keeps both answers possible: `msisdn` unique, `telebirr_open_id` nullable.

**Depends on:** B17, B17a (ADR-018, which criterion 4 updates)
**Blocks:** the phone demo, and every hosted build (today the only login needs a telebirr auth code)
**Read first:** CLAUDE.md (rules 1, 4, 5, 9, 11), `docs/v2-joint-plan.md` §3 and **Appendix A2** (the shapes), TDD
§2.1, §2.4 and §11.1–11.2, ADR-009, ADR-010, ADR-011, `app/modules/auth/README.md`, `app/modules/users/service.py`
and `repo.py`, `app/core/handles.py`, `app/core/eligibility.py`, `app/core/phone.py`, `app/adapters/sms/README.md`,
`app/shared/config.py`.

## Doc change (approving this spec approves it)
PRD ("Zero sign-up… No OTP, password or form", "Standalone web + OTP" out of scope) and TDD §2.1 ("Login (no OTP,
no password)") say the opposite. **ADR-018** (drafted in B17a) replaces them: the account is the phone number,
proved by an SMS code; a replay of verify or sign-up mints a fresh session and never re-sends a secret; until
phase 2 the only money is demo money, which the database refuses in production; a stronger age check (telebirr
KYC) is a condition for paid flags in production. TDD §2.1, §11 and the PRD lines are rewritten to match.

## Scope (shapes in the plan's Appendix A2)
1. `POST /auth/otp/request {phone, channel, locale}` → 202: normalises the number (`2519…` Ethio Telecom, `2517…`
   Safaricom), stores a hashed 6-digit code, queues the SMS through `SmsPort`. The same answer whether or not the
   number has an account; a repeat before `resendAvailableAt` sends nothing. `voice` → 409 CHANNEL_UNAVAILABLE.
2. `POST /auth/otp/verify {phone, code}` + Idempotency-Key → `SIGNED_IN` with a Session (15-min access JWT, refresh
   token, rotation, reuse detection) or `PROFILE_REQUIRED` with a single-use sign-up token (15 min, hashed, bound
   to the number). Never 401.
3. `POST /auth/signup {signupToken, handle, locale, smsReminders, isAdult: true, consentVersion}` → 201 Session:
   the account, consent and (B16a) the demo credit in one transaction. No name at sign-up: `display_name` becomes
   nullable; the claim asks for it (B23).
4. Handles: user-chosen, the plan's O13 rules, a `lower(handle)` unique index (today's UNIQUE is case-sensitive);
   `GET /handles/check`, `GET /handles/suggest`, `PATCH /me/handle` (once per 30 days, never while in a live drop).
5. `POST /auth/logout`; `POST /admin/users/{userId}/sessions/revoke` (SUPPORT, OPS, audited).
6. Limits, because every SMS costs money: a code lives 5 minutes; 3 wrong tries lock the number 10 minutes; a
   resend waits 60 s; at most 5 codes per number an hour and 10 a day, plus per-IP limits on request, verify and
   sign-up. Codes and tokens stored hashed. Logs never carry the number, the code or a token (rule 11).
7. `users.locale` defaults to `en` (O8); the refresh token slides 30 days with a 90-day absolute cap (O34).
8. `OTP_LOGIN_ENABLED`, a server-side flag, ON by default (it moves no money); OFF makes the OTP routes 404.

## Acceptance criteria
1. The operations as 0.13.0 describes them (B17); their `x-implemented` marks removed; no drift.
2. Tests first (auth): a right code logs in; a wrong, expired, reused or 4th try fails as specified; the lock and
   the limits hold; a lost answer replayed with its key mints a fresh session and revokes the first; a sign-up
   token works once; handles follow the rules and are unique ignoring case; existing telebirr users and tests
   still pass.
3. No number, code or token in any log line (the PII log test covers the new routes).
4. ADR-018, PRD, TDD §2.1 and §11, the auth and users READMEs updated. `make verify` green. No bid path, engine
   or gateway change, so no `make perf`.

## Not in this task
Demo money (B16a), the AfroMessage adapter (B16b), the frontend screens, telebirr login and payments (phase 2),
B12b hardening beyond the limits above.
