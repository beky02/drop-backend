# B21b — The bid log for players only while live, and `paused` with its times

**Status:** built on `task/B21b` (28 Nov 2026; plan auto-approved under the owner's standing approval), waiting for
its merge. Split from B21 by the project-lead (28 Nov 2026, the owner's standing approval); part 2 of 3 (B21a: the
players-only room; B21c: the bid decision ceiling). Not approved yet.
**Depends on:** B21a (the WS schema and `messages.py` in order, contract version), B23e (`app/modules/public_log/router.py`
is its file while it is open)
**Blocks:** M2 (drop-frontend's V5 shows a pause frozen from `pausedAt` / `remainingMs`, request 005)
**Read first:** `docs/v2-joint-plan.md` §3.1 O5, Appendix A5, A6; drop-frontend's requests 005 (live protocol gaps)
and its Appendix B row; ADR-019 (the bid log while live, O5); ADR-002 and `core.clock.bid_now` (B15);
`contracts/openapi.yaml` `GET /drops/{dropId}/bids` and `GET /public/drops/{dropId}/log.csv` (their B21 marks);
`contracts/ws-events.schema.json` `paused`; `app/modules/lifecycle/service.py` `_pause`; B26a's concurrency-clock
review (NIT 2)

## Goal
While a drop runs, its bid log belongs to its players; everyone reads it once the drop ends. A pause tells the
client when it began and how much time was left.

## Scope
1. `GET /drops/{dropId}/bids` while LIVE or PAUSED: 401 without a session, 403 `NOT_REGISTERED` without an ACTIVE
   registration; any status otherwise as today (no session needed, an Authorization header ignored). Security
   becomes an optional bearer.
2. `GET /public/drops/{dropId}/log.csv`: 409 `INVALID_STATE` until the drop ends (SCHEDULED, LIVE, PAUSED).
3. WS `paused` gains `pausedAt` (the drop's `paused_at`) and `remainingMs` (deadline minus `pausedAt`, ≥ 0),
   written by lifecycle's pause into the outbox payload in its transaction.
4. **Fold-in** (BACKLOG §4, B26a concurrency-clock NIT 2): the pause takes its time from `core.clock.bid_now`'s
   floor (never before the drop's last bid), so after a database clock step back `paused_at` can't precede the
   last bid and a resume gives no extra time or earlier phase.
5. 005's rest: every time in every WS message is RFC 3339 UTC with milliseconds; clients may ping every 2 s
   (`/config` `live.minPingIntervalMs`, served today) without reaching the 1008 message limit.
6. Contract (the next patch after B21a's 0.13.15 and B23e's): remove the B21 marks and `x-pending` on the two
   routes and on `paused.pausedAt` / `remainingMs`; CHANGELOG with Frontend notes; request 005 answered.

## Criteria
1. The bid log access matrix (no session / session not registered / registered × SCHEDULED, LIVE, PAUSED, ended):
   401, 403 `NOT_REGISTERED`, 200 where the contract says. A test; the 401 and 403 are problem+json.
2. `log.csv` answers 409 `INVALID_STATE` while SCHEDULED, LIVE or PAUSED and the file once ended. A test.
3. A pause's `paused` message carries `pausedAt` equal to `drops.paused_at` and `remainingMs` equal to
   `deadline_at - paused_at` in ms; it validates against the schema. A test (lifecycle + the gateway's
   validation).
4. A pause after a forced clock step back (the B15 test pattern) stores `paused_at` no earlier than the last bid;
   a resume then gives no more than the time left at the pause. A concurrency-clock test, marked as B13a needs.
5. A test over every server message type: each time field matches the millisecond pattern.
6. A client pinging every 2 s for a minute on the injected clock is never closed 1008. A unit test.
7. No `x-task: B21` mark is left on these items (the drift tool, a mark test).

## Out of scope
The room and the lobby (B21a); the bid decision ceiling and 020 (B21c); `postponed`'s new fields (B25).

## Gates
`make gate`. **`make perf AB=main`** (lifecycle is the engine, B13): the engine's perf tests the change reaches
(`test_engine_close_latency.py` at least). Reviews: security-privacy (who reads the log while live),
concurrency-clock (the pause's time), contract-keeper.

## Open decisions (plan gate)
None found at scope.
