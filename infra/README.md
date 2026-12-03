# infra

Deployment notes for in-country hosting (Proc. 1321/2024). **B12:** the reference ingress is
`deploy/nginx/` (its README lists what any other load balancer must do), the runbooks are in
`docs/runbooks/`, and the load and chaos runs are `make load` / `make chaos` (`docs/tasks/B12/report.md`).
Dashboards and alert rules are B12a.

**B28:** the Render staging (team testing and the demo, outside Ethiopia: team numbers and demo money only) is
`render.yaml` with `docs/runbooks/render-staging.md`; its last section lists what it does differently from this
file's production design.

## Admin ingress (B05, ADR-010)

The admin console and the mini-app share the API image, not a process (ADR-017: `API_SURFACE` = `public` or
`admin` in staging and production), and not an ingress.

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
- Not yet: the client IP in admin audit rows (B12b: the trusted-proxy settings now make it trustworthy).

**B12 (ADR-017):** the API runs as two process groups from one image. `API_SURFACE=public` processes answer
404 to every `/v1/admin/*` path (any spelling) and sit behind the public LB; `API_SURFACE=admin` processes
serve `/v1/admin/*` and `/healthz` only and sit behind the admin ingress. Staging and production refuse
`API_SURFACE=all`. The nginx configs and their tests are in `deploy/nginx/` and `tests/ingress/`.

## Client IP and rate limits (B06, ADR-011)

- The API reads `X-Forwarded-For` itself (uvicorn's `ProxyHeadersMiddleware` inside the app), only from peers in
  `TRUSTED_PROXY_IPS`, and uses the right-most address that isn't a trusted proxy. Set it to the load balancer's
  address(es) in staging and production (the app refuses to start without it there, and refuses `*`).
- uvicorn runs with `--no-proxy-headers` (Dockerfile, `tools/dev.sh`), so the header is read in one place only.
- Rate limits live in Redis (`REDIS_URL`) with a per-process fallback when Redis is unreachable; the values are
  `RATE_LIMIT_*` settings (`app/shared/config.py`). A Redis outage is logged once per process
  (`ratelimit.redis_unavailable`).

## telebirr payments (B09, ADR-015)

- **Webhooks:** the public LB serves `POST /v1/webhooks/telebirr/payment` to telebirr, over TLS.
  Allowlist Ethio Telecom's source addresses there once known. The API caps bodies at
  `WEBHOOK_MAX_BODY_BYTES` (8 KiB) and rate-limits only bodies that don't verify.
- **Settings:** `TELEBIRR_NOTIFY_URL` (https in production).
- **Worker:** it needs the telebirr keys and the app-role `DATABASE_URL` as well as the read-only one. It
  refuses to start without the keys. It runs reconciliation every minute, credits of waiting payments every 10 s and settlement
  at 03:30 Addis. Alert when the worker or Redis is down: payments wait, they don't fail.
- **Alerts:** every Sentry message `finance case: <KIND>=<n>` needs a person, as does `settlement reconcile
  incomplete`.
- **Dumps and replicas:** `drop_readonly` can't read `payment_events.raw_body` / `raw_bytes` (personal data),
  nor `support_cases.message` (B11), so a `pg_dump` or `SELECT *` of those tables as that role fails. Use the
  migrator for backups.

## Drop engine (B07, ADR-012)

- Run **one active engine and one standby** (`python -m app.entrypoints.engine`, `DATABASE_URL` = the app role).
  They elect a leader with the session-level advisory lock `pg_try_advisory_lock(42)`; the standby retries every
  `ENGINE_STANDBY_POLL_S` (1 s) and takes over when the leader's session ends (a crash, a kill, a lost
  connection). The engine refuses a database whose `deployment.env` isn't its `DROP_ENV`.
- **Connect it directly to Postgres, or through a session-mode pool.** A transaction-mode pooler (pgbouncer
  `pool_mode = transaction`) would hand the lock's server session to other clients: two leaders, or a lock that
  never goes. Each engine holds `ENGINE_MAX_CONCURRENCY + 2` (+ 2 overflow) connections plus one for the lock.
- **The lock session ends itself when its leader is gone** (review): it starts with TCP keepalives (5 s idle, 2 s
  interval, 3 probes), `tcp_user_timeout` 10 s and `idle_session_timeout` = `ENGINE_LOCK_IDLE_TIMEOUT_S` (30 s;
  every tick runs a statement on it). So Postgres frees lock 42 within about 10-15 s when the leader's host drops
  off the network, and within that timeout when the leader process hangs; the standby takes over. The keepalive
  settings need a TCP connection to Postgres itself (not a Unix socket, not a proxy that answers for it).
- A standby that sees work overdue by more than 10 s logs `engine_work_overdue` (every 30 s at most) with the pid
  and role of the session holding lock 42: alert on it. Any role can take an advisory lock, so a stray session on
  key 42 blocks every engine; `SELECT pg_terminate_backend(<pid>)` ends it.
- Closes, starts and funding gates need Postgres only. The outbox relay needs Redis (`REDIS_URL`); while Redis is
  down events wait in the outbox (one `relay_redis_unavailable` warning, with the error type: an outage, or an
  auth / ACL / TLS problem) and closes stay on time.
- **Redis carries private events** (`user:<id>`: balance, spend, limits). Production refuses a `REDIS_URL` that
  isn't set explicitly or has no credentials; use TLS (`rediss://`) too unless Redis is on a private network only
  the API, gateway and engine reach.
- The engine logs `engine_leader_acquired` / `engine_leader_lock_lost` / `engine_leader_released` with its
  `engine_id`; every transition it writes is audited with that id (`audit_log.data.engineId`), so a failover is
  visible in both. Alert on `engine_action_busy` (lock timeouts) and on close drift (`drop.closed` audit
  `driftMs`; TDD §10.2: alert above 1 s). The failover runbook is `docs/runbooks/engine-failover.md` (B12);
  the dashboards and alerts are B12a.

## Live gateway (B08, ADR-014)

- **Command** (same image as the API):
  `uvicorn app.entrypoints.gateway:app --host 0.0.0.0 --port 8001 --no-proxy-headers --no-access-log
  --ws-per-message-deflate false --ws-max-size 4096`. No proxy headers: the app reads `X-Forwarded-For` itself
  through `TRUSTED_PROXY_IPS` (ADR-011). No access log: it would print `?ticket=…`. `--no-access-log` doesn't
  cover WebSocket upgrades, so the gateway also drops uvicorn's `<ip> - "WebSocket /v1/live?ticket=…"` line on
  `uvicorn.error` itself (`WebSocketRequestLineFilter`); keep it if you replace the logging config. No per-message
  deflate: it would compress every message once per socket (more CPU than the fan-out). 4096 bytes: the
  protocol's limit.
- **Routing.** The load balancer sends `/v1/live` (WebSocket upgrade) to the gateways and everything else to the
  API. Its idle timeout must be longer than uvicorn's 20 s WebSocket ping. Health (B30): `/healthz` (the process
  answers), `/readyz` for routing (503 while the gateway's Redis feed is down, it holds 95 % of
  `GATEWAY_MAX_SOCKETS`, or its self-probe of a socket's steps fails: send new sockets to another gateway), and
  `/livez` for restarts (503 only once no probe has passed for `GATEWAY_STUCK_AFTER_S`, 30 s: a supervisor
  replaces a stuck gateway, never one riding out a short Redis or Postgres blip). Cap sockets per client IP at the edge (generously: carrier NAT puts many users
  behind one IP); every socket needs a signed-in ticket (B21a), and the gateway caps per user and per process.
  Deploy the API before the gateways (B21a: an old API still mints spectator tickets, which a new gateway refuses). `LIVE_WS_URL` (in
  the API's environment) is the public `wss://` URL of `/v1/live`; staging and production refuse anything else.
- **Database.** `GATEWAY_DATABASE_URL` is the `drop_readonly` role **on the primary**, never a replica: a lagging
  replica would serve snapshots older than the stream after them. The gateway checks both at startup and refuses
  to run on a replica (`pg_is_in_recovery()`) or as a role with any write privilege on the app tables. Every
  connection is `default_transaction_read_only`, `statement_timeout` 5 s, `idle_in_transaction_session_timeout`
  10 s. The pool is `GATEWAY_READ_CONCURRENCY` + 3 (+ 3 overflow) connections per process (2 of them for
  session checks), waits `DB_POOL_TIMEOUT_S` for a connection and `DB_CONNECT_TIMEOUT_S` for a new one, and
  every read gives up after `GATEWAY_READ_TIMEOUT_S` (B30: the server's `statement_timeout` can't end a wait on
  a connection the server never answers; asyncpg's `command_timeout`, 5 s, bounds the client's side). Production refuses the dev default. The role still reads every column (MSISDNs included):
  a column-restricted gateway role is B12b.
- **Redis.** One pub/sub connection per gateway process (plus at most 64 for tickets). Check
  `client-output-buffer-limit pubsub` (default 32 MB hard, 8 MB over 60 s): a gateway that falls that far behind
  is cut by Redis; it then resyncs every socket, or closes them with 1013 if Redis stays away longer than
  `GATEWAY_FEED_GRACE_MS`. Watch `live_feed_down` / `live_feed_lost` / `live_slow_client_closed` /
  `live_read_timeout` / `live_probe_failed` / `live_stuck` / `live_loop_stalled` in the logs, and
  alert on `live_session_check_failed` (a failed recheck closes nobody, so ended sessions stay connected until
  one succeeds).
- **Sizing.** Measured on the development laptop: one process holds 5,000 sockets at 50 bids/s with commit →
  client p95 387 ms at about a third of a core (`build/gateway_fanout.json`). Per process at most
  `GATEWAY_MAX_SOCKETS` (20,000) sockets. B12's load runs (`docs/tasks/B12/report.md`) connect straight to
  the gateways, not through the ingress: at the LB a proxied WebSocket holds two connections
  (`infra/deploy/nginx/nginx.conf` allows 16,384 a worker).
- **Shutdown.** uvicorn closes sockets with 1012; clients reconnect (with a new ticket) to another gateway.

## Payments (B09, ADR-015)

- **Don't deploy as it is.** B09 merged partial (`docs/tasks/B09/report.md`). Whatever the flags say: the webhook
  URL stores junk from anyone within its budgets: 213 MB a day at the global limit (measured, B09d), N times
  that with N API processes while Redis is down. Put the ingress allowlist in front of it.
  The worker now refuses to start without `TELEBIRR_PRIVATE_KEY_PATH` and `TELEBIRR_PUBLIC_KEY_PATH`, which also
  stops free-token grants and the nightly invariants.
  In dev and test with `TELEBIRR_MODE=mock` an unset path means `make keys`' files (B27); staging and production
  get no default, and an empty value is refused everywhere.
- **Ingress.** `/v1/webhooks/telebirr/*` takes connections from telebirr's addresses only (launch blocker,
  `docs/telebirr.md` Q3b), with a body limit of 8 KiB and a read timeout. The app's own budgets for unverified
  bodies are the backstop, and their global one can be spent by anyone who reaches the URL.
- **Redis.** The worker holds telebirr's keys and takes its jobs from `arq:*`. Give it its own Redis credentials
  and deny `arq:*` to every other client (API, gateway). The queue is JSON, so a write there can't run code, but
  it could still queue jobs. Deploys with a new worker can drop jobs queued as pickle by an older one: the crons
  re-create them.
- **Migration 0008 (B09g).** Deploy it with no drop LIVE or PAUSED (a stopped API blocks bids while the clock
  runs out), with the API and the worker stopped, and the new code only after it. It refuses over return, refund
  or over-cap rows. Those are append-only, so a database that has any needs a decision first, not a cleanup.
  Once any payment row exists it can't be downgraded (a dev database needs a volume reset).
- **A WAITING payment is never paid by hand** until B09f can mark it: the worker would credit it too (ADR-016).
- **Postgres.** The worker's payments pool is `RECONCILE_CONCURRENCY` + 12 connections at most (36 at the default
  24, 76 at the maximum 64), with a 5 s statement timeout. Size `max_connections` for it plus every API, gateway and
  engine pool. Migration 0009 adds `topup_orders.check_lease_until` (B09b).
- **telebirr connections.** The worker opens at most `RECONCILE_CONCURRENCY` + 2, each API process
  `TELEBIRR_MAX_IN_FLIGHT` + `TOPUP_MAX_IN_FLIGHT` (128 by default). Ask telebirr whether that is allowed.
- **Capacity** (B09b, measured; ADR-015 has the detail). One run asked 3,000 due orders in 42.5 s at 300 ms
  latency with `RECONCILE_CONCURRENCY` 24 (about 3,100 a run). Claims cost the same at 100,000 due (the queue is
  built once per run, 109 ms). That keeps every order on its tick up to about 9,000 abandoned orders a day; payable
  orders go first (R12-A). A **second worker adds nothing** (the cron is unique): raise `RECONCILE_CONCURRENCY`
  instead. `TELEBIRR_TIMEOUT_S` above 5 shortens the 45 s of claims in a minute (every lease ends 5 s before the
  next tick).
- **Clocks.** Reconciliation's ticks are the DB clock's minutes. Keep the worker's clock within 5 s of the
  database's (NTP); further ahead, a retry can slip a tick.
- **Alerts.** Sentry messages `finance case: …` (`QUERY_UNANSWERED`: telebirr can't answer about an order past
  24 h), `reconciliation late` (an order lost two chances: one more and a lost notify takes over 5 minutes),
  `reconciliation queries failing`, `reconciliation claim failed`, `reconciliation run failed`,
  `reconciliation run cancelled` (warning: a deploy cancels one), `settlement reconcile incomplete`,
  `unverified webhook bodies over their limit`, `unverified webhook bodies growing` (B09d, hourly, all
  processes), and a worker or Redis that is down (payments wait).
- **Webhook slots (B09d).** Each API process runs at most `WEBHOOK_MAX_IN_FLIGHT` (4) webhook requests against
  the database at once; the next waits up to `WEBHOOK_SLOT_WAIT_S` (1 s), then gets 503 (telebirr sends it
  again; reconciliation asks within 5 minutes).
- **Postgres log (B09d).** Set `log_error_verbosity = terse` in production (a superuser setting, so not a
  migration): a constraint's `DETAIL` can hold row data. The code avoids the one violation a payload could
  reach (a reused trade number), so this is the second line of defence.

## Database host clock (B15, ADR-002)

The database clock decides every bid, deadline and close, and each bid's time goes into the public, permanent
bid log (TDD §8.1). A bid's time is never earlier than the drop's last bid (B15), so a clock that steps back
can't put a later bid before an earlier one. But during a step back of Δ the drop's time stands still for up
to Δ (bids carry the last bid's millisecond), and a close waits up to Δ longer. A step forward of Δ shortens a
live drop's clock by Δ, and no rule in the code can catch that. So the production database host must
**slew its clock, never step it**, while drops run:

- **chrony**, with `makestep` limited to boot (`makestep 1.0 3`: step only in the first three updates). Never
  `makestep 1 -1` (always step). Not `systemd-timesyncd`, which steps large offsets. No `ntpdate`,
  `date -s` or `hwclock --hctosys` on a running database host.
- **One time source policy** for the database, the API, the engine and the gateway hosts. Pick one leap-second
  handling (`leapsecmode slew`, or a leap-smearing source) and use it everywhere: don't mix smeared and
  unsmeared sources.
- **VMs:** a live migration or a resume from suspend can step the guest clock. Use the hypervisor's PTP clock
  (`refclock PHC /dev/ptp0` in chrony) where the platform has one, and schedule migrations outside live drops.
- **Alert on a step:** chronyd logs `System clock wrong by …` / `System clock was stepped by …`; alert on
  either. Also alert when `chronyc tracking` shows `System time` more than 50 ms off, or the host is not
  synchronised.
- **Alert in the app:** any `bids.clock_behind` log line (or `BidTimings.clock_behind_ms > 0`, once B12a exports
  it) means the database clock went back during a drop. Its `behind_ms` is the size of the step. B12a wires the
  alert; `docs/runbooks/db-clock-step.md` says what to do.

## API processes (B12, ADR-017)

- **Two surfaces:** run the API image twice, `API_SURFACE=public` behind the public LB and `API_SURFACE=admin`
  behind the admin ingress (`deploy/nginx/`). Staging and production refuse `all`.
- **CORS (B18):** `CORS_ORIGINS` per surface, exact https origins. Public: the mini-app's origin (and the admin
  console's, if the console calls the public address from a browser for `/config` or the drop reads). Admin: the
  console's origin only, never the mini-app's. Empty: no CORS headers. The ingress's own answers (400, 403, 404,
  413, 429) carry no CORS headers yet (BACKLOG, B12b).
- **`GET /config` (B18):** set the values for each deployment before the pilot (`.env.example`): staging and
  production refuse the dev placeholders, http, and local or private hosts.
- **An unreachable database is a 503** (contract 0.12.2): a refused, lost or timed-out connection, a full pool, a
  server starting up or shutting down, too many connections, or a standby refusing writes answer 503 `INTERNAL`
  + `Retry-After: 1` (`db_unavailable` in the log), as long as nothing of the request had committed. A
  connection lost during the COMMIT itself stays 500 (`db_commit_outcome_unknown`: it may have committed).
- **`DB_POOL_TIMEOUT_S`** (2 s): the longest a request waits for a pool connection before that 503. Size each
  process's pool (10 + 10 overflow) and `max_connections` for every process together: the B12 load runs used
  `max_connections=400` for 2–4 API processes, 2 gateways and 2 engines.

## Postgres replication (B12)

TDD §1.4 asks for a **synchronous** replica: a commit returns only once the replica has it, so a bid the API
acknowledged survives a failover (`make chaos` → `test_c3_postgres_failover`). With a single synchronous
standby, every commit waits while that standby is down: use a failover manager that relaxes it while no standby
streams (Patroni `synchronous_mode`, non-strict), or two standbys with `ANY 1 (…)`. Every process reaches the
primary through one address the failover manager moves; `docs/runbooks/postgres-failover.md` has the steps.

