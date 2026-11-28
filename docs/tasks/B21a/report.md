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
- **`sub` decides a mode** (`app/modules/live/hub.py`): after the snapshot read, **ROOM** (registered), **ENDED**
  (an ended drop the user wasn't in: its snapshot, then lifecycle messages only), **LOBBY** (a LIVE or PAUSED drop
  the user isn't in) or **WAITING** (a SCHEDULED one). Each mode takes its own message types (`messages.ROOM_TYPES`,
  `LOBBY_TYPES`, `WAITING_TYPES`, lifecycle), checked live and at the buffer's flush: an outsider never gets a
  `bid`, `registered` or `you`. A client's `sub` always reads who the user is (`member_read_due`, sticky until a
  sync applies it), also when a resync serves it. The member read is `DbLiveSource.you`, now None
  without an ACTIVE registration (`registered_among` first: one indexed read for a non-player).
- **The lobby** (`app/modules/live/lobby.py`, `app/core/live.py` `lobby_clock`): the card's clock and counts from the
  public snapshot at the gateway's DB-clock estimate (never before the read); `phase.kind` is B26b's.
- **`lobby.tick`**: any drop message, or the clock reaching the next phase or 0:00 (one timer per drop), marks the
  lobby dirty; a build reads the shared snapshot at most once per `LOBBY_TICK_MS` (1 s) per drop per process, and the
  tick goes to each lobby socket whose fields differ and whose last read is not newer; a build whose read began
  before a lifecycle message is dropped (the next decides); the interval runs from the send; a buffered tick is
  stamped when it goes out. None after `closed` / `cancelled`; the ticker stops with the drop's last lobby socket.
- **The start and feed loss**: `started` resyncs WAITING subscriptions into lobbies (one read for the drop, no member
  read; what arrived meanwhile is flushed after the `lobby`); feed-up resyncs the outsiders' ones without a member
  read (unless the client sent `sub` since). A lobby sync whose read saw the stream move marks the lobby dirty.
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
| 1 | `POST /live/ticket` without a session → 401 problem+json; with one → bound to it; no per-IP path; `{"u": null, "s": null}` → None → 4401 | `tests/integration/test_live_ticket_api.py::test_no_session_is_401`, `::test_signed_in_ticket_is_bound_to_the_session`, `::test_bad_token_401`, `::test_suspended_403`, `::test_rate_limited_per_user` (an anonymous call is 401, not a per-IP bucket); `tests/unit/test_gateway_ws.py::test_a_spectator_ticket_from_before_b21a_closes_4401`, `tests/unit/live/test_tickets.py` (5: a stored spectator value, half tickets, through `RedisTickets.redeem`); `tests/contract/test_b08_responses_match_contract.py` (200, 401 without a session, 403, 429 per user, 503); `tests/ingress/test_ingress.py` (the ticket through the edge, signed in); `tests/integration/test_gateway_sessions.py::test_signed_in_ticket_gets_its_users_channel` |
| 2 | A player's `sub` gets today's room at every status; the gateway tests that used spectators use session tickets and keep their assertions | `tests/unit/live/test_hub_modes.py::test_a_player_gets_the_room_at_every_status` (6 statuses); `tests/integration/test_gateway_live.py::test_snapshot_by_status` (7 statuses: a player, or anyone once ended), `::test_lifecycle_messages_forwarded`, `::test_opted_out_bidder_has_phone_mask_null`, `::test_subscribing_during_a_burst_never_leaves_a_gap`, `::test_burst_is_coalesced`, `::test_registered_coalesced_with_the_exact_count`, `test_gateway_feed.py`, `test_gateway_sessions.py` (all on players); `tests/unit/live/test_hub.py` (players by default); `tests/property/test_hub_props.py` (the no-gap property, on players) |
| 3 | A non-player's `sub` to LIVE gets one valid `lobby`, then lifecycle messages, never `bid` / `registered` / `you` / `snapshot` while bids, joins and their own `you` flow; PAUSED the same (`pausedAt`, `joinOpen` false) | `tests/integration/test_gateway_live.py::test_outsider_gets_the_lobby` (bids, pause, resume; no handle or mask in any frame), `::test_snapshot_by_status[LIVE,PAUSED]` (the lobby against the DB row); `tests/unit/live/test_hub_modes.py::test_lobby_is_the_cards_clock_only`, `::test_lobby_gets_no_bids_no_you_no_registered`, `::test_lobby_gets_lifecycle_messages` (4), `::test_a_pause_ticks_with_paused_at_and_join_closed`; `tests/unit/test_gateway_ws.py::test_an_outsiders_sub_gets_the_lobby` |
| 4 | A non-player's `sub` to SCHEDULED answers nothing; `started` then a `lobby`; `cancelled`, `postponed` reach it; `phase.soon`, `bid`, `registered` don't | `tests/unit/live/test_hub_modes.py::test_waiting_gets_lifecycle_only`, `::test_postponed_reaches_a_waiting_socket`, `::test_started_turns_waiting_into_lobby_with_one_read` (20 sockets, one read, no member read), `::test_started_in_the_buffer_turns_into_lobby`; `tests/integration/test_gateway_live.py::test_outsider_before_the_start` (the real engine's start), `::test_snapshot_by_status[SCHEDULED]` |
| 5 | An ended drop's snapshot to anyone (`isRegistered` false) | `tests/unit/live/test_hub_modes.py::test_an_ended_drops_snapshot_goes_to_anyone` (4 statuses); `tests/integration/test_gateway_live.py::test_snapshot_by_status[AWARDED,NO_WINNER,CANCELLED,POSTPONED]` (an outsider) |
| 6 | After a join, `sub` again on the same socket gives the room | `tests/unit/live/test_hub_modes.py::test_sub_again_after_joining_gives_the_room`; `tests/integration/test_gateway_live.py::test_join_then_sub_again_gives_the_room` (the real join, then a bid) |
| 7 | `lobby.tick`: ≤ 1/s per drop on the injected clock, none without a change, one at a phase reached with no bid, one after `paused` with `pausedAt`; `seq` = the latest bid seq | `tests/unit/live/test_hub_modes.py::test_lobby_tick_at_most_once_per_interval` (30 bids over 3 s → 4 ticks ≥ 1 s apart), `::test_no_tick_without_a_change`, `::test_a_phase_boundary_ticks_with_no_bid`, `::test_0_00_ticks_join_closed`, `::test_a_pause_ticks_with_paused_at_and_join_closed`, `::test_ticks_share_one_read_per_drop` (50 sockets, one read, one text), `::test_a_count_that_goes_back_still_reaches_a_newer_socket`, `::test_a_tick_from_an_older_read_never_follows_a_newer_lobby`, `::test_resync_keeps_each_answer_without_a_member_read`, `::test_the_last_lobby_socket_leaving_stops_its_reads`; `tests/unit/core/test_live.py::test_lobby_clock_*` (9) and `tests/property/test_live_view_props.py::test_lobby_clock_is_the_snapshot_clock`, `::test_lobby_clock_changes_only_at_changes_at`; `tests/unit/live/test_lobby.py` (7); `tests/property/test_lobby_props.py::test_lobby_ends_exact` (500 interleavings: every lobby socket ends at the final state's lobby, no tick after `closed`, no room message); the review regressions in `test_hub_modes.py` (the first sync and the start resync tick, no LIVE tick after `closed` or `paused`, the interval from the send, a flushed tick stamped late, `sub` again during an outage or before `started`, a non-player's held buffer) |
| 8 | `ALLOWED_FIELDS` gains `lobby`, `lobby.tick`; no `x-task: B21` mark left on what B21a built | `tests/unit/live/test_messages.py::test_allowed_fields_are_the_schemas` (+ the lobby's `phase`), `::test_trim_keeps_only_schema_fields`; `tests/contract/test_b17_v2_contract.py::test_no_b21a_mark_left` (no B21 or B21a mark; the ticket bearer only), rows C23–C29; `tests/contract/test_b08_ws_messages_match_schema.py` (every `ServerMessage` type produced, `lobby` and `lobby.tick` by an outsider); `tools.contract_drift` OK; `tools.contract_marks`: B21b 7, B21c 3, no B21 |
| 9 | `test_a_cached_snapshot_expires` on the injected clock; no new unlisted clock read | `tests/unit/live/test_hub.py::test_a_cached_snapshot_expires` (an injected `monotonic_ms`, no sleep); `python -m tools.timing_scan`: nothing unlisted or stale; the lobby's hub tests run on `FakeTime` (no sleeping) |
| 10 | The live README and the contract's Frontend notes | `app/modules/live/README.md`, `contracts/CHANGELOG.md` 0.13.15 |

## 3. Runs
- **`make check`**: green on the final tree (`7fc2901`, after main was merged in and the review fixes): 3,670
  passed, 1 skipped, 5 xfailed; ruff, mypy, import-linter 6 kept; `tools.contract_drift` OK.
- **The slow gateway files, first pass** (`pytest -m "slow and not perf"`, Testcontainers, the owner's `make dev`
  running, load 4–8, AC power): `tests/integration/test_gateway_live.py`, `test_gateway_feed.py`,
  `test_gateway_sessions.py`, `test_live_ticket_api.py`, `test_no_pii_in_logs.py::test_b08_flows_log_no_pii`,
  `test_admin_sessions_revoke.py`, `tests/contract/test_b08_ws_messages_match_schema.py`: **83 tests, 81 passed, 2
  failed**, both test expectations of the change (`test_gateway_feed.py::test_pubsub_shows_one_connection_per_gateway`
  counted 3 channels, 12 now: every socket holds its user's channel; `::test_feed_reconnects_without_reusing_a_broken_connection`
  waited for 1 channel, 2 now): fixed (`9842bbe`), rerun green.
- **After the review fixes** (`7fc2901`; load 10–15: B23d's run had just ended, the owner's `make dev` up): the same
  files plus `tests/contract/test_b08_responses_match_contract.py`: **84 passed**; then **`tests/ingress`: 141
  passed** (nginx, three API processes, the gateway).
- **`DROP_MEASURE_DEADLINES=1`** on the gateway runs, then `python -m tools.timing_scan --measured`: every listed
  margin ≥ 4 (the tightest, on the second run: `test_b08_ws_messages_match_schema` 4.6x,
  `test_lifecycle_messages_forwarded` 4.9x, `test_outsider_before_the_start` 5.0x,
  `test_registered_coalesced_with_the_exact_count` 5.6x); the new entries carry the first run's numbers, and
  `tests/property/test_lobby_props.py` its own (43.3 ms of 10 s) (measured alone, not under a loaded
  `make verify`: owed).
- **The fan-out perf test, as a functional check only** (`DROP_FANOUT_SOCKETS=200 DROP_FANOUT_S=5`, not a
  measurement, before the review fixes): 200 player sockets, 236 bids, 47,200 deliveries, `problems: []` (p95
  254 ms, connect p95 609 ms, with the owner's `make dev` up). Its 5,000-socket run is part of the owed
  `make perf AB=main` (§5).
- **The reviewers' probes** (14, the session's scratchpad): all pass after the fixes; the ones that matter are in
  `tests/unit/live/test_hub_modes.py`.
- Not run: `make gate`, `make perf`, `make verify` (the owner, 27 Nov 2026), `make load` (the K re-measure, owed).

## 4. Reviews
Three reviewers on `4389920`–`d691223` (the code under review unchanged across those commits); every BLOCKER and
MAJOR is fixed, and every MINOR except one cost item (a §8 row). Their probe tests (14, in the session's scratchpad)
all pass after the fixes; the ones that matter are now in the repo.

**contract-keeper** (1 BLOCKER, 2 MAJOR, 4 MINOR, 6 NIT):
- BLOCKER 1, `tests/contract/test_b08_responses_match_contract.py` still minted anonymous tickets (also
  security-privacy's MAJOR 1): **fixed**: 401 without a session, the 429 from the per-user limit, the 503 with an
  active user's token.
- MAJOR 2, a bid during the drop's first lobby sync (or the `started` resync) never ticked (also concurrency-clock
  m1 and security-privacy MINOR 2): **fixed**: a LOBBY sync whose read saw the epoch move marks the lobby dirty.
  `test_a_bid_during_the_first_lobby_sync_ticks`, `test_a_bid_during_the_started_resync_ticks`.
- MAJOR 3, `tests/ingress/test_ingress.py`'s `_ticket()` was anonymous: **fixed**: one viewer logs in per edge.
- MINOR 4 (the rate-limit list's per-IP words), 6 (unasked `lobby` frames; the CHANGELOG's "never a snapshot",
  `closed`'s winner), 7 (a flushed tick kept its old `serverTime`: now stamped when it goes out,
  `test_a_flushed_tick_is_stamped_when_it_goes_out`): **fixed**. MINOR 5 (`lobbyFields.phase.kind` optional changes
  drop-frontend's type and breaks `live-clock.tsx` at compile time): the reviewer's verdict is that it is not a new
  breaking item (a marked shape, the marks rule, as `Phase.kind`); the Frontend notes now name the type change and
  that consumer, and B26b's spec now names the lobby's `kind`. NITs 8–13: **fixed** (the `lobby.tick` label, a sync
  line and the marks-table note, the join's "`sub` again for the room", "as today", C28/C29's two pending rows, the
  "can't read lobby views" sentence).

**concurrency-clock** (1 MAJOR, 5 MINOR, 9 NIT):
- M1, a LIVE tick could follow `closed` / `cancelled` (a build's read begun before the close): **fixed**: a build
  whose read began before a lifecycle message is dropped (`lifecycle_epoch`); the next build decides.
  `test_no_live_tick_after_closed`, `test_a_pause_during_a_build_isnt_undone_by_it`.
- m1: as contract-keeper's MAJOR 2, **fixed**. m2, a `sub` again could lose to a resync that skips the member read
  (a join during a feed outage, or `sub` queued just before `started`): **fixed** with a sticky
  `member_read_due` cleared only when a sync applies a member read (`test_sub_again_during_a_feed_outage_after_joining_gives_the_room`,
  `test_sub_again_queued_before_started_gives_the_room`). m3, two ticks < 1 s apart after a slow read: **fixed**
  (the interval runs from the send; `test_ticks_are_a_full_interval_apart_after_a_slow_read`). m4, the planned
  property test was missing: **added** (`tests/property/test_lobby_props.py::test_lobby_ends_exact`, 500 examples:
  it found my own assertion too strict, not a bug). m5, a `registered` recount nobody takes when a process has only
  outsiders on a drop: **left** (cost only, ≤ 1 read/s/drop; §8 row).
- NITs: lifecycle messages right after `started` now reach the new lobby (the buffer is carried through the resync:
  `test_paused_right_after_started_reaches_the_new_lobby`); the memo keeps its objects; `aclose` awaits the lobby
  task; the docs on "changed" and on past 0:00 aligned; the fan-out test's numbers (5,000 players, not 1,000 × 5)
  and its connect phase noted (§7). Same-millisecond reads tie (heals at the next build) and a lost `started`
  without a feed loss: left as notes (pub/sub only loses messages when its connection breaks, which resyncs).

**security-privacy** (0 BLOCKER, 1 MAJOR, 4 MINOR, 6 NIT): no path gives a non-player a bid, handle, mask, `you`,
`registered` or a live snapshot.
- MAJOR 1: as contract-keeper's BLOCKER and MAJOR 3, **fixed**.
- MINOR 2: as above, **fixed**. MINOR 3 (connect cost: a session read on 2 permits and a user-channel SUBSCRIBE per
  socket, beyond the member read): written into risk 3 and ADR-014's amendment; batching admits and subscribing
  `user:` only for rooms are §8 rows. MINOR 4 (test gaps): **added** a held-read buffer test for a non-player
  (`test_a_non_players_buffer_never_reaches_the_room`), per-drop registrations in the fake
  (`FakeSource.registered_in`, `test_a_lobby_socket_on_two_drops` now can fail), `tests/unit/live/test_tickets.py`
  (a stored spectator value through `RedisTickets.redeem`), the property test. MINOR 5: as contract-keeper's 6.
- NITs: `closed`'s winner named in ADR-019 and the `lobby` description; **an ENDED mode** (an ended drop's outsider
  takes lifecycle messages only: `test_an_ended_drops_outsider_takes_lifecycle_messages_only`); the recount (§8);
  ADR-014's edge-cap line corrected; the plan's numbers; the chaos run named in §8's load row; deploy order (API
  first) in ADR-014 and `infra/README.md`. Not done: a runtime guard in `admit` for a socket without a user (mypy's
  `warn_unreachable` makes it dead code: the types and the ticket's decode enforce it).

## 5. Gates not run, owed
- **`make perf AB=main`** (required: the gateway and `app/modules/live`): **owed, the owner (28 Nov 2026, this
  session: "Owe them")**, after B26a's `AB=cf43158` and B20a's `AB=363ad2a`, all three together before M2's phone
  demo. It reaches at least `tests/concurrency/test_gateway_fanout_load.py`, whose 5,000 sockets are now 5,000
  players (D2 = A): the A/B compares main's spectators with the tree's players, the same room fan-out plus a
  member read per socket at connect (§7, risk 3).
- **`make gate`** and **`make verify`**: not run (the owner, 27 Nov 2026), owed in §3 as every task's since then.
- **The three new timed entries' margins** under a loaded `make verify` (`DROP_MEASURE_DEADLINES=1`): owed with it.
- **B12 scenario K** (the capacity knee) re-measured with lobby connections: owed before the pilot, with the load
  harness's viewers on session tickets (§6 row).

## 6. Board changes for the merge
For /pm (BACKLOG.md and README's Next up are not edited on this branch):
- **README "Next up"**: B21a done (merged at /pm's merge); next B21b (B23e has merged, so its router is free) or
  B21c (either order, never alongside another bid-path task). The owner answered B21a's two asks (perf owed, merge
  now). The lead's B21c D1 (the top-up route under 020's rule) is the owner's, at B21c's plan.
- **BACKLOG §3 (owed runs)**: add B21a's `make perf AB=main` (gateway, live), in this order after B26a's
  `AB=cf43158` and B20a's `AB=363ad2a`, in one quiet slot with `make dev` stopped, before the demo (the owner in
  this session and /pm, 28 Nov 2026: owed), and its `make gate`; the K re-measure row re-tagged to B21a (with the
  lobby, before the pilot); the three new `timed_in_verify.py` margins under a loaded `make verify`.
- **BACKLOG §4 "### B21"** (the lead's moves): the cached-snapshot row done (B21a); the 005 row and the pause row →
  "### B21b"; the 020 row, the `Config.bid` row and the `bid_labels` / `BidLabel` row → "### B21c"; the
  `sample_db_clock` row re-tagged to the next task that changes `app/shared/db.py`'s clock sample; "Four specs'
  Gates" → "Three specs (B16b, B22, B25)". §1: B24's "(§4 B21)" → "(§4 B21c)", B26a's "NIT 2 (§4 B21)" → "(§4 B21b)".
- **New §4 rows** (B21a follow-ups): see §8.
- **drop-frontend** (at the merge): contract 0.13.15 is on backend main: `POST /live/ticket` needs a session, a
  non-player's `sub` gets `lobby` / `lobby.tick` (or nothing before the start), `lobby.phase.kind` waits for B26b.
  Their V5 reads it; today's "Watch live" stops working against `make dev` (the owner chose merge now).

## 7. Decisions, deviations, risks
- **Decisions** (the owner's standing approval, plan §7): the split as the lead wrote it; **`lobby.tick` kept in
  B21a** (the spec's B21d split line not taken); D1 = A (`lobbyFields.phase.kind` marked B26b, not required); D2 =
  A (the fan-out perf test on players); the lobby rebuilt from a fresh shared snapshot, not replayed from deltas;
  no `registered` to a lobby; no member read on the start transition or a feed resync for lobby and waiting
  subscriptions. **The owner, 28 Nov 2026 (this session):** the perf runs owed; merge now.
- **Deviations from the spec:** scope 4 asked for "the last snapshot and the feed's deltas"; the lobby is rebuilt
  from a fresh snapshot read instead (plan §7: same-seq lifecycle messages can't be replayed safely, `paused` has
  no `pausedAt` until B21b). Beyond the spec, "only when changed" is per socket (`lobby_seen`), and a tick from an
  older read never follows a newer lobby (`lobby_read_at`): two cases found while writing the tests
  (`test_a_count_that_goes_back_still_reaches_a_newer_socket`, `test_a_tick_from_an_older_read_never_follows_a_newer_lobby`).
  The hub gained an injectable `call_later` (the coalescers' timers use it too; production passes the loop's).
- **Risks:** (1) a start with many waiting sockets: one snapshot read and N `lobby` sends, no per-socket read. (2)
  The lobby's reads: at most one snapshot read per drop per second per gateway process while the drop moves. (3)
  Every socket now costs, at admit, a session read (on the 2 session permits) and its user's channel SUBSCRIBE,
  and on `sub` a member read (a non-player's is one indexed read; a player's is the `you` it got before): a
  5,000-socket connect storm does all three where spectators did none. The fan-out A/B's connect phase is not like
  for like with main (its measured fan-out window is); the owed A/B and the K re-measure show the cost. (4) Breaking for today's mini-app (0.13.0's approved
  item): its "Watch live" fails against backend main until V5.

## 8. Follow-ups (new BACKLOG §4 rows)
- `tests/load/_clients.py`'s viewers get spectator tickets (`POST /v1/live/ticket` without a session): S1 and S2
  (and `make chaos`, `tests/chaos/test_chaos.py`, which uses the same viewers) answer 401 after B21a. Give them sessions (lobby viewers and room players), with the K re-measure, before the
  pilot. — B21a, the lead's scope.
- The unused per-IP ticket limit: `rate_limit_ticket_ip_count` / `_window_s` (`app/shared/config.py`) and
  `Limits.ticket_ip` (`app/shared/ratelimit.py`), and their unit test line; `app/shared/config.py` is free since
  B23e merged. — B21a — the next task that changes `app/shared/ratelimit.py` or the config's rate limits.
- The `registered` recount runs for a drop whose local sockets are all outsiders (nobody takes it): skip it when no
  ROOM or undecided subscription is there (about one read a second per drop) — B21a concurrency-clock m5,
  security-privacy NIT 8 — the next task that changes `app/modules/live/hub.py`.
- Connect cost (every socket signed in): batch the admits' session checks into one `live_sessions(pairs)` read
  every few ms, and consider subscribing `user:<id>` only once a socket holds a ROOM subscription — B21a
  security-privacy MINOR 3 — with the K re-measure.
- `LOBBY_TICK_MS` as a setting (`GATEWAY_LOBBY_TICK_MS`) once a task changes the gateway's settings (a module
  constant now: `app/shared/config.py` was B23e's). — B21a — the next task that changes the gateway's settings.
