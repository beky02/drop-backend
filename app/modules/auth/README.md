# modules/auth

The phone login (B16: an SMS code), telebirr auth-code login, ES256 access tokens, refresh rotation with reuse
detection, logout, sign-up, support's session revoke, and the consent gate. **Task:** B04, B16, B16c, B16d ·
**Status:** done (the rename: B16e, in `modules/users`).
Import `app.modules.auth.interface` only.

| Route | What |
|---|---|
| `POST /auth/telebirr {authCode}` | The telebirr exchange runs **outside** the tx. Then one tx: `users.upsert_from_telebirr` (age gate, status), a new `auth_sessions` row (= refresh family), the first refresh token. → `Session` |
| `POST /auth/refresh {refreshToken}` | Locks the session, then the token (then, B16g, a used token's retry candidates). Valid → mark used and issue a new one. Already used → the **lost-answer retry** (B16g, below) or **reuse**: revoke the session (`REUSE_DETECTED`), audit, **commit**, then 401. → `Session` |

- **Access token:** ES256 JWT, 15 min. Header `kid` = sha256(SPKI)[:16] and `typ: at+jwt`. Claims `iss aud sub sid iat exp jti`.
  - `verify_access_token` pins `ES256`, the `kid`, the `typ`, the issuer and the audience (strict: a single string), and requires every claim.
  - Admin tokens (B05) use another audience and another key: see below.
  - Expiry uses the app clock (5 s leeway): token lifetimes are not auction logic.
- **Refresh token:** 32 random bytes, base64url, sliding 30 days per token (`REFRESH_TOKEN_TTL_S`), and the session ends 90 days after login (`SESSION_MAX_AGE_S`; B16, O34). Only its sha256 is stored. Reuse is strict but for one lost-answer retry per rotation (B16g, below): clients must still refresh single-flight (contract note).
- **Reuse:** the revocation commits on its own; the audit row is written in a second transaction, so a busy audit lock can't undo it. `now` is read after the session and token locks (`FOR NO KEY UPDATE`; B16g: and a used token's retry candidates).
- **Dependencies** (`interface`):
  - `CurrentUserDep`: valid token, live session, `ACTIVE` user. Else 401, or 403 `FORBIDDEN`. Costs one small read on its own connection.
  - `ConsentedUserDep`: adds "accepted the current `CONSENT_VERSION`", else 403 `CONSENT_REQUIRED`.
  - Every write route except `POST /me/consent`, `/auth/*` and `POST /live/ticket` (a session without consent, `CurrentUserDep`: B08; B21a: no spectator tickets) uses `ConsentedUserDep`. `tests/meta/test_write_routes_gated.py` fails otherwise.
- Keys: `JWT_PRIVATE_KEY_PATH` / `JWT_PUBLIC_KEY_PATH`. In dev: `make keys`. Production refuses `tools/keys/`. The gateway needs no key: sockets present one-time tickets from `POST /live/ticket`, bound to the session (B08).
- Logs carry user/session ids and outcome codes only. Never the auth code, tokens, MSISDN or name (`tests/integration/test_no_pii_in_logs.py`).
- Tables: `auth_sessions`, `refresh_tokens` (migration 0002). Lock order for a refresh: session, then token, then (B16g, a used token) its retry candidates in id order.
- **Admin tokens (B05, ADR-010)** — `admin.py`:
  - Issued by the admin identity proxy, never by the API. `verify_admin_token` pins ES256, `iss`, the strict
    `drop-admin` audience and requires `sub` (UUID), `role`, `iat`, `exp`, `jti`. It refuses a lifetime over
    `ADMIN_TOKEN_MAX_TTL_S` (1 h) or an `iat` in the future.
  - `admin_principal` → `AdminPrincipal(admin_id, role)` or 401. No admin key configured → 401 (fails closed).
  - `require_admin_roles(*roles)` → 403 `FORBIDDEN` for other roles. Every `/v1/admin` route uses it
    (`tests/meta/test_write_routes_gated.py`).
  - Key: `ADMIN_JWT_PUBLIC_KEY_PATH`, never the user-token key (checked at startup). Dev: `make keys`, then
    `make admin-token ROLE=OPS`.
- `OptionalUserDep` (B05): no Authorization header → `None`; a header that doesn't verify → 401. For public
  reads that add per-user fields (`isRegistered`).
- Not here yet: a user's own "sign out other sessions", accepting a previous JWT key during rotation.

**B06 rate limits** (ADR-011): `POST /auth/telebirr` per client IP, then a per-process cap on telebirr exchanges
in flight (`service.login(..., exchange_slot=)`: 503 + `Retry-After` before the call). `POST /auth/refresh` per
the token's state (`service.refresh_token_state`, an unlocked lookup, so a 429 never uses the token): an unknown
token per client IP, an unused token of a live session per session, a used token never (reuse detection must
always fire: security review M1). The client IP comes from `TRUSTED_PROXY_IPS` (uvicorn's `ProxyHeadersMiddleware` in `create_app`).

**B08:** `sessions.live_sessions(conn, pairs, max_age_s=…)`: the session ids among `(session_id, user_id)` pairs
that are not revoked, are within `SESSION_MAX_AGE_S` of their login on the DB clock, and whose user is ACTIVE
(`users.interface.active_user_ids`). One statement per batch, reads only. The live gateway binds each signed-in
socket to its session and checks it at connect and every `GATEWAY_SESSION_RECHECK_S`: a WebSocket outlives its
15-minute access token, and a refresh-token reuse must close it (4401).

**B16, the phone login** (ADR-018 and its "As built"; contract 0.13.3) — `otp.py`, `otp_repo.py`, `hashing.py`:

| Route | What |
|---|---|
| `POST /auth/otp/request {phone, channel, locale}` | 404 unless `Settings.otp_login_served` (on, and outside dev and test only with a real SMS provider, `SMS_MODE=afromessage` since B16b: the sink lists what it got); `voice` → 409; per-IP and per-IPv6-site limits. One tx on the number's `otp_numbers` row (`FOR UPDATE`): locked → 429 `OTP_LOCKED`; a live code inside its resend wait → the same 202, nothing sent; the rolling caps (`core.otp`, `otp_sends`: per number and network, a per-number ceiling a network under its hourly floor passes) → 429; else a new code. `users` is never read. After the commit the SMS goes straight to `SmsPort`; a failure lifts the resend wait and answers 503: surely not sent (B16b: refused, never reached, or the hourly budget spent) → the code is void and uncounted; maybe sent (`SmsUnavailable.maybe_sent`) → it stays live and counted |
| `POST /auth/otp/verify {phone, code}` + a UUIDv4 Idempotency-Key | Per-IP, per-IPv6-site and per-(number, network) limits (6 checks in 10 min, every answer counted). The number's row `FOR UPDATE NOWAIT` (a parallel check → 503 at once). The replay first (2 min: mint and revoke `REPLAYED`, or re-issue the sign-up token and void the first; the key with another code is 422 and a counted try), then the code (wrong → counted, the 3rd locks; right → the account's session, 403 for an account that isn't ACTIVE, or a sign-up token). Counts commit before the error is raised |
| `POST /auth/logout {refreshToken}` | Per-IP limit. Session, then token (then a used token's retry candidates): unused → `LOGOUT`; used → the family ends as reuse would (audited), except inside B16g's retry window (`LOGOUT`); unknown or revoked → 204 |

- **Stored:** HMAC-SHA256 with `AUTH_HASH_SECRET` and a domain per use (`hashing.py`): the number (the row's key),
  the code (bound to the number), the client network, the sign-up token and the two replay hashes. The plain code
  exists only in the request, on its way to `SmsPort`. `signup_tokens.msisdn` is plain (sign-up makes the account
  with it) and deleted at expiry.
- **Lock order:** `otp_numbers` → {the first `auth_sessions` row | `signup_tokens`} → `users` (read, then the new
  session's foreign-key KEY SHARE) → new `auth_sessions` → `refresh_tokens`. A refresh or logout of the old family
  takes session → token, so a replay's revoke waits for it, never the reverse. `now` is read after each lock and
  the replay window re-checked. **B16d:** support's revoke takes `users` `FOR NO KEY UPDATE` (never `FOR UPDATE`)
  before the sessions (below). **B16c:** sign-up never locks `otp_numbers` (below).
- A replay that revokes writes `auth.otp_replay_revoked` to the audit log (its own transaction, after the commit).
- **Sweep** (`interface.purge_expired_logins`, the worker's `purge_auth_secrets` every minute): expired replay
  state, dead codes, rows with nothing live (wrong tries are kept a day), sends older than 24 h, spent tokens.
- `start_session(conn, settings, user_id, now)` mints a session for both logins; `issue(...)` signs its access
  token after the commit.
- **ADR-018 Decision 1:** `POST /auth/telebirr` answers 404 where the mock's sign-in isn't served
  (`Settings.mock_login_served`: dev and test only); `users.upsert_from_telebirr` matches on the open id only and
  refuses (403) a number another account holds.
- Logs: outcome codes and ids only; never the number, the code, a token, the sign-up token or the key
  (`tests/integration/test_no_pii_in_logs.py::test_phone_login_logs_contain_no_pii`).

**B16c, the account** (ADR-018 "As built" for B16c; contract 0.13.4) — `signup.py`, `signup_repo.py`, `deps.py`:

| Route | What |
|---|---|
| `POST /auth/signup {signupToken, handle, locale, smsReminders, isAdult, consentVersion}` + a UUIDv4 Idempotency-Key | The same 404 as `/auth/otp/*`; per client IP. One tx: the token `FOR UPDATE NOWAIT` (a parallel sign-up with it → 503 at once), the replay (15 min: mint and revoke `REPLAYED`; another body → 422), then the handle rule (422 `HANDLE_INVALID` + `reason`) and the consent version (422), the account (`users.create_phone_account`: 409 `HANDLE_TAKEN`, the token stays live; the number holding an account → 400), the session, the token used (its number NULL, the replay state as HMACs), the number's other live tokens voided (`SKIP LOCKED`), B16a's demo money where it is allowed (`Settings.signup_credit_santim`: `wallet.demo_credit`, key `signup:demo-credit`, once per account; none in production, no error), the audit rows `user.consent_accepted` and `user.signed_up` last → 201 `Session`, `consentRequired` false |
| `GET /handles/*` (users router) | `interface.handle_caller`: per client IP, then an `Authorization` header (`current_user`) or a `Signup-Token` header (a live, unused token, an unlocked read: checking doesn't use it up), else 401; then per token or user id (never the token) |

- **Lock order (sign-up):** `signup_tokens` → {the first `auth_sessions` row, a replay} → `users` (the insert;
  a replay reads it, then the new session's foreign-key KEY SHARE, which waits behind a `users FOR UPDATE`) →
  the new `auth_sessions` → `refresh_tokens` → the number's other tokens (`SKIP LOCKED`, never waited for) →
  `audit_log`. Never `otp_numbers`: a verify replay takes `otp_numbers` → `signup_tokens`.
- **The sweep** deletes a used token's row once both its expiry and its replay window (sign-up + 15 min, always
  the later) have passed.
- `hashing.py`: `signup_key` (token, key) and `signup_body` (token, key, body hash), bound to the token since its
  number is dropped at use. `otp.audit_replay(..., action=)` writes both replays' audit rows.
- `settings_policy(settings, name)`: a rate-limit policy from `RATE_LIMIT_<NAME>_*` (`signup_ip`, `handles_ip`,
  `handles`; B16's own), so `app/shared/ratelimit.py` doesn't change.

**B16d, support's session revoke** (ADR-018 "As built" for B16d; contract 0.13.6) — `sessions.py`:
`revoke_user_sessions(conn, user_id)` locks the user's sessions not revoked yet (`FOR NO KEY UPDATE`, id order),
reads `now` after those locks, then sets `revoked_at = now`, `revoke_reason = 'ADMIN'` on every session of the
user not revoked yet (an expired one too: it was dead already) in a statement of its own, and returns how many,
in the caller's transaction. The route is admin's (`POST /admin/users/{userId}/sessions/revoke`, SUPPORT and OPS).
- **Lock order:** the admin's key (advisory) → `users` `FOR NO KEY UPDATE` (`users.interface.lock_account`;
  never `FOR UPDATE`, which would hold the user's bid, join and session inserts, B16 concurrency review M2) →
  the user's `auth_sessions` rows (`FOR NO KEY UPDATE`) → `now` → the UPDATE → `admin_idempotency_keys` →
  `audit_log`. A refresh, logout or replay holding a session row (session → token → B16g's candidates) finishes first, so a token a
  refresh just issued dies with its session and `revoked_at` is never before its rotation. The UPDATE's own
  snapshot also takes a session committed while the lock waited (a replay's new family, a phone sign-in); one
  committed after it (a sign-in that completes while the revoke finishes) is not ended: support revokes again. A
  verify or sign-up replay (`otp_numbers` / `signup_tokens` → its session → `users` KEY SHARE) and a phone
  sign-in never wait on the revoke's `users` lock; a telebirr login's `users FOR NO KEY UPDATE` waits for it (or
  it for the login), and takes no session row first: no cycle.
- **After the commit:** access tokens fail on the next request (`deps.current_user` reads `session_is_live`),
  refresh and logout of those families answer 401 / 204, `/live/ticket` 401, a ticket minted before is refused at
  connect and open sockets close 4401 at the gateway's next `recheck_sessions` (`live_sessions`). A login
  committed after the UPDATE's snapshot keeps its new session (support revokes again).
- Tests: `tests/integration/test_admin_sessions_revoke.py`, `tests/concurrency/test_session_revoke_races.py`
  (a refresh first, the revoke first, the user's bid passing a revoke in flight, a phone sign-in committed while
  the revoke waits),
  `tests/unit/auth/test_session_revoke_sql.py` (the statements pinned).

**B16g, the lost-answer retry** (ADR-018 "As built" for B16g; contract 0.13.37) — `service.py`, `repo.py`,
`app/core/refresh.py`: a used token P whose rotation's successor N is still unused, sent again within
`REFRESH_RETRY_WINDOW_S` (`Settings.refresh_retry_window_s`: 30 s, 0..60; 0 = the strict rule) of the rotation,
replaces N and gets a fresh pair from the same session. Once per rotation.
- **The link:** a rotation stamps P's `used_at` and N's `issued_at` from one `now`. Under the session and P's
  locks, `repo.lock_retry_candidates` locks the session's other tokens that are unused or have `used_at = P.used_at`
  (id order); `core.refresh.retry_successor` takes N only when it is the one candidate, unused, issued at P's
  `used_at`, and `P.used_at <= now < P.used_at + window` (a database clock stepped back behind the rotation is
  reuse: a step never lengthens the window). Anything else is reuse.
- **Replaced:** N's `used_at = issued_at` (`repo.mark_token_replaced`), a durable trace of every replacement. N
  sent later is reuse (the retry's token came later; in the rotation's own millisecond, P, used at that time, is a
  second candidate); P sent again is reuse (N is a second candidate); two rotations in one millisecond are reuse
  too. The candidates' `used_at = P.used_at` arm carries these: `tests/unit/auth/test_refresh_retry_sql.py` pins it.
- **Checks on the retry:** the session's maximum age and the user's status, as any refresh (401, no revocation, N
  left as it is); not P's own expiry. The new token lives `REFRESH_TOKEN_TTL_S`.
- **Logout** with P inside the window (its successor unused, no retry taken) ends the session as `LOGOUT` (log
  outcome `LOGOUT_IN_RETRY_WINDOW`, no audit row: plan Q2); otherwise a used token ends the family as reuse.
- **Audit:** `auth.refresh_retried` (`entity_id` = the session, `data` = `reason`, `replaced`, `issued`: ids only;
  no key with "token" in it, which the audit's PII check refuses), after the commit in its own transaction like
  the reuse row; `auth.retry_audit_failed` if it can't be written; the info line `auth.refresh_retried`, logged
  before the audit write, carries the same ids.
- **Rate limits:** unchanged. A used token is never limited (security M1); the cap bounds it to one pair per
  rotation, and rotations are limited per session.
- Tests: `tests/integration/test_refresh_retry.py`, `tests/concurrency/test_auth_concurrency.py` (the retry racing
  the successor's use; the strict races at window 0), `tests/unit/core/test_refresh_retry.py`,
  `tests/integration/test_logout_api.py`.
