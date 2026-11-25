# B12 — Hardening — plan

Branch `task/B12` from `main` at 91845d5 (B09l merged). **Plan approved 25 Nov 2026 with A on D1–D10.** Q1 and Q2
are still open.
If D5 = A: contract 0.12.1 → 0.12.2 (patch, wording only). No migration. No new Python dependency. The tests pull
one new Docker image (`nginx`, pinned by digest).

## In short
- The spec is several tasks' worth of work. **D1:** B12 does what its four acceptance criteria need, and writes the rest
  into three new specs: **B12a** observability (metrics, dashboards, alerts, the outbox purge), **B12b** security
  hardening (the gateway's column role, the deferred limiter items, Redis TLS and credentials, admin and secrets
  checklists), **B12c** money and capacity (the bid, refund and deadline triggers, a batched cancel, the ETB 2,000
  ceiling). The telebirr items stay in the telebirr phase, as you decided on 23 Nov.
- **Load** (`make load`, a pytest harness, D2–D3): the processes as at launch (2 API, 2 gateways, an engine and a
  standby), bids over HTTP, sockets on the gateways, seeded users. S1 is one drop at the TDD targets for 10 min, S2
  is 20 drops at once, S3 is the signup burst during a drop, S4 is a cancel at launch size, and K finds the capacity
  knee with 1, 2 and 4 API processes.
- **Chaos** (`make chaos`): kill the engine leader, kill a gateway, fail Postgres over to a synchronous replica
  (D4), restart Redis, cut a gateway's Redis subscription. Each ends with zero invariant violations, every
  acknowledged bid in the log and every socket at the final state.
- **Ingress** (criterion 4): nginx configs for the public and the admin ingress in `infra/deploy/nginx/`, tested
  against a real nginx in front of the API. They close the B04/B05 launch blockers that need an ingress. The other
  two blockers are already closed (cited in §4.3).
- **Two code changes** the runs need. A request that can't reach the database (a failover, a full pool) answers
  503 + `Retry-After`, not 500 (D5, contract 0.12.2). In staging and production an API process serves either the
  public routes or the admin routes, never both (D6).
- **Runbooks** in `docs/runbooks/` for your review (criterion 3).
- **What I expect:** on this laptop one drop saturates near 180 bids/s, because the drop row is held 5.4 ms per bid
  (`build/bid_perf.json`, 24 Nov). So criterion 1 will most likely end in a written gap plan with measured numbers
  (D8), not "met".

## 1. The spec, item by item

**Load**

| Spec item | Today (91845d5) | Here |
|---|---|---|
| 20k viewers + 200 bids/s on one drop for 10 min | B08: 5,000 sockets at 50 bids/s on one gateway, p95 352 ms. B06: one drop saturates at ~180 bids/s | **S1** |
| 20 drops in parallel | — | **S2** (D7) |
| Signup burst: 50 new users/s, login + consent, 5 min; the audit-lock wait and the 503 rate | — | **S3** (D9) |
| A cancel at launch size (B07: 50 bidders, 189 refunds, 0.82 s) | — | **S4** measures it. A batched cancel, if needed, goes to B12c |
| Close latency on the target hardware; close drift | 100 drops: p95 77 ms with spread deadlines, 117 ms on one deadline | measured in S1 and S2. The drift alert goes to B12a |
| B06 criterion 5 gap: several API processes, then PL/pgSQL or raw asyncpg | open: hold p50 5.4 ms, p95 7.2 ms at ~180/s | **K** + the gap plan (D8) |
| Ticket storms at 20,000 | 5,000 connects in 0.8 s | S1's connect phase, and **C2** (a gateway killed) |
| Tune the ADR-011 limits under load | — | S1–S3 report every 429 by route. The deferred limiter items go to B12b |
| Join `FOR SHARE` capacity line (B09l review) | — | B12c |
| `RECONCILE_CONCURRENCY` against a real outage; `payment_events` growth | — | telebirr phase |

**Chaos**

| Spec item | Today | Here |
|---|---|---|
| Kill the engine | B07: SIGKILL, the restart sweeps; a standby takes over (engine alone) | **C1**, with the whole stack |
| Kill a gateway | — | **C2** |
| Postgres failover | B07: the leader steps down when its lock connection dies | **C3** (D4) |
| Restart Redis | B08: the feed resyncs, 1013 past the grace (gateway alone) | **C4**, with the whole stack |
| Redis `client-output-buffer-limit pubsub` cut | B08: a killed pub/sub connection resyncs | **C5**, a real cut |

**B04/B05 launch blockers** (criterion 4)

| Spec item | Today | Here |
|---|---|---|
| `/auth/*` and `/me/*` limits checked through the real ingress | in the app (B06) | **I**, through nginx |
| `TRUSTED_PROXY_IPS` = the load balancer only | startup refusals (B06) | **I**: nginx's address only; a client's own `X-Forwarded-For` is ignored |
| A request-body size limit at the ingress | the app limits webhook bodies only | **I**: nginx `client_max_body_size` |
| B07's `ADMIN_ADJUSTMENT` approval trigger | **done** (B07, migration 0005) | cited |
| The join/leave rate limit (B06) | **done** | cited |
| `/v1/admin/*` only through the admin ingress; the public allowlist on the normalised path; encoded `/` and `.` refused | `infra/README.md` only | **I** + D6 |
| The API refuses percent-encoded admin paths | **done** (B05, `AdminPathGuard`) | cited |
| A separate listener or mTLS for the admin app | open decision | **D6** |

**Security**

| Spec item | Today | Here |
|---|---|---|
| Dependency audit, bandit | in every `make verify` | run and reported |
| Auth/session review | per-task reviews | the `security-privacy` reviewer on this task plus a read of auth and sessions. Small findings are fixed here, the rest go to B12b |
| Logging PII scan | `test_no_pii_in_logs.py` (unit level) | **every load and chaos run** scans every process's log (§4.4) |
| A per-IP cap on anonymous sockets at the edge (B08) | — | **I** (nginx `limit_conn`, generous) |
| Per-IP limits for public reads (B11 follow-up 4) | a per-process cap | **I**, at the edge. Caching them changes the contract: B12b |
| The webhook ingress allowlist (`docs/telebirr.md` Q3b) | — | **I**: the path is closed at the edge until telebirr's addresses are known |
| The admin hardening checklist, secrets handling | — | B12b |
| A column-restricted gateway role (B08); Redis TLS, per-process credentials, `arq:*` denied; GitHub Actions pinned to SHAs (B01); the client IP in admin audit rows and a list of admin keys (B05); the ops override for a self-exclusion set with a stolen token (B04) | — | B12b |

**Observability**: all of it goes to **B12a**. That covers OpenTelemetry metrics for bids (`BidTimings`, `BUSY`,
`RETRY_LIMITED`, `request_ms`, `clock_behind_ms`), join-gate refusals, the engine and the gateway; Grafana dashboards
with the TDD §10.2 alerts and every alert line in the spec; the outbox and notifications purge; the host-vs-database
clock alert.

**Money hardening**: all of it goes to **B12c**. That is the `bids` ↔ debit/token trigger (with its perf A/B), the
refund-outside-a-cancel trigger, the deadline-never-decreases trigger, and the ETB 2,000 refund ceiling.

**Payments (B09, ADR-016)** stay in the **telebirr phase**: Q2–Q5 and `RealTelebirr`, the testbed rerun, the
B09b–i blockers, the legal check, Q2b/Q3a/Q3b, the adjustment-credit rule, the payment alerts, `payment_events`
retention, and the payment-mismatch runbook.

**Runbooks**

| Spec item | Here |
|---|---|
| engine failover, cancel a drop, restore a backup | **written here** |
| payment mismatch | telebirr phase (D1) |
| added from the chaos runs: Postgres failover, Redis outage, gateway restart, database clock step | **written here** |

## 2. Decisions (A is my recommendation in each)

**D1 — How much of the spec B12 does.**
- **A. What the four criteria need** (§3–§4), plus what is cheap on the way: the PII scan of every run and the edge
  rules for spectators, public reads and the webhook path. Everything else goes into three specs written here:
  B12a, B12b, B12c. The telebirr items stay with the telebirr phase. B12 is still the largest task so far, with
  about 2¼ h of machine runs.
  - B12a is a pilot blocker in my view (the alerts on close drift, outbox lag and invariant violations). It can
    start right after B12.
- **B.** A plus B12a in this task: B12 grows by about half, and the dashboards could show the load runs.
- **C.** Everything in one task: about three times A, and one very long review.

**D2 — The load tool.**
- **A. Python:** pytest + asyncio with httpx and websockets (both already dev dependencies), in `tests/load/`. It
  reuses B08's socket client, `make_bidders` and the engine and gateway process helpers. Seeding and the
  commit → client latency (which needs the database clock offset) are simple there. No new dependency. TDD §10.3
  and §12 name k6: conflict C1.
- **B. k6** (the `grafana/k6` Docker image, JS scenarios), as the TDD says. Seeding and the latency join would still
  be Python: two tools to keep, and the clients would run inside Docker Desktop's VM.

**D3 — Where load and chaos run.**
- **A. Their own markers and targets, outside `make verify` and `make perf`:** `make load` (each scenario alone takes
  5–25 min, all of them ~70 min) and `make chaos` (~10 min). Both refuse to run on battery, like `make perf`. They
  write `build/load_*.json` and `build/chaos_*.json`, and the report carries the numbers. The harness's pure parts
  (percentiles, pacing, the clock offset) get unit tests that do run in `make check` and `make verify`.
- **B. Chaos inside `make verify`** as `slow` tests: about 10 min more per run, and each wait listed in
  `tests/meta/timed_in_verify.py` at ≥ 4× (B13a).

**D4 — The Postgres failover.**
- **A. A real failover:** a primary and a **synchronous** streaming replica (two Postgres 16 containers on one
  Docker network). Every process connects through a TCP proxy that stands for the service address (a VIP or a DNS
  name in production). The test kills the primary (SIGKILL), promotes the replica and switches the proxy. It proves
  that no acknowledged bid is lost (TDD §1.4 asks for a synchronous replica), that the engines elect one leader on
  the new primary, and that the gateways and the relay recover.
- **B. Restart one Postgres** on the same data directory. That tests reconnection only, and says nothing about the
  replica.

**D5 — What a request answers while the database can't be reached.**
- Today these answer **500**: a lost connection, "the database is starting up / shutting down", a standby that
  refuses writes, and a pool with no free connection for 30 s (SQLAlchemy's default wait). So a failover gives
  500s, and at saturation a request waits 30 s for a connection and then gets 500.
- **A. They answer 503 `INTERNAL` + `Retry-After: 1`**, as a lock timeout already does (B04). A retry is safe: every
  write has an Idempotency-Key whose row commits with the change, so the retry either gets the stored answer or is
  decided anew. The API's wait for a pool connection gets a bound (`DB_POOL_TIMEOUT_S`, 2 s), so a saturated process
  sheds load with 503s instead of holding requests for 30 s. Contract 0.12.2 (patch): the 503 rule names these
  cases. **Frontend:** nothing to change; it already retries a 503 with the same key.
- **B. Leave it:** failovers and saturation answer 500. Criterion 4's signup burst could then fail on a pool wait.

**D6 — The admin surface** (B05 left "a separate listener or mTLS" to B12).
- **A. One setting, `API_SURFACE` = `public` | `admin` | `all`.** A `public` process answers 404 to every
  `/v1/admin/*` path. An `admin` process answers 404 to everything but `/v1/admin/*` and the health checks. Staging
  and production refuse `all` at startup; dev and the tests keep it. Same image, two commands: the public LB sends
  to the public processes, the admin ingress to the admin ones. A public LB that forwards an admin path by mistake
  still reaches no admin route. It is small: a setting, a middleware, the startup check, tests and docs.
- **B. One process for both,** as today. The nginx tests and `AdminPathGuard` are the protection.
- **C. mTLS from the admin ingress.** It means certificates to issue and rotate, and the app would have to read the
  client certificate, which uvicorn passes on poorly. More ops work for the same effect as A.

**D7 — "20 drops in parallel": at what load.** Neither the spec nor TDD §10.1 gives a multi-drop target.
- **A. 20 LIVE drops at once that share the targets:** 200 bids/s and 20,000 viewers in all (10 bids/s and 1,000
  viewers each), with spread deadlines. Per-drop and overall p50/p95/p99, errors, and the close latency of all 20.
- **B. 200 bids/s on each drop** (4,000 bids/s on one Postgres): not a TDD target, and far past this laptop.

**D8 — The bid-hold gap** (B06 criterion 5; most likely criterion 1's gap).
- **A. Measure, don't rewrite.** K runs 1, 2 and 4 API processes and reports the highest rate that keeps bid
  p95 ≤ 150 ms, and the drop-row hold (at saturation, hold ≈ 1 / the highest rate). The gap plan in the report gives
  the numbers and the next steps: measure on the target hardware (Linux, no VM) first. If 200/s still isn't reached
  there, write the locked section as one round trip (PL/pgSQL, with golden-CSV parity tests for the clock and
  hash-chain logic it would copy) or move the hot path to raw asyncpg. If 4 processes don't reach 200/s here, I
  write that work as a **B12d** spec, to start after the target-hardware run.
- **B. Build the one-round-trip locked section now.** It would be the largest change to the hot path since B06,
  made before anyone has measured the target hardware.

**D9 — When "the audit lock is the bottleneck"** (B04 decision 3). The rule is fixed before the run, so the numbers
can't move the bar.
- **A. It is the bottleneck if** any consent answers 503 for the audit lock's timeout, or if consent's p95 is above
  150 ms and audit-lock waits make up more than half of it. Then the gap plan moves consent and reuse audits to the
  outbox (B04 decision 3). B12 doesn't build that.
- **B. No rule:** I report the numbers and you decide.

**D10 — What "still close correctly" means in a chaos run.** TDD §10.3 says "correctly and on time" (conflict C4).
- **A. "Correct" is checked exactly:** zero invariant violations of any severity, `closed_at = deadline_at`, the
  winner is the last acknowledged bid, every acknowledged bid is in the log, and every live socket ends with every
  bid (directly or through a snapshot) and the `closed` event. **"On time" is reported, with a loose bound per
  scenario.** A close can't be held to 1 s while what it needs is down (no database, no close). The bounds:
  - the engine kill: the close at most 3 s after the deadline (the standby polls every 1 s, then sweeps on boot);
  - a gateway kill or a Redis restart: the close is on time in the database, and its event reaches the sockets
    within 10 s after Redis or the other gateway is back;
  - the failover: the drop is closed within 5 s after the new primary takes connections.
- **B. Correctness only,** no time bounds.

## 3. Acceptance criteria → evidence

| # | Criterion | Tests and runs |
|---|---|---|
| 1 | All TDD §10.1 targets met, or a written gap plan | The target table below, filled from S1, S2 and K. The gap plan goes in `report.md` |
| 2 | Every chaos scenario ends with zero invariant violations | `tests/chaos/test_chaos.py::test_c1_engine_leader_killed`, `::test_c2_gateway_killed`, `::test_c3_postgres_failover`, `::test_c4_redis_restart`, `::test_c5_redis_pubsub_cut`. Each ends with `check_all(...) == []` and the D10 checks |
| 3 | Runbooks reviewed by Bereket | `docs/runbooks/*.md`, each naming the chaos test that exercises it. Your review is recorded in `report.md` |
| 4a | The B04 launch blockers are closed | the table in §4.3 |
| 4b | The signup burst gives no 5xx other than 503 + `Retry-After`, and the drop's bid p95 stays within target | `tests/load/test_load.py::test_s3_signup_burst_during_a_drop` asserts both and reports the audit-lock wait and the 503 rate |
| 4c | If the audit lock is the bottleneck, the gap plan moves consent and reuse audits to the outbox | D9's rule applied to S3's numbers, in `report.md` |

**Criterion 1's targets (TDD §10.1)**

| Target | Measured by | Test |
|---|---|---|
| 20,000 concurrent viewers per drop | S1: sockets held for 10 min, unexpected closes counted | `tests/load/test_load.py::test_s1_one_drop_at_target` |
| A burst of 200 bids/s per drop | S1's achieved rate; K | `::test_s1_one_drop_at_target`, `::test_k_capacity_knee[1]`, `[2]`, `[4]` |
| Bid API p95 ≤ 150 ms (server) | S1, K: client → API over loopback | same |
| Bid acknowledgement p95 ≤ 500 ms (client, 4G) | can't be measured here (no 4G) | gap plan: server p95 + the 4G round trip, measured on phones in the 20-person test (TDD §10.3) or on staging |
| Event fan-out p95 ≤ 1 s (commit → client) | S1, S2: exact on a sample of 1,000 sockets, counts on all | `::test_s1_…`, `::test_s2_twenty_drops` |
| Close latency ≤ 1 s (deadline → `closed`) | S1, S2: deadline → `closed` at the sample sockets, and the engine's `driftMs` | same |
| 99.9 % availability during live drops | can't be measured before launch | gap plan: C1–C5 show what each failure costs; the SLO and its alert go to B12a |

**Tests for the code changes**

| Change | Tests (written first, strict xfail until the code lands) |
|---|---|
| D5 | `tests/integration/test_db_unreachable.py`: a killed connection, a closed port, a standby that refuses writes, and a full pool each give 503 + `Retry-After`, with nothing stored. `tests/unit/test_errors.py`: each SQLSTATE (57P01, 57P02, 57P03, 25006) and each connection error |
| D6 | `tests/integration/test_api_surface.py`: a `public` process answers 404 to every admin path in every spelling; an `admin` process answers 404 to every public path; health answers on both. `tests/unit/test_shared_basics.py`: staging and production refuse `all`. The contract drift check still sees every route |
| D3 | `tests/meta/test_b13_gate.py`: neither `make verify` nor `make perf` selects `load` or `chaos`; the timing scan treats them like `perf` |
| The harness | `tests/unit/test_load_math.py`: percentiles, histogram merges, Poisson pacing, the offset correction, the report's shape |

## 4. The runs

### 4.1 Load (`tests/load/`, markers `slow` + `load`, `make load [SCENARIO=s1|s2|s3|s4|k]`)

- **Topology**, as at launch (TDD §1.4): Postgres 16 and Redis 7 (Testcontainers); N API processes (uvicorn with
  the production flags, 2 by default); 2 gateways; an engine leader and a standby, with the relay in the leader; the
  telebirr mock, for S3's logins only. No worker: none of its jobs is on these paths. The clients spread requests
  over the API processes, as the LB would. Client IPs come from a pool of 200 addresses through `X-Forwarded-For`
  (the harness is the trusted proxy; the pool models carrier NAT).
- **Seeding** (dev/test only, as in B08): users with sessions, a test credit, registrations, and access tokens signed
  with the test key, all through the `tests/_bidders.py` helpers. Runs longer than 15 min give the test API a longer
  access-token lifetime.
- **Bidders**: Poisson arrivals at the target rate over HTTP (`POST /drops/{id}/bids` with real idempotency keys and
  `expectedBidNumber`). A bidder waits while it leads and bids at most 10 times. A 10-min run at 200/s needs at
  least 12,000 bidders, so 15,000 are seeded.
- **Sockets**: B08's client, grown to 20 processes × 1,000 sockets: spectators and some registered users. Like the
  mini-app, they reconnect with a new ticket (backoff 0.5 → 8 s) and resync on a gap. The exact latency of each
  (socket, bid) pair is kept for a sample of 1,000 sockets; counts, gaps and closes for all of them.
- **Measured**: bid HTTP latency p50/p95/p99/max by outcome; status and code counts; 429s by route; commit → client
  latency; close latency (deadline → `closed` at the sample sockets, and the engine's `driftMs`); the drop-row lock
  queue (sampled from `pg_locks` every 10 ms); CPU and RSS of every process; the load average.
- **Asserted** (a run passes when it is correct, whether or not it met the targets): zero invariant violations; no
  5xx other than 503 with `Retry-After`; every 201 bid in the log exactly once; every socket got every bid, or a
  snapshot that covers it, and the `closed` event; a clean PII scan (§4.4). The targets are compared and printed as
  met or missed.

| Run | What | Knobs (defaults) | Time |
|---|---|---|---|
| S1 | one drop at the targets | `DROP_LOAD_SOCKETS` 20,000 · `DROP_LOAD_RATE` 200 · `DROP_LOAD_S` 600 · `DROP_LOAD_API` 2 · `DROP_LOAD_GATEWAYS` 2 | ~15 min |
| S2 | 20 drops at once (D7) | `DROP_LOAD_DROPS` 20; the sockets and the rate are shared | ~15 min |
| S3 | the signup burst during a drop | `DROP_BURST_RATE` 50/s for `DROP_BURST_S` 300, on a drop at `DROP_BURST_BID_RATE` 100 bids/s with 5,000 sockets, plus 60 s before and after for comparison | ~10 min |
| S4 | a cancel at launch size | 5,000 registrations (ETB 10 entry), 2,000 bidders × 5 bids: 15,000 refunds | ~5 min |
| K | the capacity knee | 1, 2 and 4 API processes × 100, 150, 200, 250 and 300 bids/s, 60 s each, 2,000 sockets | ~25 min |

- **S3** logs in new users through the telebirr mock (new MSISDNs), then sends their consent. It reports login and
  consent latency; every 5xx, with and without `Retry-After`; the 429s; the audit-lock waits (from `pg_locks`
  sampled every 10 ms: waiters, waits of 10 ms or more, the longest one); and the bid p95 before, during and after
  the burst.
- **S4** gives the number B07 asked for: how long a cancel holds the drop and every refunded wallet, and what bids
  and joins see meanwhile (some bidders also bid in a second drop). If the cancel doesn't fit its timeouts, or
  stalls the other drop, B12c gets a batched cancel (B07 plan D14).

### 4.2 Chaos (`tests/chaos/`, markers `slow` + `chaos`, `make chaos`)

The same topology, smaller: 2 API processes, 2 gateways, an engine leader and a standby, 2,000 sockets, 50 bids/s on
one drop, and a short drop that closes during or just after the fault.

| | Fault | Expected (D10) |
|---|---|---|
| C1 | SIGKILL the engine leader during bidding, a few seconds before a deadline | the standby leads within about 1 s; the drop closes with `closed_at = deadline_at`, at most 3 s after the deadline; the relay goes on from the new leader |
| C2 | SIGKILL one of the two gateways (1,000 sockets) | its clients get new tickets and reconnect to the other gateway with backoff; no 5xx on tickets; 429s counted; every socket converges |
| C3 | Postgres failover (D4) | while it runs the API answers only 201, 409, 429 and 503 (D5); no acknowledged bid is missing on the new primary; one engine leads there; the gateways and the relay recover; the drop closes correctly |
| C4 | stop Redis for 15 s (past the 2 s feed grace), then start it | bids go on (in-memory limits); events wait in the outbox; the close is on time in the database; the gateways close sockets with 1013 and clients reconnect once tickets work again; the backlog is published |
| C5 | lower `client-output-buffer-limit pubsub`, SIGSTOP one gateway for 5 s under load, then SIGCONT | Redis cuts that gateway's subscription; it resyncs every socket; no gap stays |

### 4.3 Ingress (`tests/ingress/`, marker `slow`, runs in `make verify`)

nginx configs in `infra/deploy/nginx/` (public, admin, shared proxy settings). The tests render them with the test's
addresses and run a real nginx container in front of the API processes (D6: one `public`, one `admin`). One test
per rule:
- **Public allowlist**: each public prefix reaches the API; anything else is 404 at the edge. `/v1/admin…` is 404 at
  the edge in every spelling (`%61dmin`, `//v1/admin`, `/v1/./admin`, `/v1/x/../admin`, upper case), and none of
  those requests reaches the API.
- **Encoded `/` and `.`** (`%2F`, `%2E`, either case) and `//` in the raw URI are refused with 400.
- **Body size**: a body over the limit is 413 at the edge (public 16 KiB, admin 64 KiB, webhooks 8 KiB, each checked
  against the contract's largest request).
- **`X-Forwarded-For`**: nginx replaces it with the peer's address; the API trusts nginx's address only. A client's
  forged header doesn't change its bucket: with the test's login limit at 5 a minute, the 6th login is 429 whatever
  header the client sends. Two client containers on the test network (two addresses) get two buckets.
- **The `/auth/*` and `/me/*` limits through nginx**: the 429 and its `Retry-After` and problem+json body pass
  through unchanged.
- **`/v1/live`**: the WebSocket upgrade works through nginx, and the read timeout is above uvicorn's 20 s ping (a
  config check, not a 25 s wait). A per-address socket cap (`limit_conn`, generous; lowered for the test) refuses
  the next socket from that address.
- **Public reads** (`/public/v1/*`, `GET /v1/drops/{id}/bids`): a per-address limit at the edge (lowered for the
  test).
- **`/v1/webhooks/telebirr/*`**: 403 at the edge until telebirr's addresses are known (Q3b).
- **Admin ingress**: it serves `/v1/admin/*` only (anything else is 404), only to the allowlisted network (another
  address gets 403), and only to the `admin` process.

The tests take the base URL from a fixture, so the black-box half can later run against staging's real LB.

**Criterion 4a: the launch blockers**

| Blocker | Closed by |
|---|---|
| `/auth/*`, `/me/*` limits through the ingress | `tests/ingress/test_ingress.py::test_auth_limit_through_the_ingress`, `::test_me_writes_limit_through_the_ingress` |
| `TRUSTED_PROXY_IPS` = the LB only | `::test_client_forwarded_header_is_replaced`, `::test_two_clients_two_buckets`; at startup, B06's `tests/unit/test_shared_basics.py::test_trusted_proxy_ips_must_be_narrow_networks_outside_dev` |
| A body size limit at the ingress | `::test_body_over_the_limit_413_at_the_edge` |
| `ADMIN_ADJUSTMENT` approval trigger | B07: `tests/integration/test_b07_db_guards.py::test_admin_adjustment_without_approval_refused` and its 8 siblings |
| The join/leave limit | B06: `tests/integration/test_rate_limits.py::test_join_over_limit`, `::test_leave_over_limit` |
| `/v1/admin/*` only through the admin ingress | `::test_admin_paths_never_pass_the_public_ingress`, `::test_admin_ingress_serves_admin_only`, `::test_admin_ingress_refuses_other_networks`; D6: `tests/integration/test_api_surface.py` |
| The API refuses encoded admin paths | B05: `tests/integration/test_admin_auth.py::test_encoded_or_odd_admin_paths_404` |

### 4.4 What every load and chaos run ends with
- `check_all` returns no violation of any severity (as `drop_readonly`).
- **Acknowledged bids**: every bid a client got a 201 for is in `bids` exactly once, and no 409 wrote a bid.
- **The PII scan**: every process's log lines (JSON) are searched for MSISDNs in every spelling
  `app.shared.redaction` knows, access and refresh tokens, WebSocket tickets and auth codes. Any hit fails the run.
- The numbers go to `build/<run>.json` through `tests/_perf.py::report`.

## 5. What changes besides tests
- **D5**: `app/shared/errors.py` (the database handler, plus a pool-timeout handler), `app/shared/db.py`
  (`pool_timeout`), `app/shared/config.py` (`DB_POOL_TIMEOUT_S`); the API entrypoint passes the setting. Contract
  0.12.2.
- **D6**: `app/shared/config.py` (`API_SURFACE`; staging and production refuse `all`), a middleware in
  `app/entrypoints/api.py`, a Dockerfile comment. `tools/contract_drift.py` is unchanged: the app still has every
  route.
- **Markers** `load` and `chaos` in `pyproject.toml`. `tools/gate.py` leaves them out, and `tools/timing_scan.py`
  treats them like `perf`. CLAUDE.md's B13a rule says "marked `perf`, `load` or `chaos`". The `Makefile` gets `load`
  (in place of the TODO) and `chaos`, both refusing on battery with the check `tools/perf.py` uses.
- **ADR-017** (ingress and process surfaces): D6, the allowlist, `X-Forwarded-For`, the body limits, and what any
  other LB must pass to replace nginx.
- **Docs**: `infra/README.md` (deploying the configs, `API_SURFACE`, `DB_POOL_TIMEOUT_S`), `.env.example`,
  `tools/load/README.md` (points to `tests/load/`), TDD §10.3 and §12 (if D2 = A), KICKOFF's task table, the B12
  spec's status line, and the module READMEs where the 503 rule shows up.

## 6. Files

**Add**
- `tests/load/`: `__init__.py`, `conftest.py`, `_stack.py` (the processes), `_clients.py` (bidder and socket client
  processes), `_measure.py` (histograms, clock offset, the `pg_locks` sampler, reports), `test_load.py` (S1–S4, K)
- `tests/chaos/`: `__init__.py`, `conftest.py`, `_faults.py` (kills, SIGSTOP, Redis stop/start, the primary and
  replica pair), `test_chaos.py` (C1–C5)
- `tests/ingress/`: `__init__.py`, `conftest.py` (the nginx container, rendered configs), `test_ingress.py`
- `tests/_logscan.py` (the PII scan), `tests/integration/test_db_unreachable.py`,
  `tests/integration/test_api_surface.py`, `tests/unit/test_load_math.py`
- `infra/deploy/nginx/`: `public.conf`, `admin.conf`, `proxy_common.conf`, `README.md`
- `docs/runbooks/`: `README.md`, `engine-failover.md`, `postgres-failover.md`, `redis-outage.md`,
  `gateway-restart.md`, `cancel-a-drop.md`, `restore-backup.md`, `db-clock-step.md`
- `docs/decisions/ADR-017-ingress-and-surfaces.md`
- `docs/tasks/B12a/spec.md`, `docs/tasks/B12b/spec.md`, `docs/tasks/B12c/spec.md` (and `B12d` if D8 calls for it)
- `docs/tasks/B12/report.md`

**Change**
- `app/shared/errors.py`, `app/shared/db.py`, `app/shared/config.py`, `app/entrypoints/api.py`
- `contracts/openapi.yaml` (the 503 wording), `contracts/CHANGELOG.md` (0.12.2), `contracts/README.md` if it states
  the 503 rule
- `pyproject.toml`, `Makefile`, `tools/gate.py`, `tools/timing_scan.py`, `tests/meta/test_b13_gate.py`,
  `tests/meta/timed_in_verify.py` (the ingress tests' waits)
- `tests/unit/test_errors.py`, `tests/unit/test_shared_basics.py`
- `CLAUDE.md`, `KICKOFF.md`, `docs/tdd.md`, `infra/README.md`, `tools/load/README.md`, `.env.example`, `Dockerfile`
  (a comment), `docs/tasks/B12/spec.md`

B08's `tests/concurrency/_ws_load_client.py` stays as it is: the load client is a new file built from it, so
B08's test keeps measuring what it measured.

## 7. Conflicts between docs (not resolved silently)
- **C1:** TDD §10.3 ("k6") and §12 (`tools/load/ # k6`) against D2 = A (a pytest harness in `tests/load/`). With A,
  the TDD wording changes and `tools/load/README.md` points to `tests/load/`.
- **C2:** TDD §10.1 lists launch targets, while the spec's goal is "safe to pilot", and PRD §11.2's pilots are much
  smaller (Phase 1 free tokens only; Phase 2 a 5,000-user cohort, one drop a day). The gap plan keeps the two apart:
  what the pilots need, and what launch needs.
- **C3:** "20 drops in parallel" has no rate in the spec or the TDD (D7).
- **C4:** TDD §10.3 says a chaos-hit drop closes "correctly and on time", but a close can't be on time while the
  database is down (D10).
- **C5:** the spec lists a payment-mismatch runbook; your 23 Nov decision moved telebirr work to a later phase (D1
  moves the runbook there).
- **C6:** KICKOFF's B12 row includes "observability dashboards" (D1 moves them to B12a).
- **C7:** TDD §1.4 asks for a synchronous replica, but nothing in the repo says how production gets one. C3 assumes
  it: with an asynchronous replica, a failover can lose acknowledged bids. The Postgres failover runbook states the
  requirement.

## 8. Risks
- **R1:** this laptop can't run one drop at 200 bids/s with p95 ≤ 150 ms (it saturates near 180/s). That is
  expected (D8).
- **R2:** everything runs on one 12-core laptop: the clients, Postgres (inside Docker's VM) and the servers compete,
  so the numbers are pessimistic and noisy. Each run records every process's CPU and the load average, and K
  separates the bid path from the fan-out.
- **R3:** disk: 9.8 GB free, 98 % used (Q2).
- **R4:** power: the laptop is on battery now (70 %). `make load`, `make chaos` and `make perf` refuse on battery,
  so the runs wait for AC.
- **R5:** machine time: chaos ~10 min, load ~70 min, verify ~30 min, perf A/B ~25 min, about 2¼ h in all, and more
  if a run finds a bug. I'll give each run's length before starting it, and won't run reviewers alongside timed
  runs (they skew them).
- **R6:** the runs may find real bugs (a process that doesn't recover, a 500, a stuck socket). Small fixes are made
  here, test first. Anything that changes the contract beyond 0.12.2, needs a migration, or changes the design comes
  back to you as a decision.
- **R7:** Docker Desktop's networking: on macOS, nginx's traffic may reach the host from the same address as local
  clients. So the ingress tests find the address nginx connects from and trust only that one, and use client
  containers to get distinct client addresses. Linux CI differs (`host-gateway`); the tests handle both.
- **R8:** macOS clock steps (B15's notes): a step during a run skews the commit → client latency. Each run measures
  the database clock offset before and after and reports the drift; I check `timed`'s log after each run.
- **R9:** access tokens last 15 min, so runs longer than that use a longer token lifetime on the test API (test env
  only).
- **R10:** two Postgres containers replicating over Docker Desktop's network may be slow to set up. C3 waits until
  the replica streams synchronously before the drop starts.

## 9. Order of work and runs
1. Commit this plan with your letters.
2. Contract 0.12.2 (if D5 = A). Tests first, as strict xfail: D5, D6, the marker meta tests, the harness maths.
3. D5 and D6; the markers, the gate, the timing scan, the Makefile.
4. The ingress configs and their tests.
5. The harness (processes, clients, measurements): S1–S4 and K, then the chaos faults C1–C5.
6. Runs on AC, one at a time: chaos (~10 min), then load (~70 min); fixes and reruns as needed.
7. Reviewers, with no timed run alongside: `security-privacy` (ingress, surfaces, logs), `concurrency-clock`
   (failover, engine and gateway recovery, the 503 mapping), `contract-keeper` (0.12.2), `ledger-money` (whether
   the new 503s are safe to retry on money writes; S4's cancel).
8. `make verify` (~30 min) and `make perf AB=main` (~25 min; B13 asks for it because D5 and D6 sit on every request,
   bids included).
9. The runbooks for your review, the gap plan, the B12a/b/c specs, and the report.

No PR: the repository has no remote. I'll merge `task/B12` into local `main` on your word, as before.

## 10. Hand-offs written here
- The B12a, B12b and B12c specs: every "goes to" line of §1, each with its source.
- B12d, if D8 calls for it.
- KICKOFF's task table and the B12 spec's status line.
- drop-frontend: contract 0.12.2, with nothing to change if D5 = A.

## 11. Questions
- **Q1 — Target hardware.** Is there a Linux machine I can run the harness on (a cloud VM, or the in-country host
  once there is one)? If not, B12 still runs everything here, and the gap plan says to rerun it on the target before
  the paid pilot.
- **Q2 — Disk.** 9.8 GB is free. The runs need room for Docker images and Postgres data (two clusters in C3), and a
  full disk failed a run in B13a. I'd like 20 GB free before the long runs. Can you free some, or should I list what
  looks safe to remove for you to approve?
