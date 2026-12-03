# B30 report (part A): the gateway's stuck socket path, a health check that sees it, the drops explained

Branch `task/B30`, cut from main `a43ddc7` in worktree `agitated-heyrovsky-2c656a`, started by /pm in chain mode.
**No contract change** (1013 is already "couldn't reach its database or Redis: reconnect"), **no migration**
(head stays 0023), no golden file, no flag, no money path. Plan auto-approved under **the owner's standing
approval (27 Nov 2026)**; no D-answer weakens a protection. Not pushed, not merged.

**The owner's log:** asked on 3 Dec 2026; none was saved. The diagnosis below is from the code and a local
reproduction.

## 1. Diagnosis

**Cause, reproduced:** a database read on a socket's path had no client-side bound. When a pooled connection
stops answering (its peer gone without a reset, or a hung server), the snapshot read waits forever: the server's
`statement_timeout` can't end it, asyncpg sets no TCP keepalive, and `pool_pre_ping`'s ping has no timeout. The hub
shares one snapshot read per drop, so every socket that subscribes that drop waits on the same hung read. The
sockets stay open, the receive loop keeps answering pings, nothing else is sent, and `/healthz` (a constant) and
`/readyz` (the feed and the socket cap) both say 200.

Reproduced on `main`'s code with `tests/_tcp_proxy.py`'s new `stall()` in front of the gateway's read-only engine
(3 Dec 2026, this Mac):

| What | On `main` |
|---|---|
| An admitted socket subscribes a second drop; its snapshot read takes the dead pooled connection | **nothing for 60 s**: no snapshot, no close, **30 pongs** |
| A new socket subscribes the same drop | **nothing for 20 s** (it waits on the same read) |
| A socket on another drop | snapshot after 0.3 s (a fresh connection) |
| `/healthz`, `/readyz` | **200, 200** |
| The pool | one connection checked out for good |
| The dead connection taken by a connect's session check instead | 1013 after 22 s (B21g's 20 s bound + 2 s cleanup); then healed |
| `test_a_hung_snapshot_read_closes_1013_and_the_pool_heals` (criterion 3) on `main` | **fails**: `wait_closed(within=10)` times out (the socket never closes) |

That matches drop-frontend's report: sockets accepted, nothing sent, both checks 200, a restart (a new pool) fixed it.

**Also found:** SQLAlchemy 2.1's `AsyncConnection.__aexit__` finishes `close()` even when cancelled
(`_run_to_completion`). So `asyncio.timeout` around `engine.connect()` returns only when the cleanup does; on a
dead connection that is the asyncpg dialect's `close(timeout=2)` before it terminates. The bound therefore stops
*waiting* at the deadline and lets the cleanup finish on its own.

**Still a guess (no log):** what killed the connection on Render. Candidates: an idle pooled connection dropped
without a reset by Render's network or the free Postgres, or a Postgres restart or maintenance (render.com/docs/free:
the free database "might restart" at any time). The fix doesn't depend on which.

## 2. What changed
- **Every read on a socket's path is bounded** (`app/modules/live/source.py`). `bounded()` runs each
  `DbLiveSource` read as its own task, permit wait included: snapshot, `you`, recount, the connect and recheck
  session reads, the clock sample, and the probe's reads. The caller stops waiting after
  `GATEWAY_READ_TIMEOUT_S` (new, 10 s): the task is cancelled and `ReadTimeoutError` (a `TimeoutError`) is
  raised. `live_read_timeout` is logged at most once per 10 s per read, with the count. The hub was unchanged
  except `wait_ready`: it already closes a socket whose snapshot or `you` read fails with 1013, and every socket
  sharing the read with it.
- **The cancelled read's cleanup is bounded too** (review MAJOR 1). The gateway's engine sets asyncpg's
  `command_timeout` to 5 s, the server's `statement_timeout`. Without it, any of these could wait forever on a
  dead connection and keep the read's permit: the ROLLBACK on close, the pre-ping's rollback, the wait for a
  cancel to be acknowledged, and `close()` itself. In asyncpg 0.32 a statement's timeout falls back to
  `command_timeout` (`_get_timeout_impl`), the cancel wait takes the statement's timeout
  (`_wait_for_cancellation(timeout)`), `close()` runs under one `compat.timeout`, and the CancelRequest is
  bounded by `command_timeout`. asyncpg 0.31 waits on the cancel and in `close()` with no bound, so
  `pyproject.toml` now requires `asyncpg>=0.32` (the lock already had 0.32.0; only its specifier line moved).
  SQLAlchemy then throws the connection out of the pool, so the next read gets a fresh one.
  The task stays in `_abandoned` until its cleanup ends; shutdown waits up to 3 s for those before disposing the
  pool (`DbLiveSource.aclose`).
- **The gateway's engine** takes `DB_POOL_TIMEOUT_S` and `DB_CONNECT_TIMEOUT_S` (2 s, as the API) instead of
  SQLAlchemy's 30 s and 10 s.
- **The self-probe** (`app/modules/live/health.py`, new): `SocketPathProbe.check` runs the steps a socket takes:
  - the feed is up;
  - a `PING` on the ticket store's pool (`TicketStore.ping`, never a ticket key);
  - the session path (the connects' checks and the recheck; review MAJOR 1, security MINOR 1), by evidence: it
    fails when both session permits are taken and none came back for twice the read bound
    (`DbLiveSource.sessions_wedged`). It takes no permit itself, so the recheck keeps its own (the re-read's
    MINOR);
  - a read through the snapshot path (a snapshot permit, the pool, a REPEATABLE READ READ ONLY transaction,
    `SELECT 1`).

  The snapshot-path read is skipped while every snapshot permit is taken and a snapshot or `you` read succeeded
  within the bound (`DbLiveSource.storm_served`, review MINOR 3). That is a storm being served, and queueing
  would measure the queue. Each step is bounded, and so is the whole check (`Settings.gateway_probe_timeout_s`:
  12 s by default). It runs once in the lifespan before serving (after waiting at most that long for the feed:
  `Hub.wait_ready`), then every `GATEWAY_PROBE_S` (5 s), every second while failing. It logs:
  - `live_probe_failed` (step, `failing_for_s`, `failures`, `safe_error_fields`): the first of a spell at once,
    then at most once per 10 s;
  - `live_probe_recovered`;
  - `live_stuck` once per spell (also from `/livez` if the window passed between checks).
- **Three checks:** `/healthz` is unchanged (constant). **`/readyz`** (routing) now also needs a passing probe
  that ended within one interval plus one bound. **`/livez`** (new, Render's check) answers 503 `{"status":
  "stuck"}` only once no probe has passed for `GATEWAY_STUCK_AFTER_S` (30 s), and 200 `{"status": "ok"}`
  otherwise. All three answer from memory.
- **Loop stalls** (`StallMeter`, `run_loop_watch`): a 0.5 s ticker; a wake-up at least 1 s late counts as a stall;
  at most one `live_loop_stalled` line (`stalls`, `max_ms`, `window_s`) per 10 s.
- **Settings:** `GATEWAY_READ_TIMEOUT_S` (10 s), `GATEWAY_PROBE_S` (5 s), `GATEWAY_STUCK_AFTER_S` (30 s). Settings
  refuse to load unless the stuck window exceeds one interval plus one probe's bound. `.env.example` lists them.
- **render.yaml:** the gateway's `healthCheckPath: /livez`. The worker's `maxShutdownDelaySeconds: 30` is pinned
  (backlog row, B28 NIT 8).
- **Docs:** ADR-014's B30 amendment; `app/modules/live/README.md`; `infra/README.md`; `infra/deploy/nginx/README.md`;
  `docs/runbooks/render-staging.md` (the smoke checks for `/livez` and `/readyz`, B30's deploy note, and the "live
  room shows offline" row).
- **Tests:** `tests/_tcp_proxy.py` gains `stall()` / `unstall()`. `tests/_gateway.py`'s `hub_ready` also waits for
  a passing probe. In `tests/unit/live/fakes.py`, `FakeSource` gains `probe`, `fail_you` and `fail_probe`, and a
  held read can fail on release. The new tests are in §3. Timing entries are in `tests/meta/timed_in_verify.py`
  (B13a).

## 3. Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| 1 | On `main`, a socket whose snapshot read meets a hung pooled connection gets nothing and stays open, both checks 200 | §1's table; criterion 3's test fails on `main` (`wait_closed` times out) |
| 2 | Every read stops waiting at `GATEWAY_READ_TIMEOUT_S`, permit wait included, even with a slow cleanup; a cancelled caller cancels its read; the cleanup itself is bounded (`command_timeout`) | `tests/unit/live/test_bounded_reads.py` (9: also the probe's session permit, the storm rule, the timeout log's rate); `test_gateway_ws.py::test_the_gateway_engine_takes_the_pool_timeouts` (`command_timeout` = 5 s = `statement_timeout`); test 3's run checks every abandoned cleanup ends |
| 3 | A hung snapshot read closes its socket and every socket sharing it with 1013 within the bound; the drop is served again without a restart, and no cleanup is left running | `test_gateway_stuck.py::test_a_hung_snapshot_read_closes_1013_and_the_pool_heals`: closed `[1013, 1013]` **1.0 s** after the `sub` (bound 1 s), every run (9), then served again and `cleanups_pending == 0`; `test_hub.py::test_a_failed_snapshot_read_closes_every_socket_sharing_it_1013` |
| 4 | A failed `you` read closes 1013; recount and clock keep going | `test_hub.py::test_a_failed_you_read_closes_1013`; the existing recount and clock-sync failure tests pass |
| 5 | The probe's steps, `/readyz` follows it, one probe before serving | `tests/unit/live/test_health.py` (each step, a hung check overdue); `test_gateway_ws.py::test_readyz_follows_the_probe`, `test_the_first_probe_runs_before_serving` |
| 6 | `/livez` 503 only after the window; 200 through a blip; status only | `test_health.py::test_stuck_only_after_the_window`, `test_a_blip_never_reads_as_stuck`, `test_a_hung_check_reads_as_overdue_then_stuck`; `test_gateway_ws.py::test_livez_body_is_status_only`, `test_gateway_routes_are_allowlisted` |
| 7 | End to end: hung database → `/readyz` 503, `/livez` 200 then 503 after the window, both 200 after; Redis down → `/readyz` 503, `/livez` 200 | `test_checks_follow_a_hung_database`: `/readyz` 503 with `/livez` 200 **0.70–0.74 s** after the hang (8 runs), stuck after the 4 s window, both 200 after `unstall()`; `test_checks_follow_redis_down`: `/readyz` 503 at 0.01 s, `/livez` 200, both back |
| 8 | Render checks `/livez` on the gateway, `/healthz` on the API; worker's shutdown delay 30 s | `test_render_blueprint.py::test_every_service_runs_the_launcher`, `test_the_worker_pins_its_shutdown_delay` |
| 9 | The engine's pool and connect timeouts | `test_gateway_ws.py::test_the_gateway_engine_takes_the_pool_timeouts` |
| 10 | Loop stalls logged once per interval; probe failures and read timeouts too | `test_health.py::test_loop_stalls_are_logged_once_per_interval`, `test_probe_failures_are_logged_once_per_interval`; `test_bounded_reads.py::test_read_timeouts_are_logged_once_per_interval_per_read` |
| 11 | Settings | `test_shared_basics.py::test_gateway_probe_settings` |
| 12 | No PII in the new lines | `test_health.py::test_probe_failure_log_names_the_step_only` (step, `failing_for_s`, error type; no message) |
| 13 | Docs | ADR-014, module README, `infra/README.md`, nginx README, runbook, `.env.example` (§2) |

### Runs (the owner's rule: no `make gate`, `make perf` or `make verify` for now)
- **After the re-read's fixes, on `05bf43f`:** `make check` **4,706 passed, 1 skipped**; the same 13
  slow files by file **128 passed**, exit 0; mypy strict on every changed file clean; `test_gateway_stuck.py` 3
  more runs (the second `sub` 0.1 ms after the first; closes at 1.0 s).
- **On `e320910`** (after the first review's fixes):
  - `make check`: **4,705 passed, 1 skipped** (126 s); ruff, format and import-linter green.
  - mypy strict on every file the branch changed: clean (`make check` checks only uncommitted files).
  - The slow tests by file, covering every file that uses the gateway rig, the TCP proxy or `db.connect_args`:
    **128 passed**, exit 0. The files: `tests/integration/test_gateway_stuck.py`, `test_gateway_live.py`,
    `test_gateway_feed.py`, `test_gateway_sessions.py`, `test_admin_sessions_revoke.py`, `test_api_startup.py`,
    `test_no_pii_in_logs.py`, `test_paid_play_guard.py`, `test_live_ticket_api.py`, `test_live_reads.py`,
    `test_db_helpers.py`, `tests/contract/test_b08_ws_messages_match_schema.py`,
    `tests/meta/test_gateway_readonly.py`.
- **Before the review fixes, on `5666ecc`:** `make check` 4,701 passed; the same files minus
  `test_db_helpers.py`: 120 passed.
- New unit files: `test_bounded_reads.py` (9) and `test_health.py` (15). Changed: `test_gateway_ws.py`,
  `test_hub.py`, `test_render_blueprint.py`, `test_shared_basics.py`. All run inside `make check`.
- `tools.timing_scan`: nothing unlisted; `tests/meta/test_b13_gate.py` passed.
- `test_gateway_stuck.py` alone: 16 runs in a row passed after one early failure that never came back. The
  hung-database test's final check now uses `wait_until`: a pooled connection still frozen costs one socket a
  1013, once.
- **Owed** (BACKLOG §3): `make gate` on the final commit; `make perf AB=main` (the gateway and `app/modules/live`
  are perf paths: `test_gateway_fanout_load.py`'s connect and snapshot, where each read now runs as its own task and
  the probe takes a snapshot permit every 5 s outside a storm); `make load SCENARIO=k`
  (concurrency MINOR 3: the connect storm with the new bounds); the new timing entries' `seen_ms` under a loaded
  `make verify` (measured here on this Mac at load 5–11).

## 4. Scope 3: the dropped sockets (explained; measured in part B)
The client (drop-frontend `packages/live/src/client.ts`, `LIVE_TIMING`) replaces a socket in three cases:
- 2 pings in a row go unanswered (4 s at the 2 s cadence);
- no message arrives for 6 s;
- a `sub` goes unanswered for 5 s.

The gateway answers a ping on the receive loop at once. So each of the ~6 replaced sockets in 13 minutes means the
gateway, or the path to it, was silent for 4–6 s. Ranked:
1. **The free plan's 0.1 CPU** (render.com/docs/free) is the most likely cause. A share that small stalls the
   event loop for seconds under any burst: the reconnects' snapshot reads, JSON, the probe now. Pongs come late,
   and the client's 4–6 s rule replaces the socket. `live_loop_stalled` now measures it on staging. **The owner
   decided on 3 Dec 2026 (via /pm, relayed by drop-frontend's PM): no gateway plan upgrade for now ("B31 only").**
   B30's fixes don't depend on the plan: the bounds, the probe and `/livez` work on the free instance (the probe
   costs one `PING` and two `SELECT 1`s per 5 s, the stall ticker a wake-up per 0.5 s). The free plan's share of
   the drops stays a recommendation for later, measured in B30a.
2. **The stuck read itself** before the restart: every `sub` there went unanswered for 5 s.
3. **Sleep after 15 min idle** is not the cause. WebSocket messages count as traffic (render.com/docs/free), and
   the client pings every 2–5 s while a page is open, so the service can't sleep during a live drop.
4. **Render's proxy** is unlikely. It has no maximum WebSocket duration and states no idle timeout; keepalives
   are the app's job (render.com/docs/websocket), and our pings are far inside any plausible limit.
5. **The hub's slow-client close** is not it. That close is 1013 at 256 queued messages, which doesn't happen with
   staging's handful of sockets, and it would have logged `live_slow_client_closed`.
6. **The 17 s frozen clock** fits one replace (6 s) plus a reconnect: backoff 0.5 s, `POST /live/ticket` on the
   free API, the WS open, and a `sub` whose snapshot took over 5 s and was replaced once more. A guess until part B.

**Part B (B30a)** measures this on staging after B30 deploys. It needs the gateway's `live_loop_stalled`,
`live_read_timeout` and `live_probe_failed` lines during a live drop, and drop-frontend's client log (each
replaced socket's close code and time, and the pong gaps). Then it recommends.

## 5. Deviations from the plan
- **Criterion 1's "fails on `main`"** ran in a temporary worktree of `main` with this branch's
  `tests/_tcp_proxy.py` and test 1 minus the three new settings (they don't exist on `main`): it fails at
  `wait_closed(within=10)`. The worktree is gone.
- **`Hub.wait_ready`** (not in the plan): the first probe waits, at most one probe's bound, for the feed's first
  connection, so `/readyz` is right from the first request. A gateway whose Redis is down at boot starts up to
  12 s later than before (it then serves, and refuses sockets with 1013 as before).
- **`/livez` also logs `live_stuck`** (`report_stuck`): with the window passing between two checks, or during a
  check that hangs, no failed check would log it. Once per stuck spell.
- **Shutdown** cancels the lifespan's background tasks (clock sync, recheck, probe, loop watch) instead of waiting
  them out: each may be mid-read, now bounded but up to 10 s.
- **Extra tests** beyond the plan's list: `test_a_reads_own_error_comes_out_as_it_is`,
  `test_a_failed_snapshot_read_closes_every_socket_sharing_it_1013`, `test_livez_without_a_lifespan_is_503`,
  `test_the_window_counts_from_the_start_until_the_first_pass`, `test_any_failed_step_fails_the_check`,
  `test_stuck_is_logged_once_when_livez_sees_it_first`.
- **`FakeSource`** can fail a held snapshot read on release (`fail_snapshots` read again after the gate); no
  existing test sets it while a read is held.

## 6. Reviews
Both read-only on `25d512e` (the machine was running slow tests; neither ran tests). The fixes are in `ecc97a1`
and `e320910`. /pm had concurrency-clock re-read those two (below); the re-read's own fixes are in `05bf43f`.
**No BLOCKER or MAJOR open.**

- **concurrency-clock's re-read** of `ecc97a1` and `e320910` (3 Dec 2026, read-only `git show`, no tests):
  **MAJOR 1 closed on the locked asyncpg 0.32.0; no BLOCKER or MAJOR.** Fixed in `05bf43f`:
  - **MINOR (MAJOR 1's floor):** `pyproject.toml` allowed `asyncpg>=0.30`. In 0.31, `query()` waits on
    `cancel_waiter` with no timeout, and so does `close()`, so a re-lock would bring the hang back. Now
    `asyncpg>=0.32` (uv.lock's specifier line only; it still resolves 0.32.0). §2's claim that
    `_get_timeout_impl` covers the cancel wait is corrected.
  - **MINOR (new):** the probe's session-permit read took one of the 2 shared permits, which broke "the recheck
    always has the other". With dead idle connections it held one for about 7 s per attempt, retrying every
    second. Now the probe takes no session permit: it checks the session path by evidence
    (`DbLiveSource.sessions_wedged`: both permits taken and none back for twice the read bound), and
    `test_the_probe_checks_the_session_path_without_a_permit` shows it never queues for one.
  - **NIT a** (the probe's bound allowed one read, but it made two): resolved, since the probe now makes one
    read.
  - **NIT c** (dead connections fail with asyncpg's own `TimeoutError` and logged only `live_snapshot_failed`):
    `live_read_timeout` now counts those too (`kind="statement"`;
    `test_a_statement_timeout_inside_a_read_is_logged_as_a_read_timeout`).
  - **NIT d** (`seen_ms=50` came from no source): test 1 now prints the gap between its two subs, 0.1 ms over
    3 runs, and its entry says so.
  - **NIT b declined:** setting the client's `command_timeout` 1 s above `statement_timeout`. The two timeouts
    racing is harmless: either ends the statement, and the client's costs one reconnect. One more second per
    dead connection, though, would make a whole staging pool (10 × 9 s) keep the probe failing past Render's
    60 s restart threshold.
  - **Checked fine:** permit and lock order, task leaks, a pooled connection's state after a timeout, `/livez`
    flapping, `e320910`'s entries.

- **concurrency-clock: 1 MAJOR, 5 MINOR, 3 NIT.**
  - **MAJOR 1:** a cancelled read's cleanup could still hang forever (the ROLLBACK on close, or the pre-ping's
    rollback waiting for the cancel, with no asyncpg timeout). That leaked the permit, and the probe never
    touched the session permits. **Fixed:** asyncpg `command_timeout` = 5 s on the gateway's engine, and the
    probe reads on a session permit. The overclaim in `source.py`, ADR-014 and plan §8 ("shown not to happen")
    is corrected in the ADR and the source.
  - **MINOR 2:** dead idle connections clear one per read. **Partly fixed**: now ~8 s each for the probe, 5 s
    ping + 2 s close + 1 s retry, against 11 s before. A whole staging pool of dead connections (up to 10) can
    still keep the probe failing about a minute (stuck from 30 s; Render restarts only after 60 s more of 503).
    The sockets' own reads clear connections in parallel. Draining the idle connections at the first dead one
    goes to §4 B30a.
  - **MINOR 3:** the probe queued behind a connect storm. **Fixed** (`storm_served`). `make load SCENARIO=k`
    stays owed (§3).
  - **MINOR 4:** shutdown. **Fixed:** `command_timeout` bounds `dispose()`'s closes, and `aclose` waits for
    abandoned reads. A pool of dead idle connections still closes one by one (5 s each) at shutdown, so a stuck
    gateway's restart may run into Render's 30 s SIGKILL. Harmless.
  - **MINOR 5:** log volume. **Fixed:** both lines are rate-limited.
  - **MINOR 6:** test margins. **Fixed:** the window is 4 s and the guards are at least 5×; test 1 is listed as a
    race.
  - **NITs 7, 8, 9:** **fixed.**
  - **Confirmed:** `bounded()`'s paths, the hub's shared read, every other wait on the path bounded, the probe's
    arithmetic, the proxy's stall model, rule 2 untouched.
- **security-privacy: 0 BLOCKER, 0 MAJOR, 1 MINOR, 3 NIT.**
  - **MINOR 1:** the probe skipped the session permits. **Fixed** with MAJOR 1.
  - **NIT 2:** `/readyz` and `/livez` are public on Render staging, and nginx denies them in production. No
    change.
  - **NIT 3:** the probe queuing behind a storm could restart a busy gateway. Mostly fixed by MINOR 3; part B
    watches it.
  - **NIT 4:** the Blueprint sync also needs to happen between drops. **Fixed** in the runbook.
  - **Confirmed:** `/livez` carries the status only, `live_stuck` logs once per spell, `safe_error_fields` can't
    carry a DSN, `PING` never touches a ticket key, and a timed-out recheck closes nobody (strictly better than a
    hung one).

## 7. Board changes for the merge (for /pm's board commit)

The project-lead's close (`close B30`), as text for /pm's board commit. The lead edited no file except the new
`docs/tasks/B30a/spec.md` (on this branch). README line numbers are for the merged tree
(`git merge-tree main task/B30`). BACKLOG line numbers are for main `1f2196c`; the branch doesn't touch BACKLOG,
so they hold after the merge. Apply the BACKLOG edits from the bottom up.

BACKLOG: +10 rows (§1 1, §2 1, §3 5, §4 3), 3 removed (one of them moved), 2 edited. New spec: B30a.

- **README "Next up"** (merged lines 27–63: from `Updated …` through the last bullet, before `## Parked` at 65).
  Replace with:
  ```
  Updated 3 Dec 2026, main `<sha>` (contract 0.13.34, migration head 0023; next 0024). M1 built: the owner's
  AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c (V14). M3: B25c (V14), B23f (the photo);
  no funding gate since B25a. Staging: live on Render since 1 Dec (B28); products from Postman since B29; Render
  restarts a stuck gateway (`/livez`) once B30 is deployed. Before paid production: B20e (top-ups), P5, KYC.

  - **In flight:** none (B30 merged `<sha>`, 3 Dec 2026; its part B is [B30a](B30a/spec.md)).
  - **Next:** B25d (proposed; its spec is still to write, from BACKLOG §4's B25d row) — 0024: only a cancel books an
    `ENTRY_FEE_REFUND` (S, ~45 min + gates; every perf test). Hardening before the pilot; the order since B25a's close.
  - **Then:** [B31](B31/spec.md) — the bell without a poll, shared public reads (M; contract patch; `api.py`, a perf
    path): waits for the owner's start, then goes first (it answers drop-frontend's 024, F57 in full);
    [B30a](B30a/spec.md) — the socket drops measured on staging, then recommended (S–M), after the B30 deploy and
    drop-frontend's client log; [B16f](B16f/spec.md) when something reads delivery state.
  - **Alongside, own session:** [B21j](B21j/spec.md) — the leave's in-progress rule (020), once D1 is answered; no file
    shared with B25d (no migration: registrations and the contract vs 0024 on `ledger_entries`). B21j and B31 both
    take contract 0.13.35: one at a time. Never run two perf runs at once.
  - **Not to pick yet:** [B26c](B26c/spec.md), then [B25c](B25c/spec.md) — with V14; [B23f](B23f/spec.md) — after the
    media answer.
  - **Your asks:** push main and redeploy staging for B29, B25a and B30, between drops (none starting within 30 min):
    the worker first, and create, publish or postpone nothing until its log shows `engine_leader_acquired`; the API;
    the gateway's new code, then `curl -s https://<gateway>/livez` → `{"status":"ok"}`; then the Blueprint sync
    (photo hosts, `/livez`, the worker's shutdown delay) — render-staging.md's B25a and B30 notes. Then one live drop
    with drop-frontend logging its sockets (B30a). Start or hold B31; B21j's D1. Test drops: `--start-in 20` after
    that deploy, `--start-in 60 --min-registrations 1` before it. The call-desk number (`SUPPORT_PHONE` /
    `SUPPORT_CALLS_FROM`, `SUPPORT_CHAT_URL`); where DROP's media lives → B23f; `make sms-test STATUS_AFTER=20
    LOCALE=am|om`; one quiet slot: `make gate DIFF=c6e974d..<sha>`, then `make perf AB=788b43c` (B22g…B30); B16b's
    M1; wrong-try recount; rule 2, PRD; `endedAt`; join burst; KYC; `.env`. FYI: `smsReminders`, the free-entry SMS
    line (M6).
  - **Owed before launch:** §3 — demo: gates B21d…B30 and B27c, perf B20b…B20d, B26b, B22e, B16b, B22g, B23c, B23b,
    B25, B25a, B30, the timed entries of B25 and B30, full verify, rule 2/11, PRD, B27b's `make dev`; hosted phone
    demo: B16b's am/om sends; staging: the smoke checklist (B28), the B25a + B30 redeploy, the day-30 Postgres, 0017,
    0020–0023 (`MEDIA_HOST` placeholder), break count; paid production: B20e, KYC, `PRODUCT_IMAGE_HOSTS` (B29);
    pilot: B18 A/B, B21a knee (with B30's K); launch: B12, B16b's M1 share, the gate's old-row code (B25a).
  - **Waiting on others:** drop-frontend: the live client's socket log for one staging drop after B30's deploy (each
    replaced socket's rule, close code and time; pong gaps) → B30a; their sync of 0.13.33 (admin only) and 0.13.34
    (WS `postponed`'s two times required) in one task; older notes: 0.13.18 first, 0.13.19 the bell, 0.13.20 with V5;
    V5 → B21's deploy; V14 → B26c, B25c; AfroMessage's sender-name approval → production SMS; the media host (owner,
    ops) → B23f (staging on a placeholder); drop-frontend's host and its /d/ forward → share links on staging.
  ```
- **The Done line:** in `docs/tasks/B30/spec.md`, after line 5 ("…unless the answer weakens a protection."), add:
  "Plan approved under the owner's standing approval (3 Dec 2026). Done (part A): merged into main `<sha>` (3 Dec
  2026): every read on a socket's path bounded (`GATEWAY_READ_TIMEOUT_S`, asyncpg `command_timeout`), a self-probe
  behind `/readyz` and a new `/livez` that Render checks, loop stalls logged, the runbook's "room offline" row; no
  contract change, no migration. No log was saved (the owner, 3 Dec 2026). make gate and make perf AB=main owed
  (BACKLOG §3); part B is B30a."
- **BACKLOG §4, "### No task yet":**
  - **Remove** lines 2095–2097 ("The next task that changes render.yaml … pin maxShutdownDelaySeconds …"). Done in
    B30: render.yaml pins `maxShutdownDelaySeconds: 30`, tested by `test_the_worker_pins_its_shutdown_delay`. B28's
    §1 row already records the declined reaping.
  - **Remove** lines 2012–2013 (`LOBBY_TICK_MS` as a setting); it moves to ### B30a below.
  - **Lines 2002–2003** (`sample_db_clock`): change "so its timed read pays the prepare, and has no time bound)" to
    "so its timed read pays the prepare; B30 bounded it: `bounded()`, `GATEWAY_READ_TIMEOUT_S`)". The shared helper
    and its trigger stay.
- **BACKLOG §4, new section before `### B12a` (line 1712)**, followed by a blank line:
  ```
  ### B30a (B30's part B: measure on staging, then recommend)

  - [ ] Drain the gateway's idle pool at the first dead connection, so a pool of dead connections (up to 10 on
    staging) no longer keeps the probe failing about a minute (now about 8 s each: 5 s ping, 2 s close, 1 s retry)
    and shutdown no longer closes them one by one at 5 s each; how is that task's plan — B30 concurrency-clock
    MINOR 2 (partly fixed in `ecc97a1`) and MINOR 4's residual, report §6 — B30a measures it on staging
    (`live_probe_failed`'s `failures`, `failing_for_s`); the code goes in the task it recommends
  - [ ] The probe against a connect storm on the free plan's 0.1 CPU: whether a reconnect burst ever reaches
    `live_stuck` (Render restarting a busy gateway) despite `storm_served` — B30 security-privacy NIT 3,
    concurrency-clock MINOR 3, report §6 — B30a (staging's lines), with `make load SCENARIO=k` (§3)
  - [ ] `LOBBY_TICK_MS` as a setting (`GATEWAY_LOBBY_TICK_MS`; a module constant now). Its trigger (the next task that
    changes the gateway's settings) fired in B30, which didn't take it: not on the stuck path (B30 plan §2) — B21a
    report §8 — the code task B30a recommends if the stalls track the lobby tick; otherwise the next task that
    changes the gateway's settings
  ```
- **BACKLOG §3, after line 1460** (the end of B25a's perf row), four rows:
  - "- [ ] **B30** (merged `<sha>`): `make gate` owed at the owner's word (27 Nov 2026). Ran instead: B30's §1 row
    (`make check`, the gateway's slow files by file). B30 changes `pyproject.toml` (the asyncpg floor), so the gate
    selects every slow test. DRY=1 not run. Command: `make gate DIFF=<sha>^1..<sha>`, or
    extend the quiet slot to `make gate DIFF=c6e974d..<sha>`. AC power, `make dev` stopped, alone — B30 report §3 —
    before the demo"
  - "- [ ] **B30** (merged `<sha>`): `make perf AB=main` **required, owed**. Perf paths: `app/entrypoints/gateway.py`
    and `app/modules/live` (`source.py`'s `bounded()` runs each read as its own task; `health.py`'s probe takes a
    snapshot permit every 5 s outside a storm). Perf tests: `test_gateway_fanout_load.py`'s
    connect and snapshot. Expected: a small cost per read, none on fan-out. **Reusing the A/B:** the quiet slot's
    `make perf AB=788b43c` on main after `<sha>` reaches these tests too; a neutral result closes this row, otherwise
    `make perf AB=<sha>^1`. AC power, `make dev` stopped, alone, after the gate — B30 report §3 — before the demo"
  - "- [ ] **B30's timed entries:** the 13 `tests/meta/timed_in_verify.py` keys B30 added (`test_gateway_stuck.py`,
    `test_bounded_reads.py`, `test_health.py::_probe`, `test_gateway_ws.py`, `test_shared_basics.py`) carry
    worst-seen times from this Mac at load 5–11, not from a loaded `make verify`. Re-measure with
    `DROP_MEASURE_DEADLINES=1 make verify`, then `python -m tools.timing_scan --measured`; widen any bound under 4×
    the loaded worst — B30 report §3, concurrency-clock MINOR 6 — with the owed full `make verify` (B18's row),
    before the demo"
  - "- [ ] **B30:** `make load SCENARIO=k` after B30: the capacity knee with `bounded()`'s task per read and the
    probe's permits under a connect storm (concurrency MINOR 3's `storm_served`, security NIT 3). Needs the load
    viewers on session tickets first (§4 No task yet: K's spectator tickets answer 401 since B21a); run it as B21a's
    K re-measure (this section, line 1044). AC power, alone (`tools/heavy.py`) — B30 report §6, B30a — before the
    pilot"
- **BACKLOG §3, after line 1443** (the end of the B25a staging-deploy row): "- [ ] **B30, at its staging deploy**
  (no migration, no contract change): between drops (a deploy closes every live socket). **The gateway's new code
  first**, then `curl -s https://<gateway>/livez` → `{"status":"ok"}`, **then the Blueprint sync, between drops
  too**: it moves Render's check to `/livez` and pins the worker's `maxShutdownDelaySeconds: 30`, which may redeploy
  the worker and the engine with it. In the other order, the old gateway answers `/livez` with 404 and Render
  restarts it every minute. **Rolling the gateway back past B30:** set its health check path back to `/healthz`
  first. Goes with the B25a redeploy (worker first). Then the smoke checklist's `/livez` and `/readyz` lines —
  render-staging.md's B30 note, security-privacy NIT 4 — before B30a and a demo on Render; closes at the owner's
  deploy"
- **BACKLOG §2:**
  - **Remove** lines 518–520 (the owner saves the gateway log). None was saved (the owner, 3 Dec 2026); B30 worked
    from the code and a local reproduction.
  - **In its place:** "- [ ] drop-frontend: the live client's socket log for one live drop on staging after B30's
    deploy: each replaced socket's time, the rule that fired (2 missed pongs, 6 s without a message, a `sub`
    unanswered 5 s), the close code and reason, pong round trips over 1 s, the tickets taken; and whether pongs kept
    arriving during the 2 Dec stuck spell, if their log kept it. Their client logs none of this today (assumed from
    `client.ts`'s `console.error`: refused frames only). No ticket, token or phone number in it — B30 report §4,
    B30a — before B30a"
- **BACKLOG §1:**
  - **New row after line 511** (B25a's row; `## 2.` is at 512): "- [ ] **B30** — reviews on `25d512e`, read-only (the
    machine was running slow tests; neither reviewer ran tests): concurrency-clock 0 BLOCKER, 1 MAJOR, 5 MINOR, 3
    NIT; security-privacy 0, 0, 1 MINOR, 3 NIT. Fixes `ecc97a1` and `e320910`, not re-read. `ecc97a1`: concurrency
    MAJOR 1 with security MINOR 1 (asyncpg `command_timeout` 5 s on the gateway's engine, the probe on a session
    permit, the overclaim corrected in ADR-014 and `source.py`); MINOR 3 (`storm_served`); MINOR 4 (`aclose` waits
    for abandoned reads); MINOR 5 (the lines rate-limited); MINOR 6 (margins); NITs 7–9; security NIT 4 (the
    runbook's Blueprint sync between drops). `e320910`: the new guards' timing entries, B13a. Runs: `make check`
    4,701 passed, 1 skipped on `5666ecc`; the gateway's slow files by file, 120 passed on `5666ecc`; final on
    `e320910`: `make check` 4,705 passed, 1 skipped, the slow files by file (13) 128 passed, mypy strict on every
    changed file clean; `test_gateway_stuck.py` 16 runs in a row. Re-read by concurrency-clock on 3 Dec 2026
    (`ecc97a1`, `e320910`, read-only): MAJOR 1 closed on asyncpg 0.32; its MINORs fixed in `05bf43f` (the
    `asyncpg>=0.32` floor; the probe checks the session path by evidence, not with a permit), NITs a, c, d fixed,
    NIT b declined (a client timeout 1 s above the server's would push a full staging pool's drain past Render's
    restart); on `05bf43f`: `make check` 4,706 passed, 1 skipped, the slow files by file (13) 128 passed. Merged `<sha>`; `make gate` and `make perf AB=main`
    owed (§3). No BLOCKER or MAJOR open. Left: concurrency MINOR 2, partly fixed (about 8 s per dead idle
    connection; draining the pool at the first dead one: §4 B30a); MINOR 4's residual (dead idle connections close
    one by one, 5 s each, at shutdown, so a stuck gateway's restart may meet Render's 30 s SIGKILL; harmless,
    recorded; the same drain shortens it); security NIT 2 (`/readyz` and `/livez` are public on Render staging,
    nginx denies them in production: no change); NIT 3 (the probe against a storm on 0.1 CPU: §4 B30a)."
  - **B28's row, lines 492–493:** change "pinning maxShutdownDelaySeconds," to "pinning maxShutdownDelaySeconds
    (pinned later, in B30),".
- **The line for drop-frontend's PM:** "drop-backend B30 (merged `<sha>`, 3 Dec 2026; no contract change). A socket
  whose snapshot or `you` read hangs is now closed with 1013 within 10 s, along with every socket sharing that read;
  before, it was left open and silent with pongs flowing. Render now restarts a gateway that can't serve for about
  90 s (`/livez`). Both take effect at the owner's staging deploy. For B30a, please log on staging, per replaced
  socket: the time, the `LIVE_TIMING` rule that fired, and the close code and reason; also pong round trips over
  1 s and the tickets taken; and, if you still have it, whether pongs arrived during the 2 Dec stuck spell. No
  ticket, token or phone number in it."
- **Drift the lead found** (each fixed by the edits above):
  - B30's spec has no Done line.
  - README's "Then: B30's part B" is now B30a.
  - BACKLOG §2's save-the-log row is void.
  - §4's maxShutdownDelaySeconds row was done in B30.
  - §4's `LOBBY_TICK_MS` trigger fired in B30 but the row wasn't taken.
  - §4's `sample_db_clock` row says "no time bound".
  - B28's §1 row says "declined" pinning maxShutdownDelaySeconds, which B30 then pinned.
  - Not fixed here: README's Next names B25d, which has no spec, so the board can't show it ready (fix: write
    `docs/tasks/B25d/spec.md` from §4's row at lines 1682–1688 before `/task B25d`).

## Next up
**Next (the lead's pick):** B25d: 0024, a database trigger that accepts an `ENTRY_FEE_REFUND` only for a
CANCELLED drop. S (~45 min plus gates; every perf test). Its spec has to be written first, from BACKLOG §4's row.
B31 goes ahead of it once the owner starts it. B30a comes after the staging deploy and drop-frontend's client log.

**Asks for the owner:**
- Redeploy staging for B29, B25a and B30, between drops: the worker, then the API, then the gateway; check
  `/livez`, then sync the Blueprint.
- Run one live drop with drop-frontend logging its sockets (for B30a).
- Start or hold B31, and answer B21j's D1.
- One quiet slot for the owed gate and perf runs.
- No plan upgrade asked: the owner kept the gateway on the free plan for now (3 Dec 2026). B30a reports the free
  plan's share of the drops for later.
