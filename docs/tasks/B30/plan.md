# B30 plan (part A): the gateway's stuck socket path, a health check that sees it, the drops explained

**auto-approved** (`/task B30 auto`, started by /pm in chain mode, 3 Dec 2026). The D-answers in §3 are the
recommended ones (the project-lead's scope brief and this plan), taken under **the owner's standing approval
(27 Nov 2026)**; none weakens a protection (§3 says why for each).

Branch `task/B30` from `main` `a43ddc7` (contract 0.13.34, migration head 0023). **No contract change** (1013 is
already "couldn't reach its database or Redis: reconnect with backoff", `ws-events.schema.json` line 5; the
gateway's HTTP routes are not in `openapi.yaml`), **no migration, no golden file, no flag, no money path.**

**The owner's log:** asked on 3 Dec 2026; none was saved. The diagnosis works from the code and a local
reproduction (§1).

**Gates** (the owner's rule: no `make gate` / `make perf` / `make verify` for now): `make check`, the task's own
tests, and the gateway's slow tests by file (§6). `make gate` and `make perf AB=main` are **owed** in BACKLOG §3
(the gateway, `app/modules/live` and `app/shared/config.py`'s gateway settings are perf paths). Reviews:
concurrency-clock (the bounds, the probe task, cancellation and the connection thrown away), security-privacy
(a new unauthenticated route on a public URL; the new log lines).

## 1. Diagnosis (evidence first)

**Reproduced on `main`'s code** (`tests/_tcp_proxy.py` gains `stall()`: every forwarded connection open now stops
forwarding both ways and is never closed, as a pooled connection whose peer vanished without a reset, or a hung
server; new connections still work, as Postgres itself was up). The gateway's read-only engine goes through the
proxy; a player subscribes once (the pool warms), the proxy stalls, then:

| What | On `main` (3 Dec 2026, this Mac) |
|---|---|
| The admitted socket sends `sub` for a second drop (its snapshot read takes the dead pooled connection) | **nothing for 60 s**: no snapshot, no close; **30 pongs** (the receive loop answers pings) |
| A new socket subscribes the same drop | **nothing for 20 s**: it waits on the same hung read (the hub shares one read per drop) |
| A socket on another drop | snapshot after 0.3 s (a fresh pooled connection) |
| `/healthz`, `/readyz` | **200, 200** |
| The pool | 1 connection checked out for good |
| (Other order) the dead connection taken by a connect's session check | closed 1013 after 22 s (B21g's 20 s bound + 2 s cleanup), then the pool healed |

That is the 2 Dec report: sockets accepted, nothing sent, both checks 200, a restart fixes it (a new pool).

**Where a socket can wait without a bound** (`main`): `DbLiveSource.snapshot`, `.you`, `.registered_count`,
`.sample_clock` and the recheck's `.live_sessions` (`source.py`): only the server's `statement_timeout` (5 s),
which can't end a wait on a connection the server never answers. asyncpg sets no TCP keepalive, and
`pool_pre_ping`'s ping has no timeout. Every other step on the path is bounded: the ticket redeem
(`LIVE_REDIS_TIMEOUT_MS`), the feed's SUBSCRIBE write (redis-py's `socket_timeout`, 2 s) and its confirmation
(2 s), the connect's session check (20 s). The hub's single-flight read (`Hub._snapshot`) turns one hung read into
a silent drop for every socket that subscribes it until a message moves the epoch.

**Also found:** SQLAlchemy 2.1's `AsyncConnection.__aexit__` runs `close()` to the end even after a cancel
(`_run_to_completion`), so an `asyncio.timeout` around `engine.connect()` returns only once the cleanup does
(measured: +2 s, the asyncpg dialect's `close(timeout=2)` before `terminate()`). The bound below therefore stops
**waiting** at the deadline and lets the cleanup finish on its own.

**Still a guess** (no log): what killed the pooled connection on Render (an idle connection dropped without a
reset by the network or the free Postgres, or a Postgres restart's half-closed socket). The fix doesn't depend on
which.

## 2. What changes
- **Every DB read on a socket's path is bounded** (`source.py`): `DbLiveSource` runs each read (snapshot, `you`,
  recount, session checks, clock sample, the probe's read) as its own task, permit wait included, and stops
  waiting after `GATEWAY_READ_TIMEOUT_S` (new setting, default 10 s): it cancels the task and raises
  `ReadTimeoutError`; the task's cleanup (SQLAlchemy invalidates the cancelled connection) goes on alone, so the
  pool heals without a restart. A caller that is cancelled cancels its read. The hub already closes a socket
  whose snapshot or `you` read failed with 1013 (`live_snapshot_failed`), every socket sharing the read too; the
  recount falls back to the count received; the clock keeps its estimate; the recheck closes nobody.
- **The gateway's engine** takes `DB_POOL_TIMEOUT_S` and `DB_CONNECT_TIMEOUT_S` (2 s each, as the API) instead of
  SQLAlchemy's 30 s and 10 s (`gateway.build_resources`).
- **A self-probe** (`app/modules/live/health.py`, new): every `GATEWAY_PROBE_S` (5 s) the steps a socket takes:
  the feed is up; a Redis round trip on the ticket store's pool (`TicketStore.ping`: `PING`, never a ticket key,
  bounded by `LIVE_REDIS_TIMEOUT_MS`); a read through the snapshot path (`LiveSource.probe`: a snapshot permit,
  the pool, a REPEATABLE READ READ ONLY transaction, `SELECT 1`, bounded as above). The whole check has its own
  bound. It runs once in the lifespan before the gateway serves, then as a task (stopped at shutdown like the
  clock sync). Each failure logs `live_probe_failed` (`step`, `failing_for_s`, `safe_error_fields`); the first
  pass after failures logs `live_probe_recovered`; the stuck window passing logs `live_stuck` once.
- **`/readyz`** (routing): 503 also while the last check failed or is overdue (its loop hung), besides the feed
  and the 95 % cap. **`/livez`** (new; restart): 503 only when no check has passed for `GATEWAY_STUCK_AFTER_S`
  (30 s; counted from the start until the first pass); answers from memory, body `{"status": "ok" | "stuck"}`.
  **`/healthz`** unchanged (constant: the process answers).
- **`render.yaml`**: the gateway's `healthCheckPath: /livez`; the worker's `maxShutdownDelaySeconds: 30` pinned
  (backlog row, B28 NIT 8: the launcher's 25 s grace sits under it). The API keeps `/healthz`.
- **Loop stalls logged** (`health.py` `run_loop_watch`): a 0.5 s ticker; a wake-up 1 s or more late counts as a
  stall; at most one `live_loop_stalled` line per 10 s (`stalls`, `max_ms`). Cheap, and the instrument part B
  needs to measure the free plan's 0.1 CPU against the client's 4–6 s pong rule (§5).
- **Settings** (`app/shared/config.py`): `GATEWAY_READ_TIMEOUT_S` (10 s, 0.1–60), `GATEWAY_PROBE_S` (5 s,
  0.1–60), `GATEWAY_STUCK_AFTER_S` (30 s, 1–600); checked: the stuck window must exceed one probe interval plus
  the probe's bound (else one slow check would read as stuck). `.env.example`'s list.
- **Docs:** ADR-014 amendment (B30: bounded reads, the probe, `/livez`); `app/modules/live/README.md`;
  `infra/README.md` "Live gateway" (three checks; an LB routes on `/readyz`, a supervisor restarts on `/livez`);
  `docs/runbooks/render-staging.md` ("the live room shows offline" row; the health path; "quiet spell" row kept).
- **Tests:** `tests/_tcp_proxy.py` `stall()` / `unstall()`; `tests/_gateway.py`'s `hub_ready` waits for the
  first passing check too.

Not changed: `sessions.READ_TIMEOUT_S` (20 s) stays as the outer layer of the connect's batch (the read itself is
now bounded at 10 s); the shared `sample_db_clock` (backlog row; the API's copy is the HTTP stack's perf path);
`LOBBY_TICK_MS` as a setting (not on the stuck path; re-pointed at close); uvicorn's WS ping (20 s / 20 s).

## 3. D-decisions (recommended answers, taken)
- **D1, what Render checks: A.** A new `/livez` (stuck only) for Render; `/readyz` stays the routing check (now
  with the probe); `/healthz` constant (compose and the infra docs use it). *B:* make `/healthz` deep (no plain
  liveness left). *C:* point Render at `/readyz`: it would restart at the socket cap and on every feed blip.
  Rejected. Protection: none weakened (Render restarted nothing before).
- **D2, how the check knows: A.** A background probe of the socket's steps, bounded; the routes read its state.
  *B:* probe per request (a request would wait on I/O; Render's 5 s check timeout).
- **D3, no restart loop on a blip: A.** `/livez` 503 only after 30 s with no passing check. Render stops routing
  after 15 s of failed checks and restarts after 60 s (render.com/docs/health-checks), so a failure shorter than
  ~90 s never restarts the gateway, and a stuck gateway is replaced within ~1.5 min. A long Postgres or Key Value
  outage does restart it (harmless: it can't serve then; its start waits for the database). *B:* 60 s.
- **D4, the bounds: A.** One setting, `GATEWAY_READ_TIMEOUT_S` = 10 s, on every read (permit wait included),
  waiting stops at the bound, the connection thrown away; the engine's pool and connect timeouts from the API's
  settings (2 s). The client gives up on a `sub` after 5 s anyway (drop-frontend `LIVE_TIMING.snapshotWaitMs`);
  10 s leaves a connect storm's queue room (B21g). No client-side TCP keepalives: the bound covers a hung
  connection whatever its cause. *B:* constants.
- **D5, split: A.** Part A here (spec scope 1, 2, 4, and scope 3's explanation from the code, Render's docs and
  the client's rules, plus the stall log). Part B (B30a, written at close): measure the drops on staging after
  this deploys (the stall log, drop-frontend's client log of close codes and pong gaps), then recommend.

## 4. Doc notes (none is a disagreement between two docs on a rule, so none stops the task)
1. `render.yaml` points Render at `/healthz`, which our docs call liveness only (gateway docstring, the module
   README, `infra/README.md` 113–114, `infra/deploy/nginx/README.md` 99–100: "a production LB should check
   `/readyz`"). Render has one check that both stops routing (15 s) and restarts (60 s). D1 resolves it; the docs
   are updated.
2. ADR-014 (B21g amendment) and `sessions.py` bound the connect's session read only; the other reads had none.
   ADR-014 gets a B30 amendment.
3. `sessions.READ_TIMEOUT_S` = 20 s was reasoned from a 10 s connect and two 5 s statements. With 2 s connect and
   pool timeouts and the read bounded at 10 s it stays valid as an outer layer: unchanged.
4. The spec's "Depends on" and scope 1 name the owner's saved log: none exists (the owner, 3 Dec 2026).
5. `infra/README.md` 113 asks for an LB idle timeout above uvicorn's 20 s ping; Render states no proxy idle
   timeout and no maximum WebSocket duration (render.com/docs/websocket). The client pings every 2–5 s.

## 5. Scope 3: the dropped sockets (from the code, Render's docs and the client; measured in part B)
The client (drop-frontend `packages/live/src/client.ts` `LIVE_TIMING`) replaces a socket after 2 unanswered pings
(4 s at the 2 s cadence), 6 s without any message, or a `sub` unanswered for 5 s; the server answers a ping on the
receive loop at once. So a replaced socket means the gateway (or the path to it) was silent for 4–6 s. Candidates:
- **The free plan's CPU (0.1 CPU, render.com/docs/free):** a CFS share that small stalls the event loop for
  seconds under any burst (a reconnect's snapshot reads, JSON, TLS on the proxy side is Render's). Most likely;
  the stall log (§2) measures it. The runbook already moves the gateway to `0.5c-512mb` before a demo.
- **Sleep after 15 min idle:** WebSocket messages count as traffic (render.com/docs/free) and the client pings
  every 2–5 s while a page is open, so not during a live drop.
- **Render's proxy:** no maximum duration, no stated idle timeout, keepalives left to the app (render.com/docs/
  websocket); our pings are far inside any plausible idle limit. Unlikely.
- **The hub's slow-client close (1013 at 256 queued messages):** not at staging's handful of sockets; it logs
  `live_slow_client_closed`.
- **The 17 s frozen clock:** one replace (6 s) plus a reconnect (backoff 0.5 s, `POST /live/ticket` on the free
  API, the WS open, a `sub` whose snapshot exceeded 5 s and was replaced again) fits; a guess until part B.

## 6. Acceptance criteria → tests
| # | Criterion | Test(s) |
|---|---|---|
| 1 | On `main`, a socket whose snapshot read meets a hung pooled connection gets nothing and stays open while both checks say 200 | the §1 run (report); criterion 3's test fails on `main` |
| 2 | Every `DbLiveSource` read stops waiting at `GATEWAY_READ_TIMEOUT_S` (permit wait included), even when its cleanup takes longer; a cancelled caller cancels its read | `tests/unit/live/test_bounded_reads.py` (new): `test_a_read_that_never_ends_raises_at_the_bound`, `test_the_caller_does_not_wait_for_a_slow_cleanup`, `test_a_cancelled_caller_cancels_its_read`, `test_a_permit_wait_counts_toward_the_bound`, `test_a_read_within_the_bound_returns_its_value` |
| 3 | A hung snapshot read closes its socket and every socket sharing it with 1013 within the bound; the next `sub` of that drop is served (the dead connection thrown away, no restart) | `tests/integration/test_gateway_stuck.py` (new): `test_a_hung_snapshot_read_closes_1013_and_the_pool_heals` |
| 4 | A hung `you` read closes 1013 too; the recount and the clock sample keep going on a failure | `tests/unit/live/test_hub.py`: `test_a_failed_you_read_closes_1013`; existing recount and clock-sync failure tests |
| 5 | The probe: feed, ticket-store Redis, snapshot-path read, each bounded; `/readyz` 503 while the last check failed or is overdue; one check runs before the gateway serves | `tests/unit/live/test_health.py` (new); `tests/unit/test_gateway_ws.py`: `test_readyz_follows_the_probe`, `test_the_first_probe_runs_before_serving` |
| 6 | `/livez` 503 only after `GATEWAY_STUCK_AFTER_S` with no passing check; 200 through a shorter failure; from memory; status only | `tests/unit/live/test_health.py`: `test_stuck_only_after_the_window`, `test_a_blip_never_reads_as_stuck`, `test_a_hung_check_reads_as_overdue_then_stuck`; `test_gateway_ws.py`: `test_livez_body_is_status_only`, `test_gateway_routes_are_allowlisted` |
| 7 | End to end: a hung database → `/readyz` 503 at the next check, `/livez` 200 inside the window and 503 after it, both 200 once the probe passes; Redis down → `/readyz` 503, `/livez` 200 inside the window | `tests/integration/test_gateway_stuck.py`: `test_checks_follow_a_hung_database`, `test_checks_follow_redis_down` |
| 8 | Render checks `/livez` on the gateway, `/healthz` on the API; the worker's shutdown delay is pinned at 30 s | `tests/unit/test_render_blueprint.py`: `test_every_service_runs_the_launcher` (changed), `test_the_worker_pins_its_shutdown_delay` |
| 9 | The gateway's engine uses `DB_POOL_TIMEOUT_S` / `DB_CONNECT_TIMEOUT_S` | `tests/unit/test_gateway_ws.py`: `test_the_gateway_engine_takes_the_pool_timeouts` |
| 10 | Loop stalls are logged at most once per interval with their count and worst lag | `tests/unit/live/test_health.py`: `test_loop_stalls_are_logged_once_per_interval` |
| 11 | Settings: defaults, bounds, the stuck window above a probe interval plus its bound | `tests/unit/test_shared_basics.py` (or the settings test file): `test_gateway_probe_settings` |
| 12 | No PII in the new lines: step names and `safe_error_fields` only | `tests/unit/live/test_health.py`: `test_probe_failure_log_names_the_step_only` |
| 13 | Runbook, ADR-014, module README, infra README, `.env.example` | review; `make check`'s doc checks |

New clock reads or deadlines in tests follow B13a: fake clocks, zero-second bounds ("data", as B21g's), or
entries in `tests/meta/timed_in_verify.py` with their margins (`python -m tools.timing_scan`).

**Slow tests by file:** `test_gateway_stuck.py` (new), `test_gateway_live.py`, `test_gateway_feed.py` (the
proxy changes), `test_gateway_sessions.py`, `test_live_ticket_api.py`, `test_live_reads.py`,
`tests/meta/test_gateway_readonly.py`.

## 7. Backlog rows taken
- §4 No task yet: pin `maxShutdownDelaySeconds` (B28 NIT 8): done here (render.yaml changes).
- §4 No task yet: the gateway's clock sample has no time bound (B18): the bound only (`source.sample_clock`); the
  shared `sample_db_clock` stays a row.
- §2: the owner's "save the gateway log" row: closed (none was saved).

## 8. Risks
- **Cancelling mid-query.** The read's cleanup runs after the caller has moved on; if it hung forever its permit
  would stay taken. Shown not to happen (asyncpg's dialect terminates after 2 s; the integration test checks the
  pool heals), and if it did, reads would fail at the bound, the probe would fail and `/livez` would restart it.
- **A shared read failing closes every socket on it at once**: they reconnect together with the client's backoff
  (contract). Tested in criterion 3.
- **Restarts:** only after 30 s + Render's 60 s with no passing check; a long outage restarts the gateway (D3).
- **The probe's load:** one Redis `PING` and one `SELECT 1` transaction per 5 s per gateway; staging's pool is
  4 + 3 (+3) of the free Postgres's 100.
- **Readiness got stricter:** `/readyz` now also fails while a check fails. Only an LB uses it (none on Render);
  the gateway's own admission doesn't read it.
- **Perf:** the bound adds a task per read (the snapshot single-flight already makes one). `make perf AB=main`
  owed (§3).
