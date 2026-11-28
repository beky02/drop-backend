# B21a report — the players-only room: session tickets, the room or the lobby, `lobby.tick`

Branch `task/B21a` from main `d589157` (contract 0.13.13 → **0.13.15**, after B23e's 0.13.14; migration head 0016,
no migration), in its own worktree alongside B23e. Plan: `docs/tasks/B21a/plan.md` (auto-approved; every plan-gate
answer the recommended one, under **the owner's standing approval (27 Nov 2026)**). Specs: `docs/tasks/B21a/spec.md`
(this task), `docs/tasks/B21b/spec.md`, `docs/tasks/B21c/spec.md` (the project-lead's split of B21).

## 1. What changed
- **Tickets need a session** (`app/modules/live/router.py`, `tickets.py`): `POST /live/ticket` takes `CurrentUserDep`
  (401 without a session or with a bad header, 403 suspended, no consent gate), rate limited per user only.
  `TicketClaims` always has a user and a session; a stored `{"u": null, "s": null}` (a spectator ticket minted before
  the deploy) redeems as none, so the socket closes 4401. `Conn.user_id` / `session_id` are never None.
- **`sub` decides a mode** (`app/modules/live/hub.py`): after the snapshot read, **ROOM** (registered, or anyone once
  the drop has ended), **LOBBY** (a LIVE or PAUSED drop the user isn't in) or **WAITING** (a SCHEDULED one). Each mode
  takes its own message types (`messages.ROOM_TYPES`, `LOBBY_TYPES`, `WAITING_TYPES`), checked live and at the
  buffer's flush: a lobby never gets a `bid`, `registered` or `you`. The member read is `DbLiveSource.you`, now None
  without an ACTIVE registration (`registered_among` first: one indexed read for a non-player).
- **The lobby** (`app/modules/live/lobby.py`, `app/core/live.py` `lobby_clock`): the card's clock and counts from the
  public snapshot at the gateway's DB-clock estimate (never before the read); `phase.kind` is B26b's.
- **`lobby.tick`**: any drop message, or the clock reaching the next phase or 0:00 (one timer per drop), marks the
  lobby dirty; a build reads the shared snapshot at most once per `LOBBY_TICK_MS` (1 s) per drop per process, and the
  tick goes to each lobby socket whose fields differ and whose last read is not newer. None after `closed` /
  `cancelled`; the ticker stops with the drop's last lobby socket.
- **The start and feed loss**: `started` resyncs WAITING subscriptions into lobbies (one read for the drop, no member
  read); feed-up resyncs LOBBY and WAITING ones without a member read.
- **The hub's timers are injectable** (`call_later`, `lobby_tick_ms`, beside `monotonic_ms`): the lobby tests run on a
  fake clock, no sleeping (B13a).
- **Contract** (0.13.15): WS `lobby`, `lobbyTick`, `lobbyFields` built (marks removed), `lobbyFields.phase.kind` marked
  B26b (no longer required), the snapshot's B21 pending answered, the "until B21" sentences gone; `POST /live/ticket`
  bearer only; every other B21 mark retagged B21b (the bid log while live, `log.csv`, `paused`'s times) or B21c (020,
  the decision ceiling, `Config.bid`). CHANGELOG with Frontend notes.
- **Docs:** ADR-014's B21a amendment, ADR-019's "As built (B21a)", TDD §0 row 7, §3.2, §6, the live README, the infra
  README's edge-cap line, the gateway's docstring.

## 2. Criteria ↔ evidence
(filled in below)

## 3. Runs
(filled in below)

## 4. Reviews
(filled in below)

## 5. Gates not run, owed
(filled in below)

## 6. Board changes for the merge
(filled in below)
