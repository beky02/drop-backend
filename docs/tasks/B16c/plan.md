# B16c plan — phone login, part 2: the account

**Status:** approved at the plan gate by the owner (26 Nov 2026), `auto`:
- **D1:** no blocked words for the demo: `NOT_ALLOWED` covers runs of 6+ digits only (the list file exists, empty).
- **D2:** the first rename is allowed right after sign-up (`handle_changed_at` NULL at sign-up).
- **After the security review (M1):** at most 5 digits in a handle in all (O13's "no run of 6" let a number split
  by `_` through).
- **Gates:** `make gate` now, `make perf AB=main` owed (§7).
- **The split:** B16c (this plan) now; **B16d** (the rename and support's revoke) after B16a, before B16b.
Branch `task/B16c` in worktree `b16c-2547eb`, cut from `main` at `bfcbfe7`, beside B13e (parallel mode). Scope
brief: the project-lead, mode `scope B16c` (26 Nov 2026): READY TO PLAN yes, size **L** for the whole spec.

## 1. Split (the owner's call)

The whole spec is L (~4 h + gates): 5 operations, a 15-minute replay built like verify's, 4 forced races, the
rename's lock design, the admin revoke, and the PRD/TDD rewrite. The lead proposes the spec's own split:

| Part | What | Criteria |
|---|---|---|
| **B16c (this plan), "make the account"**, M | `POST /auth/signup` + its 15-minute replay + the UUIDv4 key; the O13 rule in `app/core` (D1's list); `GET /handles/check`, `GET /handles/suggest`; `/config` `flags.otpLogin`; `claim_identity`'s "None" name (and the notices' "None" open id, §3.7); PRD §1.1/§5.1/§7.1/§7.2, TDD §8.3/§11, ADR-018 "As built", the auth and users READMEs | 1 (signup, check, suggest), 2, 3, 4 (token and handle races), 5 (check, suggest), 7, 8 (sign-up, check, suggest), 9 |
| **B16d (new spec at close), "change the account"**, S–M | `PATCH /me/handle` (30 days, `HANDLE_LOCKED_LIVE`, the race in §4); `POST /admin/users/{userId}/sessions/revoke` | 4 (rename, revoke), 5 (rename), 6, 8 (rename, revoke) |

B16a (demo money in the sign-up transaction) needs only B16c's part. M1 order becomes B16 → B16c → B16a → B16d →
B16b (B16d before B16b: every hosted phone login needs B16b, and support's revoke should exist before one runs,
ADR-018 Consequences). With the split, `otpLogin` turns true before support's revoke exists, but only where the
phone login is served at all: dev and test until B16b. Part 1 retags the rename's and the revoke's marks **B16d**
(`/me/handle`, the revoke, `HANDLE_CHANGE_TOO_SOON`, `HANDLE_LOCKED_LIVE`, `Problem.nextChangeAt`), so "no B16c
mark left" holds. **If the owner says "one task"**, §4 joins this plan, its criteria join §2 and the gate runs
once at the end.

## 2. Acceptance criteria → tests (B16c's share)

| Criterion (spec) | Tests |
|---|---|
| 1. The operations as 0.13.3 describes them (with this patch), no B16c mark left, the B17 xfails pass, no drift | `tests/contract/test_routes_match_contract.py` (signup, check, suggest served: their xfails become passes); `tests/contract/test_b17_v2_contract.py` C4–C6, C11 rows → `here`, C7, C9 and two C11 codes → `new`/`value` B16d, `::test_no_b16c_mark_left`; `tests/contract/test_b16c_responses_match_contract.py` (bodies of 201, check, suggest and each problem against the schema); `python -m tools.contract_drift` OK |
| 2. Tests first for the rule: every reason in both scripts, mixed scripts, the 6-digit run, the blocked list ignoring case, a Hypothesis property that the server rule and `HANDLE_RULE` agree; `app/core` at 100 % | `tests/unit/core/test_handle_rule.py` (written before `app/core/handles.py`'s rule): `test_reasons_latin`, `test_reasons_ethiopic`, `test_mixed_scripts`, `test_six_digit_run`, `test_five_digits_pass`, `test_starts_with_a_letter`, `test_ethiopic_numerals_and_marks_refused`, `test_blocked_words_ignore_case_and_underscores`, `test_reason_order`, `test_rule_agrees_with_handle_rule` (Hypothesis, any text and a generator of near-valid handles), `test_suggestions_pass_the_rule`; `tests/unit/core/test_blocked_handles.py` (the list is casefolded, ≥ 3 characters, no `_`) |
| 3. Sign-up (integration) | `tests/integration/test_signup_api.py`: `test_signup_makes_account_consent_preference_and_session`, `test_signup_session_needs_no_consent`, `test_failure_leaves_no_account_and_token_live` (an audit failure injected after the insert), `test_used_voided_expired_unknown_token_is_400`, `test_taken_handle_any_case_is_409_token_still_usable`, `test_invalid_handle_is_422_with_reason`, `test_old_consent_version_is_422`, `test_token_msisdn_null_once_used`, `test_non_v4_key_is_422`, `test_number_got_an_account_meanwhile_is_400`, `test_signup_not_served_is_404`, `test_signup_per_ip_limit`; the replay: `test_replay_mints_and_revokes_first_replayed`, `test_replay_is_audited`, `test_replay_after_window_is_400`, `test_replay_after_logout_is_400`, `test_replay_for_inactive_account_is_400`, `test_same_key_other_body_is_422`, `test_other_key_on_used_token_is_400`, `test_failed_signup_key_retried_with_another_handle`; the sweep: `tests/integration/test_otp_sweep.py::test_used_token_kept_until_replay_window_ends` |
| 4. Concurrency (B16c's half) | `tests/concurrency/test_signup_races.py`: `test_two_signups_one_token_make_one_account` (one 201, the other 503 at once or 400), `test_two_signups_one_handle_any_case` (one 201, one 409, the loser's token still usable), `test_two_tokens_one_number_one_account` (`users_msisdn_uq` → 400, never 500), `test_sweep_during_replay` (forced: the sweep never deletes a token inside its window) |
| 5. Check and suggest | `tests/integration/test_handles_api.py`: `test_check_with_signup_token`, `test_check_with_session`, `test_check_without_either_is_401`, `test_check_with_used_or_expired_token_is_401`, `test_check_token_in_query_is_401`, `test_check_reasons`, `test_check_taken_any_case`, `test_check_own_handle`, `test_check_does_not_use_up_the_token`, `test_check_rate_limited_per_token`, `test_check_rate_limited_per_user`, `test_suggest_three_free_valid`, `test_suggest_skips_taken`, `test_suggest_with_session`, `test_suggest_without_auth_is_401` |
| 7. `otpLogin` exactly where `otp_login_served`; no "None" name | `tests/unit/test_client_config.py::test_otp_login_follows_otp_login_served` (dev/test on, off, staging with sink, staging with gateway); `tests/integration/test_config_api.py` body; `tests/integration/test_users.py::test_claim_identity_of_phone_account_has_no_name`, `::test_notification_contact_of_phone_account_has_no_open_id`; `tests/integration/test_claims_api.py::test_phone_winner_claim_view_has_null_name`, `::test_phone_winner_confirm_needs_a_name_422`; `tests/unit/test_notifications.py::test_push_without_open_id_is_skipped` |
| 8. No number, sign-up token or key in any log line | `tests/integration/test_no_pii_in_logs.py::test_phone_login_logs_contain_no_pii` extended: a sign-up, its replay, its 409 and 422, check and suggest with the `Signup-Token` header, a token in a query string; the stored-rows check covers `signup_tokens` after use (no `msisdn`, no plain key) |
| 9. PRD, TDD §8.3 and §11, ADR-018, the READMEs as built | Read by the reviewers; `docs/` diffs |

## 3. Design (B16c)

### 3.1 Contract 0.13.4 (contract first; contract-keeper confirms the kind)
- **Served, unmarked:** `/auth/signup`, `/handles/check`, `/handles/suggest`; `ErrorCode` `SIGNUP_TOKEN_INVALID`,
  `HANDLE_TAKEN`, `HANDLE_INVALID`; `Problem.reason` `TOO_SHORT`, `TOO_LONG`, `BAD_CHARACTERS`, `MIXED_SCRIPTS`,
  `NOT_ALLOWED`.
- **Retagged B16d** (with the split): `PATCH /me/handle`, `POST /admin/users/{userId}/sessions/revoke`,
  `HANDLE_CHANGE_TOO_SOON`, `HANDLE_LOCKED_LIVE`, `Problem.nextChangeAt`; the "B16c" words in the conventions
  (rate limits, admin roles) say B16d where they are about these two.
- **Tightened (a patch: no client calls sign-up yet):** `/auth/signup` takes `IdempotencyKeyV4`; its replay,
  the 503 for a same-token sign-up in flight, the 404 where the phone login isn't served, `HANDLE_TAKEN` leaving
  the token live, and the token's number dropped once used, written in its description.
- **`/handles/*`:** an `Authorization` header is read first (401 if it doesn't verify), else `Signup-Token`; a
  token in the query string is ignored (so 401); per client IP, then per token or user; the caller's own current
  handle is `TAKEN` (a case-only change of it is available: only you hold it).
- **`otpLogin`:** "true where the phone login is served whole: `OTP_LOGIN_ENABLED`, and outside dev and test only
  with a real SMS provider", in `/config`, `Config.flags.otpLogin` and the `telebirrLogin` text.
- The spec's "sign-up replay's `x-pending`" doesn't exist (the lead and `tools.contract_marks`): nothing to remove.
- CHANGELOG 0.13.4; a §2 row for drop-frontend (random v4 sign-up keys, `otpLogin`, the handle rule's reasons).

### 3.2 The O13 rule (`app/core/handles.py`, pure; tests first)
`handle_reason(handle, blocked) -> HandleReason | None`, checked in the contract's order:
1. `TOO_SHORT` (< 3 code points), `TOO_LONG` (> 16; the body allows 64, more is 422 `VALIDATION`);
2. `BAD_CHARACTERS`: a character outside ASCII Latin letters, Ethiopic letters (`text_rules.ETHIOPIC_LETTERS`),
   ASCII digits and `_`, or a first character that isn't a letter (Ethiopic numerals, marks, spaces, any other
   script included). No normalisation and no trimming: the server never changes a handle (every valid handle is
   NFC already);
3. `MIXED_SCRIPTS`: a Latin and an Ethiopic letter in one name;
4. `NOT_ALLOWED`: a run of 6+ digits, or a blocked word: the handle casefolded with `_` removed **contains** an
   entry (so `B_a_D` and `bAd` match `bad`).

The list (D1) lives in `app/core/blocked_handles.py` (`BLOCKED_HANDLE_WORDS: frozenset[str]`): changing it is a
task with its tests. The property test: with no blocked words, `handle_reason(s) is None` exactly when
`HANDLE_RULE.matches(s)`, for any text and for near-valid handles. Existing telebirr handles (`Name_NN`) aren't
re-checked: the rule applies to sign-up and renames.

**Suggestions** (`suggestion(word, number)`, `SUGGESTION_WORDS`): a fixed list of ~24 neutral Latin words
(`Lion`, `Falcon`, `Buna`, `Tana`, `Entoto`, …, each tested against the rule and the blocked list) plus `_` and a
number from `suffix_range` (2 digits first, wider after collisions). The service draws candidates, keeps those
free ignoring case (one `lower(handle) = ANY(…)` read), and returns three. Nothing is held.

### 3.3 Sign-up (`app/modules/auth/signup.py`, `POST /auth/signup` in the auth router)
Route: the `_otp_enabled` 404; per client IP (`rate_limit_signup_ip_*`, built by `_policy` like B16's, so
`app/shared/ratelimit.py` doesn't change); `IdempotencyKeyV4`; the pure rule (422 `HANDLE_INVALID` + `reason`)
and `consentVersion == CONSENT_VERSION` (else 422 `VALIDATION`) before any transaction.

One transaction (READ COMMITTED), in this order:
1. `signup_tokens` by the token's HMAC, **`FOR UPDATE NOWAIT`**: a second sign-up with the same token while one
   runs answers 503 at once (the contract's same-key rule; verify does the same on its number). Unknown → 400
   `SIGNUP_TOKEN_INVALID`. `now` from the DB clock **after** the lock.
2. **The replay** (ADR-018 D5): used, `replay_until > now` and the key's HMAC matches → the body's HMAC matches →
   lock the first session (`lock_session`), re-read `now`, re-check the window; live (not revoked, inside
   `SESSION_MAX_AGE_S`) and the account ACTIVE → revoke it `REPLAYED`, `start_session`, retarget
   `replay_session_id`, 201; otherwise 400. The key with another body → 422 `VALIDATION`. A used token with
   another key → 400. Only successes store replay state, so a key whose first try failed (409, 422) is simply
   re-evaluated with its new body.
3. Not usable (used, voided, expired) → 400. The token's number already holds an account (a telebirr login or
   another token got there first) → 400.
4. `users.create_phone_account(...)`: `INSERT … ON CONFLICT DO NOTHING RETURNING id` with the token's
   `msisdn`, the handle, `locale`, `sms_reminders`, `consent_version` + `consent_at` = `now`,
   `handle_changed_at` (D2: NULL, or `now`), `display_name` / `telebirr_open_id` / `dob` NULL, `kyc_level` 0.
   No row → the number's account (→ 400) or the handle (`lower` or the plain UNIQUE → 409 `HANDLE_TAKEN`; the
   transaction rolls back, so the token stays live).
5. `start_session` (auth_sessions → refresh_tokens).
6. The token used: `used_at`, `user_id`, `msisdn` NULL, the replay state (HMAC of token + key, HMAC of token +
   key + the body's `request_hash`, `replay_until = now + 15 min`, the session id).
7. The audit row last (`user.signed_up`: consent version, `isAdult`, locale, `smsReminders`; the audit lock is
   global), as `/me/consent` writes its own. **B16a's demo credit goes between 6 and 7.**

After the commit: the access token is signed (`issue`), `consentRequired` false. A replay's
`auth.signup_replay_revoked` audit row goes in its own transaction after the commit, as verify's does.

**Lock order:** `signup_tokens` → {the first `auth_sessions` row (a replay)} → `users` (the insert; a replay only
reads it) → the new `auth_sessions` → `refresh_tokens` → `audit_log`. Never `otp_numbers` (a verify replay takes
`otp_numbers` → `signup_tokens`). A refresh or logout of the first family takes session → token, never the
sign-up token, so a replay's revoke waits for it, never the reverse.

**The sweep** already deletes a token row only when `expires_at` and `replay_until` have both passed, and
`replay_until` (sign-up + 15 min) is always after `expires_at`, so the replay state goes with the row. A test
forces the sweep against a replay (§2, criterion 4).

**Hashing:** two new domains in `hashing.py`: `drop.signup.key.v1` (token, key) and `drop.signup.body.v1`
(token, key, body hash). Bound to the token, since the number is dropped at use.

**Sealing the number (ADR-018 "As built" 4): not done.** The plain number sits ≤ 15 minutes in a table only
`drop_app` reads, goes NULL at use or void and the row is deleted at expiry, while every account's number is in
`users.msisdn` in plain anyway. Sealing would protect only numbers that verified and never signed up, against WAL
and backups, at the cost of a new secret with rotation and a change to verify's token. A BACKLOG row ("before
launch"); ADR-018 "As built" says so.

### 3.4 `/handles/check`, `/handles/suggest` (users router, `tags: [auth]`)
A dependency in auth (`interface.handle_caller`): an `Authorization` header → `current_user` (401 if it doesn't
verify), else `Signup-Token` → an unlocked read of the token by its HMAC with the DB clock: live and unused, else
401; neither → 401. A per-client-IP limit runs first (`rate_limit_handles_ip_*`, generous: a carrier NAT), then
per token id or user id (`rate_limit_handles_*`). The subject is an id, never the token. Check: the pure rule's
reason, else `TAKEN` when `lower(handle)` is held by another account, or when it is exactly the caller's own
handle; else available. Reads only, nothing held. `GET`s, so the consent gate doesn't apply.

### 3.5 `/config`
`flags.otpLogin = settings.otp_login_served`.

### 3.6 Settings
`RATE_LIMIT_SIGNUP_IP_COUNT/WINDOW_S` (120 / 600 s), `RATE_LIMIT_HANDLES_IP_COUNT/WINDOW_S` (600 / 60 s),
`RATE_LIMIT_HANDLES_COUNT/WINDOW_S` (60 / 60 s, per token or user). `.env.example`.

### 3.7 The "None" text from B16's nullable columns
- `claim_identity` returns `display_name: str | None`: the claim view shows `recipientName: null` (the contract
  already says so), and confirming a claim without a name answers 422 `VALIDATION` ("a recipient name is
  needed") instead of a 500 from `recipient_name NOT NULL`, until B23 asks for the name (`NAME_REQUIRED`).
- `notification_contacts`: `str(r.telebirr_open_id)` sends the text "None" to the push port for a phone account.
  `open_id: str | None`, and a PUSH notice without one is skipped `NO_CHANNEL`. Same cause, the first account
  of that kind comes from this task's sign-up (§9 conflict 5).

### 3.8 Docs
PRD §1.1 (channel), §5.1 ("zero sign-up"), §7.1 (accounts tied to telebirr KYC), §7.2 (18+ via KYC); TDD §8.3
(one account per KYC identity) and §11 (flags): rewritten to ADR-018. ADR-018 "As built" for B16c (sign-up, its
replay, sealing not done, the handle rule and list, `otpLogin`). The auth README (sign-up, its replay, the lock
order, `handle_caller`) and the users README (`create_phone_account`, handles, the "None" fixes).

## 4. B16d's design (in this task only if the owner says "one task")
- **Rename** (`PATCH /me/handle`, consent-gated, the `/me/*` bucket, a user-scope key with the stored-response
  replay). Postgres treats an UPDATE of `handle` as a key update (0001's plain `UNIQUE`): it takes the row's
  `FOR UPDATE` lock and holds every foreign-key KEY SHARE on that user (their join, bid and session inserts) until
  the commit. The rename uses that: `lock_key` → `replay` → an unlocked read of the user's ACTIVE registrations in
  drops not ended (`drops.interface`, a new `open_drops_of_user`-style read through `registrations.registered_among`,
  so no file under `app/modules/registrations` changes) → LIVE or PAUSED → 409 `HANDLE_LOCKED_LIVE` → the
  SCHEDULED/POSTPONED ones `FOR SHARE` in id order (drop first, rule 3; a go-LIVE waits for the rename) → the
  status re-checked → `users FOR UPDATE` → `now` → the 30-day rule (409 `HANDLE_CHANGE_TOO_SOON` +
  `nextChangeAt`) → the registrations re-read: one not locked above (a join that committed meanwhile) → 503
  `Retry-After` (nothing changed) → the UPDATE (a unique violation → 409 `HANDLE_TAKEN`; exactly the current
  handle → 409 `HANDLE_TAKEN`) → store 200 `{handle, handleChangeableAt}` → audit `user.handle_changed` last.
  Past bids keep `bids.handle`; the public log and its hashes never change. Today no one joins a LIVE drop (join
  closes at `start_at`); B20's join-while-live waits on the rename's row lock, so it gets the new handle.
- **Admin revoke** (`POST /admin/users/{userId}/sessions/revoke`, SUPPORT and OPS, admin-scope key): `lock_key`
  → `replay` → `users FOR NO KEY UPDATE` (404 if none; never `FOR UPDATE`) → `now` → `UPDATE auth_sessions SET
  revoked_at, revoke_reason = 'ADMIN' WHERE user_id AND revoked_at IS NULL` (a refresh holding a session row
  finishes first; its new token dies with the session) → store 204 → audit `user.sessions_revoked` with the
  reason and the count. Live sockets close at the gateway's next session check (4401). A login committed after
  the revoke's statement keeps its new session (support revokes again: it is idempotent).

## 5. Files
- **Contract:** `contracts/openapi.yaml`, `contracts/CHANGELOG.md` (0.13.4).
- **Core:** `app/core/handles.py` (the rule, suggestions), `app/core/blocked_handles.py` (new),
  `app/core/text_rules.py` (docstring), `app/core/README.md`.
- **Auth:** `signup.py` (new), `signup_repo.py` (new: the token row's SQL, kept apart from `otp_repo.py`),
  `hashing.py`, `router.py`, `schemas.py`, `deps.py` (`handle_caller`), `interface.py`, `README.md`.
- **Users:** `service.py` (`create_phone_account`, `handle_status`, `free_handles`, `ClaimIdentity`,
  `NotifyContact`), `repo.py`, `router.py` (`/handles/*`), `schemas.py`, `interface.py`, `README.md`.
- **Others:** `app/modules/client_config/service.py`; `app/modules/claims/service.py` (the name guard);
  `app/modules/notifications/service.py` (the open id); `app/shared/config.py`; `.env.example`.
- **Docs:** `docs/prd.md`, `docs/tdd.md`, `docs/decisions/ADR-018-phone-login.md`, `docs/tasks/B16d/spec.md`
  (new, at close).
- **Tests:** the files in §2; `tests/unit/test_contract_drift_cli.py` (its example of a marked operation moves
  to B16a's `/admin/users/search`); `tests/meta/test_write_routes_gated.py` (`POST /v1/auth/signup` joins
  `PHONE_LOGIN`).
- **No migration** (0014 holds every column; the lead confirmed it). **Touched only for the version string:**
  `app/entrypoints/api.py` (`version="0.13.4"`; corrected after the concurrency review, MINOR 5). **Not touched:**
  `app/shared/ratelimit.py`, `app/modules/{bids,registrations,lifecycle,live}`, `tools/selection.py` (no new
  table), `docs/tasks/README.md`, `docs/tasks/BACKLOG.md` (B13e's session keeps them).
- No new dependency.

## 6. Owner decisions (the plan gate)
- **D1:** O13's blocked words: none for the demo (`NOT_ALLOWED` = runs of 6+ digits only; the list file exists,
  empty), or the owner's words now (matched as in §3.2).
- **D2:** the first rename: allowed right after sign-up (`handle_changed_at` NULL), or 30 days after sign-up
  (sign-up sets it). Part 1 needs the answer: sign-up writes the column.
- **The split** (§1), and with it `otpLogin` true before support's revoke (dev and test only until B16b).
- Plan calls, not the owner's: sealing (§3.3: no), the caller's own handle in check (§3.4: `TAKEN`), the
  rename's race (§4).

## 7. Gates
- **`make gate`**, alone on the machine after B13e's handshake. auth, users, `app/shared/config.py` and
  `app/core` fan out widely until B13e merges; `make gate DRY=1` at the start of verify says how many and the
  owner hears the minutes first if it is over ~15 min.
- **`make perf AB=main`: required by the gate's rule, owed at the owner's word.** `api.py` changes only in its
  version string (0.13.4), but it is on the HTTP stack, so `make gate` selects the 6 HTTP perf tests (~10 min).
  The owner (26 Nov 2026): `make gate` now (`PERF=0`), perf owed. Nothing under bids, registrations, lifecycle,
  live or `ratelimit.py` changes. (The plan said "not required" at first: corrected after the concurrency
  review, MINOR 5.)
- **Reviews** (before or after the gate, never alongside): security-privacy (a new account path, the
  `Signup-Token` credential, the plain number while a token lives, PII in logs), concurrency-clock (the token and
  handle races, the replay's lock order, the sweep, the 15-minute window on the DB clock), contract-keeper
  (marks served or moved, the v4 tightening, the patch kind). No money moves: no ledger-money.
- `make verify`: only at the owner's word.

## 8. Risks
- **Two tokens for one number** (a verify replay issues a new one and voids the first, but two verifies of two
  codes minutes apart can leave two live tokens): `users_msisdn_uq` makes the second sign-up 400, never 500.
- **Both unique indexes** (`users_handle_key` and `users_handle_lower_uq`) can fire: both map to 409.
- **The audit lock** is global: a sign-up waits for it as `/me/consent` does; a failure rolls the sign-up back
  (the token stays live).
- **The handle rule against drop-frontend's input filter:** both read `HANDLE_RULE`; the property test pins the
  server to it.
- **The public ingress** (`infra/deploy/nginx/templates/drop-public.conf.template`, deny by default) lists none of
  the phone login's paths: B16's `/v1/auth/otp/*` and `/v1/auth/logout` are missing already, and this task's
  `/v1/auth/signup` and `/v1/handles/*` would be too (`/v1/me/handle` is under `/v1/me/`). No hosted phone login
  runs before B16b (`otp_login_served`), so not here: a BACKLOG row for B16b, with its ingress tests.
- **Timing (B13a):** windows are tested by moving rows into the past, never by sleeping; the races use barriers
  (`asyncio.Event`), and any bound on a duration is marked `perf` or listed in `tests/meta/timed_in_verify.py`.

## 9. Conflicts between docs (not resolved silently)
1. PRD §1.1, §5.1, §7.1, §7.2 and TDD §8.3, §11 disagree with ADR-018. ADR-018 governs (B16 plan §8 conflict 1);
   this task rewrites them.
2. The contract's `/auth/signup` names `IdempotencyKey`; ADR-018 "As built" 5 and the spec require v4. This
   patch changes the contract.
3. 0014's docstring says the case-sensitive `UNIQUE` on `handle` "costs nothing"; for a rename it makes the
   UPDATE a key update (`FOR UPDATE` on the row). 0014 is applied and isn't edited; the users README and §4
   record it (B16d uses it).
4. ADR-018 Consequences counts support's revoke among what bounds a lost number's or a web view's refresh token's
   damage; with the split, `otpLogin` is true before the revoke exists (only where the phone login is served: dev
   and test until B16b). The owner's (§6).
5. The spec names `claim_identity` only; `notification_contacts` has the same "None" text (`telebirr_open_id`).
   Fixed here with it (§3.7); listed so the reviewers see it.
6. The spec mentions a "sign-up replay `x-pending`"; the contract has none (§3.1).
