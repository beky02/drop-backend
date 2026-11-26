# B16 plan — phone login, part 1: sign in with an SMS code

**Status:** approved at the plan gate by the owner (26 Nov 2026), `auto`:
- §1 split: **B16 / B16c** as proposed.
- §6a ADR-018's interim readings: **all four accepted** until phase 2.
- §6b CLAUDE.md rule 5: **the wording approved** (edited once B13d's session agrees).
- §7 perf: **`make perf AB=main` runs at the gate.**
- After the reviews (the owner, 26 Nov 2026): **contract 0.13.3 stays a patch** (no staging build runs on the
  telebirr mock); **the residual lockout risk is accepted until before real money** (a BACKLOG row); **outside
  dev and test the phone login runs only with a real SMS provider** (a staging phone demo waits for B16b);
  **`make gate` (~15 min) then `make perf AB=main` (~15–20 min)**, alone on the machine.

Branch `task/B16` in worktree `b16-aae529`, cut from `main` at `cdee4fc`, beside B13d (parallel mode). Scope brief:
the project-lead, mode `scope B16` (26 Nov 2026).

## 1. Split (the owner's call)

The spec is L: 8 contract operations, a migration and 8 BACKLOG rows. The lead proposes two parts of about 2 h
each. Both parts end on a green gate.

| Part | What | Why here |
|---|---|---|
| **B16 (this plan), "sign in with a code"**, M | migration 0014 (all of B16's and B16c's columns); `POST /auth/otp/request`; `POST /auth/otp/verify` (both results: PROFILE_REQUIRED issues the sign-up token); the verify replay; the 3-try lock; the per-number and per-IP caps; the 30-day sliding / 90-day cap sessions; `POST /auth/logout`; `OTP_LOGIN_ENABLED`; ADR-018 Decision 1's guards; the `code` redaction and the PII test; the sweep that deletes expired codes, tokens and replay state; ADR-018 update, TDD §2.1, the auth README, CLAUDE.md rule 5 | One machine: code, lock, caps, replay, session family. Needs no more owner input than §6 |
| **B16c (new spec at close), "the account"**, M | `POST /auth/signup` (consumes B16's sign-up token; its 15-min replay); the O13 handle rule in `app/core` with the owner's blocked words; `GET /handles/check`, `GET /handles/suggest`; `PATCH /me/handle` (30 days, `HANDLE_LOCKED_LIVE`); `POST /admin/users/{userId}/sessions/revoke`; `/config` `flags.otpLogin` → true; claims' NULL `display_name`; PRD §1.1/§5.1/§7.1/§7.2 and TDD §8.3/§11 rewritten; users README | Needs O13's blocked words. `otpLogin` turns true only once sign-up exists, so the frontend gets one switch |

Consequences: B16a (demo credit in the sign-up transaction) then depends on B16c. M1 order: B16 → B16c → B16a →
B16b. **If the owner says "one task"**, B16c's rows join this plan and the gate runs once at the end (~4 h).

## 2. Acceptance criteria → tests (B16's share)

| Criterion (spec) | Tests |
|---|---|
| 1. The operations as 0.13.0 describes them; marks removed; no drift | `tests/contract/test_routes_match_contract.py` (drift: the 3 routes now exist); `tests/contract/test_b17_v2_contract.py` (its B16 xfails for these three turn into passes; the B16c ones stay xfail); `tests/contract/test_b16_contract.py::test_marks_left_are_b16c_only`, `::test_verify_result_matches_schema` |
| 2a. A right code logs in | `tests/integration/test_otp_api.py::test_right_code_for_an_account_signs_in`, `::test_right_code_for_a_new_number_gives_a_signup_token` |
| 2b. Wrong, expired, reused, 4th try | `::test_wrong_code_counts_down_tries`, `::test_third_wrong_try_locks_the_number`, `::test_locked_number_refuses_request_and_verify`, `::test_lock_ends_after_lockout`, `::test_expired_code`, `::test_used_code_with_another_key_is_expired`, `::test_new_code_voids_the_last`, `::test_tries_carry_across_new_codes` |
| 2c. The lock and the limits hold | `::test_repeat_inside_resend_sends_nothing`, `::test_five_codes_an_hour_per_number_and_network`, `::test_ten_codes_a_day_per_number_and_network`, `::test_other_network_still_gets_a_code`, `::test_per_number_ceiling`, `::test_request_per_ip_limit`, `::test_verify_per_ip_limit`, `::test_logout_per_ip_limit`; `tests/concurrency/test_otp_guesses.py::test_parallel_wrong_guesses_lock_after_three` |
| 2d. A lost answer replayed with its key mints a fresh session and revokes the first | `::test_replay_signed_in_mints_and_revokes_first`, `::test_replay_profile_required_reissues_token_and_voids_first`, `::test_replay_after_window_is_expired`, `::test_replay_after_logout_is_expired`, `::test_replay_with_other_code_is_422_and_counts`, `::test_same_key_in_flight_answers_503`, `::test_non_v4_key_refused` |
| 2e. A sign-up token works once | (B16c: sign-up consumes it.) B16: `::test_signup_token_stored_hashed_bound_to_number`, `tests/unit/auth/test_otp_hashing.py` |
| 2f. Existing telebirr users and tests still pass | the existing suite; `tests/integration/test_otp_api.py::test_telebirr_login_never_reaches_a_phone_account`, `::test_telebirr_login_never_takes_a_phone_accounts_number`, `tests/unit/auth/test_mock_login_served.py` |
| Spec 1: same 202 with or without an account; voice → 409 | `::test_request_same_answer_for_account_none_suspended`, `::test_voice_is_unavailable`, `::test_bad_phone_is_phone_invalid`, `::test_phone_spellings_normalise` |
| Spec 2: suspended or closed account | `::test_right_code_for_suspended_account_is_403_without_session` |
| Spec 5: logout | `tests/integration/test_logout_api.py::test_logout_ends_the_family`, `::test_logout_with_used_token_ends_family`, `::test_logout_unknown_token_is_204` |
| Spec 6: SMS costs money (caps, hashed) | the caps rows above; `::test_code_and_tokens_stored_hashed`; `::test_sms_failure_answers_503_and_frees_resend` |
| Spec 7: 30-day slide, 90-day cap; locale `en` | `tests/integration/test_auth_api.py::test_refresh_slides_30_days`, `::test_session_ends_90_days_after_login`; `tests/integration/test_b16_migration.py::test_locale_defaults_to_en` |
| Spec 8: `OTP_LOGIN_ENABLED` OFF → 404 | `::test_flag_off_routes_404` |
| 3. No number, code or token in any log line | `tests/integration/test_no_pii_in_logs.py::test_phone_login_logs_contain_no_pii` (request, verify wrong/right/replay, logout: the number in every spelling, the code, both tokens, the sign-up token, the Idempotency-Key; and no plain code or key in any stored row) |
| Sweep (ADR-018 D5: deleted at expiry) | `tests/integration/test_otp_sweep.py::test_sweep_deletes_expired_codes_tokens_and_replay_state` |
| Migration 0014 | `tests/integration/test_b16_migration.py` (msisdn unique, `lower(handle)` unique, nullable columns, `REPLAYED`, grants, downgrade) |
| Pure parts (tests first) | `tests/unit/core/test_otp.py` (code format, SMS text ≤ 70 per locale with the WebOTP line, caps arithmetic, lock decision) |
| 4. ADR-018, TDD §2.1, auth README updated | review; the PRD/TDD §8.3/§11 rewrite is B16c's (§1) |

No test sleeps or times the wall clock: deadlines are moved in the database (`UPDATE … SET code_expires_at = …`) or
come from short settings, so `tools/timing_scan.py` finds nothing new (B13a).

## 3. Design

### 3.1 Migration `0014_phone_login`
- `users`: `telebirr_open_id` and `display_name` DROP NOT NULL; `locale` DEFAULT `'en'` (O8); UNIQUE index
  `users_msisdn_uq (msisdn)`; UNIQUE index `users_handle_lower_uq (lower(handle))` (the old case-sensitive UNIQUE
  stays: it costs nothing and old code relies on its name nowhere); `handle_changed_at timestamptz` (B16c's 30-day
  rule). Phone accounts get `kyc_level` 0. The two unique indexes fail the migration loudly if a database holds
  duplicates (none can in production; the telebirr mock gives one open id per number, so tests can't either).
- `auth_sessions.revoke_reason` gains `REPLAYED` (the CHECK is dropped and re-added).
- New `otp_numbers` (one row per normalised number that asked for a code): `phone_hash` PK (HMAC-SHA256 of the
  E.164 number with `AUTH_HASH_SECRET`: no plain number for someone who never signed up), `code_hash`,
  `code_expires_at`, `code_used_at`, `resend_at`, `wrong_tries`, `locked_until`, and the verify replay state
  (`replay_key_hash`, `replay_body_hash`, `replay_until`, `replay_session_id`, `replay_signup_token_id`).
- New `otp_sends` (`phone_hash`, `net_hash`, `sent_at`): one row per SMS sent, kept 24 h, for the caps.
- New `signup_tokens`: `id`, `token_hash` (unique), `phone_hash`, `msisdn` (plain: the account's number at
  sign-up; the row is deleted at expiry), `expires_at`, `used_at`, `voided_at`, `user_id`, and B16c's sign-up
  replay state (`replay_key_hash`, `replay_body_hash`, `replay_until`, `replay_session_id`).
- Grants: `drop_app` SELECT, INSERT, UPDATE, DELETE on the three (the sweep deletes); `drop_readonly` none (they
  hold secrets' hashes and a number). No append-only table is written.

### 3.2 Hashes and the secret
`AUTH_HASH_SECRET` (new setting, 32+ characters, required outside dev and test like `RATE_LIMIT_KEY_SECRET`):
HMAC-SHA256 with a domain prefix for each use: the number, the code (bound to the number), the sign-up token, the
network, and verify's two replay hashes (key + number; key + number + code). A 6-digit code hashed without a secret
falls to a dump in 10⁶ tries; with it, a dump alone gives nothing.

### 3.3 `POST /auth/otp/request`
1. `OTP_LOGIN_ENABLED` off → 404. `channel: voice` → 409 `CHANNEL_UNAVAILABLE`. A number `normalize_msisdn`
   refuses → 422 `VALIDATION` `reason: PHONE_INVALID`. Per-IP limit (Redis, a policy built in the auth module).
2. One transaction, the number's `otp_numbers` row locked (`INSERT … ON CONFLICT DO NOTHING`, then `FOR UPDATE`),
   every time on the DB clock: locked → 429 `OTP_LOCKED` `lockedUntil`. A live code inside `resend_at` → the same
   202 for it, nothing sent, nothing counted. Caps (below) → 429 `RATE_LIMITED` with `Retry-After` (when the oldest
   counted send leaves its window). Else a new code (6 digits, `secrets`), which voids the last one and its replay
   state, and an `otp_sends` row. `users` is never read: the same answer and the same work for any number.
3. After the commit, the SMS through `SmsPort` (no network inside the transaction, rule 3). If it fails
   (`SmsUnavailable`): a second transaction frees the resend wait and removes that send's count, then 503
   `INTERNAL` `Retry-After: 1`. The code stays live (the SMS may still arrive). **This settles BACKLOG §4 B16b's
   row:** the plain code goes only from the request to `SmsPort`, never into the outbox or a job, so a failed code
   SMS is retried by the user (resend), and B16b's adapter may retry inside `send_sms`; B16b rewords its spec.
4. 202 `{expiresAt, resendAvailableAt, channel: sms}`.

**Caps (spec 6, and the BACKLOG row "the caps can't keep a number's owner out"):** the spec's 5 codes an hour and
10 a day count **per number and client network** (an IPv4 address or an IPv6 /64, as the rate limiter keys them),
in rolling windows (1 h, 24 h: no calendar edge to double the allowance at midnight), plus a ceiling **per number**
of 20 a day whatever the network (the SMS bill). So a stranger on another network can't spend the owner's codes:
the owner still gets theirs. Residual: a stranger behind the owner's own carrier-NAT address shares the owner's
count; the ceiling, a lock (O10, by design) and support remain. Every code the stranger triggers lands on the
owner's phone, not the stranger's. Values are settings. Per client IP: request, verify and logout policies.

### 3.4 `POST /auth/otp/verify`
1. 404 when off; per-IP limit; the number normalised (422 `PHONE_INVALID`); the `Idempotency-Key` must be a
   **UUIDv4** (422 otherwise; BACKLOG §4 "to consider": decided yes, see §5).
2. One transaction, the number's row locked `FOR UPDATE NOWAIT`: a repeat while the first is running (or a parallel
   guess) answers 503 `INTERNAL` `Retry-After: 1` at once (the contract's in-flight rule). No row or no live code →
   400 `CODE_EXPIRED`. Locked → 429 `OTP_LOCKED`.
3. **Replay** (inside `replay_until`, 2 min): key + number matches and the code matches → SIGNED_IN: the first
   family live and the account ACTIVE → revoke it (`REPLAYED`), mint a new session; PROFILE_REQUIRED: the first
   token unused and not voided → void it, issue a new one. Otherwise 400 `CODE_EXPIRED`. Key matches, code
   doesn't → 422 `VALIDATION` **and it counts as a wrong try** (BACKLOG §4: the replay is no way around the lock).
4. A wrong code: `wrong_tries + 1`; the 3rd in a row → `locked_until = now + 10 min`, the code voided, 429
   `OTP_LOCKED`; else 400 `INVALID_CODE` `triesLeft`. The count is committed before the error is raised (as the
   refresh's reuse revocation is). Tries carry across new codes and reset only on a right code.
5. A right code: used; tries reset. The account with that number (`users.msisdn`): not ACTIVE → 403 `FORBIDDEN`,
   no session, no token. ACTIVE → session + refresh token, SIGNED_IN. None → a sign-up token (32 random bytes,
   15 min, hashed, bound to the number), PROFILE_REQUIRED. The replay state is stored on the row.
6. Lock order: `otp_numbers` → `users` → `auth_sessions` → `refresh_tokens` (written into the auth README). A
   refresh of the old family takes session → token, so the replay's revoke waits for it, never the reverse.

**Residual (BACKLOG §4, O10 stands):** `INVALID_CODE` vs `CODE_EXPIRED` tells a caller whether a live code exists
for a number, i.e. that someone asked for one in the last 5 minutes. It doesn't say whether the number has an
account, and it costs a counted try (`INVALID_CODE`) to learn.

### 3.5 Sessions, logout, the sweep
- `REFRESH_TOKEN_TTL_S` default 7 d → 30 d (sliding), `SESSION_MAX_AGE_S` 30 d → 90 d (O34). The code doesn't
  change; the gateway's `live_sessions` already reads the second.
- `POST /auth/logout {refreshToken}`: per-IP limit; an unused token → its session revoked `LOGOUT`; a used one →
  the family revoked as reuse would (`REUSE_DETECTED`, audited); unknown or revoked → 204. Session, then token.
- The worker's `purge_auth_secrets` (every minute): clears replay state past `replay_until`, deletes
  `otp_numbers` rows with nothing live (no live code, lock or replay), `otp_sends` older than 24 h, and
  `signup_tokens` past their expiry and replay window (ADR-018 D5: "deleted when it expires").

### 3.6 ADR-018 Decision 1's guards (BACKLOG §4, a test proves each)
- **The mock sign-in** (`POST /auth/telebirr` with `TELEBIRR_MODE=mock`, where any `test-<msisdn>` gets in) is
  served only where `DROP_ENV` is `dev` or `test`: staging answers 404 (production refuses mock mode already).
  `OTP_LOGIN_ENABLED` doesn't change that. *(The owner's word, §6a.)*
- **A telebirr login never reaches or changes a phone account:** it matches on `telebirr_open_id` only (never on
  `msisdn`); a new telebirr account, or a telebirr account's changed number, that would take a number another
  account holds → 403 `FORBIDDEN`, nothing written (`users.repo.update_kyc` no longer overwrites a number blindly).
  The contract's `/auth/telebirr` 403 text says so.
- **The other direction** (lead, conflict 6): a right code for a number held by an account made by telebirr signs
  in to it: the account is the number (ADR-018 D1). *(The owner's word, §6a.)*

### 3.7 Logs and redaction
Verify's `code`, the phone, every token and the `Idempotency-Key` on these routes are `repr=False` fields and never
passed to a logger; the problem `detail` never holds them; the routes' own log lines carry outcome codes and ids
only. The redaction stays in the auth module (route-specific, as the BACKLOG row asks): `app/shared/logging.py`
and `redaction.py` are not touched (a change there would make the engine and gateway perf tests run).

## 4. Files
- Contract (first): `contracts/openapi.yaml` 0.13.2 → **0.13.3** (patch): marks off `/auth/otp/request`,
  `/auth/otp/verify`, `/auth/logout`, `OtpVerifyResult`, `Problem.triesLeft`, `Problem.lockedUntil`, the ErrorCode
  values CHANNEL_UNAVAILABLE, OTP_LOCKED, INVALID_CODE, CODE_EXPIRED and the reason PHONE_INVALID; the session
  `x-pending` (30/90 and the verify replay; sign-up's replay stays B16c's); the UUIDv4 rule on verify; the
  `/auth/telebirr` 403 line; the caps' wording (per number and network). `contracts/CHANGELOG.md`. No WS change.
- `migrations/versions/0014_phone_login.py`.
- `app/core/otp.py` (new, pure): code format, SMS text per locale with the WebOTP line, caps and lock arithmetic.
- `app/modules/auth/`: `otp.py` (service), `otp_repo.py`, `hashing.py`, routes in `router.py`, `schemas.py`,
  `interface.py` (the sweep), README.
- `app/modules/users/`: `find_by_msisdn`, the telebirr guard in `upsert_from_telebirr`, `update_kyc`; README line.
- `app/shared/config.py`: `otp_login_enabled`, `auth_hash_secret`, the caps and per-IP settings, the 30/90
  defaults, `mock_login_served`. `app/shared/ports.py`: `get_sms`.
- `app/entrypoints/api.py`: `AppResources.sms` (built with `build_sms`, closed at shutdown). **A perf path** (§7).
- `app/entrypoints/worker.py`: the `purge_auth_secrets` cron.
- `app/modules/client_config/service.py`: unchanged (`otpLogin` stays false until B16c).
- Tests (§2), `tests/_api.py` (an in-memory `SmsPort` that keeps the last messages; `otp_login` helper).
- Docs: ADR-018 (as built: the tables, the caps, the guards, the SMS route), TDD §2.1, auth README, users README
  line, CLAUDE.md rule 5 (after the owner's word and B13d's agreement).
- Dependencies: none.

## 5. BACKLOG rows taken
- §4 B16: redact `code` (§3.7, PII test); caps can't keep the owner out (§3.3); replay state with the code or token,
  hashed, deleted at expiry (§3.1, §3.5; sign-up's half in B16c); INVALID_CODE vs CODE_EXPIRED residual (§3.4);
  no account without the SMS proof (§3.6); replayed verify counts toward the lock (§3.4); **UUIDv4-only keys:
  decided yes** for verify (B16c does sign-up): the contract already says "v4 from the client", the key is half a
  credential here, and nothing served sends another (a patch); the plain code never takes the notification
  pipeline (§3.3, PII test).
- §4 B16b: how a failed code SMS is retried: settled in §3.3.
- Left: B16 D1 and D4 (after the demo), the real age check (before real money), B12b's rate-limit row, rule 11's
  copy (unless the owner approves it with rule 5).

## 6. Decisions for the owner
a. **ADR-018's interim readings** (BACKLOG §3): (1) until old D1, a telebirr login never reaches or changes a
   phone account (403), and the mock sign-in is served only in `dev` and `test`; (2) a code for a number held by a
   telebirr-made account signs in to it; (3) the future real age check covers the accounts that only ticked 18+
   (ADR-018 D8 already says so); (4) a recycled number's two effects are accepted until phase 2: the previous
   holder's balance and personal data reach the new holder, and a suspended or closed number's new holder can't
   get in (support's revoke and the account status answer a report).
b. **CLAUDE.md rule 5**, proposed: "…(exceptions: R9 …; B10 …; **B16: a replayed OTP verify or sign-up mints a new
   session (revoking the first) or a new sign-up token, never the stored one; its replay state is kept hashed with
   the code or token, not in the key tables**)."
c. **The split** (§1).
d. **Perf** (§7).
e. For B16c: O13's blocked-words list (without it `NOT_ALLOWED` covers runs of 6+ digits only).

## 7. Gates
- `make gate` after B13d has merged and `main` is merged into `task/B16` (parallel rule 4). The migration's slow-test
  fan-out (B13d's new rule: the touched tables' modules; `users` is imported widely) is printed by `make gate
  DRY=1` then; if it is over ~15 min, the owner is asked first.
- **`make perf AB=main`:** `app/entrypoints/api.py` changes (the SMS port), a perf path, which reaches all 18 perf
  tests (~15–20 min on AC power). The owner's call: run it at the gate, or leave it owed as B18a's was. B13b's
  concurrency MAJOR 3 (widen the perf paths to `users`) changes nothing for B16: `api.py` already selects every
  perf test.
- Reviewers, before or after the gate, never alongside: security-privacy, concurrency-clock, contract-keeper.
  ledger-money: no money moves.
- Golden CSVs: unchanged.

## 8. Doc conflicts (listed, not resolved silently)
1. PRD §1.1, §5.1 ("Zero sign-up… No OTP"), §7.1, §7.2 and TDD §2.1 ("Login (no OTP, no password)"), §8.3, §11
   against ADR-018: ADR-018 governs; B16 rewrites TDD §2.1, B16c the rest.
2. The auth README (7-day slide, 30-day end) against spec 7 and O34 (30/90): O34 wins, README rewritten.
3. Spec criterion 4 "no `make perf`" against CLAUDE.md's perf rule: wiring `SmsPort` changes `api.py` (§7).
4. Spec criterion 4 "`make verify` green" against CLAUDE.md (B13b): `make gate`; verify at the owner's word.
5. B16b's spec and the joint plan's B16b row ("retries through the notifications worker") against ADR-018 D3 and
   0.13.0 (the code never in a job or the outbox): §3.3 settles it; B16b rewords its line.
6. ADR-018 D1 covers telebirr → phone account only; the reverse (§3.6, the owner's §6a.2).
7. The spec's "at most 5 codes per number an hour and 10 a day" against the contract's "a stranger can't keep the
   number's owner out for long": §3.3 counts the spec's numbers per number and network, with a per-number ceiling.

## 9. Risks
- Parallel guesses: the `FOR UPDATE NOWAIT` row lock serialises them (concurrency test).
- A replay racing a refresh of the old family: lock order (§3.4.6).
- `display_name` NULL reaches claims as the string "None" (`users/service.py` `ClaimIdentity`): no phone account
  exists until B16c's sign-up; B16c fixes it.
- The SMS send in the request adds the provider's latency to the 202 (the sink is local; B16b's provider ~1 s).
- Gate cost: `users` and `api.py` fan out widely.
