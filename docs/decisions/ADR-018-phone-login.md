# ADR-018 — Phone login: the account is a phone number proved by an SMS code

Nov 26, 2026 · B17a (V2 joint plan O8, O9, O10, O11, O34, O35, P4; the owner, 25 Nov 2026; B17 plan D4) · Status:
accepted, built by B16 (login), B16a (demo money) and B16b (the AfroMessage adapter); B16 updates it as it builds

## Context
Today the only way in is a telebirr auth code (TDD §2.1 "Login (no OTP, no password)"; PRD §1.1 replaced v1's
"Standalone web + OTP" with telebirr login, and §5.1 promises "Zero sign-up… No OTP, password or form"). telebirr
login and payments are phase 2, after Ethio Telecom accepts the proposal and the demo, so every hosted build and the
phone demo need another way in. On 25 Nov 2026 the owner decided that phone-number login is a **permanent** way in,
in production too, not a demo shortcut (B16 spec), and that phase 1 is phone login plus demo money (joint plan §1).
Contract 0.13.0 (B17) holds the shapes: `POST /auth/otp/request`, `/auth/otp/verify`, `/auth/signup`,
`/auth/logout`, `/handles/*`, `PATCH /me/handle`, and the Idempotency rule's new exception for verify and sign-up.

## Decision
1. **The account is the phone number**, proved by a code sent by SMS: `users.msisdn` is unique and accounts are
   created by phone; `telebirr_open_id` and `display_name` become nullable (no KYC name at sign-up: the prize claim
   asks for one, B23). Ethiopian mobile numbers only (`GET /config` `phone`). **No account is reached without that
   proof:** on a deployment that holds phone accounts (from B16 on), whatever `OTP_LOGIN_ENABLED` says, the telebirr
   mock's sign-in (which lets any `test-<msisdn>` in) isn't served, and until the link is decided (9) a telebirr
   login never reaches or changes a phone account (no match on `msisdn`, no `msisdn` overwrite). B16's plan says
   how.
2. **The SMS provider is swappable** behind `SmsPort`; the first one is **AfroMessage** (O11's D2, after the
   comparison in `docs/sms-providers.md`; B16b builds the adapter). The provider receives every number and plain
   code: send with POST, never GET (no code in a URL log); a callback has no effect without a status lookup (its
   callbacks look unsigned); its token and the replay-state secret come from the secret store. Dev and tests keep
   the sink. No voice codes in phase 1 (O35).
3. **The code:** 6 digits, 5 minutes, stored hashed; it works once. Its plain value goes only to the SMS provider:
   never into a log, a notice, the outbox or a job's arguments (0.13.0), so a login code can't take the
   notification pipeline's outbox → notice → worker route. The 3rd wrong try in a row locks the number for 10
   minutes (O10). `POST /auth/otp/request` gives the same 202 whether or not the number has an account, also for a
   suspended or closed account's number, and a repeat before `resendAvailableAt` sends nothing. A right code for a
   suspended or closed account answers 403 with no session and no token. The verify body stays `{phone, code}`; the
   server redacts `code` on that route.
4. **The sign-up token:** a new number's verify answers `PROFILE_REQUIRED` with a sign-up token: 15 minutes, single
   use, stored hashed, bound to the number. `POST /auth/signup` creates the account, records its consent and, where
   demo money is allowed (7), its demo credit (B16a), in one transaction.
5. **A replay of verify or sign-up mints; it never re-sends a secret.** A replay with the same Idempotency-Key and
   body (verify: within 2 minutes; sign-up: within 15) that signed in mints a fresh session and revokes the first
   one's family, only while that family is live (not logged out, revoked or ended by reuse detection) and the
   account ACTIVE. A replay of a `PROFILE_REQUIRED` verify returns a fresh sign-up token and voids the first, only
   while the first is unused. Otherwise a replay answers as a spent code or token would. The key is scoped to the
   normalised number (there is no user yet) and works like a credential: it is never logged, and its replay state
   is kept with the code or token, hashed with a server secret, and deleted when that expires, not in the key tables.
6. **Sessions** slide 30 days with a 90-day absolute cap (O34). New accounts default to English (O8).
7. **Demo money only where `TEST_CREDIT` is allowed:** dev, test and staging, by migration 0001's guard (fail
   closed); production refuses it. Until phase 2 that is the only money (`GET /config` `money.demo`), and every bid
   is paid from the balance (O36, B18a), so in phase 1 every entry fee and bid is paid with demo money.
8. **Age:** the 18+ tick at sign-up (`isAdult: true`, O9), no date of birth. **A real age check** (telebirr KYC or
   another) **is a condition before `PAID_BIDDING_ENABLED` or `TOPUP_ENABLED` go on in production**, and it must
   cover the accounts that only ticked, not just new sign-ups. It is written down here, not enforced by code (B17
   plan D4, as the owner answered): no such check exists to enforce yet.
9. **After the demo** (O11, P4): how a telebirr login links to a phone account (B16's old D1) and the balance cap
   (old D4; ETB 1,000 for the demo). Accounts keyed on `msisdn` with `telebirr_open_id` nullable keep either answer
   possible. Recycled numbers are handled in phase 2 with telebirr KYC (joint plan §8).

## Consequences
- PRD §1.1 (Channel), §5.1 ("Zero sign-up"), §7.1 ("Accounts are tied to the telebirr KYC identity") and §7.2 ("18+
  only, checked against telebirr KYC… restriction to Level 2"), and TDD §2.1, §8.3 ("One account per telebirr KYC
  identity") and §11 say otherwise; this record replaces them until B16 rewrites them (its criterion 4).
- Every SMS costs money: B16 caps codes per number and per client IP, limits verify and sign-up per client IP, and a
  resend waits 60 s. The caps must not let a stranger keep a number's owner out for long; the 10-minute lock (O10)
  is itself such a lever, by design (B17 report Follow-ups, B16).
- **A recycled number** reaches its previous holder's account: the balance, and also their personal data (an open
  or past claim's name, contact phone and delivery place), inbox, drops, ledger and an unclaimed prize. The reverse:
  the new holder of a suspended or closed account's number gets 403 and can never sign up. The joint plan defers
  recycled numbers to phase 2 (§8); whether both effects are acceptable until then is a question for the owner
  (B17a report, Follow-ups). Meanwhile support's session revoke and the account status answer a report of a lost
  or changed number.
- Refresh tokens may live in a web view's storage: the 90-day cap, reuse detection and support's session revoke
  (`POST /admin/users/{userId}/sessions/revoke`) bound the damage.
- No number, code, token or sign-up token in any log line (CLAUDE.md rule 11; B16's PII log test covers the new
  routes). CLAUDE.md rule 5's wording of the replay exception is the owner's to approve (BACKLOG §3).
- telebirr login (`POST /auth/telebirr`) is phase 2; today's mock sign-in serves dev and demo builds only until B16
  serves the phone login (0.13.1's `/config`), then 1 applies.
- Production mustn't take real money before the age check exists (8) and safer play is back on (ADR-021). Only the
  second has a guard: no code stops the first, which rests with whoever switches the flags (the migrator, ADR-009).

## Rejected
- **Phone login as a demo-only shortcut:** the owner made it permanent (25 Nov 2026).
- **Voice codes** ("Call me with the code"): only Twilio offers them, and the data would leave Ethiopia (O35).
- **A date of birth at sign-up** (Appendix A2's `dob`, `AGE_RESTRICTED`): the owner chose the tick (O9).
- **A replay that returns the stored session** (the usual Idempotency rule): it would keep a live secret in the
  append-only key tables. Minting stores none, and revoking the first family makes a stolen replay visible: the
  first holder is logged out.
