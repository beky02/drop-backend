# B12 — Hardening

> **Status (25 Nov 2026):** plan approved with D1 = A: B12 does the four acceptance criteria (load, chaos,
> runbooks, the B04/B05 launch blockers through the ingress); the rest of this spec went to B12a
> (observability), B12b (security) and B12c (money and capacity), and the payment items stay with the
> telebirr phase. See `plan.md` §1 for where each item went, and `report.md`.

**Depends on:** all  
**Read first:** CLAUDE.md, docs/tdd.md (sections named below), contracts/

## Goal
Prove the system meets TDD §10 targets and is safe to pilot.

## Scope
- Load: 20k viewers + 200 bids/s on one drop for 10 min; 20 drops in parallel (report p50/p95/p99, errors).
- Chaos: kill engine, kill a gateway, Postgres failover, Redis restart — drops still close correctly.
- Load: a signup burst during the live drop, 50 new users/s doing login + consent for 5 min. Report the audit-lock wait and the 503 rate (B04 decision 3).
- Security: dependency audit, bandit, auth/session review, rate limits, admin hardening checklist, secrets handling, logging PII scan.
- Launch blockers from B04 (decisions 1–2):
  - B06's `/auth/*` and `/me/*` rate limits checked through the real ingress.
  - uvicorn `--forwarded-allow-ips` set to the load balancer only.
  - A request-body size limit at the ingress.
  - B07's `ADMIN_ADJUSTMENT` approval trigger in place.
  - From B05: the join/leave rate limit (B06), and the admin ingress rule below.
  - From B05 (ADR-010): `/v1/admin/*` reachable only through the admin ingress. The public LB serves an
    allowlist of public prefixes matched on the normalised path, and refuses encoded `/` and `.`. The API also
    refuses percent-encoded admin paths. Consider a separate listener or mTLS for the admin app.
- From B06 (21 Nov 2026):
  - **Criterion 5 gap** (`docs/tasks/B06/report.md`): on the development laptop (Docker Desktop, ~0.35 ms per
    statement) the bid transaction holds the drop row ~4–5 ms and the p95 < 5 ms target (lock wait included)
    is missed at 200 bids/s. Measure on the target hardware first (`tests/concurrency/test_bid_perf.py`,
    `DROP_PERF_RATE`/`DROP_PERF_S`). If it still misses: run the API on several processes, then consider a
    PL/pgSQL locked section (one round trip; needs golden-CSV parity tests for the clock and hash-chain logic
    it would duplicate) or raw asyncpg on the hot path.
  - `TRUSTED_PROXY_IPS` = the load balancer only (replaces "uvicorn `--forwarded-allow-ips`": uvicorn runs with
    `--no-proxy-headers` and the app reads the header, ADR-011). Tune the ADR-011 limits under load; during a
    Redis outage each process limits on its own (N processes → N× a limit).
  - Wire `app.modules.bids.interface.add_observer` to OpenTelemetry (lock wait, hold, tx time, rejections per
    code). B09l: one `BidTimings` per try; bid latency panels use `request_ms` (earlier tries and pauses
    included), not `tx_ms`; it still leaves out the router's two limit calls and the pre-checks, so it stays
    below HTTP latency. Alert on the `BUSY` rate and on `RETRY_LIMITED` (the per-user bid limit refused a busy
    bid's retry), with no per-user labels.
  - From B09l's reviews: a label-free counter for join-gate refusals (they're 503 `INTERNAL`, so a 5xx SLO counts
    double taps); a capacity line for many accounts' joins, each with a busy wallet, overlapping their
    `FOR SHARE` on one SCHEDULED drop (a new `FOR SHARE` doesn't queue behind a waiting `FOR UPDATE`, so about
    50 such accounts could starve a postpone or cancel; the start is protected by the peek after `start_at`).
  - The rate-limit items ADR-011 defers: failure-counted login limits per IP, a per-IP share of the telebirr
    in-flight cap, answering NOT_REGISTERED without the drop lock, a single half-open Redis probe.
  - Money hardening (B06 money review L4): a `BEFORE INSERT` trigger on `bids` checking the debit/token link
    (BALANCE: a BID_DEBIT of the same user, `ref_id = NEW.id`, amount `-fee`; FREE_TOKEN: the bidder's token,
    `used_bid_id = NEW.id`; the fee = `ladder[bid_number]`), if the hot-path budget allows it. The nightly
    invariants (`bid_debit_link`, `bid_fee_wrong`, `free_token_link`) detect it today.
- From B07 (21 Nov 2026):
  - Close latency here: p95 70 ms over 100 drops (spread deadlines), 146 ms for 100 drops sharing one deadline
    (`build/close_latency.json`). Measure on the target hardware, and the close drift alert (TDD §10.2) from
    `drop.closed` audit `driftMs`.
  - A cancel or postpone runs in one transaction (TDD §5.3): 50 bidders / 189 refunds took ~0.7 s for the whole
    approve request here. It locks every refunded wallet until commit; at launch size measure it, and if needed
    batch it (CANCELLED first, refunds per user batch, idempotent per debit).
  - Chaos: kill the engine (`tests/concurrency/test_engine_failover.py` does it with SIGKILL), fail over
    Postgres (the leader's lock session dies: it steps down; the standby takes over), restart Redis (events wait,
    closes don't). The engine must connect without a transaction-mode pooler (`infra/README.md`).
  - Purge published outbox rows (a worker job), and OpenTelemetry on the engine (actions, BUSY, drift, relay lag).
  - A refund can't push a balance past the ETB 2,000 hard ceiling (DB CHECK): if one would, the whole cancel or
    postpone fails. Very unlikely (top-up cap + monthly limit); decide whether to handle it.
  - Money hardening to consider next to the bid ↔ debit trigger: a `BEFORE INSERT` trigger refusing a
    `DROP_CANCEL_REFUND` / `ENTRY_FEE_REFUND` outside a cancelled / postponed drop (the B07 invariant
    `refund_without_cancel` detects it nightly; a trigger needs the older wallet tests' synthetic refs replaced).

- From B09 (22 Nov 2026, ADR-015):
  - **Launch blockers for `TOPUP_ENABLED`:** `docs/telebirr.md` Q2–Q5 answered and `RealTelebirr` built against
    them; then the TDD §10.3 payment list rerun on telebirr's testbed. Everything in B09 is proven on our mock.
  - **B09 merged partial.** Launch blockers: B09b, B09d, B09e, B09f, B09g, B09h and B09i for `TOPUP_ENABLED`, B09c for
    `PAID_BIDDING_ENABLED`, B09d before the webhook URLs are public (done 23 Nov 2026; B09m holds what its review
    left, none of it reachable from the webhook). (B09a is superseded by B09g.)
  - **Launch blockers from ADR-016 (no returns):** a legal check of a balance that can't be withdrawn, telebirr's
    agreement (Q4), the notice before paying, and a new consent version for the changed terms.
  - **Launch blockers from the B09 reviews:** Q2b (telebirr honours the 15-minute order expiry), Q3a (answers
    signed and bound to our request), and an ingress allowlist for `/v1/webhooks/telebirr/*` (Q3b).
  - Nothing books an `ADMIN_ADJUSTMENT` credit today: whoever adds that route must count waiting and open top-ups
    against the cap too (`topups.interface.topups_now`).
  - Alert when a host's clock and the database's differ by minutes: over 5 minutes, every notify looks future-dated.
  - Redis: separate credentials for the worker, with `arq:*` denied to everyone else (`infra/README.md`).
  - Runbook "payment mismatch": one entry per `finance_cases` kind (`app/modules/topups/cases.py`).
  - Alerts: worker or Redis down (payments wait), `topups.reconcile_backlog` (the oldest due order is more than
    2 minutes late), age of the oldest waiting payment that fits (`topup_waiting_with_room`), the count of cases.
  - The case left of the B07 note below (a refund can't push a balance past ETB 2,000) is refunds of spends alone:
    no credit of new money passes ETB 1,000, also a waiting one (ADR-016).
  - Retention of `payment_events` bodies (personal data in an append-only table): needs a legal answer.
  - Load: reconciliation runs `RECONCILE_CONCURRENCY` (24) calls at once. Check it against a real
    notify outage and telebirr's real latency and rate limits.
  - `payment_events` growth (B09d, measured): 1,233 bytes an unverified row, 213 MB a day at the global limit,
    N × that with N API processes while Redis is down, at most 4 rows a signed message. Size the disk and the
    retention decision (above) for it, and route the alert `unverified webhook bodies growing`.

- Observability: OTel traces on bid path, Grafana dashboards + alerts from TDD §10.2.
- Runbooks in `docs/runbooks/` (engine failover, payment mismatch, cancel a drop, restore backup).

## Acceptance criteria
1. All TDD §10.1 targets met or a written gap plan.
2. Every chaos scenario ends with zero invariant violations.
3. Runbooks reviewed by Bereket.
4. The B04 launch blockers are closed. The signup burst gives no 5xx other than 503 + `Retry-After`, and the drop's bid p95 stays within target. If the audit lock is the bottleneck, the gap plan moves consent and reuse audits to the outbox.

- From the B07 reviews (21 Nov 2026):
  - Alert on `engine_work_overdue` (a standby sees work overdue > 10 s: a hung leader, or an action failing every
    tick) and on repeated `engine_action_failed` for one drop. Known case: a postpone or cancel whose refund would
    push a balance past the ETB 2,000 hard ceiling fails every tick (a cancel answers 409 `BALANCE_CAP` to the
    approving admin); the drop stays SCHEDULED with its fees held until someone acts.
  - Optional: a 0005-style trigger that `deadline_at` never decreases (today the code and `core.clock` keep it so;
    test helpers that backdate times would need the migrator role).
  - Redis TLS (`rediss://`) for the private `user:<id>` events if Redis is reachable beyond the app's network.

- From B08 (22 Nov 2026):
  - Fan-out here: 5,000 sockets on one drop at 50 bids/s, one gateway process → commit → client p95 387 ms (p50
    185, p99 442), a third of a core (`build/gateway_fanout.json`). Rerun `tests/concurrency/
    test_gateway_fanout_load.py` at 20,000 sockets and 200 bids/s (`DROP_FANOUT_SOCKETS`, `DROP_FANOUT_RATE`,
    `DROP_FANOUT_S`, `DROP_FANOUT_CLIENTS`, `DROP_FANOUT_GATEWAYS` for two or more gateway processes) on the target
    hardware. If CPU runs short: frame each message once and write the same bytes to every socket.
  - Chaos: kill a gateway (every client reconnects with a new ticket: a `POST /live/ticket` storm, rate limited
    per user; snapshots are shared per drop, `you` reads are not); restart Redis (each gateway resyncs within
    `GATEWAY_FEED_GRACE_MS` or closes everyone with 1013); a Redis `client-output-buffer-limit pubsub` cut.
  - The load balancer: WebSocket upgrade on `/v1/live`, an idle timeout above uvicorn's 20 s ping, `/readyz` as
    the health check (503 while a gateway's feed is down), `LIVE_WS_URL` = the public `wss://` URL.
  - OpenTelemetry for the gateway: sockets, subscriptions, fan-out lag (relay publish → send), coalescing ratio,
    resyncs, close codes, `live_slow_client_closed`, ticket issue/redeem failures.
  - Ticket storms: 5,000 connects took 0.8 s here with `LIVE_REDIS_TIMEOUT_MS` 1 s (at the limiter's 100 ms, 70
    of 5,000 redemptions timed out). Check it at 20,000.
  - Security review leftovers (B08 plan D37, D38): a per-IP cap on anonymous spectator sockets at the edge (set
    generously: carrier NAT puts many users behind one IP); a column-restricted gateway role, so the internet-
    facing process can build masks without being able to read MSISDNs, names or birth dates (a migration plus
    ops: grant column-level SELECT, or read through a view that only exposes the mask inputs); an alert on
    `live_session_check_failed` (a failed recheck closes nobody, so ended sessions stay connected until one
    succeeds).
