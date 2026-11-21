# B08 — WebSocket gateway

**Depends on:** B07  
**Read first:** CLAUDE.md, docs/tdd.md (sections named below), contracts/

## Goal
Live updates for players and spectators that match `contracts/ws-events.schema.json`.

## Scope (TDD §6 + v1.1 additions)
- `POST /live/ticket` (auth optional → spectator), one-time 60 s tickets in Redis.
- `entrypoints/gateway.py`: `sub`/`unsub`/`ping`; on `sub` send `snapshot` (built from DB/cache), subscribe Redis `drop:{id}` and `user:{id}`; forward `bid`, `phase.soon`, `paused`, `resumed`, `closed`, `cancelled`, `registered`, `you`.
- Phone masking from `users.show_masked_phone` at event build time (never send full MSISDN).
- Coalescing: max 5 `bid` events/s per socket under load, always latest deadline/leader.
- `pong {t0, serverTime}`.
- Every outgoing message validated against the schema in tests (and optionally in dev mode at runtime).

- From B05: the `registered` outbox payload is `{type, dropId, seq, registeredCount}`. Add `serverTime` when
  sending. `registeredCount` can lag when joins commit together (each counts what was committed before it), so
  prefer the count from a fresh snapshot, or recount when coalescing.

- From B06 (21 Nov 2026):
  - `bid` outbox payloads (topic `drop.<id>`) are complete except `serverTime`: `{type, dropId, seq, bid: {seq,
    handle, phoneMask, at}, deadlineAt, leaderHandle, bidCount, phaseIndex, resetS}`. **`phoneMask` is already
    computed** at bid time from the bidder's opt-in (null = hidden): forward it as is; the gateway never needs a
    phone number.
  - `you` payloads arrive ready on `user:<id>` (topic `user.<id>`): the bidder's commits with the bid, the
    previous leader's comes from a small transaction right after. Add `serverTime`. They carry the bid's `seq`
    and can arrive out of order when bids commit close together: **apply a `you` only if its `seq` isn't older
    than the last one applied**, and say so to the frontend.
  - Build the snapshot's `you` with `app.modules.bids.interface.you_payload`.
  - The gateway reads client IPs the way the API does (ADR-011): uvicorn's `ProxyHeadersMiddleware` inside the
    app with `TRUSTED_PROXY_IPS`, and `--no-proxy-headers` (`tools/dev.sh` still starts the gateway with
    uvicorn's default) and `--no-access-log`.
  - Join/leave are limited per user (20/min), so N accounts can still cause N × 20 `registered` events a
    minute on one drop: coalesce `registered` per drop (latest count) before fanning out.

- From B07 (21 Nov 2026):
  - The relay (`modules/outbox`, in the engine process) publishes each outbox row's payload **unchanged**:
    `drop.<id>` → `drop:<id>`, `user.<id>` → `user:<id>`, `drops` → `drops`. Add `serverTime` and forward.
    Delivery is at least once (a crash between PUBLISH and COMMIT republishes; an engine handover may briefly run
    two relays, which split rows with `SKIP LOCKED`). Never dedupe lifecycle messages on `seq`: they carry the
    seq of the last bid before them (contract 0.5.0); only `bid` messages are deduped and gap-checked on it.
  - New messages on `drop:<id>`: `started {seq 0, startedAt, deadlineAt, resetS}`, `phase.soon {nextPhaseIndex,
    at, newResetS}` (once per boundary, 60 s ahead; again after a resume moved it), `paused {reason}`, `resumed
    {deadlineAt, pausedTotalMs}`, `closed {closedAt, winnerHandle, totalBids, finalHash}` (`finalHash` = genesis
    when there were no bids), `cancelled {reason}` and the new `postponed` (contract 0.5.0). `reason` is the
    admin's public reason.
  - No per-user `you` follows a cancel or a postpone: the client refetches `GET /drops/{id}/me` on `cancelled` /
    `postponed`. Consider sending a fresh `you` to each registered socket of that drop (the balance changed).
  - Snapshot of a PAUSED drop: compute the phase with `now = paused_at` (`core.clock` rule); `pausedTotalMs` =
    `drops.paused_total_ms`. A POSTPONED / CANCELLED drop has no live clock. CLOSED is never stored: a finished
    drop is AWARDED or NO_WINNER.

## Acceptance criteria
1. Contract tests: every message type produced in tests validates against the schema.
2. Spectator receives public events but no `you`.
3. 5,000 simulated sockets on one drop with 50 bids/s → p95 commit→client < 1 s (report numbers).
4. Opted-out bidder appears with `phoneMask: null`.
