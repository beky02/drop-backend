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
  instead of a 429. Keys are `rl:<policy>:<keyed blake2b(subject)>`: no IP or id can be read back from Redis.
- **Redis down or slower than `REDIS_OP_TIMEOUT_MS` (100 ms)** → this process's in-memory windows, same limits,
  for 1 s, then Redis again. One warning per outage, without keys. Never unlimited, never a 500.
- **Limits** (settings, defaults): bids 1 per 700 ms per user per drop and 10 per second per user across drops
  (B09l: a busy wallet's retry of a bid counts there too, since each try takes the drop: ADR-015);
  login 600/min per client IP; refresh 10/min per session, and 600/min per client IP for **unknown** tokens
  only; `/me/*` writes 30/min per user; join + leave 20/min per user. Login also has a per-process cap of 64
  telebirr exchanges in flight (`TELEBIRR_MAX_IN_FLIGHT`): over it → 503 `INTERNAL` + `Retry-After: 1` before
  the call is made.
- **Refresh**: the token is looked up without a lock before any limit, so a 429 never uses it; the contract
  (0.4.0) lets the client retry once with the same token. Its state picks the limit (security review M1/M3):
  an unknown token → per IP (guessing); an unused token of a live session → per session; a used token or a
  revoked session → **no limit**, so reuse detection always fires (a thief can't keep the session bucket full
  to turn the victim's reuse into a 429), and one client behind a shared address can't lock its neighbours
  out of refreshing.
- **Subjects**: IPv6 clients are keyed by their /64 (one subscriber's prefix), IPv4-mapped addresses by the
  IPv4 address. The key hash is keyed with `RATE_LIMIT_KEY_SECRET` (required, 32+ characters, in staging and
  production), so a Redis key can't be matched to an IP by enumerating addresses.
- **Client IP**: uvicorn's `ProxyHeadersMiddleware` inside the app, with `TRUSTED_PROXY_IPS` (IPs/CIDRs of the
  load balancer). `X-Forwarded-For` is read only when the peer is trusted, and the right-most untrusted hop
  counts, so a client can't choose its key by prepending addresses. uvicorn runs with `--no-proxy-headers`
  (Dockerfile, `tools/dev.sh`) so the header is read in exactly one place, and with `--no-access-log` in the
  image (uvicorn's access line would now carry the real client IP). Staging and production must set
  `TRUSTED_PROXY_IPS` explicitly; each entry must be an IP or CIDR no wider than /8 (IPv4) or /32 (IPv6), and
  `*` is refused: with the default, everyone behind the load balancer would share one login bucket, and a
  network like `0.0.0.0/0` would trust every hop.
- **B09 (ADR-015):** top-ups 10/min and returns 5/min per user. New top-up orders also have limits counted in
  Postgres (5 per 15 min, 20 per Addis day), so their `Retry-After` can be hours. Webhook bodies that count as
  unverified: 30/min per address, 60/min per IPv6 /48, 120/min for everyone together, checked in that order.
  A verified notify is never limited.
- **Fallback memory**: bounded at 100k windows; when full a new subject drops the oldest window (O(1)), and
  expired windows are swept at most once a second.

## Consequences
- Fixed windows allow up to 2× a limit across a window edge; the bid interval is exact (its window starts at
  the bid).
- During a Redis outage each API process limits on its own: N processes allow up to N× a limit.
- The numbers are a starting point. B12 tunes them under load and checks the ingress (body-size limit,
  `TRUSTED_PROXY_IPS` = the load balancer) as launch blockers.
- **Deferred to B12** (security review M3/M4, L5; concurrency review L7), to tune under load:
  - login counts every attempt per IP; counting failed exchanges per IP (tighter) under a high overall ceiling
    would stop one NAT neighbour from locking out the rest;
  - the in-flight cap is per process: a few addresses holding slow exchanges can fill it (a per-IP share of
    the slots would bound that);
  - users who haven't joined still take the drop lock to be told NOT_REGISTERED (bounded by the per-drop
    limit); an unlocked pre-read of the registration on a LIVE drop could answer them;
  - when the Redis circuit closes again, concurrent requests may each probe Redis (no single half-open
    probe), and a subject can get up to one more window when the store switches, per process: Redis and the
    memory keep their own windows (B09l security review L2; users can't trigger a switch).
- Rejected: per-IP limits alone (carrier NAT would block legitimate bursts), a sliding log in Redis (more
  memory and round trips for no product need), trusting `X-Forwarded-For` from anyone.
