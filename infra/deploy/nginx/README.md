# infra/deploy/nginx — the reference ingress (B12, ADR-017)

Two nginx servers in front of the API processes and the gateways. They close the launch blockers that need an
ingress (B04 decisions 1–2, B05, ADR-010, ADR-011); `tests/ingress/test_ingress.py` checks each rule through a
real nginx (`nginx:1.27-alpine`, pinned by digest in `tests/ingress/conftest.py`).

| File | What |
|---|---|
| `nginx.conf` | replaces the image's own: loads the two DROP servers only (not the image's port-80 `default.conf`), 16,384 connections a worker, no access log but the servers' |
| `templates/drop-public.conf.template` | the public listener: the mini-app's API, `/v1/live` (WebSocket) and telebirr's notify; and (B23e) the share host's server, `/d/<code>` only |
| `templates/drop-admin.conf.template` | the admin listener: `/v1/admin/*` only, from the allowlisted networks only |
| `drop/proxy_api.conf`, `drop/proxy_admin.conf`, `drop/proxy_live.conf` | how each forwards: `X-Forwarded-For` set to the peer, never appended; `X-Request-ID` the edge's own |
| `drop/problems.conf`, `drop/problem.conf` | the answers nginx gives itself (400, 403, 404, 413, 429) as problem+json, `Cache-Control: no-store`; the 429 with `Retry-After` |
| `drop/headers.conf` | headers on every answer, nginx's own included (HSTS in production) |
| `drop/admin_sources.conf` | who may reach the admin listener (`deny all;` until ops lists the VPN / office) |
| `drop/telebirr_sources.conf` | telebirr's notify addresses (`deny all;` until Ethio Telecom names them, Q3b) |
| `drop/tls.conf`, `drop/tls_admin.conf`, `drop/tls_share.conf` | the certificates (the API host's, the admin ingress's, the share host's), TLS 1.2+ and HSTS (empty in the tests) |
| `drop/real_ip.conf` | only if a WAF or CDN sits in front: take the client's address from it |

## Deploying

The official image renders `/etc/nginx/templates/*.template` into `conf.d/` at start. Mount `nginx.conf` over
`/etc/nginx/nginx.conf`, `templates/` at `/etc/nginx/templates/` and `drop/` at `/etc/nginx/drop/`, and set
**`NGINX_ENVSUBST_FILTER=^DROP_`**: then only the `DROP_*` variables are rendered, and a variable that shares
a name with one of nginx's own (`remote_addr`, `request_id`) can't rewrite the config. Then set:

| Variable | Production | Tests |
|---|---|---|
| `DROP_PUBLIC_LISTEN` | `443 ssl` (with `drop/tls.conf`) | `8080` |
| `DROP_ADMIN_LISTEN` | `443 ssl` on the VPN-only address (with `drop/tls_admin.conf`) | `8081` |
| `DROP_API_PUBLIC_SERVERS` | `server 10.0.0.5:8000; server 10.0.0.6:8000;` (processes with `API_SURFACE=public`) | one |
| `DROP_API_ADMIN_SERVERS` | `server 10.0.0.9:8000;` (`API_SURFACE=admin`) | one |
| `DROP_GATEWAY_SERVERS` | `server 10.0.0.7:8001; server 10.0.0.8:8001;` | one |
| `DROP_LIVE_SOCKETS_PER_ADDRESS` | generous, e.g. `200`: carrier NAT puts many users behind one address | `2` |
| `DROP_LOG_READS_RATE` / `DROP_LOG_READS_BURST` | e.g. `10r/s` / `20` | `1r/m` / `2` |
| `DROP_SHARE_HOST` | the share host, the API's `SHARE_HOST` (e.g. `s.drop.et`), its DNS and certificate (`drop/tls_share.conf`). It shares `DROP_PUBLIC_LISTEN` with the API host's server: socket options there (`backlog=`, `reuseport`, `default_server`, …) are allowed once per address, so nginx refuses to start with them; put them on another `listen` line of the API host's server instead | `s.drop.test` |
| `DROP_SHARE_READS_RATE` / `DROP_SHARE_READS_BURST` | generous, e.g. `30r/s` / `60`: crawlers come from few addresses, carrier NAT puts many people behind one | `1r/s` / `20` |

Then on the processes behind it:
- **`TRUSTED_PROXY_IPS`** = the address(es) nginx connects from, and nothing else (ADR-011). The API takes the
  client's address from `X-Forwarded-For` only from those peers.
- **`API_SURFACE`** = `public` on the processes behind `DROP_API_PUBLIC_SERVERS`, `admin` behind
  `DROP_API_ADMIN_SERVERS` (ADR-017; staging and production refuse `all`).

## What any other load balancer must do

If production uses the hosting provider's LB instead, it must pass the same checks. The black-box half of
`tests/ingress/test_ingress.py` (the allowlist, the refusals, the body limits, the admin listener) can be pointed
at it; the rest needs the API's cooperation (`TRUSTED_PROXY_IPS` = that LB).

1. **Deny by default.** Serve only the public prefixes (`/v1/auth/telebirr`, `/v1/auth/refresh`, `/v1/me`,
   `/v1/drops`, `/v1/wallet`, `/v1/awards/`, `/v1/support/cases`, `/v1/public/`, `/v1/live/ticket`, `/v1/live`,
   `/v1/winners`, `/v1/config`, `/v1/webhooks/telebirr/payment`, since B23e the phone login's exact paths
   `/v1/auth/otp/request`, `/v1/auth/otp/verify`, `/v1/auth/signup`, `/v1/auth/logout`, `/v1/handles/check`,
   `/v1/handles/suggest`, since B34a the exact path `/v1/polls/current`, and since B34b the vote's exact path
   `/v1/polls/<a UUID>/votes`), matched on
   the **normalised** path. `/v1/admin` is never one of them, nor `/d/` or
   `/v1/share/` (the share host's).
2. **Refuse** an encoded `/`, `.`, `\` or NUL (`%2F`, `%2E`, `%5C`, `%00`, any case), `//`, a `.` or `..`
   segment, and a `#`, in the path: 400. An LB that matches on the normalised path but forwards the path as
   sent (nginx does) would otherwise let `/v1/admin/../drops` through as `/v1/drops`, a spelling the API routes
   for itself; nginx also ends the path at a `#` when it normalises, while uvicorn drops the fragment. Then the
   API only ever sees the spelling the ingress matched (B05 and B12 security reviews).
3. **Body limits:** 16 KiB public (the largest body is a 2,000-character support case), 8 KiB on the webhook
   (`WEBHOOK_MAX_BODY_BYTES`), 128 KiB admin (`ADMIN_MAX_BODY_BYTES`: a product at every maximum in raw UTF-8,
   B28b). The API applies the public and admin numbers itself too, as a second line.
4. **Set** `X-Forwarded-For` to the client's address; drop the client's own `X-Forwarded-For`, `Forwarded` and
   `X-Real-IP`. Set `X-Request-ID` to the LB's own id and log it, so a client never picks the id on the API's
   log lines and an edge line joins the API's.
5. **WebSockets on `/v1/live`:** the upgrade headers, and an idle timeout above uvicorn's 20 s ping (60 s here).
   A per-address cap on sockets at once (generous).
6. **Public log reads** (`GET /v1/drops/{id}/bids`, `/v1/public/*`, and since B23a `GET /v1/winners`): a
   per-address rate limit. Never on `POST /v1/drops/{id}/bids`, nor on `GET /v1/polls/current` (B34a: read on
   every Home open, like `/v1/drops`; the API keeps a shared copy for 30 s and caps its own reads), nor on the
   vote `POST /v1/polls/{id}/votes` (B34b: authenticated, the API limits it per user with the `/me/*` writes). `/v1/winners` carries a free-text `?q=` that
   people may fill with a phone number: its error log is `emerg` only (an upstream error line quotes the
   request), and the access log has the path without the query.
7. **The webhook path** takes telebirr's addresses only.
8. **The admin ingress** is a listener of its own (VPN or an IP allowlist, TDD §8.2) that serves `/v1/admin/*`
   only, to `API_SURFACE=admin` processes only.
9. **No query strings in its logs** (`?ticket=…` is a secret): the access log here holds the path as sent, cut
   at `?` and `#` (so a refused spelling is logged as it came), and `/v1/live` logs at `emerg` only (its error
   and ALERT lines quote the request). No other server or log format of the image may stay active. B19a: a
   `/v1/drops/by-code/<x>` path whose `<x>` isn't code-shaped (`DR-` or `DR` optional, then 5 letters or digits,
   any case) is logged as `/v1/drops/by-code/-`: people type it, sometimes a phone number.
10. **Its own answers are the contract's:** problem+json (`code` `VALIDATION`, `FORBIDDEN`, `NOT_FOUND`,
    `RATE_LIMITED`), `Cache-Control: no-store`, and a 429 carries `Retry-After` (contract: Rate limits).
11. **Keep-alive to the API shorter than uvicorn's** (5 s): 4 s here. Else the LB can send a request on a
    connection uvicorn is closing, and the client gets a 502 (for a refresh: "log in again").
12. **Room for the sockets:** a proxied WebSocket holds two connections at the LB (16,384 a worker here).
13. **The share host** (B23e, contract 0.13.14 `GET /share/{code}`): a host of its own (`SHARE_HOST`, TLS) that
    serves only `GET`/`HEAD /d/<code>` (`<code>`: `DR-`, `DR` or nothing, then 5 letters or digits, any case),
    forwarded to the API as `/v1/share/<code>` **with the query dropped**, and 404 for anything else; 403 for
    another method; rule 2's refusals; a per-address rate limit of its own (generous). The API answers
    `no-store`: the share host sets **`Cache-Control: public, max-age=60` on its 200 and 302 only** (the API's
    `Vary: User-Agent` kept) and `no-store` on anything else, a 404 above all (a drop published later would
    otherwise stay "not found" in a cache). Its access log has the path only, `/d/-` for a `/d/` path that isn't
    code-shaped and `/-` for any other path, and its `/d/` location logs errors at `emerg` only (an error line
    quotes the query). The same applies to `/v1/handles/check` (a typed `?handle=`). **A cache in front** (a CDN)
    must key on `User-Agent` for `/d/`, as `Vary` says, or not cache it: one that ignores `Vary` on HTML would serve
    the first answer to everyone for 60 s (people the crawler's page, crawlers the redirect; nothing leaks). The
    limit counts people's 302s too (they read no database): keep it generous for carrier NAT.

Health checks: nginx OSS checks upstreams passively only. A production LB should check `/healthz` on the API
processes and `/readyz` on the gateways (503 while a gateway's Redis feed is down, it is nearly full, or its
self-probe fails: B30) on its private side, and whatever restarts gateways should check `/livez` (503 only when
one has been stuck for `GATEWAY_STUCK_AFTER_S`); none of these paths is served to the internet.
