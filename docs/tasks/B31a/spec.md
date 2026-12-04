# B31a — An admin's change to a drop drops the API's shared copies of it

**Status:** proposed 4 Dec 2026 by /pm, from drop-frontend's request 025 (`requested_by: F64`, against 0.13.35) and
BACKLOG §4's eviction row (B31's follow-up). The owner said start it in /pm's session (4 Dec 2026: "Yes, start it",
answering "Shall I start the admin-edit fix next?").
Done: merged into main `5810133` (4 Dec 2026). An admin's or the engine's change to a drop (publish, postpone,
cancel, pause, resume, start, close) ends every public API process's shared copies of `GET /drops/{dropId}`,
`GET /drops/by-code/{code}` and every `GET /drops` page within about a second. Each such process subscribes to the
relay's `drops` channel (`RedisFeed`); each message and each confirmed (re)subscription makes older copies and
reads in flight stale (never replayed, joined or stored). Start, pause, resume and postpone (`drop.rescheduled`)
gained their `drops` rows, written before the socket event in all six lifecycle changes. While the channel is down
or behind, the 5 s bound holds; bids never evict. Contract 0.13.38 (patch, descriptions only; request 025 →
`in-contract`); no migration, golden, `ErrorCode`, flag, WS event or money path. `make gate` and
`make perf AB=main` owed (BACKLOG §3).
**Depends on:** B31 (merged `589980a`: `SharedReadCache`, the shared reads, contract 0.13.35).
**Blocks:** drop-frontend's request 025 → `in-contract`; their F64 smoke can stop reading past the shared age.
**Read first:** CLAUDE.md (rules 3, 6, 7), `../drop-frontend/docs/contract-requests/025-shared-copy-dropped-on-admin-change.md`,
`app/shared/shared_reads.py` (its docstring: the keys, single-flight, "a late read never replaces a newer entry"),
`app/entrypoints/api.py` (`_cache_headers`, where the cache is built, the lifespan), `app/modules/outbox/` (README,
`relay.py`, `events.py`: the topics `drop.<id>` and `drops` and their Redis channels), `contracts/openapi.yaml`
info.description's `Cache-Control` rule (the shared-reads paragraph, ~line 171), the B31 report (its reviews: the
stampede, the late store, the bound).

## Why
B31 lets every API process keep the anonymous answers of `GET /drops`, `GET /drops/{dropId}` and
`GET /drops/by-code/{code}` for 5 s. drop-frontend's real-backend smoke (3 Dec 2026) caught this: Detail, opened a
few seconds after two admins postponed a drop, got a copy made before the move (the old start, no
`postponedFromStartAt`). The app then keeps that answer for up to 10 minutes, and Detail's socket sends no event for
a move made before it subscribed. So a player may plan around a start that has moved. The same holds for a cancel,
a publish, a pause or resume, and a start or close: a list card can show the old start or still offer a Join (the
server refuses it, nothing is charged).

The ask: an admin's change to a drop is never hidden behind a server copy made before it. The 5 s window stays for
everything else (counts, a LIVE drop's `deadlineAt`, which each bid moves: the contract already says count down
from the socket).

## Scope
1. **Which changes.** Publish, postpone (`drop.rescheduled` / `drop.postponed`), cancel, pause, resume, start and
   close. The plan lists every write that changes a field these three answers carry and who makes it: the admin
   surface (the worker process on Render), the engine (start, close, the auto-cancel), the API. It also lists any
   other admin edit of a published drop that the answers show, if one exists. For each, it says whether an outbox
   row is written today. One that writes none gets one in the same transaction (rule 6: commit first, broadcast
   second; never publish to Redis from a handler). If several are missing, say so at the plan gate: it may make
   this L.
2. **Crossing processes.** The cache lives in each API process; the changes commit in other processes. Each API
   process subscribes in Redis to the channel the relay already publishes these on (the `drops` lifecycle channel,
   or `drop:<id>`; the plan picks, with the volume each carries during a live drop: bids must not evict). Never a
   database read per request (that would undo B31).
3. **What is dropped.** On a change to drop D: its `GET /drops/{D}` entry, its `GET /drops/by-code/{code}` entry
   (the cache indexes entries by drop id, or the event carries the code; the plan picks), and every `GET /drops`
   page (all list keys: a list's membership can change). Optional, the plan decides: `GET /drops/{D}/result` on a
   prize state change (AWARDED → FULFILLED / FORFEITED), which request 025 doesn't ask for.
4. **The race with a read in flight** (concurrency-clock). A read that started before the change and lands after
   the eviction must not store its old answer, and its waiters must not replay it. For example, a per-drop
   generation (or a global one for the lists) taken at the flight's start and checked at the store. The
   single-flight rules stay as B31 left them.
5. **When eviction can't happen.** Redis is down, the subscription drops, or a message is lost (pub/sub keeps
   nothing). The plan picks the fallback: keep the N s bound as today (recommended; say so in the contract), or
   stop serving shared copies until the subscription is back. A process that re-subscribes drops everything it
   holds (it can't know what it missed). The process starts with an empty cache, so a start needs nothing.
6. **The honest bound.** The eviction comes after the commit by the relay's lag (outbox poll + Redis). The contract
   sentence says what the server guarantees, not more: request 025's text ("at once") or a short stated lag ("within
   about a second of the change; up to N s while the server can't hear changes"). The plan writes it. A CDN in
   front (none today; Render's edge caching is off) could still serve one for N s, as request 025 says.
7. **Contract:** patch 0.13.38 (descriptions only): request 025's sentence, adjusted per 5 and 6, in the
   shared-reads paragraph; CHANGELOG. No schema, path, status, WS event or `ErrorCode` change. Request 025 goes to
   `accepted` when the plan is approved and `in-contract` on merge. /pm tells drop-frontend's PM.

## Not in scope
The 5 s window itself (kept by drop-frontend's choice (a)), `GET /winners`, a CDN purge (none stands in front), the
client's 10-minute cache (drop-frontend's side), bids and counts (they stay up to N s old, as the contract says).

## Acceptance criteria
1. For each of the seven changes, made by the process that makes it in production: an anonymous `GET /drops/{id}`,
   by-code and `GET /drops` read before it is cached; a read after the eviction answers the new state (status,
   `startAt`, `postponedFromStartAt`, `joinOpen`), not the copy. A slow test, with the relay and Redis as in
   `make dev`.
2. A read in flight across the change never stores or replays the old answer (a unit test with the cache's own
   clock and a held route; and the slow test if it can be made deterministic).
3. A bid never evicts (a LIVE drop's reads stay shared between bids).
4. Redis down or the subscription lost: the chosen fallback holds (a test); re-subscribing drops every entry.
5. B31's tests stay green (`tests/integration/test_b31_shared_reads.py`, the shared-reads unit tests,
   `test_drops_api::test_cache_headers`); the contract drift check passes; the new sentence matches what is built.

## Gates
`make check`, the task's own tests, and the slow files it touches by file. `make gate` and `make perf AB=main` are
owed under the owner's standing word (27 Nov 2026; BACKLOG §3). `api.py` and `shared_reads.py` are perf paths
(CLAUDE.md), so the report says so and BACKLOG §3 gets the perf row. Reviews: concurrency-clock (required: the race,
the subscription, cross-process), contract-keeper (the sentence, 0.13.38).

**Size:** M (~2 h + gates), assumed. L if several of the seven changes write no outbox row today (scope 1).
**Owner decisions:** none expected (the fallback and the wording take the recommended answers under the standing
approval of 27 Nov 2026; not money, not breaking, no protection removed).
