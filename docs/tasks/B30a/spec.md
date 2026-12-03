# B30a — The socket drops on Render staging: measured, then recommended

**Status:** listed from B30's close (3 Dec 2026; B30's part B, its plan D5, written by the project-lead). Not
approved yet.
**The owner, 3 Dec 2026** (via /pm, relayed by drop-frontend's PM): **no gateway plan upgrade for now** ("B31
only"). Measure and report the free plan's share of the drops (its CPU, the 15-minute sleep) as a recommendation
for later; whatever this task recommends for now must work on the free plan.
**Depends on:** B30 (merged `<sha>`).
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

   Also, if their log still has it: whether pongs kept arriving during the 2 Dec stuck spell (B30's reproduction
   says they should have). Their client doesn't log these today (assumed from `console.error` in `client.ts`: refused
   frames only). Adding the log is their part.
3. **Render's metrics** for `drop-staging-gateway` over the same window: CPU (against the free plan's 0.1), memory,
   restarts and health-check events.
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
