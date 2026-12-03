# ADR-018 — Phone login: the account is a phone number proved by an SMS code

Nov 26, 2026 · B17a (V2 joint plan O8, O9, O10, O11, O34, O35, P4; the owner, 25 Nov 2026; B17 plan D4) · Status:
accepted, built by B16 (the code: done, 0.13.3, see "As built"), B16c (sign-up and the handles: done, 0.13.4),
B16a (demo money: done, 0.13.5), B16d (support's revoke: done, 0.13.6), B16e (the rename: done, 0.13.8; split
from B16d by the owner, 27 Nov 2026) and B16b (the AfroMessage adapter: built, no contract change, see "As built";
the delivery callback is B16f's); each updates it as it builds. B16g (0.13.37) loosens reuse detection by one
lost-answer retry: see "As built · B16g"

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
  identity") and §11 say otherwise; this record replaces them until they are rewritten (TDD §2.1 by B16; the rest
  by B16c: done, 26 Nov 2026).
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
  (`POST /admin/users/{userId}/sessions/revoke`, served since B16d, 0.13.6) bound the damage. Since B16g (0.13.37,
  the owner, 3 Dec 2026) reuse detection lets one lost-answer retry through within 30 s of a rotation: see "As
  built · B16g".
- No number, code, token or sign-up token in any log line (CLAUDE.md rule 11; B16's PII log test covers the new
  routes). CLAUDE.md rule 5's wording of the replay exception is the owner's to approve (BACKLOG §3).
- telebirr login (`POST /auth/telebirr`) is phase 2. From B16 on, the mock's sign-in is served by dev and test
  builds only (1; the owner, 26 Nov 2026): a staging build on the mock has no way in until B16c serves sign-up.
- Production mustn't take real money before the age check exists (8) and safer play is back on (ADR-021). Only the
  second has a guard: no code stops the first, which rests with whoever switches the flags (the migrator, ADR-009).

## Rejected
- **Phone login as a demo-only shortcut:** the owner made it permanent (25 Nov 2026).
- **Voice codes** ("Call me with the code"): only Twilio offers them, and the data would leave Ethiopia (O35).
- **A date of birth at sign-up** (Appendix A2's `dob`, `AGE_RESTRICTED`): the owner chose the tick (O9).
- **A replay that returns the stored session** (the usual Idempotency rule): it would keep a live secret in the
  append-only key tables. Minting stores none, and revoking the first family makes a stolen replay visible: the
  first holder is logged out.

## As built · 26 Nov 2026 (B16, contract 0.13.3): signing in with a code
B16 was split at its plan gate (the owner, 26 Nov 2026): **B16** serves the code (`POST /auth/otp/request`,
`/auth/otp/verify`, `/auth/logout`); **B16c** serves sign-up, the handle rules, `/handles/*`, `PATCH /me/handle`,
the admin session revoke and `/config` `flags.otpLogin` true. What B16 built, Decision by Decision:
- **1, the owner's interim readings (accepted 26 Nov 2026, until phase 2):** a telebirr login matches on
  `telebirr_open_id` only, never on `msisdn`; if telebirr's number belongs to another account, a new telebirr
  account or a changed number answers 403 `FORBIDDEN` and nothing is written. The telebirr mock's sign-in is served
  only by `dev` and `test` builds (`Settings.mock_login_served`; staging answers 404), whatever `OTP_LOGIN_ENABLED`
  says. **The other direction** (not written above; the owner's reading): a right code for a number an account made
  by telebirr holds signs in to that account, since the account is the number. The real age check covers the
  accounts that only ticked (8), and a recycled number's two effects stand until phase 2 (Consequences).
- **2, the route of the code SMS:** the plain code goes from the request straight to `SmsPort`, after the
  commit (no network inside a transaction), never into the outbox, a notice or a job. A send that fails answers
  503 and lifts the resend wait: surely not sent → the code is void and uncounted; maybe sent
  (`SmsUnavailable.maybe_sent`, a timeout) → it stays live and counted. So a failed code SMS is retried by the
  user's resend, never by the worker; B16b's adapter may retry inside `send_sms`. The API process wires the
  adapter (`AppResources.sms`, `build_sms`). **Outside dev and test the phone login is served only with a real
  provider** (`SMS_MODE=afromessage` since B16b; `Settings.otp_login_served`): the dev sink lists every message it got, so a
  staging sink would hand out login codes (security review MAJOR 2). A phone demo on staging waits for B16b.
- **3, the code:** `otp_numbers` (migration 0014), one row per number, keyed by an HMAC of the E.164 number:
  no plain number is stored for someone who only asked for a code (a verified new number's sign-up token keeps
  it until spent or expired, 4). The code is stored as an HMAC bound to the number,
  with `AUTH_HASH_SECRET` (the secret store outside dev and test; a dump alone gives nothing back). The 3rd wrong
  try in a row locks the number and voids the code; tries carry across new codes, reset on a right code and are
  forgotten a day after the number's last request or check. A verify takes the number's row `FOR UPDATE NOWAIT`: a parallel check
  answers 503 at once, so racing guesses can't each see the same count. **The caps** keep the spec's 5 codes an
  hour and 10 a day **per number and client network** (an IPv4 address or an IPv6 /64), rolling, plus 20 a day
  per number whatever the network (the SMS bill), except that a network with no code to the number in the last
  hour always gets one more: a stranger who fills the 20 from elsewhere keeps the owner out an hour at most.
  **Checks** are limited per number and network too (6 in 10 minutes, every answer counted, also per IPv6 /48),
  so polling for the owner's next code to lock it with 3 wrong tries costs a stranger many networks. Per client
  IP and per IPv6 site (/48): request, verify; per IP: logout. **Residual (the owner's, before real money):** a
  stranger with many networks can still lock a number (O10's lock, by design) or keep it at the ceiling; one
  behind the owner's own carrier-NAT address shares the owner's counts; the full fixes (tries counted per
  network, or a verify bound to its request) change O10 or D3. A global hourly SMS budget is B16b's, before a
  paid provider. **INVALID_CODE vs CODE_EXPIRED** tells a caller
  whether a live code exists for a number (someone asked in the last 5 minutes), never whether it has an account,
  and learning it costs a counted try.
- **4, the sign-up token:** issued by verify (32 random bytes, an HMAC stored, bound to the number, 15 minutes,
  `signup_tokens`). The table keeps the plain `msisdn`, because sign-up (B16c) creates the account with it; a
  voided token drops it at once (B16c: a used one too), and the row is deleted at expiry. It lasts as long as the
  database's WAL and backups. B16c may seal the number into the token instead (AES-GCM, a key from the secret
  store), so the table holds only hashes.
- **5, the replay:** verify's replay state (an HMAC of the key and number, another of the key, number and
  code, the window's end and what it minted) lives on the number's row and is cleared when the window ends; the
  worker's `purge_auth_secrets` deletes expired replay state, dead codes, idle rows, sends older than 24 h and
  spent sign-up tokens every minute. A replay revokes the first family with the new reason `REPLAYED` and an
  audit row (`auth.otp_replay_revoked`), so a stolen replay is visible. **The same
  key with another code is 422 and counts as a wrong try.** **The key must be a UUIDv4** on verify (B16c: sign-up
  too): it is half a credential there, and a client following the contract already sends one.
- **6:** `REFRESH_TOKEN_TTL_S` 30 days, `SESSION_MAX_AGE_S` 90 days; `users.locale` defaults to `en`.
- **9:** `users.msisdn` is unique, `telebirr_open_id` and `display_name` nullable (`users_msisdn_uq`,
  `users_handle_lower_uq` for B16c's handles).

## As built · 26 Nov 2026 (B16c, contract 0.13.4): making the account
B16c was split at its plan gate (the owner, 26 Nov 2026): **B16c** serves sign-up, the handle rule, `/handles/*`
and `/config` `flags.otpLogin`; **B16d** serves the rename (`PATCH /me/handle`) and support's session revoke
(split again at B16d's plan gate: the rename is **B16e**'s, below).
The owner's answers: no blocked words for the demo (O13's list is empty), the first rename may come right after
sign-up (`handle_changed_at` NULL at sign-up), and, after the security review's M1, **at most 5 digits in a
handle** in all (O13's "no run of 6+ digits" let a number split by `_` through: `T09112_23344`).
- **4, sign-up** (`POST /auth/signup`, `app/modules/auth/signup.py`): one transaction. The token's row is taken
  `FOR UPDATE NOWAIT` by its HMAC (a second sign-up with the token while one runs answers 503 at once); then
  the account (the token's number, the handle, `locale`, `smsReminders`, the consent at `consentVersion`, which
  must be the current one, checked after the replay; no name, no open id, KYC 0), the session, the token used
  with its number dropped (`signup_tokens.msisdn` NULL), the number's other live tokens voided with their
  numbers (`SKIP LOCKED`; a token skipped there, held by another sign-up or a verify replay, or one a verify
  mints at that moment, which can't see the uncommitted account, keeps its number until the sweep deletes it
  at expiry, and can only answer 400: B16a security-privacy NIT 5, the sealing row covers it), and the audit rows `user.consent_accepted` (as `POST /me/consent` writes it) and
  `user.signed_up`, last. A taken handle (either unique index, any case) is 409 and rolls everything back, so
  the token stays usable. The number already holding an account (a telebirr login, or another live token of
  the same number) is 400 `SIGNUP_TOKEN_INVALID`, never 500. B16a's demo credit goes into this transaction,
  before the audit rows (see "As built", B16a). **Sealing the number into the token: not done.** The plain number sits in a table only
  `drop_app` reads, goes NULL at use or void and the row is deleted at expiry (by the worker's sweep), while
  every account's number is in `users.msisdn` in plain anyway; sealing would protect only numbers that
  verified and never signed up, against a dump, the WAL and backups (so `hashing.py`'s "a dump alone gives
  nothing back" doesn't hold for them yet). It needs no new secret: AES-GCM under a key derived (HKDF) from
  the 256-bit sign-up token, which only the client holds; but the ciphertext needs its own `bytea` column
  (migration 0015: 0014's `msisdn` CHECK holds only a number). A BACKLOG row, before launch (security review
  M2).
- **5, the sign-up replay:** the replay state lives on the token's row: an HMAC of the token and the key
  (`drop.signup.key.v1`), another of the token, the key and the body's hash (`drop.signup.body.v1`), the window's
  end (sign-up + 15 minutes, always after the token's own expiry, so the sweep keeps the row through it) and the
  session it minted. A replay revokes that family `REPLAYED` (audited `auth.signup_replay_revoked`, after the
  commit) and mints a fresh one, only while the family is live and the account ACTIVE; another body with the key
  is 422; a used token with another key is 400. **The key must be a UUIDv4** (`IdempotencyKeyV4`), as on verify.
  Lock order: `signup_tokens` → {the first `auth_sessions` row} → `users` → the new `auth_sessions` →
  `refresh_tokens` → `audit_log`; never `otp_numbers`.
- **The handle rule (O13)** is `core.handles.handle_reason`, in the contract's order: `TOO_SHORT`, `TOO_LONG`,
  `BAD_CHARACTERS` (anything but ASCII Latin letters, Ethiopic letters, ASCII digits and `_`, or a first
  character that isn't a letter; nothing is trimmed or normalised), `MIXED_SCRIPTS`, `NOT_ALLOWED` (6 or more
  digits anywhere, or a word of `core.blocked_handles`, matched inside the handle casefolded without `_`). With no blocked
  words it agrees with `GET /config`'s `handle` pattern (a property test). **The served pattern changed:**
  Ethiopic letters are now exactly the assigned letters of the four Ethiopic blocks; the old ranges let 51
  unassigned code points through, which the bid log's canonical-handle check refuses. Telebirr-made handles
  aren't re-checked.
- **`GET /handles/check` and `/handles/suggest`** read only: a `Signup-Token` header (a live, unused token; using
  it doesn't use it up) or a session (an `Authorization` header is read first; a suspended or closed account's
  is 403), per client IP and then per token or user. TAKEN is another account's handle in any case, or exactly your own (a change of case of your own is
  free). Suggestions are `Word_NN` from a fixed Latin word list (2–4 digits), free when read.
- **`flags.otpLogin`** is `Settings.otp_login_served`: true in dev and test, and elsewhere only with a real SMS
  provider (B16b). With the split it is true before support's revoke exists (B16d), which is fine while only dev
  and test serve the phone login; B16d goes before B16b.
- **Display name and open id:** an account made by phone has neither. `users.claim_identity` answers a None name
  (the claim view shows `recipientName: null`, and confirming a claim answers 422 until B23 asks for the name),
  and `notification_contacts` a None open id (a PUSH notice to it is skipped `NO_CHANNEL`). Before, both wrote
  the text "None".

## As built · 27 Nov 2026 (B16a, contract 0.13.5): demo money
The owner approved one task (no split) at its plan gate (27 Nov 2026), and confirmed that a fresh account sits at
the ETB 1,000 cap (O11), so an admin credit to it is 409 `BALANCE_CAP` until it spends.
- **4 and 7, the sign-up credit** (`app/modules/auth/signup.py`, `_create`): after the other tokens are voided
  and before the audit rows, `wallet.demo_credit` books `Settings.signup_credit_santim` as a `TEST_CREDIT`
  (ledger key `signup:demo-credit`, ref `TEST` = the user id), so it is once per account by
  `UNIQUE (user_id, idempotency_key)`; a replay never reaches it. `SIGNUP_TEST_CREDIT_SANTIM` defaults to
  100,000 (ETB 1,000, the cap), 0 turns it off, and the config refuses anything above the cap (every sign-up
  would be 409 `BALANCE_CAP`). Lock order: … the number's other tokens → the new account's `wallets` row
  (inserted, then `FOR UPDATE`; nobody else can hold it) → `ledger_entries` → `audit_log`; `user.signed_up`
  records `demoCreditSantim` (0: none). No migration.
- **7, where demo money is allowed:** `Settings.demo_money` (dev, test, staging; `GET /config` `money.demo`
  reads it too). Production decides on it before any insert: sign-up credits nothing and answers as before (no
  error); the admin credit is 409 `FLAG_OFF`. 0001's guard stays the backstop (fail closed, `deployment.env`):
  `wallet.demo_credit` turns its refusal (`check_violation` with the guard's own message; other triggers' keep
  their 500) into 409 `FLAG_OFF`, so a database that disagrees with `DROP_ENV` (start-up refuses that) makes a
  sign-up fail whole: no account, the token still live. **Not chosen:** a savepoint that signs up without the
  credit (two round trips on every sign-up, for a case start-up refuses, and it would hide a misconfigured
  database).
- **The admin routes** (`app/modules/admin/users_router.py`): OPS and FINANCE, one admin. **Search**
  `{phone, reason}`: the number in the body in any form the login takes (422 `PHONE_INVALID`), limited per admin
  (`RATE_LIMIT_ADMIN_SEARCH_*`, 30 per 10 minutes, keyed on the admin), audited `user.searched` with the reason
  and the match's id (or none), never the number; 200 `{user}` or `user: null`. **Test credit**
  `{amountSantim, reason}` + Idempotency-Key: the admin's key (`lock_key`, `replay`), the account (404), then
  `wallet.demo_credit` under a fresh server key (`test-credit:<ref>`), the stored answer and the audit row
  `user.test_credited` last. Both reasons are checked for personal data (`admin.schemas.audited_reason`).
- **"Demo money"** is `TEST_CREDIT`'s history label in English and Afaan Oromo (`core.ledger_labels`); the
  Amharic stays "የሙከራ ገንዘብ" for the copy review.
- **`make test-credit PHONE=… AMOUNT=…`** (`tools/demo_credit.py`, dev and test only): a dev OPS token, the
  search, then the credit, through the admin API; it prints the user id, the handle and the balance, never the
  number.
- **The contract version** is read from `contracts/openapi.yaml`'s `info.version` (`api.contract_version`), so
  a contract bump no longer edits `app/entrypoints/api.py` (B16c concurrency-clock MINOR 5).

## As built · 27 Nov 2026 (B16d, contract 0.13.6): support's session revoke
The owner split B16d at its plan gate (27 Nov 2026): support's revoke here, the rename (`PATCH /me/handle`, O13's
once per 30 days, never in a LIVE or PAUSED drop) as **B16e**, after B19 (it reads drops); D1 (reserved names)
goes with the look-alike check before launch, and D2 (a case-only change counts as the rename) is B16e's.
- **The route** (`app/modules/admin/users_router.py`, beside B16a's): `POST /admin/users/{userId}/sessions/revoke
  {reason}` + an admin-scope Idempotency-Key, SUPPORT and OPS, one admin; the reason checked for personal data
  (`audited_reason`). One transaction: the key → `users` **`FOR NO KEY UPDATE`** (`users.lock_account`; never
  `FOR UPDATE`, so the user's bids, joins and session inserts pass) → the user's sessions `FOR NO KEY UPDATE` →
  `now` after those locks → every session of the user not revoked yet → `ADMIN` (0002's reason; a statement of
  its own, `auth.revoke_user_sessions`) → the stored 204 → the audit row `user.sessions_revoked` (the reason and
  the count) last. 404 for no such user (nothing stored), 204 with nothing to revoke. No migration.
- **What it bounds:** every refresh token of the sessions it revoked is dead at the commit (a refresh holding a
  session row finishes first and its new token dies with the session; a session committed while the revoke
  waited is revoked too), every access token of them on its next request, a socket ticket at connect, an open
  socket at the gateway's next session check (≤ `GATEWAY_SESSION_RECHECK_S`, 60 s). **Not bounded:** a sign-in
  that completes while the revoke finishes, or after it, may keep its session: whoever holds the number gets a
  code, so a lost number also needs its SIM blocked; support revokes again once it is (the contract says so).
  No per-admin limit on the revoke (the search has one): the owner's call (BACKLOG).

## As built · 27 Nov 2026 (B16e, contract 0.13.8): the handle rename
`PATCH /me/handle {handle}` + a user-scope Idempotency-Key, consent-gated, in the `/me/*` writes' limit → 200
`{handle, handleChangeableAt}` (`app/modules/users/rename.py`). No migration (0014's `handle_changed_at`,
`users_handle_lower_uq`; 0001's `users_handle_key`), no setting: the 30 days are O13's constant in
`core.handles` (`next_handle_change`).
- **The rule:** sign-up's (`handle_reason`, 422 `HANDLE_INVALID`); taken by another account in any case, or
  exactly your own → 409 `HANDLE_TAKEN`; once per 30 days on the DB clock, the first rename after sign-up at once
  → 409 `HANDLE_CHANGE_TOO_SOON` + `nextChangeAt`; never while registered (ACTIVE) in a LIVE or PAUSED drop →
  409 `HANDLE_LOCKED_LIVE`. A case-only change of your own handle is a rename (the owner's D2).
- **One transaction:** the key → the replay (a stored 200 wins over a rule changed since) → the rule → an
  unlocked read of the user's ACTIVE registrations in drops not ended (409 if one is LIVE or PAUSED) → unlocked
  refusals (your own handle, the 30 days, another account's: no drop lock for a rename sure to fail) → the
  others `FOR SHARE` in id order (re-checked) → `users` **`FOR
  UPDATE`** (an UPDATE of `handle` is a key update: it takes this lock anyway, and holds the user's join, bid
  and session inserts until the commit) → `now` → your own handle, the 30 days → the registrations read again (a
  join committed meanwhile → 503 `Retry-After`, nothing changed) → the UPDATE (a unique violation → 409) → the
  stored 200 → the audit row `user.handle_changed` (the new and the old handle) last. Errors aren't stored.
- **What it bounds:** no drop of the user goes LIVE under a rename, and no rename commits in the minute before a
  drop the user joined starts (409 `HANDLE_LOCKED_LIVE`: a bid reads its identity before its drop lock, so a bid
  at the start never hashes a handle given up a moment before); a go-LIVE never waits on a rename, and a bid
  only in the 503 window. Past bids keep `bids.handle`; the public log and its hashes never change. B16d's revoke and
  the rename take turns on the `users` row (no cycle: users README).
- **Left for launch** (BACKLOG §3): reserved names (`DROP_Support`, `Telebirr`, …) and the look-alike check (D1);
  a handle given up by a rename is free for anyone at once (D3, the owner's standing approval, 27 Nov 2026), so
  an old public-log row can show a handle someone else holds now: whether to hold freed handles goes with D1.

## As built · 30 Nov 2026 (B16b, no contract change): the AfroMessage adapter
Part 1 of the spec (the project-lead's split, 30 Nov 2026); the delivery callback route (a new route, so a contract
change, and delivery state to keep) is **B16f**'s. The API is AfroMessage's public docs' word until the owner's
first real send. Details: `app/adapters/sms/README.md`.
- **2, the provider:** `SMS_MODE=afromessage` (`AfroMessageSms`); the `gateway` placeholder is gone, so a deployed
  `flags.otpLogin` is no longer true while no code can be sent. One `POST /api/send` (POST only: no number or code
  in a URL), `Authorization: Bearer` with `AFROMESSAGE_TOKEN` (a `SecretStr` from the secret store, required with
  `afromessage`), `sender` (an approved name in production; empty or `AfroMessage`, the beta default, elsewhere) and `from` when
  set, no `callback`. No retry inside `send_sms` (a second code, a second charge): a code's retry stays the user's
  resend. `maybe_sent` is False when never reached, refused (3xx, 4xx, `acknowledge` "error" or "fail…") or over
  the budget; True on no answer, a 5xx or an answer it can't read (another word included). The worker FAILs a
  maybe-sent notice at once (`MAYBE_SENT`): never billed twice. Fixed messages, no httpx exception kept as the
  context; one warning per failure with a reason code, the HTTP status and the purpose. The base URL is exactly
  `https://api.afromessage.com` in staging and production (no hosted mock collects the codes), https elsewhere but
  to this host.
- **A callback has no effect without a status lookup** (2): none is sent yet. `delivery_status` (`GET
  /api/status`, at most 25 a minute per process, none for 2 minutes after a 429) is the truth B16f's callback will
  confirm by; `make sms-test` reads it. `cost` isn't read.
- **3, the global hourly SMS budget** (the residual above): two windows, login codes and notices, the owner's
  numbers (`SMS_HOURLY_BUDGET_LOGIN`, `_NOTICES`; no default, required with `afromessage`), on Redis through
  `RateLimiter` and taken before each request; spent → `SmsUnavailable(maybe_sent=False)` with the window's rest,
  so a code is voided and uncounted and the request answers its 503 with that `Retry-After`; a send that surely
  never went out is given back. Redis down → each process counts alone (N×) for that spell; a window's edge can
  let 2× out in a rolling hour. A spent window logs and alerts (Sentry) once per spell. **Residual
  (security-privacy M1, the owner's call before launch):** one source sending to many fresh numbers can spend the
  login window, and nobody gets a code until it opens; AfroMessage's daily plan cap does the same without it. The
  fix is a share per source network, traded against carrier NAT (BACKLOG).
- **Where it is served:** `otp_login_served` is dev and test, or `afromessage`; staging with the sink stays
  unserved. Production requires `afromessage`, a token, an approved sender name (not empty, not `AfroMessage`),
  both budgets and AfroMessage's own https URL; staging with `afromessage` the same but the sender. A settings error
  never prints its input (`hide_input_in_errors`: the token, the secrets, the database URLs). A staging phone demo
  waits only for the token in its secret store and the two budgets.
- **The owner's check:** `make sms-test` sends one sample code SMS (a code that logs nobody in) after a typed `y`,
  never printing the full number or the token.

## As built · 3 Dec 2026 (B16g, contract 0.13.37): a lost refresh answer gets one retry
drop-frontend's F63 ("stay signed in", one refresh per launch) found that on weak 3G a lost refresh answer signed the
player out and cost a new SMS code. The owner said yes (through drop-frontend's PM, then directly in /pm's session,
"Start both", 3 Dec 2026).
- **The rule:** a rotated token sent again within `REFRESH_RETRY_WINDOW_S` (30 s by default, 0..60, 0 = the strict
  rule) of its rotation, while the token that rotation issued is unused, replaces that token (marked used at its own
  issue time) and gets a fresh pair from the same session: never the first token back (only hashes are stored).
  **Once per rotation.** A second retry, a retry after the window, after the issued token was used, or the replaced
  token sent later, is reuse: the whole session is revoked, as before. A logout with the old token where a retry
  would be accepted ends the session as `LOGOUT` (no reuse alarm).
- **No migration:** a rotation stamps the old token's `used_at` and its successor's `issued_at` from one `now`, so
  the link is an equality (`app/core/refresh.py`); two rotations in one millisecond, or a second retry, leave two
  candidates and fall back to reuse.
- **What it costs** (security review MINOR 1; each follows from the approved rule, nothing more):
  - **A stolen old copy:** someone who sends a stolen copy of a token within `REFRESH_RETRY_WINDOW_S` of its
    rotation (30 s as the contract promises; the setting is bounded at 60), while its successor is unused, takes
    the next pair. Before B16g that copy was reuse at once. They hold the session **until the real holder's next
    refresh**, which sends the replaced token: reuse, and everyone is signed out. For an active holder that is
    about 15 minutes (their access token's life); if the holder never refreshes again (the app unused, the phone
    lost), up to `SESSION_MAX_AGE_S`, 90 days from the login.
  - **Detection is not guaranteed:** the taker can log out with the token they got (an unused token: a plain
    `LOGOUT`), or the session can reach its maximum age first; the holder's next refresh then answers 401
    (`SESSION_REVOKED` / `SESSION_TOO_OLD`) and no `REUSE_DETECTED` row is written. The `auth.refresh_retried`
    row (and the replaced token's `used_at = issued_at`) remains.
  - **The mirror case:** someone steals the *current* token X and rotates it first; if the holder's own refresh
    with X comes within the window, it is taken as the retry and the taker's token is replaced. The taker's
    access token keeps working for up to 15 minutes, and no alarm fires unless they refresh again (then reuse,
    and everyone is signed out). Before B16g the holder's refresh revoked the session and that access token at
    once.
  - The window to exploit is 30 s and one retry per rotation; a database clock stepped back behind a rotation
    is reuse, so a clock step never lengthens it.
- **A false alarm that isn't theft** (concurrency review NIT 2): if the client's abandoned request reaches the
  server after its retry, the abandoned request is taken as the retry, the token the client kept is the replaced
  one, and its next refresh is reuse: an `auth.refresh_retried` row followed by `auth.refresh_reuse_detected` on
  the same session, which looks like theft. The contract tells the client to abort the abandoned request; support
  reading such a pair should check the times (seconds apart, one device) before treating it as a stolen token. The used-token path has no rate limit (B06 security M1); the cap bounds
  it to one pair per rotation, and rotations are limited per session.
- **Visible:** every retry writes `auth.refresh_retried` (ids only: the session, the replaced and the issued token
  ids) after the commit, in its own transaction like the reuse row; a failed write is logged
  (`auth.retry_audit_failed`) and the info line `auth.refresh_retried` carries the same ids.
