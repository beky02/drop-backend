# infra

Deployment (compose/k8s/ansible), nginx/TLS, observability (dashboards, alert rules, OTel collector).
In-country hosting (Proc. 1321/2024). Filled in **B12**.

## Admin ingress (B05, ADR-010)

The admin console and the mini-app share the API process. They don't share an ingress.

| Ingress | Serves | Rules |
|---|---|---|
| Public LB (mini-app) | an **allowlist** of public prefixes (`/v1/auth`, `/v1/me`, `/v1/drops`, `/v1/wallet`, …), deny by default | Match on the **normalised** path. Refuse encoded `/` and `.` (`%2F`, `%2E`) and `//`. `/v1/admin` is never on the list. A denylist of `/v1/admin/*` on the raw path is not enough: `/v1/%61dmin/drops` decodes to an admin path (security review M1). |
| Admin ingress | `/v1/admin/*` only | VPN or an IP allowlist (TDD §8.2), then the **admin identity proxy**. |

The admin identity proxy:
- signs admins in with **TOTP 2FA** (an identity-aware proxy or IdP; the API never sees passwords or TOTP codes);
- issues a short **ES256 JWT** for the API: `aud=drop-admin`, `iss=$ADMIN_JWT_ISSUER`, `sub`=admin id (UUID),
  `role` ∈ ADMIN/OPS/FINANCE/SUPPORT/COMPLIANCE, lifetime ≤ 1 h;
- signs with its own key. The API gets only the public half (`ADMIN_JWT_PUBLIC_KEY_PATH`, from the secrets
  manager). It must never be the user-token key; staging and production refuse that at startup.

Key rotation: publish the new public key, switch the proxy, wait out the old tokens (≤ 1 h), then remove the
old key. Today the API accepts one admin key, so the switch is a deploy of the new public key at the same time
as the proxy switch. Accepting a list of keys is a follow-up.

If the proxy is down, admins can't get tokens and every `/v1/admin/*` call is 401. The mini-app is unaffected.

Defence in depth in the API (B05):
- `AdminPathGuard` answers 404 to any admin path that arrives percent-encoded, so the decoded path and the raw
  path the ingress matched are always the same string.
- Admin tokens must have `typ: at+jwt` (`ADMIN_JWT_TYP`). Configure the proxy to issue RFC 9068 access tokens:
  an ID token (`typ: JWT`) for the console is refused even with the right audience and key.
- Staging and production cap `ADMIN_TOKEN_MAX_TTL_S` at 3600.
- Not yet: the client IP in admin audit rows. It needs the trusted-proxy settings from B12 to be trustworthy.

A separate listener or app for the admin router (or mTLS from the admin ingress) would remove the shared-port
risk entirely; that's a B12 decision.

## Client IP and rate limits (B06, ADR-011)

- The API reads `X-Forwarded-For` itself (uvicorn's `ProxyHeadersMiddleware` inside the app), only from peers in
  `TRUSTED_PROXY_IPS`, and uses the right-most address that isn't a trusted proxy. Set it to the load balancer's
  address(es) in staging and production (the app refuses to start without it there, and refuses `*`).
- uvicorn runs with `--no-proxy-headers` (Dockerfile, `tools/dev.sh`), so the header is read in one place only.
- Rate limits live in Redis (`REDIS_URL`) with a per-process fallback when Redis is unreachable; the values are
  `RATE_LIMIT_*` settings (`app/shared/config.py`). A Redis outage is logged once per process
  (`ratelimit.redis_unavailable`).

## Drop engine (B07, ADR-012)

- Run **one active engine and one standby** (`python -m app.entrypoints.engine`, `DATABASE_URL` = the app role).
  They elect a leader with the session-level advisory lock `pg_try_advisory_lock(42)`; the standby retries every
  `ENGINE_STANDBY_POLL_S` (1 s) and takes over when the leader's session ends (a crash, a kill, a lost
  connection). The engine refuses a database whose `deployment.env` isn't its `DROP_ENV`.
- **Connect it directly to Postgres, or through a session-mode pool.** A transaction-mode pooler (pgbouncer
  `pool_mode = transaction`) would hand the lock's server session to other clients: two leaders, or a lock that
  never goes. Each engine holds `ENGINE_MAX_CONCURRENCY + 2` (+ 2 overflow) connections plus one for the lock.
- Closes, starts and funding gates need Postgres only. The outbox relay needs Redis (`REDIS_URL`); while Redis is
  down events wait in the outbox (one `relay_redis_unavailable` warning) and closes stay on time.
- The engine logs `engine_leader_acquired` / `engine_leader_lock_lost` / `engine_leader_released` with its
  `engine_id`; every transition it writes is audited with that id (`audit_log.data.engineId`), so a failover is
  visible in both. Alert on `engine_action_busy` (lock timeouts) and on close drift (`drop.closed` audit
  `driftMs`; TDD §10.2: alert above 1 s). B12 adds the dashboards and the failover runbook.
