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
The spec's criteria (`docs/tasks/B21a/spec.md`); every test named ran green on 28 Nov 2026 (the fast ones in
`make check`, the slow ones with `pytest -m "slow and not perf"` on the gateway files, §3).

| # | Criterion | Evidence |
|---|---|---|
| 1 | `POST /live/ticket` without a session → 401 problem+json; with one → bound to it; no per-IP path; `{"u": null, "s": null}` → None → 4401 | `tests/integration/test_live_ticket_api.py::test_no_session_is_401`, `::test_signed_in_ticket_is_bound_to_the_session`, `::test_bad_token_401`, `::test_suspended_403`, `::test_rate_limited_per_user` (an anonymous call is 401, not a per-IP bucket); `tests/unit/test_gateway_ws.py::test_a_spectator_ticket_from_before_b21a_closes_4401`; `tests/integration/test_gateway_sessions.py::test_signed_in_ticket_gets_its_users_channel` |
| 2 | A player's `sub` gets today's room at every status; the gateway tests that used spectators use session tickets and keep their assertions | `tests/unit/live/test_hub_modes.py::test_a_player_gets_the_room_at_every_status` (6 statuses); `tests/integration/test_gateway_live.py::test_snapshot_by_status` (7 statuses: a player, or anyone once ended), `::test_lifecycle_messages_forwarded`, `::test_opted_out_bidder_has_phone_mask_null`, `::test_subscribing_during_a_burst_never_leaves_a_gap`, `::test_burst_is_coalesced`, `::test_registered_coalesced_with_the_exact_count`, `test_gateway_feed.py`, `test_gateway_sessions.py` (all on players); `tests/unit/live/test_hub.py` (players by default); `tests/property/test_hub_props.py` (the no-gap property, on players) |
| 3 | A non-player's `sub` to LIVE gets one valid `lobby`, then lifecycle messages, never `bid` / `registered` / `you` / `snapshot` while bids, joins and their own `you` flow; PAUSED the same (`pausedAt`, `joinOpen` false) | `tests/integration/test_gateway_live.py::test_outsider_gets_the_lobby` (bids, pause, resume; no handle or mask in any frame), `::test_snapshot_by_status[LIVE,PAUSED]` (the lobby against the DB row); `tests/unit/live/test_hub_modes.py::test_lobby_is_the_cards_clock_only`, `::test_lobby_gets_no_bids_no_you_no_registered`, `::test_lobby_gets_lifecycle_messages` (4), `::test_a_pause_ticks_with_paused_at_and_join_closed`; `tests/unit/test_gateway_ws.py::test_an_outsiders_sub_gets_the_lobby` |
| 4 | A non-player's `sub` to SCHEDULED answers nothing; `started` then a `lobby`; `cancelled`, `postponed` reach it; `phase.soon`, `bid`, `registered` don't | `tests/unit/live/test_hub_modes.py::test_waiting_gets_lifecycle_only`, `::test_postponed_reaches_a_waiting_socket`, `::test_started_turns_waiting_into_lobby_with_one_read` (20 sockets, one read, no member read), `::test_started_in_the_buffer_turns_into_lobby`; `tests/integration/test_gateway_live.py::test_outsider_before_the_start` (the real engine's start), `::test_snapshot_by_status[SCHEDULED]` |
| 5 | An ended drop's snapshot to anyone (`isRegistered` false) | `tests/unit/live/test_hub_modes.py::test_an_ended_drops_snapshot_goes_to_anyone` (4 statuses); `tests/integration/test_gateway_live.py::test_snapshot_by_status[AWARDED,NO_WINNER,CANCELLED,POSTPONED]` (an outsider) |
| 6 | After a join, `sub` again on the same socket gives the room | `tests/unit/live/test_hub_modes.py::test_sub_again_after_joining_gives_the_room`; `tests/integration/test_gateway_live.py::test_join_then_sub_again_gives_the_room` (the real join, then a bid) |
| 7 | `lobby.tick`: ≤ 1/s per drop on the injected clock, none without a change, one at a phase reached with no bid, one after `paused` with `pausedAt`; `seq` = the latest bid seq | `tests/unit/live/test_hub_modes.py::test_lobby_tick_at_most_once_per_interval` (30 bids over 3 s → 4 ticks ≥ 1 s apart), `::test_no_tick_without_a_change`, `::test_a_phase_boundary_ticks_with_no_bid`, `::test_0_00_ticks_join_closed`, `::test_a_pause_ticks_with_paused_at_and_join_closed`, `::test_ticks_share_one_read_per_drop` (50 sockets, one read, one text), `::test_a_count_that_goes_back_still_reaches_a_newer_socket`, `::test_a_tick_from_an_older_read_never_follows_a_newer_lobby`, `::test_resync_keeps_each_answer_without_a_member_read`, `::test_the_last_lobby_socket_leaving_stops_its_reads`; `tests/unit/core/test_live.py::test_lobby_clock_*` (9) and `tests/property/test_live_view_props.py::test_lobby_clock_is_the_snapshot_clock`, `::test_lobby_clock_changes_only_at_changes_at`; `tests/unit/live/test_lobby.py` (7) |
| 8 | `ALLOWED_FIELDS` gains `lobby`, `lobby.tick`; no `x-task: B21` mark left on what B21a built | `tests/unit/live/test_messages.py::test_allowed_fields_are_the_schemas` (+ the lobby's `phase`), `::test_trim_keeps_only_schema_fields`; `tests/contract/test_b17_v2_contract.py::test_no_b21a_mark_left` (no B21 or B21a mark; the ticket bearer only), rows C23–C29; `tests/contract/test_b08_ws_messages_match_schema.py` (every `ServerMessage` type produced, `lobby` and `lobby.tick` by an outsider); `tools.contract_drift` OK; `tools.contract_marks`: B21b 7, B21c 3, no B21 |
| 9 | `test_a_cached_snapshot_expires` on the injected clock; no new unlisted clock read | `tests/unit/live/test_hub.py::test_a_cached_snapshot_expires` (an injected `monotonic_ms`, no sleep); `python -m tools.timing_scan`: nothing unlisted or stale; the lobby's hub tests run on `FakeTime` (no sleeping) |
| 10 | The live README and the contract's Frontend notes | `app/modules/live/README.md`, `contracts/CHANGELOG.md` 0.13.15 |

## 3. Runs
- **`make check`**: green on the final tree after main was merged (3,652 passed, 1 skipped, 5 xfailed; ruff, mypy,
  import-linter 6 kept), and on every commit before.
- **The slow gateway files** (`pytest -m "slow and not perf"`, Testcontainers, the owner's `make dev` running, load
  4–8, AC power): `tests/integration/test_gateway_live.py`, `test_gateway_feed.py`, `test_gateway_sessions.py`,
  `test_live_ticket_api.py`, `test_no_pii_in_logs.py::test_b08_flows_log_no_pii`, `test_admin_sessions_revoke.py`,
  `tests/contract/test_b08_ws_messages_match_schema.py`: **89 tests, 87 passed, 2 failed** first, both test
  expectations of the change (`test_gateway_feed.py::test_pubsub_shows_one_connection_per_gateway` counted 3
  channels, 12 now: every socket holds its user's channel; `::test_feed_reconnects_without_reusing_a_broken_connection`
  waited for 1 channel, 2 now): fixed (`9842bbe`), rerun green with `test_outsider_gets_the_lobby`.
- **`DROP_MEASURE_DEADLINES=1`** on those runs, then `python -m tools.timing_scan --measured`: every listed margin
  ≥ 4 (the tightest: `test_b08_ws_messages_match_schema` 4.6x, `test_outsider_before_the_start` and
  `test_lifecycle_messages_forwarded` 5.0x, `test_registered_coalesced_with_the_exact_count` 5.7x); the three new
  entries carry these numbers (measured alone, not under a loaded `make verify`: owed).
- **The fan-out perf test, as a functional check only** (`DROP_FANOUT_SOCKETS=200 DROP_FANOUT_S=5`, not a
  measurement): 200 player sockets, 236 bids, 47,200 deliveries, `problems: []` (p95 254 ms, connect p95 609 ms,
  with the owner's `make dev` up). Its 5,000-socket run is part of the owed `make perf AB=main` (§5).
- Not run: `make gate`, `make perf`, `make verify` (the owner, 27 Nov 2026), `make load` (the K re-measure, owed).

## 4. Reviews
(filled in below)

## 5. Gates not run, owed
(filled in below)

## 6. Board changes for the merge
(filled in below)
