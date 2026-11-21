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

## Acceptance criteria
1. Contract tests: every message type produced in tests validates against the schema.
2. Spectator receives public events but no `you`.
3. 5,000 simulated sockets on one drop with 50 bids/s → p95 commit→client < 1 s (report numbers).
4. Opted-out bidder appears with `phoneMask: null`.
