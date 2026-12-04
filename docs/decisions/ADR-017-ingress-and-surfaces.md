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
     `.`, `\` or NUL, for `//`, for a `.` or `..` segment, or for a `#` in the path (nginx matches the
     normalised path but forwards the path as sent: only a path normalising wouldn't change may pass); bodies up
     to 16 KiB
     (8 KiB on the webhook); `X-Forwarded-For` set to the peer's address (a client's own `X-Forwarded-For`,
     `Forwarded` and `X-Real-IP` dropped) and `X-Request-ID` to the edge's own; the WebSocket upgrade on
     `/v1/live` with a 60 s read timeout and a per-address cap on sockets; a per-address limit on public
     bid-log reads; the telebirr webhook closed until telebirr's addresses are known.
   - Admin: a listener of its own, from allowlisted networks only (`deny all` until ops lists them), serving
     `/v1/admin/*` only.
   - Both: the ingress's own answers are problem+json with `Cache-Control: no-store` (a 429 with
     `Retry-After`), as the contract says; its own `nginx.conf` replaces the image's (no port-80 server, room
     for the sockets); only `DROP_*` variables are rendered; keep-alive to the API shorter than uvicorn's.
2. **Two surfaces of one API image** (D6 = A): `API_SURFACE` = `public` (every `/v1/admin/*` path, in any
   spelling, is 404), `admin` (everything but `/v1/admin/*` and `/healthz` is 404), or `all` (dev and tests).
   Staging and production refuse `all` at startup. The public load balancer reaches the public processes only,
   the admin ingress the admin ones only, so a misrouted public LB still reaches no admin route. B05's
   `RawPathGuard` stays: the admin surface still answers only to the plain spelling.
3. **A 503 means nothing was changed, also for the database** (D5 = A, contract 0.12.2): a refused, lost or
   timed-out connection, a full pool, a server shutting down or starting up, too many connections, or a standby
   that refuses writes answer 503 `INTERNAL` + `Retry-After: 1`, as a lock timeout already did. The engine's
   connect itself marks what couldn't reach the database (`DatabaseUnreachableError`, within
   `DB_CONNECT_TIMEOUT_S`, 2 s on the API), so a network error of anything else stays a 500. Two cases are
   500, because the promise wouldn't hold: a connection lost during the COMMIT itself (`tx()` raises
   `CommitOutcomeUnknownError`: it may have committed), and **any 503** (a lock timeout, an unreachable
   database, a cap) after a transaction of the same request has committed (`db.committed_here()`, one holder
   per request that child tasks report to). The exception is a route whose contract documents a 503 after a
   commit, and says so in code (`db.allow_busy_after_commit()`): `POST /wallet/topups` (the order may be
   recorded) and the payment webhook (the message may have been stored and applied). The API waits at most
   `DB_POOL_TIMEOUT_S` (2 s) for a pool connection, so a saturated process sheds load instead of holding
   requests for 30 s.

## Consequences
- The launch blockers of B04/B05 that need an ingress are closed for an nginx ingress; another LB needs the
  checks run against it.
- An admin deployment is two process groups (public, admin) from one image. Sizing the admin one is small.
- During a failover clients see 503s and retry with the same Idempotency-Key (C3's numbers are in the B12
  report). A request whose COMMIT was in flight answers 500; its same-key retry gets the stored answer if it
  committed. A refresh whose commit was lost answers 500 and its user logs in again.
- `tx()` re-raises the body's own error when its rollback fails only because the connection is gone: a
  rejection stays a rejection (found by B12's tests: the rollback's `InterfaceError` used to replace it).

## Rejected
- **One process for both surfaces** (D6 = B): the ingress rules and `RawPathGuard` would be the only protection.
- **mTLS from the admin ingress** (D6 = C): certificates to issue and rotate, and uvicorn passes the client
  certificate on poorly; the same effect as two surfaces, with more operations.
- **Leaving 500 for an unreachable database** (D5 = B): the mini-app shows an error instead of retrying, and the
  signup burst could fail on a pool wait.

## Amendment — staging's admin surface on a public URL (B28a, 4 Dec 2026)
The owner's decision in /pm's session, for **staging only**, after being told the cost: the admin API must be
reachable at a normal https URL, not only through an SSH tunnel to the Render worker's loopback (B28 plan D2).
- **Staging on Render** runs the admin surface as a web service of its own (`drop-staging-admin`,
  `API_SURFACE=admin`), next to the public API (`API_SURFACE=public`). Decision 2 still holds there: one surface
  per process, `all` refused, every public path 404 on the admin surface and every admin path 404 on the public
  one, `RawPathGuard` on both. The launcher pins each command's surface (`tools/render_launch.py`, `SURFACES`).
- **What staging lacks:** decision 1's admin ingress (allowlisted networks, `deny all`) and ADR-010's TOTP identity
  proxy. On staging the admin token is the only check: ES256, signed on the owner's laptop with a staging-only key,
  at most 1 hour. A leaked token works from anywhere until it expires. Staging holds team phone numbers and demo
  money only. An IP allowlist was weighed and not taken (B28a plan D5: forgeable behind Cloudflare, the owner's
  address changes); BACKLOG §4 keeps it as a row.
- **Production is unchanged:** an admin ingress with its allowlist, then the TOTP identity proxy issuing the
  tokens. Nothing in this amendment applies to it.
