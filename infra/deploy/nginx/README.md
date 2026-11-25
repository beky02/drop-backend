# infra/deploy/nginx — the reference ingress (B12, ADR-017)

Two nginx servers in front of the API processes and the gateways. They close the launch blockers that need an
ingress (B04 decisions 1–2, B05, ADR-010, ADR-011); `tests/ingress/test_ingress.py` checks each rule through a
real nginx (`nginx:1.27-alpine`, pinned by digest in `tests/ingress/conftest.py`).

| File | What |
|---|---|
| `templates/drop-public.conf.template` | the public listener: the mini-app's API, `/v1/live` (WebSocket) and telebirr's notify |
| `templates/drop-admin.conf.template` | the admin listener: `/v1/admin/*` only, from the allowlisted networks only |
| `drop/proxy_api.conf`, `drop/proxy_admin.conf`, `drop/proxy_live.conf` | how each forwards: `X-Forwarded-For` set to the peer, never appended |
| `drop/admin_sources.conf` | who may reach the admin listener (`deny all;` until ops lists the VPN / office) |
| `drop/telebirr_sources.conf` | telebirr's notify addresses (`deny all;` until Ethio Telecom names them, Q3b) |
| `drop/tls.conf`, `drop/tls_admin.conf` | the certificates, TLS 1.2+ and HSTS (empty in the tests) |
| `drop/real_ip.conf` | only if a WAF or CDN sits in front: take the client's address from it |

## Deploying

The official image renders `/etc/nginx/templates/*.template` into `conf.d/` at start (envsubst of the `DROP_*`
variables; nginx's own `$variables` are left alone). Mount `templates/` there and `drop/` at
`/etc/nginx/drop/`, and set:

| Variable | Production | Tests |
|---|---|---|
| `DROP_PUBLIC_LISTEN` | `443 ssl` (with `drop/tls.conf`) | `8080` |
| `DROP_ADMIN_LISTEN` | `443 ssl` on the VPN-only address (with `drop/tls_admin.conf`) | `8081` |
| `DROP_API_PUBLIC_SERVERS` | `server 10.0.0.5:8000; server 10.0.0.6:8000;` (processes with `API_SURFACE=public`) | one |
| `DROP_API_ADMIN_SERVERS` | `server 10.0.0.9:8000;` (`API_SURFACE=admin`) | one |
| `DROP_GATEWAY_SERVERS` | `server 10.0.0.7:8001; server 10.0.0.8:8001;` | one |
| `DROP_LIVE_SOCKETS_PER_ADDRESS` | generous, e.g. `200`: carrier NAT puts many users behind one address | `2` |
| `DROP_LOG_READS_RATE` / `DROP_LOG_READS_BURST` | e.g. `10r/s` / `20` | `1r/m` / `2` |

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
   `/v1/webhooks/telebirr/payment`), matched on the **normalised** path. `/v1/admin` is never one of them.
2. **Refuse** an encoded `/`, `.`, `\` or NUL (`%2F`, `%2E`, `%5C`, `%00`, any case), and `//`, in the path:
   400. Then no spelling the ingress didn't match reaches the API (B05 security review M1).
3. **Body limits:** 16 KiB public (the largest body is a 2,000-character support case), 8 KiB on the webhook
   (`WEBHOOK_MAX_BODY_BYTES`), 64 KiB admin.
4. **Set** `X-Forwarded-For` to the client's address; drop the client's own `X-Forwarded-For`, `Forwarded` and
   `X-Real-IP`.
5. **WebSockets on `/v1/live`:** the upgrade headers, and an idle timeout above uvicorn's 20 s ping (60 s here).
   A per-address cap on sockets at once (generous).
6. **Public log reads** (`GET /v1/drops/{id}/bids`, `/v1/public/*`): a per-address rate limit. Never on
   `POST /v1/drops/{id}/bids`.
7. **The webhook path** takes telebirr's addresses only.
8. **The admin ingress** is a listener of its own (VPN or an IP allowlist, TDD §8.2) that serves `/v1/admin/*`
   only, to `API_SURFACE=admin` processes only.
9. **No query strings in its logs** (`?ticket=…` is a secret); the access log here uses `$uri`, and `/v1/live`
   logs upstream errors at `crit` only (those lines quote the request).

Health checks: nginx OSS checks upstreams passively only. A production LB should check `/healthz` on the API
processes and `/readyz` on the gateways (503 while a gateway's Redis feed is down or it is nearly full) on its
private side; neither path is served to the internet.
