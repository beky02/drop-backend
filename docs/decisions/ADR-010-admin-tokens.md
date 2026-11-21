# Admin tokens are issued by the admin identity proxy and only verified by the API

**Status:** accepted · 21 Nov 2026 · B05 plan D13

## Decision
- The admin console reaches `/v1/admin/*` only through the **admin ingress**: VPN or an IP allowlist, then
  the admin identity proxy, which signs admins in with TOTP 2FA (TDD §8.2) and issues a short **ES256 JWT**.
- The API never issues admin tokens. It verifies them with the proxy's public key
  (`ADMIN_JWT_PUBLIC_KEY_PATH`). That key is never the user-token key: staging and production refuse the same
  path, and the API refuses to start if the two keys are the same.
- Claims: `iss` = `ADMIN_JWT_ISSUER` (`drop-admin-idp`), `aud` = `ADMIN_JWT_AUDIENCE` (`drop-admin`, strict,
  never the mini-app audience), `sub` = the admin's id (a UUID), `role` ∈ ADMIN, OPS, FINANCE, SUPPORT,
  COMPLIANCE (PRD §8), plus `iat`, `exp`, `jti`. Header `typ` = `ADMIN_JWT_TYP` (`at+jwt`, RFC 9068), so an
  ID token the proxy issues to the console never passes. At most `ADMIN_TOKEN_MAX_TTL_S` (1 h) between `iat` and `exp`,
  and no `iat` in the future. The algorithm is pinned to ES256; `kid` is not pinned (one key; rotation = a list
  later).
- Each admin route declares the roles it allows (`require_admin_roles`); anything else is 403 `FORBIDDEN`.
  `tests/meta/test_write_routes_gated.py` fails for an admin route without a role check, and for an admin
  dependency outside `/v1/admin/*`.
- No `admins` table yet: `sub` is the actor id in `audit_log` and the owner of admin Idempotency-Keys
  (`admin_idempotency_keys`).
- Dev and test mint tokens with `tools/admin_token.py` / `make admin-token ROLE=…`, signed with a dev key from
  `make keys`. The tool refuses outside dev/test and any key outside `tools/keys/`.

## Why
- The spec asks for a separate JWT audience and a role claim, with 2FA and the IP allowlist enforced at the
  proxy. If the API issued admin tokens it would need its own admin login, TOTP and session store: a second
  identity system inside the public API process.
- A separate key means whoever holds the API's user-token signing key still can't mint an admin token.
- The separate audience means a stolen user token never opens an admin route, and an admin token never works
  as a user token.

## Consequences
- Before staging, ops must run the proxy and give the API its public key. See `infra/README.md` "Admin
  ingress".
- The public load balancer serves an allowlist of public prefixes on the normalised path; only the admin
  ingress routes `/v1/admin/*`. The API refuses percent-encoded admin paths (404) and checks the token anyway, so
  a routing mistake fails closed (401).
- An admin who is removed keeps a valid token until it expires (≤ 1 h). A deny list or an `admins` table with
  a status is a follow-up if that's too long.
- B07's two-person rules (pause/resume/cancel, `ADMIN_ADJUSTMENT`) identify admins by `sub`.
