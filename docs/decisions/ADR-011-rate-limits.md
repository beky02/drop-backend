# ADR-011 — Rate limits and the trusted proxy

Nov 21, 2026 · B06 (plan D10–D13) · Status: accepted

## Context
B04 decision 2 made rate limits on `/auth/*` and `/me/*` writes a launch blocker, B05's security review (M2)
added join/leave, and TDD §5.2 asks for one bid per user per drop per 700 ms. The limits must hold when Redis
is down, must never answer 500, and must key per-IP limits on the real client address behind the load
balancer, which carrier NAT shares between many users.

## Decision
- **One limiter** (`app/shared/ratelimit.py`) for every route, called after authentication and before any
  transaction: 429 `RATE_LIMITED` + `Retry-After` (whole seconds, ≥ 1) means nothing was changed or stored.
- **Fixed windows on Redis** (one Lua script: `INCR`, expiry on the first hit). The bid interval stores the
  request's Idempotency-Key, so a retry with the same key inside the 700 ms passes and gets its stored answer
  instead of a 429. Keys are `rl:<policy>:<blake2b(subject)>`: no raw IP or id in Redis.
- **Redis down or slower than `REDIS_OP_TIMEOUT_MS` (100 ms)** → this process's in-memory windows, same limits,
  for 1 s, then Redis again. One warning per outage, without keys. Never unlimited, never a 500.
- **Limits** (settings, defaults): bids 1 per 700 ms per user per drop and 10 per second per user across drops;
  login 600/min per client IP; refresh 600/min per IP and 10/min per session; `/me/*` writes 30/min per user;
  join + leave 20/min per user. Login also has a per-process cap of 64 telebirr exchanges in flight
  (`TELEBIRR_MAX_IN_FLIGHT`): over it → 503 `INTERNAL` + `Retry-After: 1` before the call is made.
- **Refresh**: the session is looked up without a lock before its limit, so a 429 (or 503) never uses the
  refresh token; the contract (0.4.0) lets the client retry once with the same token.
- **Client IP**: uvicorn's `ProxyHeadersMiddleware` inside the app, with `TRUSTED_PROXY_IPS` (IPs/CIDRs of the
  load balancer). `X-Forwarded-For` is read only when the peer is trusted, and the right-most untrusted hop
  counts, so a client can't choose its key by prepending addresses. uvicorn runs with `--no-proxy-headers`
  (Dockerfile, `tools/dev.sh`) so the header is read in exactly one place. Staging and production must set
  `TRUSTED_PROXY_IPS` explicitly, and `*` is refused: with the default, everyone behind the load balancer
  would share one login bucket.

## Consequences
- Fixed windows allow up to 2× a limit across a window edge; the bid interval is exact (its window starts at
  the bid).
- During a Redis outage each API process limits on its own: N processes allow up to N× a limit.
- The numbers are a starting point. B12 tunes them under load and checks the ingress (body-size limit,
  `TRUSTED_PROXY_IPS` = the load balancer) as launch blockers.
- Rejected: per-IP limits alone (carrier NAT would block legitimate bursts), a sliding log in Redis (more
  memory and round trips for no product need), trusting `X-Forwarded-For` from anyone.
