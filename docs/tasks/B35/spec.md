# B35 — Sign in with Telegram: one tap, one account per phone number

**Status:** proposed 5 Dec 2026 by /pm, from the V3 joint plan (`docs/v3-joint-plan.md`, Q8). **The owner's direct
answers, in /pm's session (5 Dec 2026):** "lets have the telegram sign in option" and "lets have One account per phone
number". drop-frontend adds it to the sign-in sheet as F82 (on their F79).
**Depends on:** B16 (merged: phone login, `users_msisdn_uq`, the sign-up token, ADR-018).
**Read first:**
- CLAUDE.md: rules 3, 5, 9 and 11, adapters behind ports (`app/shared/ports.py`, mock adapters in tests).
- `docs/tdd.md` §2.1 (login, ADR-018) and its threat table rows for phone login abuse and multiple accounts.
- `docs/v3-joint-plan.md`; the owner's handoff `docs/drop-handoff-v3/`: BACKEND §7.3 and API §5 "Telegram" are the
  designer's sketch, not our names; FRONTEND §6 has the sheet's `telegram` step and the "verified with Telegram" line.
- `contracts/openapi.yaml`:
  - `/auth/otp/request` and `/auth/otp/verify`, their limits and replay rules;
  - `/auth/signup` and its `signupToken`;
  - `/auth/telebirr`: a login behind a flag;
  - `/webhooks/telebirr/payment`: how a webhook is described;
  - `GET /config` `flags`.
- `app/modules/auth/`: `otp.py`, `signup.py`, `sessions.py`, `tokens.py`, `hashing.py`. Also `app/shared/config.py`'s
  OTP settings and `OTP_ALLOWED_NUMBERS` (B28).
- Telegram's Bot API: deep links with `?start=<parameter>` (at most 64 characters, `A-Z a-z 0-9 _ -`); a reply
  keyboard button with `request_contact`; the contact message's `contact.user_id` and `from.id`; `setWebhook` with
  `secret_token` and the `X-Telegram-Bot-Api-Secret-Token` header.

## Why
The V3 sign-in sheet offers **Continue with Telegram** outside telebirr:
1. The app gets a link to DROP's Telegram bot.
2. The player opens Telegram, taps Start, and shares their phone number with the bot's contact button.
3. The app signs them in, with no code to type.

There is one account per phone number whatever the method. A Telegram sign-in on a number that already has an account
reaches that account. A new number goes on to the usual sign-up: handle, 18+ and consent.

## Scope
1. **Start:** `POST /auth/telegram/start`, token-less.
   - It returns `{deepLink, statusToken, matchCode, expiresAt}`, where `deepLink` is `https://t.me/<bot>?start=<nonce>`
     and `matchCode` is the 2-digit code the sheet shows (question (a)).
   - The nonce and the status token are separate random secrets (at least 128 bits each), stored only hashed, single use,
     and valid for 5 minutes (a setting).
   - The nonce travels through Telegram, so anyone holding the link sees it. The status token goes only to the client
     that started, and it alone can collect the result.
   - Limits per client IP and per IPv6 site, as the OTP start has them.
2. **The bot's webhook:** `POST /webhooks/telegram`.
   - **Checks first:** the request must carry the secret header set with `setWebhook`, compared in constant time; else
     401 with nothing done. Updates are idempotent on `update_id`.
   - **`/start <nonce>` from a user:** the bot asks the player to pick the sheet's code from 3 choices (question (a)).
     After a right pick it shows one "Share my phone number" contact button.
   - **A contact message:**
     - It counts only if `contact.user_id` equals `from.id`. Someone could share another person's contact, so any other
       contact is refused with a reply: no one is signed in, and the status turns `REJECTED`.
     - The number is normalised to E.164 and must be an Ethiopian mobile number (`+2519…` / `+2517…`).
     - In staging it must be on `OTP_ALLOWED_NUMBERS`, as for SMS codes.
     - Then the nonce is confirmed: with the account of that number (signed in), or with a sign-up token bound to the
       number (a new one).
     - The bot replies "Done, go back to DROP", and it never repeats the number in full.
   - **Calls to Telegram** (the replies, `setWebhook`) go through a new port in `app/shared/ports.py`, with a mock
     adapter for tests and dev, and never run inside a database transaction.
3. **Status:** `GET /auth/telegram/status`, with the status token in a header, never the URL (privacy rule: no
   secrets in query strings). Its `status` is one of four (drop-frontend's F82 note):
   - `PENDING`;
   - `CONFIRMED`, carrying the same answer as `/auth/otp/verify`: `result` `SIGNED_IN` with a session for an existing
     phone account, or `PROFILE_REQUIRED` with a `signupToken` for a new number. The sheet then reuses the usual
     sign-up, with no new branch;
   - `EXPIRED`;
   - `REJECTED` with a `reason`, for example `CONTACT_MISMATCH` (someone else's contact) or `NOT_ETHIOPIAN_NUMBER`.
     The plan lists every reason. drop-frontend brings their copy to the owner.

   A suspended or closed account gets what `/auth/otp/verify` gives it today; the plan says how that maps here. A
   session or sign-up token is handed out once. A later read gets `EXPIRED`, and a replay never re-sends a secret
   (B16's rule). The app polls every 2 seconds while the Telegram step is open, up to `expiresAt`, with no socket.
   Status is rate-limited per status token, so that rhythm passes and a flood doesn't. Start is limited per client IP
   and IPv6 site, as the OTP start is.
4. **The account:**
   - `users` gains `telegram_user_id` (bigint, unique, nullable), recorded when a Telegram sign-in reaches or creates
     the account.
   - A suspended or closed account → `FORBIDDEN`, with no session.
   - Sign-up from Telegram is `/auth/signup` as today, with the token from step 2. The sheet's "verified with
     Telegram" line is the app's.
5. **Two security questions the plan must answer, with security-privacy's review:**
   - **(a) A forwarded link.** Someone starts a sign-in, sends the Telegram link to a victim ("tap to win"), the victim
     shares their contact, and the starter collects a session on the victim's account. **drop-frontend's view (5 Dec
     2026): number matching, not a confirm question.** "Did you just tap…?" stops nobody who was talked into tapping
     the link.
     - Start also returns a short code: 2 digits, shown large on the sheet.
     - The bot asks the player to pick it from 3 choices before it asks for the contact.
     - A wrong pick ends the nonce: status `REJECTED`, with a reason such as `CODE_MISMATCH`. The sheet offers to start
       again.
     - Someone who opened a forwarded link can't see the starter's screen.

     The plan designs it this way unless security review finds a gap, and tests it. One gap to weigh: a victim who
     guesses blindly picks right one time in three, and a phisher can send many links. The plan says whether 3 choices
     are enough, or whether more choices or a cap on fresh starts are needed. The copy for the sheet and the bot
     goes to the owner through drop-frontend.
   - **(b) A number that changed hands.** A Telegram account keeps the number it was made with, even after Ethio
     Telecom gives that number to someone new. Its old owner could then sign in to the new owner's DROP account,
     balance included, which an SMS code (proof the SIM is in hand now) prevents. The plan weighs:
     - (1) Telegram signs in to any account directly, as the handoff draws it;
     - (2) the first Telegram sign-in to an account that already exists needs one SMS code to link it, then Telegram
       alone (by `telegram_user_id`); a brand-new number can sign up by Telegram alone;
     - another design it finds.

     **drop-frontend's view (5 Dec 2026): (2) is fine.** The sheet reuses its code step for that one SMS code, and the
     plan designs how the status tells the app a code is needed.
     **This is a protection question:** if the plan picks anything weaker than (2) for an existing account, the task
     session stops at the plan gate and asks the owner, with the risk in plain words.
6. **Flag and settings:**
   - `TELEGRAM_LOGIN_ENABLED`, default OFF (rule 9), shown as `GET /config` `flags.telegramLogin`. While it is off the
     routes answer 404, and the webhook does nothing.
   - The bot token and the webhook secret are secrets, set by the owner per environment, never logged (rule 11).
   - The bot's username is a plain setting.
   - Production refuses to start with the flag on and a secret missing, like the other production guards.
7. **Decision record:** a new ADR (Telegram login), and TDD §2.1 updated:
   - one account per phone number for phone codes and Telegram (the owner, 5 Dec 2026, V3-6);
   - phase 2's telebirr login will link by number too, which answers O11. ADR-018 Decision 1's text says so; the
     linking itself stays in the telebirr task.
   - The threat table gains rows (a) and (b).
8. **Contract:**
   - the two routes, the webhook, `flags.telegramLogin`, any new `ErrorCode`;
   - a `CHANGELOG` entry;
   - the next free patch at plan time (B32, B33, B34 and B21j also want one; the plan updates the README line);
   - drop-frontend's contract request, if they send one, goes to `accepted` at the plan gate and `in-contract` on
     merge. The task session tells drop-frontend's PM.
9. **Tools and runbook:** a command that calls `setWebhook` for an environment, and `docs/runbooks/render-staging.md`
   gains a "Telegram bot" section:
   - the owner creates the bot with BotFather;
   - sets the token, the secret and the username on `drop-staging-api`;
   - runs the command;
   - turns the flag on.

## Not in scope
- telebirr one-tap login and its linking (phase 2).
- Signing in with Telegram inside telebirr.
- Telegram notifications or reminders.
- A Telegram Login Widget (the bot's contact flow is the design).
- Unlinking Telegram from an account (a later support tool).
- The sheet itself (drop-frontend's F82; Telegram shows only outside telebirr).

## Acceptance criteria
1. Start → the bot's `/start` → the player's own contact → status gives `CONFIRMED` with `SIGNED_IN` for an existing
   number or `PROFILE_REQUIRED` for a new one, through the mock Telegram adapter (an integration test of the whole flow).
2. A contact whose `user_id` isn't the sender's signs no one in, and the status says `REJECTED` `CONTACT_MISMATCH` (a
   test). So does a non-Ethiopian number (`NOT_ETHIOPIAN_NUMBER`), or in staging one off the allow list.
3. The webhook without the right secret header is 401 and does nothing. An update sent twice acts once.
4. The nonce and the status token work once and expire after 5 minutes. A second status read after `CONFIRMED` gives
   no second session. The status token is never accepted from the URL.
5. Questions (a) and (b) are answered as the plan chose, with a test each, and the owner's answer recorded if the plan
   asked.
6. With the flag off, the routes answer 404 and the webhook acts on nothing.
7. No log line, audit row, outbox row or job argument carries a full phone number, the nonce, the status token, the bot
   token or the webhook secret (a test like B16's).
8. Contract drift passes. The ADR and TDD §2.1 say one account per phone number.

## Gates
- `make check`, the task's own tests, and the slow auth files by file: phone login, sign-up, the new module's
  integration tests, the migration's tests.
- **Perf:** not one of the listed perf paths (the webhook rule covers the top-up webhook). If mounting the router or a
  middleware change touches `app/entrypoints/api.py`, the plan says so and `make perf AB=main` is owed (BACKLOG §3).
- `make gate` owed under the owner's standing word.
- **Reviews:**
  - security-privacy (required: a new login path, a public webhook, (a) and (b));
  - contract-keeper (required);
  - concurrency-clock (the nonce's expiry and single use under concurrent status reads).

**Size:** L (~5–6 h + gates). The plan gate may split it, for example the account and status first, then the bot and
webhook. **Owner decisions:** made: Telegram sign-in is in, one account per phone number. Possibly one more at the
plan gate: question (b), if the plan picks anything weaker than an SMS code to link an existing account. **Owner
actions before staging:** create the bot with BotFather and set its token and secret on Render (Claude never reads or
sets secrets).
