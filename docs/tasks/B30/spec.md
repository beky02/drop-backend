# B30 — The gateway on Render: a stuck socket path and dropped sockets

**Status:** proposed 3 Dec 2026 by /pm from drop-frontend's PM, who filed these findings from the owner's staging
walk-through on 2 Dec 2026 (Vercel and Render). Its plan gate takes the recommended answers under the owner's standing
approval (27 Nov 2026), unless the answer weakens a protection.
Plan approved under the owner's standing approval (3 Dec 2026). Done (part A): merged into main `de36489` (3 Dec
2026): every read on a socket's path bounded (`GATEWAY_READ_TIMEOUT_S`, asyncpg `command_timeout`), a self-probe
behind `/readyz` and a new `/livez` that Render checks, loop stalls logged, the runbook's "room offline" row; no
contract change, no migration. No log was saved (the owner, 3 Dec 2026). make gate and make perf AB=main owed
(BACKLOG §3); part B is B30a.
**Depends on:** none. The owner's saved gateway log helps (see below); without it, work from the code and a local
reproduction.
**Blocks:** a demo on Render (the live room must not go dark without a restart); BACKLOG §3's staging smoke.
**Read first:** CLAUDE.md, `app/entrypoints/gateway.py` (`healthz`, `readyz`, the lifespan's engine, ticket store,
feed and hub), `app/modules/live` (`feed.py`: the feed's pings and reconnect; `connection.py`: ticket redemption, the
snapshot, `sub`/`ping`; the hub's slow-client rule), `app/shared/db.py` (`pool_timeout`, `connect_timeout`),
`render.yaml` (the gateway is `plan: free`, `healthCheckPath: /healthz`), `tools/render_launch.py`,
`docs/runbooks/render-staging.md`, ADR-014, and Render's docs on WebSockets, health checks and the free plan.

## What was seen (drop-frontend's report, 3 Dec 2026)
1. Around 23:20 EAT on 2 Dec, `drop-staging-gateway` accepted WebSocket connections and sent nothing back: no
   snapshot and no countdown, so the room showed "offline". `/healthz` and `/readyz` both answered 200, so Render
   didn't restart it. The owner's manual restart fixed it.
2. During the live drop after the restart, about 6 sockets in 13 minutes were replaced. One was a 17-second frozen
   clock at 23:32:59. There were 8 tickets in all, 2 of them from page changes.

## Goal
A gateway that can no longer serve sockets is noticed and replaced without a person, and the cause of last night's
stuck state is known or narrowed down with evidence. The socket drops are explained: the free plan, Render's proxy,
or our code. Each gets a fix or a recommendation.

## Scope
1. **Diagnosis.** From the owner's saved log (`drop-staging-gateway`, 2 Dec, 22:45 to 23:45 EAT), or from the code
   and a local reproduction under `make dev` (drop Postgres and Redis connections, starve the CPU), find where a new
   socket can wait forever. Candidates: ticket redemption on the ticket store's pool; the snapshot read on the
   read-only engine (a pool checkout or a dead connection after the free Postgres or Key Value dropped idle
   connections); the hub; the feed (its pings cover only its own connection). State what the evidence shows and
   what stays a guess.
2. **A readiness that catches a stuck socket path.** `/readyz` today reports only the feed and the socket cap, and
   Render checks `/healthz`. Design a check that fails when a socket could not be served: for example, a bounded
   self-probe of the steps a socket takes, with short timeouts. Point Render's health check at it, or explain why
   not. **Plan question:** how to avoid restart loops on a short Redis or Postgres blip, since Render restarts a
   service whose health check fails. Every wait on a socket's path gets a bound, so a socket that can't be served
   is closed with a code the client reconnects on, and is never left open and silent.
3. **Socket drops on Render.** Measure them. Candidates: the free plan's CPU share and its 15-minute sleep, Render's
   proxy and idle timeouts against our ping interval, the hub's slow-client close. If the free plan is the cause,
   say so; the runbook already moves the gateway to `0.5c-512mb` before a demo.
4. **Runbook.** A "room offline" row in `docs/runbooks/render-staging.md` covering what to look at and when to
   restart. Point the health-check path at whatever item 2 decides.

## Not in scope
The engine, bids, money paths and the contract (if the close code or a WS field must change, stop and say so:
that's a contract change). Upgrading Render plans is the owner's action; this task recommends.

## Gates
`make check` and the task's own tests, including the gateway's slow tests run by file. The gateway is a perf path:
`make perf AB=main` is owed at the owner's word (BACKLOG §3). Reviews: concurrency-clock (the gateway's waits,
timeouts and tasks); security-privacy if logging changes.

## Coordination
B25a merged on 3 Dec 2026 (`444bb93`, contract 0.13.34): `app/modules/live` and WS `postponed` are as main has them.
One contract bump at a time: the next is 0.13.35 (B21j may take it; check `git log main` first).
