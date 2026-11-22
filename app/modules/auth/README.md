# modules/auth

telebirr auth-code login, ES256 access tokens, refresh rotation with reuse detection, and the consent gate.
**Task:** B04 · **Status:** done. Import `app.modules.auth.interface` only.

| Route | What |
|---|---|
| `POST /auth/telebirr {authCode}` | The telebirr exchange runs **outside** the tx. Then one tx: `users.upsert_from_telebirr` (age gate, status), a new `auth_sessions` row (= refresh family), the first refresh token. → `Session` |
| `POST /auth/refresh {refreshToken}` | Locks the session, then the token. Valid → mark used and issue a new one. Already used → **reuse**: revoke the session (`REUSE_DETECTED`), audit, **commit**, then 401. → `Session` |

- **Access token:** ES256 JWT, 15 min. Header `kid` = sha256(SPKI)[:16] and `typ: at+jwt`. Claims `iss aud sub sid iat exp jti`.
  - `verify_access_token` pins `ES256`, the `kid`, the `typ`, the issuer and the audience (strict: a single string), and requires every claim.
  - Admin tokens (B05) use another audience and another key: see below.
  - Expiry uses the app clock (5 s leeway): token lifetimes are not auction logic.
- **Refresh token:** 32 random bytes, base64url, sliding 7 days per token, and the session ends 30 days after login (`SESSION_MAX_AGE_S`). Only its sha256 is stored. Reuse is strict, with no grace window: clients must refresh single-flight (contract note).
- **Reuse:** the revocation commits on its own; the audit row is written in a second transaction, so a busy audit lock can't undo it. `now` is read after the session and token locks (`FOR NO KEY UPDATE`).
- **Dependencies** (`interface`):
  - `CurrentUserDep`: valid token, live session, `ACTIVE` user. Else 401, or 403 `FORBIDDEN`. Costs one small read on its own connection.
  - `ConsentedUserDep`: adds "accepted the current `CONSENT_VERSION`", else 403 `CONSENT_REQUIRED`.
  - Every write route except `POST /me/consent`, `/auth/*` and `POST /live/ticket` (an optional session, `OptionalUserDep`: B08) uses `ConsentedUserDep`. `tests/meta/test_write_routes_gated.py` fails otherwise.
- Keys: `JWT_PRIVATE_KEY_PATH` / `JWT_PUBLIC_KEY_PATH`. In dev: `make keys`. Production refuses `tools/keys/`. The gateway needs no key: sockets present one-time tickets from `POST /live/ticket`, bound to the session (B08).
- Logs carry user/session ids and outcome codes only. Never the auth code, tokens, MSISDN or name (`tests/integration/test_no_pii_in_logs.py`).
- Tables: `auth_sessions`, `refresh_tokens` (migration 0002). Lock order for a refresh: session, then token.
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
- Not here yet: rate limits on `/auth/*` (plan D5, with B06's limiter), logout / "sign out other sessions", accepting a previous JWT key during rotation.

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
