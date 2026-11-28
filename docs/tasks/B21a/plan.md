# B21a plan — the players-only room: session tickets, the lobby, lifecycle-only before the start

**auto-approved** (chain mode, started by /pm). Every plan-gate answer below is the recommended one, taken under
**the owner's standing approval (27 Nov 2026)** and listed in §7. **Two owner asks** (§8), asked at the end, before
/pm merges (neither changes what is built): **the owed perf runs** (B26a's `make perf AB=cf43158`, then B20a's
`AB=363ad2a`, then this task's `AB=main`; ~15–20 min each, alone on the machine, on AC power) and **the merge's
timing** (B21a on backend `main` before drop-frontend's V5: a breaking contract change's landing, the owner's).

Branch `task/B21a` from main `d589157` (contract 0.13.13, migration head 0016), in its own worktree, alongside
**B23e** (the share page, its own worktree). Shared with B23e: `contracts/openapi.yaml` and
`contracts/ws-events.schema.json` (different sections), the CHANGELOG head and
`tests/contract/test_b17_v2_contract.py` (B23e told before it is edited). B23e took 0.13.14 and merged first
(`2a0e1bf`); this task's CHANGELOG entry was "0.13.x (B21a)" until then, and is 0.13.15 since main was merged in. Files left to B23e:
`app/modules/public_log/router.py`, `app/shared/config.py`, `app/modules/drops/interface.py`, the nginx
templates, `tests/ingress/`.

Scope brief: the project-lead (`scope B21`, as B21a). Specs: `docs/tasks/B21a/spec.md` (this task),
`docs/tasks/B21b/spec.md` (the bid log while live, `paused` fields), `docs/tasks/B21c/spec.md` (the bid decision
ceiling, 020's in-progress rule). `docs/tasks/B21/spec.md` stays as the parent.

## 1. Design

### 1.1 Tickets need a session
- `POST /live/ticket` takes `CurrentUserDep` (a session; no consent, as before): no Authorization header → 401
  `UNAUTHENTICATED`, a bad one → 401, a suspended or closed account → 403. Rate limited per user only (the
  per-IP policy has no caller; its settings live in `app/shared/config.py`, B23e's file: a follow-up removes them).
- `TicketClaims` always has a user and a session (`SPECTATOR` is gone). A stored ticket without a user (minted
  before the deploy, ≤ 60 s old) is refused like a used one: the socket closes 4401 and the client gets a new
  ticket, which now needs a session.
- `Conn.user_id` / `session_id` are never None: the types and the ticket's decode enforce it (a runtime guard in
  `admit` would be unreachable code under mypy's `warn_unreachable`).

### 1.2 Three kinds of subscription
Every `sub` decides, after its snapshot read, what the subscription is (`Mode`):

| Mode | When | Sent on `sub` | Then |
|---|---|---|---|
| `ROOM` | registered (ACTIVE) in the drop, any status; or anyone, once the drop has ended (CLOSED, AWARDED, NO_WINNER, CANCELLED) | `snapshot` (+ `you` if registered), then the buffer minus what it covers | every drop message (bids, `registered`, lifecycle) and the user's `you` (today's room) |
| `LOBBY` | not registered, LIVE or PAUSED | `lobby`, then the buffer's lifecycle messages and newer `lobby.tick`s | lifecycle messages and `lobby.tick`; never `bid`, `registered`, `you` |
| `WAITING` | not registered, SCHEDULED (or the old POSTPONED status, which has ended: ROOM) | nothing | `started`, `cancelled`, `postponed` only; after `started`, a `lobby` (the sub becomes `LOBBY`) |

- **The registration check is part of the member read the room already does.** `LiveSource.you` returns None when
  the user has no ACTIVE registration (a `registered_among` read first, in the same REPEATABLE READ snapshot as
  the `you`; a non-player costs one indexed read, not the wallet and limits reads). The read follows the snapshot
  read, as today's `you` does; a join committed between the two reads makes a room sub whose `you` is newer than
  its snapshot, as today's (the buffer's flush already handles that order).
- **A join doesn't move a socket into the room**: the contract says to `sub` again after a join, and that `sub`
  decides again. The hub learns of registrations only through `sub` (a `registered` message carries a count, not
  who).
- **Messages are filtered per mode**, both live and when a buffer is flushed: each subscription keeps the set of
  message types it takes (`ROOM_TYPES`, `LOBBY_TYPES`, `WAITING_TYPES`), and `_emit` checks `out.kind in
  sub.takes`. A `you` goes only to ROOM subscriptions (a non-player has no `you`).
- **The no-gap rule is unchanged for rooms.** A lobby has no gap rule (the contract): it is eventually exact
  (§1.3). A WAITING subscription only needs lifecycle messages, which the buffer keeps through its sync.

### 1.3 The lobby and `lobby.tick` (kept in B21a: the lead's B21d split not taken, §7)
- **`lobby` is built from the drop's public snapshot** (`app/modules/live/lobby.py`, pure): `status`,
  `deadlineAt`, `pausedAt`, `phase {index, resetS}` (`kind` is B26b's: phases carry no kind yet, so it is marked
  `x-implemented: false`, `x-task: B26b` like `phase.kind`, and the implemented view doesn't require it),
  `nextPhaseAt`, `registeredCount`, `bidCount`, `joinOpen`, with the base `seq` (the drop's last bid seq) and
  `serverTime`. The clock fields are `core.live.lobby_clock` (pure, tests first, 100 %: `snapshot_clock` plus
  `joinOpen` and the next time-driven change) at the time it is built: the gateway's estimate of the DB clock
  (`clock_sync`, the `serverTime` source; never earlier than the snapshot's own read), never the process clock, so
  the phase is right also for a snapshot read up to a second earlier. `joinOpen` is a hint (LIVE and before
  `deadlineAt`, `core.schedule.join_open`'s rule); the join decides on `clock_timestamp()` (B20a). The lobby is the drop card's clock: nothing in it is
  per user, nothing is a bid or a handle.
- **`lobby.tick`: per drop, at most one a second, only when a field changed.** Every message on the drop's
  channel (a bid, `registered`, a lifecycle message) marks the drop's lobby dirty while it has LOBBY
  subscriptions. A dirty lobby is rebuilt at most once per `LOBBY_TICK_MS` (1,000) from a snapshot whose read began
  after the message arrived (the drop's existing single-flight read and cache: a room sub arriving at the same
  time shares it), and sent as `lobby.tick` to the LOBBY subscriptions only when its fields differ from the last
  tick's. So the lobby costs at most one snapshot read per drop per second per gateway process while the drop
  moves, whatever the number of lobby sockets, and no new Redis traffic (ADR-019's "a projection of the drop's
  existing feed").
- **Time-driven changes tick too:** a LIVE lobby also changes at the next phase boundary (`phase`,
  `nextPhaseAt`) and at `deadlineAt` (`joinOpen` turns false), with no message. After each build the hub arms one
  timer at the earlier of the two (DB clock, through the gateway's offset); when it fires, the lobby is dirty. A
  PAUSED lobby stands still (no timer).
- **"Changed" is per subscription** (as built, after the tests found the per-drop version wrong): each lobby
  socket keeps the fields it last got and the read they came from; a tick goes to those whose fields differ, never
  from an older read than theirs, never from a read that began before a lifecycle message (review fixes).
- **A buffered `lobby.tick`** (one that arrived while a LOBBY subscription was syncing) is covered by the
  subscription's snapshot when it was built from an older read (the `registered` rule, `counted_at_ms` = the read's
  DB time).
- **After `closed` or `cancelled`** the lobby is over: the subscription gets the lifecycle message and no more ticks
  (the builder answers None for an ended status). `sub` again gives the ended drop's snapshot.

### 1.4 Before the start, and the start itself
- A WAITING subscription gets nothing on `sub` (the contract: lifecycle messages only), then `started`,
  `cancelled` or `postponed` as they come.
- **On `started`** the hub forwards it, then resyncs each WAITING subscription of the drop **without a new
  registration check** (`recheck=False`): one snapshot read for the drop (single-flight, its read after the
  `started` arrived, so it shows LIVE), and each gets a `lobby` and becomes LOBBY. Skipping the member read keeps
  a start with thousands of browsing sockets at one read, not one per socket (a user who joined meanwhile `sub`s
  again for the room, as the contract says). A WAITING subscription still syncing when `started` arrives finds it
  in its buffer: it is flushed, and the same resync follows.

### 1.5 Feed loss and the session recheck
- On `on_up` every subscription resyncs, as today; LOBBY and WAITING ones with `recheck=False` (no member read: a
  reconnect storm doesn't cost a member read per browsing socket), ROOM ones with their `you`.
- The session recheck now covers every socket (all are signed in).

### 1.6 What stays
Coalescing, the snapshot cache and its age bound, the caps, `NOT_FOUND`, close codes, the mask guard and `trim`
(now with `lobby` and `lobby.tick` in `ALLOWED_FIELDS`, `phase` trimmed to `index`, `kind`, `resetS`), the
read-only role, `serverTime`. No migration, no golden file, no flag.

## 2. Acceptance criteria → tests

| # | Criterion | Tests |
|---|---|---|
| 1 | `POST /live/ticket` needs a session: 401 without one or with a bad one, 403 suspended; the ticket is bound to the session | `tests/integration/test_live_ticket_api.py::test_no_session_is_401`, `::test_ticket_is_bound_to_the_session` (kept), `::test_bad_header_is_401` (kept), `::test_suspended_is_403` (kept) |
| 2 | A ticket stored without a user is refused (4401); the hub refuses a socket without a user | `tests/unit/live/test_tickets.py::test_a_ticket_without_a_user_is_refused`, `tests/unit/test_gateway_ws.py::test_a_spectator_ticket_is_closed_4401` |
| 3 | A player's `sub` gets the room at every status (snapshot, `you`, bids, `registered`, lifecycle) | `tests/integration/test_gateway_live.py::test_player_snapshot_by_status`, `::test_players_get_the_room_and_their_you` |
| 4 | A non-player's `sub` to a LIVE or PAUSED drop gets `lobby`, then `lobby.tick` and lifecycle messages; never `bid`, `registered`, `you`, a handle or a mask | `tests/integration/test_gateway_live.py::test_outsider_gets_the_lobby`, `tests/unit/live/test_hub_modes.py::test_lobby_gets_no_bids_no_you_no_registered`, `::test_lobby_gets_lifecycle_messages` |
| 5 | `lobby.tick`: at most one a second per drop, only on change; a time-driven change (phase boundary, 0:00) ticks | `tests/unit/live/test_hub_modes.py::test_lobby_tick_at_most_once_per_interval`, `::test_no_tick_without_a_change`, `::test_a_phase_boundary_ticks`, `::test_ticks_share_one_read_per_drop`, `tests/integration/test_gateway_live.py::test_outsider_gets_the_lobby` |
| 6 | The lobby's fields are the drop card's clock and counts (pure builder, PAUSED frozen, `joinOpen`) | `tests/unit/live/test_lobby.py` (every status; phase at build time; PAUSED; `joinOpen` at and after 0:00), `tests/unit/core/test_live.py::test_lobby_clock_*` (and a property: the next change is the first time the fields differ) |
| 7 | A non-player's `sub` to a SCHEDULED drop gets nothing, then `started` (→ `lobby`), `cancelled`, `postponed`; no `registered` | `tests/unit/live/test_hub_modes.py::test_waiting_gets_lifecycle_only`, `::test_started_turns_waiting_into_lobby_with_one_read`, `::test_started_in_the_buffer_turns_into_lobby`, `tests/integration/test_gateway_live.py::test_outsider_before_the_start` |
| 8 | An ended drop's snapshot goes to anyone | `tests/integration/test_gateway_live.py::test_outsider_snapshot_of_an_ended_drop` (AWARDED, NO_WINNER, CANCELLED) |
| 9 | After a join, `sub` again gives the room | `tests/unit/live/test_hub_modes.py::test_sub_again_after_joining_gives_the_room`, `tests/integration/test_gateway_live.py::test_join_then_sub_again_gives_the_room` |
| 10 | A resync after feed loss keeps each subscription's mode, with no member read for lobby and waiting ones | `tests/unit/live/test_hub_modes.py::test_resync_keeps_the_lobby_without_a_member_read` |
| 11 | The no-gap property holds for rooms; lobbies are eventually exact | `tests/property/test_hub_props.py` (players), `tests/property/test_lobby_props.py::test_lobby_ends_exact` |
| 12 | The schema: `lobby`, `lobby.tick` implemented (marks removed but `phase.kind` → B26b); `snapshot`'s B21 pending answered; `ALLOWED_FIELDS` = the schema | `tests/unit/live/test_messages.py::test_allowed_fields_are_the_schemas`, `tests/contract/test_b17_v2_contract.py` (C23–C25 rows; `test_no_b21a_mark_left`, like B20a's), `make check`'s drift steps |
| 13 | Privacy: no number, handle or user id in a lobby frame | `tests/integration/test_gateway_live.py::test_outsider_gets_the_lobby` (frames scanned), `test_no_pii_in_logs.py::test_b08_flows_log_no_pii` (kept) |

Existing tests that used spectators move to players (the room) or outsiders (the lobby): `tests/unit/live/test_hub.py`,
`tests/unit/test_gateway_ws.py`, `tests/property/test_hub_props.py`, `tests/integration/test_gateway_live.py`,
`test_gateway_sessions.py`, `test_gateway_feed.py`, `test_live_ticket_api.py`, and the perf test
`tests/concurrency/test_gateway_fanout_load.py` (5,000 room sockets of 5,000 players, a socket each). The
load harness's viewers (`tests/load/_clients.py`) sign in later (a §4 row, with the K re-measure).

## 3. Files
- `contracts/ws-events.schema.json`: marks removed from `lobby`, `lobbyTick`, `lobbyFields`; `lobbyFields.phase.kind`
  marked B26b; `snapshot`'s B21 `x-pending` removed; root description and `snapshot.isRegistered` without the
  "until B21" sentences.
- `contracts/openapi.yaml`: `POST /live/ticket` bearer only, its B21 `x-pending` removed, the "until B21" lines
  gone; `info.version` 0.13.15 (after B23e).
- `contracts/CHANGELOG.md`: "0.13.x (B21a)" → 0.13.15.
- `app/modules/live/`: `tickets.py`, `router.py`, `connection.py`, `hub.py`, `messages.py`, `source.py`,
  `snapshot.py` (the `LiveDrop` kept on `PublicSnapshot` for the lobby builder), new `lobby.py`, `README.md`.
- `app/core/live.py`: `lobby_clock(...)` (pure).
- `app/shared/ratelimit.py`: the ticket's per-IP policy removed if nothing else reads it (its settings stay in
  `config.py`, B23e's: follow-up).
- Docs: ADR-014 amendment (spectators gone), ADR-019 "As built (B21a)", TDD §0 row 7, §3.2, §6 (spectators),
  `docs/tasks/B21a/report.md`.
- Tests as in §2.

## 4. Contract
Patch bump (0.13.15), no operation or `ErrorCode` added, no golden file. It delivers 0.13.0's approved breaking items
**spectator tickets removed** and **no watching without paying** (the lobby), which drop-frontend's V5 reads; it
lands on both mains together (the spec, ADR-019). `phase.kind` in the lobby is B26b's, as everywhere else.

## 5. Backlog rows (the lead's scope)
- **Taken:** `test_a_cached_snapshot_expires` made clock-free (the hub's injected `monotonic_ms`, §4); "Specs'
  Gates still say `make verify`" (the three part specs say `make gate`; the parent points to them).
- **Moved by the lead** (they don't touch B21a's files): the pause row and 005 → B21b; `bid_labels` / `BidLabel`,
  `Config.bid`'s `x-pending` and 020 → B21c; `sample_db_clock` re-tagged to the next task that changes
  `app/shared/db.py`'s clock sample; §3's K re-measure re-tagged to B21a, owed.
- **New rows at the close:** `tests/load/_clients.py`'s viewers need session tickets (S1, S2 answer 401 after
  B21a; with the K re-measure, before the pilot); the unused per-IP ticket limit (`rate_limit_ticket_ip_*`,
  `Limits.ticket_ip`) removed once `app/shared/config.py` is free (after B23e).

## 6. Gates, reviews
- `make check`; the new and changed test files (unit, property, and the slow gateway files, one session at a
  time with B23e); `make gate`, `make perf` and `make verify` not run (the owner, 27 Nov 2026), owed in the report.
- **Perf is required** (the gateway and `modules/live`): the fan-out perf test reaches it. Owed or run per §8.
- Reviews: **concurrency-clock** (must: the sync, the start transition, the ticker), **security-privacy** (the
  tickets, what a lobby shows), **contract-keeper**.

## 6.1 Risks
- **A start with many WAITING sockets**: one snapshot read and N `lobby` sends; no per-socket read (§1.4).
- **The lobby's reads**: at most one snapshot read per drop per second per process while the drop moves; under a
  bid storm the room's subs don't read at all, so this is the gateway's only steady read (measured with the knee
  re-measure, BACKLOG §3).
- **Every socket now does a member read on `sub`** (a non-player's is one indexed read): a connect storm of 5,000
  sockets is 5,000 reads behind `GATEWAY_READ_CONCURRENCY` where spectators did none. The fan-out perf test's
  connect numbers show it.

## 7. Answers taken (the owner's standing approval, 27 Nov 2026)
- **The split:** B21a (this), B21b (the bid log while live, `paused` fields, 005's rest, the pause row), B21c (the
  bid decision ceiling, 020, `Config.bid`'s mark, the `bid_labels` removal), as the lead wrote them.
- **The spec's split line (B21d = `lobby.tick`): not taken.** `lobby.tick` stays in B21a (/pm's scope): a lobby
  without ticks freezes the card's clock at the first bid, so V5 can't use one without the other; a separate part
  would cost one more contract bump and merge for about an hour of work, and the design (§1.3) needs no more than
  what the `lobby` message already reads. `lobbyTick`'s mark goes with `lobby`'s. Size: L.
- **D1 = A:** `lobbyFields.phase.kind` marked `x-implemented: false, x-task: B26b` (the implemented view drops it from
  `required`, as with `phase.kind`); B26b serves it. No kinds are stored yet.
- **D2 = A:** the fan-out perf test's 5,000 sockets are players (its fixture inserts the users, sessions and ACTIVE
  registrations: 5,000 players, a socket each), so `AB=main` compares the room's fan-out with the
  room's.
- **The lobby rebuilt from a fresh snapshot, not replayed from the messages' deltas** (the spec's scope 4 asks
  for "the last snapshot and the feed's deltas"): every message only marks the lobby dirty, and the rebuild reads
  the drop's shared snapshot (single-flight, cached), at most once a second per drop per process. Replaying deltas
  goes wrong with lifecycle messages that share a seq (pause, resume, pause with no bid between: a buffered
  `paused` can't be told from one the base already shows), `paused` has no `pausedAt` until B21b (the spec reads a
  fresh snapshot for it anyway), and "the snapshot always wins" is the contract's rule. The cost is bounded by
  drops × processes, never by lobby sockets, and adds no Redis traffic (ADR-019's wording holds).
- **No `registered` to a lobby sub** (the lead's conflict 2): the root description lists what a lobby sub gets and
  `registered` isn't a lifecycle type; the count rides on `lobby.tick`.
- **No member read on the start transition or a feed resync** for lobby and waiting subscriptions (§1.4, §1.5).

## 8. Owner asks (at the end, before /pm merges)
**Answered by the owner, 28 Nov 2026 (this session), both the recommended answer:** the perf runs **owed** (B26a's,
B20a's and B21a's `make perf AB=…` in BACKLOG §3, run together before M2's phone demo), and **merge now** (B21a
on backend `main` before V5, "lands together" read as "deploy together"; drop-frontend told at the merge).

1. **The perf runs:** B26a's `make perf AB=cf43158` and B20a's `AB=363ad2a` are owed before this task's
   `make perf AB=main` (gateway, live). Run the three now (on AC power, alone on the machine, ~15–20 min each,
   with the owner's `make dev` stopped), or owe them in BACKLOG §3 with B26a's and B20a's? Recommended: owe them,
   as the owner chose for B20a (28 Nov 2026), and run them together before M2's phone demo.
2. **The merge's timing** (the lead's conflict 3): the joint plan says "M2 lands B21 and drop-frontend's V5
   together, on both mains", while chain mode merges on green. Once `main` has B21a, the owner's `make dev`
   (served from the main checkout for drop-frontend's real-backend tests) refuses tickets without a session and
   sends a signed-in non-player the lobby, which today's mini-app can't read. Recommended: merge B21a into
   backend `main` now and read the joint plan's condition as "deploy together" (nothing is hosted; drop-frontend
   builds against MSW and the marks, and its real-backend tests of the room sign in and join first), telling
   drop-frontend at the merge; the alternative is to hold `task/B21a` unmerged until V5 is ready.

## 9. Doc conflicts (none without a recommendation)
1. `lobbyFields.phase.kind` required vs kinds being B26b's: D1 (§7).
2. Whether a lobby sub gets `registered`: not (§7).
3. "M2 lands B21 and V5 together" vs chain mode's merge on green: the owner's (§8.2).
4. The parent spec's Gates say `make verify`: read as `make gate` (B13b); the part specs say so.
5. TDD §0 row 7, §3.2 and §6 still give spectators a ticket and the room: ADR-019 (accepted) replaces them; this
   task rewrites them.
6. The spec's scope 4 (deltas) vs this plan's fresh snapshot: §7, recommended answer taken.
