# ADR-017 — The ingress, the API's two surfaces, and what a 503 means

Nov 25, 2026 · B12 (plan D5, D6) · Status: accepted

## Context
B04 (decisions 1–2) and B05 (ADR-010) left launch blockers that only an ingress can close: the public load
balancer must serve an allowlist matched on the normalised path and refuse encoded separators, admin paths must
be reachable only through an admin ingress, request bodies need a limit at the edge, and `X-Forwarded-For` must
come from the load balancer only (ADR-011). B05 also left a decision: one API process for the public and the
admin routes, or a separate listener or mTLS for the admin app. B12's chaos runs added a third question: a
database failover answered every in-flight request with 500.

## Decision
1. **A reference ingress in the repo** (`infra/deploy/nginx/`): a public server and an admin server, rendered by
   the official nginx image from templates. Its rules are checked by `tests/ingress/test_ingress.py` through a
   real nginx in front of real API processes. Whatever load balancer production ends up with must pass the same
   checks (`infra/deploy/nginx/README.md` lists them).
   - Public: deny by default, an allowlist of public prefixes on the normalised path, 400 for an encoded `/`,
     `.`, `\` or NUL or for `//` in the path; bodies up to 16 KiB (8 KiB on the webhook); `X-Forwarded-For` set
     to the peer's address (a client's own `X-Forwarded-For`, `Forwarded` and `X-Real-IP` dropped); the
     WebSocket upgrade on `/v1/live` with a 60 s read timeout and a per-address cap on sockets; a per-address
     limit on public bid-log reads; the telebirr webhook closed until telebirr's addresses are known.
   - Admin: a listener of its own, from allowlisted networks only (`deny all` until ops lists them), serving
     `/v1/admin/*` only.
2. **Two surfaces of one API image** (D6 = A): `API_SURFACE` = `public` (every `/v1/admin/*` path, in any
   spelling, is 404), `admin` (everything but `/v1/admin/*` and `/healthz` is 404), or `all` (dev and tests).
   Staging and production refuse `all` at startup. The public load balancer reaches the public processes only,
   the admin ingress the admin ones only, so a misrouted public LB still reaches no admin route. B05's
   `RawPathGuard` stays: the admin surface still answers only to the plain spelling.
3. **A 503 means nothing was changed, also for the database** (D5 = A, contract 0.12.2): a refused, lost or
   timed-out connection, a full pool, a server shutting down or starting up, too many connections, or a standby
   that refuses writes answer 503 `INTERNAL` + `Retry-After: 1`, as a lock timeout already did. Two cases stay
   500, because the promise wouldn't hold: a connection lost during the COMMIT itself (`tx()` raises
   `CommitOutcomeUnknownError`: it may have committed), and any database error after a transaction of the same
   request has committed (`db.committed_here()`, reset per request). The API waits at most `DB_POOL_TIMEOUT_S`
   (2 s) for a pool connection, so a saturated process sheds load instead of holding requests for 30 s.

## Consequences
- The launch blockers of B04/B05 that need an ingress are closed for an nginx ingress; another LB needs the
  checks run against it.
- An admin deployment is two process groups (public, admin) from one image. Sizing the admin one is small.
- During a failover clients see 503s and retry with the same Idempotency-Key (C3: 17 of 1,982 bids answered
  503, none 500). A refresh whose commit was lost answers 500 and its user logs in again.
- `tx()` re-raises the body's own error when its rollback fails only because the connection is gone: a
  rejection stays a rejection (found by B12's tests: the rollback's `InterfaceError` used to replace it).

## Rejected
- **One process for both surfaces** (D6 = B): the ingress rules and `RawPathGuard` would be the only protection.
- **mTLS from the admin ingress** (D6 = C): certificates to issue and rotate, and uvicorn passes the client
  certificate on poorly; the same effect as two surfaces, with more operations.
- **Leaving 500 for an unreachable database** (D5 = B): the mini-app shows an error instead of retrying, and the
  signup burst could fail on a pool wait.
