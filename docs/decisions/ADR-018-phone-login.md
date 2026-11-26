# ADR-018 — Phone login: the account is a phone number proved by an SMS code

Nov 26, 2026 · B17a (V2 joint plan O8, O9, O10, O11, O34, O35, P4; the owner, 25 Nov 2026; B17 plan D4) · Status:
accepted, built by B16 (login), B16a (demo money) and B16b (the AfroMessage adapter); B16 updates it as it builds

## Context
Today the only way in is a telebirr auth code (TDD §2.1 "Login (no OTP, no password)"; PRD §1.1 puts "Standalone
web + OTP" out of scope and §5.1 promises "Zero sign-up… No OTP, password or form"). telebirr login and payments are
phase 2, after Ethio Telecom accepts the proposal and the demo, so every hosted build and the phone demo need
another way in. On 25 Nov 2026 the owner decided that phone-number login is a **permanent** way in, in production
too, not a demo shortcut (B16 spec), and that phase 1 is phone login plus demo money (joint plan §1). Contract
0.13.0 (B17) holds the shapes: `POST /auth/otp/request`, `/auth/otp/verify`, `/auth/signup`, `/auth/logout`,
`/handles/*`, `PATCH /me/handle`, and the Idempotency rule's new exception for verify and sign-up.

## Decision
1. **The account is the phone number**, proved by a code sent by SMS: `users.msisdn` is unique and accounts are
   created by phone; `telebirr_open_id` and `display_name` become nullable (no KYC name at sign-up: the prize claim
   asks for one, B23). Ethiopian mobile numbers only (`GET /config` `phone`).
2. **The SMS provider is swappable** behind `SmsPort`; the first one is **AfroMessage** (O11's D2, after the
   comparison in `docs/sms-providers.md`; B16b builds the adapter). Dev and tests keep the sink. No voice codes in
   phase 1 (O35).
3. **The code:** 6 digits, 5 minutes, stored hashed; it works once. The 3rd wrong try in a row locks the number for
   10 minutes (O10). `POST /auth/otp/request` gives the same 202 whether or not the number has an account, and a
   repeat before `resendAvailableAt` sends nothing. A right code for a suspended or closed account answers 403
   with no session and no token. The verify body stays `{phone, code}`; the server redacts `code` on that route.
4. **The sign-up token:** a new number's verify answers `PROFILE_REQUIRED` with a sign-up token: 15 minutes, single
   use, stored hashed, bound to the number. `POST /auth/signup` creates the account, records its consent and (B16a)
   its demo credit in one transaction.
5. **A replay of verify or sign-up mints; it never re-sends a secret.** A replay with the same Idempotency-Key and
   body (verify: within 2 minutes; sign-up: within 15) mints a fresh session and revokes the first one's family, or
   (a `PROFILE_REQUIRED` verify) a fresh sign-up token that voids the first. It does so only while the first
   family is live (not logged out, revoked or ended by reuse detection) and the account ACTIVE, or the first token
   unused; otherwise it answers as a spent code or token would. The key is scoped to the normalised number (there
   is no user yet) and works like a credential: it is never logged, and its replay state is kept with the code or
   token, hashed with a server secret, and deleted when that expires, not in the key tables.
6. **Sessions** slide 30 days with a 90-day absolute cap (O34). New accounts default to English (O8).
7. **Demo money only where `TEST_CREDIT` is allowed:** dev, test and staging, by migration 0001's guard (fail
   closed); production refuses it. Until phase 2 that is the only money (`GET /config` `money.demo`), and every bid
   is paid from the balance (O36, B18a), so in phase 1 every entry fee and bid is paid with demo money.
8. **Age:** the 18+ tick at sign-up (`isAdult: true`, O9), no date of birth. **A real age check** (telebirr KYC or
   another) **is a condition before `PAID_BIDDING_ENABLED` or `TOPUP_ENABLED` go on in production.** It is written
   down here, not enforced by code (B17 plan D4, as the owner answered): no such check exists to enforce yet.
9. **After the demo** (O11, P4): how a telebirr login links to a phone account (B16's old D1), the balance cap
   (old D4; ETB 1,000 for the demo), and what happens to a recycled number. Accounts keyed on `msisdn` with
   `telebirr_open_id` nullable keep either answer possible.

## Consequences
- PRD §1.1 (Channel), §5.1 ("Zero sign-up"), §7.1 ("Accounts are tied to the telebirr KYC identity") and §7.2 ("18+
  only, checked against telebirr KYC… restriction to Level 2"), and TDD §2.1 and §11 say otherwise; this record
  replaces them until B16 rewrites them (its criterion 4).
- Every SMS costs money: B16 caps codes per number and per client IP, and a resend waits 60 s. The caps must not
  let a stranger keep a number's owner out (B17 report Follow-ups, B16).
- A recycled number reaches the account of its previous holder, balance included. In phase 1 that balance is demo
  money; phase 2 handles it with telebirr KYC (joint plan §8).
- Refresh tokens may live in a web view's storage: the 90-day cap, reuse detection and support's session revoke
  (`POST /admin/users/{userId}/sessions/revoke`) bound the damage.
- No number, code, token or sign-up token in any log line (CLAUDE.md rule 11; B16's PII log test covers the new
  routes). CLAUDE.md rule 5's wording of the replay exception is the owner's to approve (BACKLOG §3).
- telebirr login (`POST /auth/telebirr`) stays for phase 2; dev and demo builds keep the telebirr mock meanwhile.
- Production can't take real money until the age check exists (8) and safer play is back on (ADR-021).

## Rejected
- **Phone login as a demo-only shortcut:** the owner made it permanent (25 Nov 2026).
- **Voice codes** ("Call me with the code"): only Twilio offers them, and the data would leave Ethiopia (O35).
- **A date of birth at sign-up** (Appendix A2's `dob`, `AGE_RESTRICTED`): the owner chose the tick (O9).
- **A replay that returns the stored session** (the usual Idempotency rule): it would keep a live secret in the
  append-only key tables and hand it to whoever holds the key.
