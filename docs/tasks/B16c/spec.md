# B16c — Phone login, part 2: the account (sign-up, handles, the rename, support's revoke)

**Status:** listed from B16's plan gate (the split, plan §1: the owner, 26 Nov 2026) and B16's report (Follow-ups,
Reviews). Approved at its plan gate (26 Nov 2026) and split: B16c (this part, built) and B16d (the rename and
support's revoke); see `plan.md`.
**Depends on:** B16 (migration 0014, the sign-up token verify issues, `start_session`)
**Owner's input:** O13's blocked-words list (D1, at the plan gate)
**Blocks:** a new number finishing the phone login, so `GET /config` `flags.otpLogin` can turn true (drop-frontend
gets one switch); B16a's sign-up credit (it goes into this task's sign-up transaction); the phone demo (M1)
**Read first:** CLAUDE.md (rules 2, 3, 4, 5, 11), `docs/tasks/B16/plan.md` (§1 the split, §3.4–3.6, §8 conflicts,
§9 risks), `docs/tasks/B16/report.md` (Follow-ups, Reviews), `docs/decisions/ADR-018-phone-login.md` ("As built"
4, 5, 9), `docs/v2-joint-plan.md` O13, O14 and Appendix A2, `contracts/openapi.yaml` 0.13.3 (every `x-task: B16c`
mark: `/auth/signup`, `/handles/check`, `/handles/suggest`, `/me/handle`, `/admin/users/{userId}/sessions/revoke`,
`Config.handle`, `flags.otpLogin`), `contracts/CHANGELOG.md` 0.13.3, `app/modules/auth/README.md` (the lock order
and its "B16c" line), `app/modules/auth/otp.py`, `otp_repo.py`, `hashing.py`, `app/modules/users/` (`service.py`
`claim_identity`, `repo.py`, README), `app/core/text_rules.py` (`HANDLE_RULE`), `app/core/handles.py`,
`app/modules/client_config/service.py`, `migrations/versions/0014_phone_login.py` (`signup_tokens`,
`handle_changed_at`, `users_handle_lower_uq`)

## Goal
A number that verified its code and got PROFILE_REQUIRED becomes an account: it picks a handle, ticks 18+, takes
the consent and leaves signed in, all in one transaction. Handles follow O13 at sign-up and at a rename. Support
can end every session of a user. `/config` serves `otpLogin: true` where the phone login is served whole.

## Scope
**Sign-up**
- `POST /auth/signup {signupToken, handle, locale, smsReminders, isAdult: true, consentVersion}` + an
  Idempotency-Key that must be a **UUIDv4** (`IdempotencyKeyV4`, as verify: ADR-018 "As built" 5) → 201 Session,
  per-IP limit. One transaction: the token (live, unused, not voided) used; the account from the token's number
  (`display_name` and `telebirr_open_id` NULL, `kyc_level` 0, `locale`); the consent at `consentVersion` (it must
  be `/config` `consent.currentVersion`); the `smsReminders` switch (O14); the session (`start_session`). The
  token's `msisdn` is set NULL when it is used (ADR-018 "As built" 4). Token unknown, used, voided or expired →
  400 `SIGNUP_TOKEN_INVALID`; a taken handle (any case, `users_handle_lower_uq`) → 409 `HANDLE_TAKEN`, the token
  still live.
- **The 15-minute replay** (contract, ADR-018 D5, CLAUDE.md rule 5): the same key, token and body within 15
  minutes → 201 with a fresh session and the first family revoked `REPLAYED` (audited, as verify's
  `auth.otp_replay_revoked`), only while that family is live and the account ACTIVE; otherwise 400
  `SIGNUP_TOKEN_INVALID`; the same key with another body → 422 `VALIDATION`. The replay state lives on the
  `signup_tokens` row (0014's `replay_key_hash`, `replay_body_hash`, `replay_until`, `replay_session_id`), HMACs
  with `AUTH_HASH_SECRET` (a new domain in `hashing.py`), never in the key tables; the sweep
  (`purge_expired_logins`) deletes it past its window.
- ADR-018 "As built" 4's alternative, the plan's call: seal the number into the token (AES-GCM, a key from the
  secret store) so `signup_tokens` holds hashes only.

**Handles**
- **The O13 rule in `app/core`** (pure, tests first): 3–16 characters, Latin or Ethiopic letters with one script
  per name, digits and `_`, starting with a letter, no run of 6+ digits, not on the blocked list (D1). Reasons
  `TOO_SHORT`, `TOO_LONG`, `BAD_CHARACTERS`, `MIXED_SCRIPTS`, `NOT_ALLOWED` (Problem.reason, always with
  `HANDLE_INVALID`). It agrees with `core.text_rules.HANDLE_RULE`, which `/config` serves.
- `GET /handles/check?handle=` and `GET /handles/suggest`: a `Signup-Token` header (a live, unused token) or a
  session, else 401; rate limited per token or user; `reason` null when available, else `TAKEN` or a
  `HANDLE_INVALID` reason; nothing is held. Three free suggestions that pass the rule (`core/handles.py` has the
  telebirr-era `make_handle` and `suffix_range`).
- `PATCH /me/handle {handle}` + Idempotency-Key (the stored-response replay): the same rule; once per 30 days on
  the database clock by `users.handle_changed_at` (409 `HANDLE_CHANGE_TOO_SOON` with `nextChangeAt`); never while
  registered in a LIVE or PAUSED drop (409 `HANDLE_LOCKED_LIVE`). **The race** between a rename and a drop going
  LIVE (or a join while live, B20) is the plan's call: rule 3's lock order is drop → registration → wallet →
  spend_counters, so a rename that takes `users` must not take a drop or registration row after it. Past bids
  keep the handle they were hashed with (the public log never changes).

**Support's revoke**
- `POST /admin/users/{userId}/sessions/revoke {reason}` + Idempotency-Key: SUPPORT and OPS, one admin, audited
  with its reason; every session of the user revoked `ADMIN` (0002's CHECK has it) with its refresh tokens; 204
  for a user without sessions. Lock order (the auth README, B16 concurrency review M2): `users` `FOR NO KEY
  UPDATE`, **never `FOR UPDATE`** (that would block the foreign-key KEY SHARE of the user's bid, join and session
  inserts), then sessions → tokens. Live sockets close with 4401 through the gateway's existing session check.

**The rest**
- `/config` `flags.otpLogin` true only where `Settings.otp_login_served` (dev and test, or a real SMS provider
  elsewhere: B16's security MAJOR 2), false otherwise; its contract text updated.
- `users.service.claim_identity`: `str(row.display_name)` writes the text "None" for an account made by phone;
  return `None` and let the claim ask for the name (B23).
- **Docs:** PRD §1.1, §5.1, §7.1, §7.2 and TDD §8.3, §11 rewritten to ADR-018 (B16 plan §8 conflict 1: ADR-018
  governs); ADR-018 "As built" for B16c; the users README (sign-up, handles, the rename, `claim_identity`); the
  auth README (sign-up, its replay, the revoke).
- **Contract:** every `x-task: B16c` mark removed (5 operations, 5 `ErrorCode` values, `Problem.nextChangeAt`, 5
  `Problem.reason` values, the sign-up replay's `x-pending`); `IdempotencyKeyV4` on `/auth/signup`; the
  `otpLogin` text; CHANGELOG. A patch assumed (0.13.4: serving what 0.13.0 described); contract-keeper confirms.
- **Schema:** no migration expected: 0014 carries `handle_changed_at`, `signup_tokens` with its replay columns,
  `users_handle_lower_uq` and `REPLAYED`, and 0002 has `ADMIN`. A new need is a new migration (0015), never 0014.

## Criteria
1. Contract: the five operations as 0.13.3 describes them (with this task's patch), no B16c mark left (a test
   like B16's `test_no_b16_mark_left`), the B17 xfails for them pass, `tools.contract_drift` OK.
2. Tests first for the handle rule (`tests/unit/core/`): each reason in both scripts, mixed scripts, the 6-digit
   run, the blocked list ignoring case, and a Hypothesis property that the server rule and `HANDLE_RULE` agree;
   `app/core` stays at 100 %.
3. Sign-up (integration): a live token makes the account, consent, preference and session together, and a failure
   in any part leaves no account and the token live; a used, voided, expired or unknown token → 400; a taken
   handle in any case → 409 with the token still usable; the token's `msisdn` NULL once used; a non-v4 key → 422.
   The replay: within 15 minutes a fresh session with the first family revoked `REPLAYED` and audited; after the
   window, after logout or for an account not ACTIVE → 400; another body → 422.
4. Concurrency: two sign-ups with one token make one account; two sign-ups for one handle (any case) give one 201
   and one 409; a rename against a drop going LIVE or a join holds the rule the plan picks; the admin revoke
   against a refresh of the same family and against the user's bid (the revoke doesn't hold the bid's KEY SHARE).
5. Handles: check and suggest with a sign-up token or a session, 401 without, the rate limit; suggestions pass the
   rule and are free. The rename: 30 days on the database clock with `nextChangeAt`, `HANDLE_LOCKED_LIVE`, the key
   replay, the public log unchanged.
6. The admin revoke: SUPPORT and OPS allowed, the other roles 403, audited with the reason, every refresh of the
   user fails afterwards, the gateway's session check sees it, 204 when there is nothing to revoke.
7. `/config` serves `otpLogin` true exactly where `otp_login_served`; a phone account's claim identity has no
   "None" name.
8. No number, sign-up token or Idempotency-Key in any log line: `test_phone_login_logs_contain_no_pii` covers
   sign-up, check, suggest, the rename and the revoke.
9. PRD, TDD §8.3 and §11, ADR-018 and the auth and users READMEs read as built.

## Gates
`make gate` (`auth/`, `users/` and `admin/` fan out widely until B13e). `make perf AB=main` only if the diff
reaches a perf path: `app/entrypoints/api.py` (a new module router in `MODULE_ROUTERS`), `app/modules/registrations`
(the live-drop check for the rename), `app/shared/ratelimit.py` (new policies); the plan says which it touches,
and keeping the routes in the existing auth, users and admin routers avoids it. Reviews: **security-privacy** (a
new account path, tokens, the admin route, PII), **concurrency-clock** (the token and handle races, the rename,
the revoke's lock order, the 15-minute and 30-day windows on the database clock), **contract-keeper** (5
operations unmarked, `otpLogin`). No money moves: ledger-money only if B16a's credit joins (it doesn't here).

## Size
M (~2 h + gates), per B16's plan §1: 5 contract operations, one pure rule, no migration, three modules' own files,
the PRD and TDD text. On the edge of L: if the plan finds it larger, the split is **sign-up, the handle rule,
check and suggest, `otpLogin`, `claim_identity`, the docs** first (B16a needs only these), then **the rename and
the admin revoke** as a follow-up.

## Risks
- The token race: a token used twice in parallel must make one account (a row lock on `signup_tokens`, or the
  `users_msisdn_uq` backstop answering 400, never 500). Sign-up never locks `otp_numbers` after a token (the auth
  README: a verify replay takes `otp_numbers` → `signup_tokens`).
- The rename against the live-drop check: a read without the drop row can let a rename slip in as the drop goes
  LIVE; taking the drop row would come after `users` and break rule 3's order.
- Existing telebirr-made handles (from `core/handles.py`) may not pass O13: the rule applies to new handles and
  renames; the plan says whether `check` refuses a user's own current handle.
- The handle rule's Ethiopic range: what counts as an Ethiopic letter (and its marks) follows `text_rules`; a
  mismatch with drop-frontend's input filter (it reads `Config.handle`) shows up as `HANDLE_INVALID` after the app
  said yes.

## Open decisions (the owner's, at the plan gate)
- **D1:** O13's blocked-words list (Amharic and English): the owner's words now, or none for the demo, so
  `NOT_ALLOWED` covers runs of 6+ digits only (B16 plan §6e). Where the list lives (a data file in `app/core`, so a
  change is a task) is the plan's.
- **D2:** the first rename after sign-up: allowed at once (`handle_changed_at` NULL at sign-up) or 30 days after
  sign-up (set at sign-up). A product rule.
