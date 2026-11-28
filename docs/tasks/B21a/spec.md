# B21a — The players-only room: session tickets, room or lobby

**Status:** split from B21 by the project-lead (28 Nov 2026, the owner's standing approval); part 1 of 3 (B21b: the
bid log while live and `paused`, after B23e; B21c: the bid decision ceiling and 020's in-progress rule). Approved
at its plan gate (28 Nov 2026, the owner's standing approval; `lobby.tick` kept in B21a, plan §7).
**Depends on:** B19a, B20a (merged `87f2b41`)
**Blocks:** M2, the first phone demo (B21 lands with drop-frontend's V5, joint plan §4); drop-frontend V3's lobby
mode for cards
**Read first:** `docs/v2-joint-plan.md` §3.1 O5, §4 ("Breaking changes in 0.13.0", "M2 lands B21 and V5 together"),
§8 (the gateway's capacity with lobby sockets), Appendix A5; `docs/decisions/ADR-019-join-while-live.md` (no watching
without paying, the lobby stream); ADR-014; `contracts/ws-events.schema.json` (root description, `lobbyFields`,
`lobby`, `lobbyTick`, `snapshot` and its B21 `x-pending`, `isRegistered`); `contracts/openapi.yaml` `POST
/live/ticket`; `app/modules/live/README.md`; B18 report Follow-ups (the gateway's clock sample)

## Goal
No watching without paying on the socket: a ticket needs a session, a player gets the room, and anyone else gets
only a LIVE or PAUSED drop's clock and counts (the lobby), or a SCHEDULED drop's lifecycle messages.

## Scope
1. **Session tickets.** `POST /live/ticket` takes `CurrentUserDep` (401 without a session, 403 suspended or closed
   as today), rate limited per user only. `SPECTATOR` goes from `app/modules/live/tickets.py`; a stored ticket
   without a user (issued before the deploy, at most `LIVE_TICKET_TTL_S` old) redeems as no ticket (4401).
2. **`sub` by registration and status** (a registration = an ACTIVE one, as `you.isRegistered` reads it):
   - registered → the room, as today (snapshot, `you`, `bid`, `registered`, lifecycle messages);
   - not registered, drop ended (AWARDED, NO_WINNER, CANCELLED, POSTPONED until B25) → its snapshot, as today;
   - not registered, LIVE or PAUSED → `lobby` (the `lobbyFields`, `seq` = the snapshot's, `serverTime`), then
     the lifecycle messages; never `bid`, `registered` or `you` (the contract lists what a lobby sub gets);
   - not registered, SCHEDULED → nothing in answer; `started`, `cancelled`, `postponed` only; after `started`
     the server sends that sub a `lobby`, and it is a lobby sub from then on.
   A `sub` again re-decides (after a join it gives the room). A `you` from the user's channel for a drop the
   socket holds as a lobby or SCHEDULED sub is not sent.
3. **`lobby.tick`** (part 2, see "Split line"): per drop with lobby subs, at most one a second and only when a
   lobby field changed: a bid (deadlineAt, bidCount, phase), the count (registeredCount), a phase reached by time
   (phase, nextPhaseAt), a pause or resume (status, pausedAt, deadlineAt, joinOpen), `joinOpen` turning false at
   deadlineAt. Stops at `closed` / `cancelled`. From the drop's existing channel: no new Redis traffic (plan §8).
4. **The lobby's fields** come from a pure projection (`app/core/live`, tests first, 100 %) of the last snapshot
   and the feed's deltas, at the gateway's estimate of the database clock (`clock_sync`, the `serverTime`
   source), never the process clock. `joinOpen` is a hint (LIVE and before deadlineAt): the join decides on
   `clock_timestamp()` (B20a). While PAUSED, `pausedAt` is the drop's `paused_at`: after a `paused` message
   (which carries no `pausedAt` until B21b) the lobby takes it from a fresh snapshot read, shared per drop.
5. **Contract** (0.13.15, a patch: it delivers 0.13.0's approved breaking items "`POST /live/ticket` needs a
   session" and "a non-player's `sub` gets the lobby"): remove the `x-implemented: false` / `x-task: B21` marks on
   `lobby`, `lobbyTick`, `lobbyFields` and the B21 `x-pending` on `snapshot` and `POST /live/ticket`; the ticket's
   `security` becomes bearer only; reword every "Until B21" line those carry (root description, `isRegistered`,
   the ticket's 401). `paused.pausedAt` / `remainingMs` keep their marks (B21b). CHANGELOG with Frontend notes.
6. **Fold-in** (BACKLOG §4): `tests/unit/live/test_hub.py::test_a_cached_snapshot_expires` made clock-free with
   the Hub's injected `monotonic_ms` (no `asyncio.sleep` against the cache age).

## Criteria
1. `POST /live/ticket` without a session → 401 `UNAUTHENTICATED` (problem+json); with one → a ticket bound to
   it; the per-IP path is gone. A test. A Redis value `{"u": null, "s": null}` redeems as None → close 4401. A
   test.
2. A registered user's `sub` (SCHEDULED, LIVE, PAUSED, ended) gets exactly today's room messages. The gateway
   integration tests that used spectator tickets use session tickets and keep their assertions.
3. A non-player's `sub` to a LIVE drop gets one `lobby` valid against the schema (`GATEWAY_VALIDATE_OUTGOING`),
   then lifecycle messages, and no `bid`, `registered`, `you` or `snapshot` while bids, joins and the user's own
   `you` flow. The same for PAUSED (`pausedAt` set, `joinOpen` false). Tests (hub unit + one integration).
4. A non-player's `sub` to a SCHEDULED drop answers nothing; it gets `started` then a `lobby`; `cancelled` and
   `postponed` reach it; `phase.soon`, `bid` and `registered` don't. Tests.
5. A non-player's `sub` to an ended drop gets its snapshot (`isRegistered` false). A test.
6. After a join, a `sub` again on the same socket gives the room (snapshot, then `you`). A test.
7. `lobby.tick`: at most one per drop per second on the injected clock, none when nothing changed, one when a
   phase is reached with no bid, one after `paused` carrying `pausedAt`; `seq` is the latest bid seq and the gap
   rule isn't applied. Hub unit tests with the injected monotonic clock and a fake DB-clock estimate (no sleep,
   no `perf` marker needed); the projection's unit and property tests in `tests/core`.
8. `messages.ALLOWED_FIELDS` gains `lobby` and `lobby.tick` (`test_allowed_fields_are_the_schemas` stays green);
   the drift tool and the WS schema test find no `x-task: B21` mark left on what this task built (a test like
   B20a's `test_no_b20_mark_left`, scoped to B21a's items).
9. `test_a_cached_snapshot_expires` uses the injected clock; `tools/timing_scan.py` finds no new unlisted clock
   read in the changed tests.
10. `app/modules/live/README.md` (routes, `sub` rules, close codes) and the contract's Frontend notes say what
    changed.

## Split line (proposed at scope: the whole is ~2.5–3 h)
Part 1 (B21a): scope 1, 2, 4 (the `lobby` message only), 5, 6; criteria 1–6, 8 (`lobby` only), 9, 10. Part 2
(B21d, proposed, no spec yet): scope 3 and the tick's half of 4; criteria 7 and 8's `lobby.tick`; `lobbyTick`
keeps its mark until then. Both before M2. The plan gate decides.

## Out of scope
The bid log and `log.csv` refusals and `paused` with `pausedAt` / `remainingMs` (B21b); the bid decision ceiling
and 020 (B21c); `Phase.kind` stored and served (B26b, see D1); `tests/load/_clients.py`'s viewers (spectator
tickets today: a §4 row with the K re-measure); `app/shared/config.py` (B23e's while it is open: no new setting,
the 1 s lobby interval is a module constant; the unused per-IP ticket limit stays defined, a §4 row).

## Gates
`make gate` (B13b; the full `make verify` at the owner's word). **`make perf AB=main`** (the gateway and
`app/modules/live`, B13): the perf tests it reaches, at least `tests/concurrency/test_gateway_fanout_load.py`
(`make gate DRY=1` prints the list), after B26a's and B20a's owed A/B runs (BACKLOG §3). The capacity knee (B12
scenario K) with lobby sockets stays owed in BACKLOG §3 (before the pilot). Reviews: concurrency-clock,
security-privacy, contract-keeper.

## Open decisions (plan gate)
- **D1** `lobbyFields.phase.kind` is required, but phase kinds are stored and served by B26b (not merged). A: make
  it optional with `x-implemented: false, x-task: B26b` in 0.13.15 (the client falls back to the index, as on
  `Phase.kind` today); B26b makes it required. B: B26b first. C: derive the kind by index from the defaults now.
  Recommended: A.
- **D2** `test_gateway_fanout_load.py` (perf) connects 5,000 spectators. A: they become players (users, sessions
  and ACTIVE registrations inserted by its fixture): the room fan-out is measured as on `main`. B: lobby subs.
  Recommended: A (the A/B compares like with like; the lobby's cost is the K re-measure, §3).
