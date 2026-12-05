# B30a — The socket drops on Render staging: measured, then recommended

**Status:** listed from B30's close (3 Dec 2026; B30's part B, its plan D5, written by the project-lead). Not
approved yet.
**The owner, 3 Dec 2026** (via /pm, relayed by drop-frontend's PM): **no gateway plan upgrade for now** ("B31
only"). Measure and report the free plan's share of the drops (its CPU, the 15-minute sleep) as a recommendation
for later; whatever this task recommends for now must work on the free plan.
Done: merged into main `9fa69b2` (5 Dec 2026). Measured from drop-frontend's two 4 Dec room logs and the owner's
Render logs for 3–4 Dec (the gateway's unfiltered, the API's; Metrics and the health check path not collected). No
socket was replaced by the network or the server. The 7 slow pongs (1.0–2.9 s) were delayed outside the gateway, not
in it: no `live_loop_stalled` in 2 h 12 min of uptime through three drops, so the free plan's 0.1 CPU did not hold it
up for 1 s or more. Outside it: the tab itself (its Mac was running another task's tests in the same 20 minutes,
exact times unknown: a weak lead, not proof) or the network path; the logs can't tell which. The slow reads (1.1–1.3 s,
20:14:30Z) stay open (the tab's Mac, the path, or the API's side; the API can't time itself). No code change:
uvicorn's WebSocket ping keeps its defaults; the runbook's "live room shows offline" and "drops after a quiet spell"
rows say what the measurement showed. The reviews' residuals were not seen on staging and stay in BACKLOG §4 (plan
D2); K stays owed (§3); the API's own timing is a new §4 row (B12a); a note on the 3 s "stale" rule and the tab's own
lag went to drop-frontend (§2). No contract, migration, golden file or flag.
**Depends on:** B30 (merged `de36489`).
**Waits on:** B30 deployed on Render staging (the owner's deploy: BACKLOG §3's B30 staging row; render-staging.md's
B30 note) and one live drop there with a few players; drop-frontend's client log for that drop (BACKLOG §2). Not to
pick before both.
**Read first:** `docs/tasks/B30/report.md` (§1 the diagnosis, §4 the ranked candidates, §6 the reviews' residuals)
and `plan.md` (§5, D3, D4); `app/modules/live/health.py` (`SocketPathProbe`, `StallMeter`, `run_loop_watch`),
`app/modules/live/source.py` (`bounded()`, `storm_served`, the abandoned reads), `app/modules/live/connection.py`
(the pong, the slow-client close), `app/entrypoints/gateway.py` (the lifespan, `/readyz`, `/livez`); `render.yaml`
(the gateway on `plan: free`, `healthCheckPath: /livez`); `tools/render_launch.py` (`_uvicorn`: no WebSocket ping
flags, so uvicorn's 20 s / 20 s defaults); `docs/runbooks/render-staging.md` (the "live room shows offline" row, "From
free to paid"); drop-frontend's `packages/live/src/client.ts` (`LIVE_TIMING`); render.com/docs/free, /websocket and
/health-checks.

## Goal
Know from numbers, not a ranking, why sockets on staging get replaced: the free plan's 0.1 CPU, a stuck read,
Render's proxy, or our code. Say what to do about each: the owner's plan upgrade, uvicorn's WebSocket ping settings,
a note for drop-frontend's client timing, or a code change in its own task. B30a itself changes no code.

## What drop-frontend saw on 2 Dec 2026 (observations, no logs; their PM via /pm, 3 Dec 2026)
During the stuck spell (about 20:18–20:24 UTC, 23:18–23:24 EAT), until the owner's manual restart:
- In the browser every socket failed to open (the client's `openTimeoutMs`, 6 s, ran out), while
  `POST /live/ticket` answered 200 each time.
- **No pong ever arrived.** The client pings as soon as a socket opens, and no page load in the spell synced its
  clock.
- A raw Node client (through Cloudflare) got `101 Switching Protocols` and then **nothing**: no close frame even for
  `?ticket=bogus`, then 1006 after about 20 s. Seen twice.
- `/healthz` answered 200 throughout. After the restart the browser connected at once.

**What the code says about it** (B30's close, read from the code; uvicorn 0.54.0 / websockets 17.4, which staging
ran too):
- `?ticket=bogus` never reaches Redis or the database. `RedisTickets.redeem` checks the format first (43 base64url
  characters), and `connection.serve` closes the socket with 4401.
- uvicorn's sans-I/O protocol writes the 101 when `serve` calls `ws.accept()`. Its `send()` waits only on
  `writable`, which a fresh connection has set, so the 101 and the 4401 close frame go out in the same event-loop
  step with no await between them that could wait on anything.
- So a 101 with no close after it means one of two things: our handler never ran (the 101 came from in front of it),
  or our process wrote both and the close never reached the client.
- Either way the stall was in front of `serve()` or on the network path. It was not in the ticket store, and not in
  B30's reproduced snapshot-read hang. That hang leaves a socket open and silent *after* a `sub`, with pongs
  flowing, which is not what was seen here. A valid ticket's redemption was already bounded before B30
  (`LIVE_REDIS_TIMEOUT_MS` covers the pool's wait and the socket).
- **Candidates**, ranked:
  1. **The event loop starved or blocked while HTTP still answered.** The free plan has 0.1 CPU, and a write to a
     full stdout pipe blocks. A 101 later than 6 s would fail the browser's open. B30's `live_loop_stalled` shows
     this now, and the probe going overdue sends `/livez` to 503.
  2. **Render's proxy or Cloudflare** relayed a 101 but nothing after it. A ~20 s idle or upstream timeout would fit
     the 1006. The gateway's lines would then show nothing at all for those sockets.
  3. **uvicorn's WebSocket protocol** stuck in some state while HTTP worked. No mechanism found in the code.

  B30's probe covers the feed, the ticket store's pool, the session path and the snapshot path. It does not cover
  the WebSocket accept path itself or Render's proxy.
- **A possible follow-up, not built:** a loopback WebSocket self-check in the probe. It would open
  `ws://127.0.0.1:$PORT/v1/live` with no ticket and expect 4401 within about 2 s, so `/livez` covers uvicorn's
  WebSocket path in the process. Size S–M. It can't see Render's proxy. Decide it with this task's evidence.

## Inputs (collected, not built)
1. **The gateway's lines on Render** for one live drop, from 15 minutes before its start to its close:
   `live_loop_stalled` (`stalls`, `max_ms`, `window_s`), `live_read_timeout` (`read`, `count`), `live_probe_failed`
   (`step`, `failing_for_s`, `failures`), `live_probe_recovered`, `live_stuck`, `live_slow_client_closed`, and the
   launcher's restarts. The owner copies that window from Render's log into a file outside the repo.
2. **drop-frontend's client log** for the same drop:
   - each replaced socket's time;
   - the rule that fired (2 missed pongs, 6 s without a message, a `sub` unanswered for 5 s);
   - the close code and reason the browser saw;
   - pong round trips over 1 s;
   - the tickets taken.

   Also: per socket, when the 101 arrived after the open began, and whether a close frame came (code, reason) or
   the connection dropped (1006). Their client doesn't log these today (`console.error` in `client.ts`: refused
   frames only). The log is coming as drop-frontend's **F62**.
3. **Render's metrics** for `drop-staging-gateway` over the same window: CPU (against the free plan's 0.1), memory,
   restarts and health-check events.
3a. **At the next "offline" spell, before anyone restarts the gateway** (the runbook's "live room shows offline"
   row, B30's capture step): the three checks with their response times, a raw upgrade with no ticket (does a 101
   come back, and does a 4401 close follow it?), the gateway's Render log for the window and the Metrics tab. That
   separates candidate 1 (the checks slow, `live_loop_stalled`), 2 (101 relayed, nothing in our log) and 3.
4. **Optional, later:** the same kind of drop on `0.5c-512mb`, only if the owner upgrades one day (not for now:
   the owner, 3 Dec 2026). That A/B would settle candidate 1.

## Scope
1. **Correlate.** Match each replaced socket against what was happening within its 4–6 s window: a
   `live_loop_stalled`, a read timeout or probe failure, a CPU peak, or nothing on our side (that points at the path:
   Render's proxy or the phone's network). This goes in the report as a table.
2. **Rank again.** Re-rank B30 report §4's candidates with the numbers: the 0.1 CPU, the stuck read, Render's proxy,
   the hub's slow-client close, and the chain behind the 17 s frozen clock.
3. **The reviews' residuals.** Measure each one where staging shows it:
   - **Draining the idle pool at the first dead connection.** This is concurrency-clock MINOR 2, partly fixed in B30:
     each dead pooled connection now costs the probe about 8 s, so up to 10 of them can keep it failing for about a
     minute. After a database blip, `live_probe_failed`'s `failures` and `failing_for_s` show whether this happens.
     The same drain would shorten the shutdown (MINOR 4's residual: dead idle connections close one by one, 5 s
     each, before Render's 30 s SIGKILL).
   - **The probe against a connect storm on 0.1 CPU** (security-privacy NIT 3, after MINOR 3's `storm_served`).
     Does a reconnect burst on the free gateway ever reach `live_stuck`? That would mean Render restarts a busy
     gateway because of its own health check.
   - **`make load SCENARIO=k` after B30** (BACKLOG §3). This is the local capacity knee with `bounded()`'s one task
     per read and the probe's snapshot permit every 5 s. It needs the load harness's viewers on session tickets first
     (BACKLOG §4 No task yet: since B21a, K's spectator tickets answer 401). If that row isn't done, say so and leave
     K owed.
4. **Recommendations.** Each one cites its evidence and says who acts:
   - **The plan, for later:** the free plan's share of the drops, and what `0.5c-512mb` would change. The owner
     kept the free plan for now (3 Dec 2026); an upgrade is the owner's action, never this task's. Recommendations
     for now must work on the free plan (code, settings, the client's timing).
   - **uvicorn's WebSocket ping** (`--ws-ping-interval` / `--ws-ping-timeout`): keep the defaults, change them or
     turn the ping off. The client's own pings already run every 2–5 s.
   - **The client's `LIVE_TIMING`:** if its 4–6 s rules are too tight for the gateway's measured stalls, a note for
     drop-frontend's PM. The call is theirs.
   - **`LOBBY_TICK_MS` as a setting** (BACKLOG §4 B30a, re-pointed here at B30's close): only if the stalls track the
     lobby tick.
   - **Any code change** (the idle-pool drain, a setting, a ping flag) becomes a new task with its own spec, listed in
     the report and BACKLOG §4.
5. **The runbook.** Update render-staging.md's "live room shows offline" row with what the measurement showed: what
   a stall line means, when to restart, when to upgrade.

## Not in scope
Code changes (each gets its own task). Plan upgrades (the owner's). The contract: if a close code or WS field must
change, stop and ask. drop-frontend's client (their PM's).

## Open decisions (for the plan gate)
- D1: how many drops to measure. One on the free plan (the owner keeps it for now), or two to separate the free
  plan's CPU from a stuck read.
- D2: if a residual shows on staging (the idle-pool drain, or the probe restarting a busy gateway), is its code task
  scheduled before the demo or after it?

## Criteria (draft; the plan makes them exact)
- A table in the report covers every replaced socket in the measured drop: its time, the client's rule, the close
  code, the server line within its window, the CPU that minute, and a verdict.
- Each candidate in B30 report §4 is confirmed, ruled out, or left open with the reason.
- Concurrency MINOR 2 and security NIT 3 are each either measured or stated as not seen in the window, with the lines
  that show it. K either ran, with its numbers in `build/load_k.json`, or stays owed in BACKLOG §3 with the reason.
- Each recommendation names its evidence, who acts (the owner, drop-frontend or a new task), and before what (the
  demo or the pilot).
- No ticket, token, full phone number or IP goes into the repo. Log excerpts are summarized; the raw logs stay
  outside.
- render-staging.md's "live room shows offline" row is updated.

## Size
S–M (assumed): about 1 h of analysis once the inputs exist, plus the drop's own time. K, if its harness row is done,
adds its own run (B12's numbers) and runs alone.

## Gates
Documents only: `make check`. No perf path changes. K, if run, uses `make load SCENARIO=k` on AC power, alone
(`tools/heavy.py`), never alongside another gate. Reviews: concurrency-clock, read-only, on the stall and probe
analysis; security-privacy if any log excerpt enters the repo.
