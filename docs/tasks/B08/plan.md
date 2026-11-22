# B08 — WebSocket gateway — plan

**Branch:** `task/B08` (from `main` 9cc38c5) · **Status:** approved 22 Nov 2026 as written (the recommended option for D1–D20); changes found by tests in §7 (D30–D32) and by the reviews in §8 (D33–D40).
**Sources:** `spec.md` (with the B05, B06 and B07 hand-offs); TDD §0 (#6, #7, #8), §1.1–1.4, §4 (`outbox`), §5.4,
§6 (all), §7.1 (`/live/ticket`), §8.2 (phone privacy), §8.3 (ws-ticket binding), §9 (reconnect, stale socket),
§10.1–10.2, §12.1; PRD S4 (live room: the last-5 feed, "Reconnecting… Your bids are safe"), §5.5; CLAUDE.md rules
2, 3, 6, 7, 11; ADR-002, -005, -006, -010, -011, -012; B04 README (`OptionalUserDep`, gateway keys), B06 report
(hand-offs), B07 plan D12, D20 and report; `contracts/openapi.yaml` 0.5.0, `ws-events.schema.json`,
`golden/clock_cases.csv`, `golden/phase_cases.csv`.
**Golden CSVs:** unchanged. The snapshot's clock fields use `core.clock` as it is; a test replays the existing
phase and clock rows through the new snapshot view.
**No new dependencies:** the server side of `websockets` comes with `uvicorn[standard]`, the client side is already in
the dev group; `redis.asyncio` as the relay uses it; `jsonschema` (dev group) is loaded only when runtime validation
is on, which only dev and test allow (D15).
**No migration:** tickets live in Redis and the gateway only reads.

## 1. Acceptance criteria → tests

Unit tests run in `make check` and drive the gateway's logic with fakes (an in-memory feed, ticket store and data
source), so ordering, coalescing, limits and close codes are covered without Docker. DB tests are
`@pytest.mark.slow` (Testcontainers Postgres 16 + Redis 7) and run in `make verify`. In those, the gateway runs on a
real port in the test's event loop (`uvicorn.Server`, the same app `create_app` builds) with the read-only role, the
API runs in-process (`httpx.ASGITransport`, as in B05–B07), and the outbox relay and the engine run in-process
(`tests/_engine.running_engine`). Clients are `websockets` clients wrapped in a `LiveClient` that **validates every
frame it receives** against the schema. Every test that moves money ends with `invariants.check_all` → `[]`.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | Contract tests: every message type produced in tests validates against the schema | `tests/contract/test_b08_ws_messages_match_schema.py::test_every_server_message_type_is_produced_and_valid`: one scenario through the real stack produces every `ServerMessage` branch: `snapshot` (and the `you` after it), `registered` (joins), `started`, `bid` single and coalesced (`fromSeq`), `phase.soon`, `paused`, `resumed`, `closed`, `cancelled`, `postponed` (a failed funding gate), `you` (a bid, an outbid), `pong`, `error` (a `sub` to an unknown drop). Every frame is validated (Draft 2020-12 + format checker), and the set of types seen must equal the branch list **read from the schema**, so a type added later fails the test until something produces it.<br>Every gateway test uses the same validating `LiveClient`, and the gateway runs with `GATEWAY_VALIDATE_OUTGOING` on: an invalid outgoing message is dropped and counted, and the fixture asserts the count is 0.<br>`tests/unit/live/test_messages.py::test_every_builder_validates[...]` (each builder, each drop status); `::test_client_messages` (the gateway acts on exactly what `ClientMessage` allows and ignores the rest, as B01 does).<br>`tests/contract/test_b08_responses_match_contract.py`: `POST /live/ticket` 200 / 401 / 403 / 429 / 503 against the contract. |
| 2 | Spectator receives public events but no `you` | `tests/integration/test_gateway_live.py::test_spectator_gets_public_events_but_no_you[anonymous\|signed_in_not_registered]`: a LIVE drop, two registered bidders each with a socket, one spectator socket. Bids by both (so one is outbid), a pause and a resume. The spectator's public messages (types, seqs and payloads without `serverTime`) equal the bidders' public messages; its snapshot says `isRegistered: false`; it receives no `you` at all. For the anonymous one the gateway subscribed no `user:` channel (`PUBSUB CHANNELS`).<br>`::test_you_goes_only_to_its_owner`: each bidder's `you` messages (after the snapshot, after its own bid, after being outbid) match its own `GET /drops/{id}/me` and wallet, never the other bidder's.<br>`::test_older_you_is_not_forwarded`: a `you` with a lower seq published after a higher one is dropped.<br>Unit: `tests/unit/live/test_hub.py::test_spectators_never_get_you`. |
| 3 | 5,000 simulated sockets on one drop with 50 bids/s → p95 commit→client < 1 s (report numbers) | `tests/concurrency/test_gateway_fanout_load.py::test_5000_sockets_50_bids_per_s_p95_under_1s`. The gateway runs as a **subprocess** (uvicorn with the production flags, D18). 5 client subprocesses open 1,000 spectator sockets each, all subscribed to one LIVE drop. Bids arrive at 50/s (Poisson) for `DROP_FANOUT_S` seconds (default 30) from 300 funded, registered bidders through `bids.service.place_bid`; the relay runs in the test process.<br>**Latency** per (socket, bid) = the client's receive time − the bid's `accepted_at`. `accepted_at` is the DB clock a few ms before COMMIT, so the number is slightly overstated. It is converted to the host clock by a min-RTT offset measured before and after the run (the drift between the two is reported). A coalesced message delivers every bid it covers (`fromSeq…seq`), so the coalescing wait is counted.<br>**Asserts:** p95 < 1,000 ms; every socket got every seq (no gap, nothing missing); no socket closed; at most 5 `bid` messages per socket in any 1 s window (+1 for a lifecycle flush).<br>**Writes** `build/gateway_fanout.json`: p50/p95/p99/max; the split commit → relay publish (`outbox.published_at`) → client; messages per socket per second; connect + snapshot p50/p95 for the 5,000 connects; the gateway's CPU seconds and RSS. `DROP_FANOUT_SOCKETS`, `DROP_FANOUT_RATE` and `DROP_FANOUT_S` change the run (B12 reuses it). |
| 4 | Opted-out bidder appears with `phoneMask: null` | `test_gateway_live.py::test_opted_out_bidder_has_phone_mask_null`: bidder A keeps the default (`show_masked_phone` false); bidder B opts in through `PATCH /me/preferences`. Every live `bid` for A has `bid.phoneMask: null`, and B's has `+251 9•• ••• •NN`. The same holds in snapshot `recentBids` and in coalesced `recentBids`; `leaderPhoneMask` is null while A leads. After B opts out, a new snapshot shows B's earlier bids with `null` too (D10). No frame (raw text) contains any bidder's number (its 9 national digits, in any spacing).<br>`tests/unit/live/test_messages.py::test_phone_mask_guard`: a payload carrying anything but a mask or null goes out as `null`, and the log line has no value. |

**Spec scope beyond the four criteria**

| Scope item | Test(s) |
|---|---|
| `POST /live/ticket` (auth optional → spectator), one-time 60 s tickets in Redis | `tests/integration/test_live_ticket_api.py`:<br>• `::test_anonymous_gets_a_spectator_ticket`, `::test_signed_in_ticket_is_bound_to_the_session` (also before consent: the contract exempts this route);<br>• `::test_bad_token_401` (`Basic …`, a stale token), `::test_suspended_403`;<br>• `::test_ticket_stored_hashed_with_a_ttl` (Redis key `wst:<sha256>`, never the ticket itself; PTTL ≤ 60 s);<br>• `::test_rate_limited_per_user_and_per_ip` (429 + `Retry-After`, nothing stored), `::test_redis_down_503`, `::test_no_store_and_no_idempotency_key_needed`.<br>Gateway side, `tests/integration/test_gateway_sessions.py`: `::test_ticket_is_single_use` (a second connect → 4401), `::test_expired_ticket_4401`, `::test_unknown_or_malformed_ticket_4401` (a malformed one never reaches Redis), `::test_no_ticket_4401`. |
| `sub` / `unsub` / `ping`; a snapshot on `sub` | `test_gateway_live.py`:<br>• `::test_snapshot_by_status[scheduled\|live\|paused\|awarded\|no_winner\|cancelled\|postponed]`: the clock fields of D9, `pausedAt`, `registeredCount` = the REST count, the last 20 `recentBids` in ascending order, `isRegistered`;<br>• `::test_sub_to_unknown_or_draft_drop_gets_error_not_found`, `::test_resub_sends_a_fresh_snapshot`, `::test_unsub_stops_the_drop`, `::test_too_many_subscriptions_error`, `::test_ping_pong_server_time_tracks_the_db_clock`.<br>`tests/unit/core/test_live_view.py` (tests first): the per-status clock view, with every `phase_cases.csv` row and `clock_cases.csv`'s `paused_shifts_phase` replayed through it. `tests/property/test_live_view_props.py`: PAUSED doesn't depend on `now`; LIVE never goes back a phase as `now` grows; a finished drop is frozen at `closed_at`. |
| Subscribe Redis `drop:{id}` and `user:{id}`; forward `started`, `bid`, `phase.soon`, `paused`, `resumed`, `closed`, `cancelled`, `postponed`, `registered`, `you`, adding `serverTime` | `test_gateway_live.py::test_lifecycle_messages_forwarded[started\|phase_soon\|paused\|resumed\|closed\|cancelled\|postponed]`: each comes from a real engine action or two-admin command and arrives as the outbox payload plus `serverTime`; lifecycle messages are never deduped (a second `paused` with the same seq after a resume is forwarded). `::test_channels_follow_sockets` (`PUBSUB CHANNELS`: a channel is subscribed with its first local socket and dropped with its last). Unit: `test_hub.py::test_lifecycle_flushes_a_held_bid_first`, `::test_unknown_message_types_are_not_forwarded`. |
| No gap between the snapshot and the stream (§3.3) | `test_gateway_live.py::test_subscribing_during_a_burst_never_leaves_a_gap`: 20 sockets subscribe at random moments during a 50 bids/s burst. For each, the snapshot plus the messages rebuild exactly the DB's final `bidCount`, leader, deadline and last 20 bids, and every `bid` message continues the one before (`fromSeq` = last seq + 1). Unit: `test_hub.py::test_buffered_messages_the_snapshot_covers_are_dropped`, `::test_snapshot_cache_is_never_older_than_the_socket`. Property (Hypothesis): `tests/property/test_hub_props.py::test_snapshot_plus_stream_is_gap_free` (random interleavings of commits, deliveries, subs and snapshot reads, on fakes). |
| Coalescing: at most 5 `bid` events/s per socket, always the latest deadline and leader | `tests/unit/live/test_coalesce.py` (tests first): single bids pass unchanged when they come slower than 5/s; a burst gives one message per 200 ms with the latest bid, deadline, leader, `bidCount`, `fromSeq` and at most 5 `recentBids` ending with `bid`; duplicates and older seqs are dropped; a lifecycle message flushes a held bid. `tests/property/test_coalesce_props.py`: for any arrival pattern, at most one message per 200 ms (flushes aside), consecutive messages continue each other, nothing is lost, and the last message carries the highest seq. Integration: `test_gateway_live.py::test_burst_is_coalesced` (60 bids in ~1 s → at most 6 `bid` messages per socket, the last one = the DB's last bid). Criterion 3 checks it under load. |
| `registered` coalesced per drop, with a fresh count | `test_coalesce.py::test_registered_*`; `test_gateway_live.py::test_registered_coalesced_with_the_exact_count` (40 joins and 5 leaves within ~1 s by different users → at most 2 `registered` per socket per second; the last count = `GET /drops/{id}` `registeredCount`) |
| `you` from `user:<id>`, never older than the last one sent | Criterion 2's tests; `test_hub.py::test_you_routing_and_order` |
| Phone masking at build time; never a full MSISDN | Criterion 4; `tests/integration/test_no_pii_in_logs.py::test_b08_flows_log_no_pii`: ticket issue and redeem, connects with `?ticket=` in the URL, snapshots with opted-in masks, a feed loss, a session recheck, all at DEBUG. No ticket, token, MSISDN or name appears in any log line. |
| `pong {t0, serverTime}` | `tests/unit/test_gateway_ws.py` (kept: a finite `t0` is echoed, NaN/Infinity → 0; now through a ticket); `tests/unit/live/test_clock_sync.py` (the DB-clock offset: the lowest-RTT sample wins; the wall clock until the first sample); `test_gateway_live.py::test_ping_pong_server_time_tracks_the_db_clock` |
| Client IPs as the API reads them (ADR-011); `--no-proxy-headers`, `--no-access-log` | `tests/unit/test_gateway_ws.py::test_gateway_has_the_proxy_headers_middleware`, `::test_dev_script_runs_the_gateway_with_the_safe_flags` (`tools/dev.sh` has `--no-proxy-headers --no-access-log --ws-per-message-deflate false --ws-max-size 4096` on the gateway line) |
| Feed loss (Redis pub/sub is at most once) | `tests/integration/test_gateway_feed.py`:<br>• `::test_killed_pubsub_connection_resyncs_every_socket`: `CLIENT KILL TYPE pubsub` → every socket gets a fresh `snapshot` (and its `you`) within the grace, and the bids made meanwhile are in it;<br>• `::test_redis_down_past_the_grace_closes_1013`: Redis container paused → sockets closed with 1013, new connects closed with 1013, `/readyz` 503; after unpausing, a new ticket and socket work.<br>Unit: `test_hub.py::test_feed_loss_*`. |
| Sessions and limits | `test_gateway_sessions.py`:<br>• `::test_revoked_session_closed_4401` (a refresh reuse revokes the session: its sockets close within `GATEWAY_SESSION_RECHECK_S`, set to 1 s), `::test_suspended_user_closed_4401`;<br>• `::test_sixth_socket_evicts_the_oldest_4409`, `::test_message_flood_closed_1008`, `::test_oversized_message_closed_1009`, `::test_slow_reader_closed_1013` (a client that stops reading).<br>Unit: `test_hub.py::test_*_cap_*`. |
| The gateway never writes and never publishes | `test_gateway_sessions.py::test_gateway_runs_as_the_readonly_role` (every gateway query goes through `GATEWAY_DATABASE_URL` = `drop_readonly`; a write on that engine fails); `tests/meta/test_gateway_readonly.py::test_live_module_never_publishes` (no `.publish(` or `enqueue(` in `app/modules/live`) |
| Meta and contract gates | `tests/meta/test_write_routes_gated.py`: `POST /v1/live/ticket` is the one user write without a required session; it must use `optional_user`, not `current_user` (so no consent gate, as the contract says), and call the limiter (`test_write_routes_rate_limited.py`, unchanged). `tests/contract/test_routes_match_contract.py`: the `/live/ticket` xfail turns into a pass. `test_contract_valid.py` checks the changed schema. Settings guards: `tests/unit/test_shared_basics.py::test_b08_settings_guards[...]`. |

## 2. Files

### 2.1 Contract first (`openapi.yaml` and `ws-events.schema.json` 0.5.0 → **0.6.0**, CHANGELOG with **Frontend** notes; D20)

`contracts/ws-events.schema.json`
- **Root description.** The URL is `wss://…/v1/live?ticket=…`, one ticket per connection (`POST /live/ticket`).
  - The dedupe and gap rule now uses `fromSeq`: skip a `bid` whose `seq` you already applied; there is a gap when `(fromSeq ?? seq) > last applied seq + 1` → send `sub` again.
  - The server may send a `snapshot` at any time (it lost its event feed, or you sent `sub` again): replace your state for that drop.
  - Close codes (§3.6).
- **`bid`** gains optional `fromSeq` (integer ≥ 1) and `recentBids` (at most 5 `bidRow`, ascending by seq, the last one is `bid`). They are present only when the message stands for several bids (coalesced: at most 5 `bid` messages per second per drop). A single bid keeps the 0.5.0 shape.
- **`snapshot`**:
  - new optional `pausedAt` (date-time or null; set only while PAUSED);
  - what `deadlineAt`, `phaseIndex`, `resetS` and `nextPhaseAt` mean per status (D9);
  - `recentBids` = the last 20, ascending by seq; FULFILLED and FORFEITED are shown as AWARDED (D9);
  - `isRegistered` false = spectator, no `you`; a signed-in registered user gets a `you` right after the snapshot, with the same seq (D1).
- **New `error`** message: `{type: "error", code: "NOT_FOUND" | "TOO_MANY_SUBSCRIPTIONS", dropId, serverTime}`. No seq; `additionalProperties: false`.
- **`you`**: sent right after a snapshot (registered sockets only) and after your bids and outbids. It may arrive before the coalesced `bid` it follows.
- **`registered`**: coalesced per drop, at most one per second; the count is read from the database when it is sent.

`contracts/openapi.yaml`
- `POST /live/ticket`:
  - description: no Authorization header → a spectator ticket; a header that doesn't verify → 401; a session-bound ticket otherwise; no Idempotency-Key and no consent needed; valid 60 s, once;
  - `url` = the full URL to open, ticket included;
  - responses 401 `Problem`, 403 `Problem` (account suspended or closed), 429 `RateLimited`, 503 `Busy`.
- Conventions: `/live/ticket` joins `/auth/*` and webhooks as exceptions to the Idempotency-Key rule (D5). The rate-limit list gains "WebSocket tickets (per user; without a session, per client IP)".
- `info.version` 0.6.0 (and `create_app(version=…)` in the API).

`contracts/CHANGELOG.md` 0.6.0:
- **Breaking for the mini-app:** the new `error` type; `fromSeq` in the gap rule (without it every coalesced message would trigger a re-`sub`); snapshots the server sends unasked; close codes; `pausedAt`; the ticket's `url`.
- **Clarified:** coalescing, `registered` counts, `you` after a snapshot, masks in snapshots (D10).
- **Frontend** notes on each, and: send `sub` again after joining while watching (D2); refetch after a random 0–2 s delay on `cancelled` / `postponed` (D13).

### 2.2 `app/core` (tests first; stays at 100 % coverage)

- `app/core/live.py`:
  - `snapshot_clock(status, started_at, paused_at, paused_total_ms, deadline_at, closed_at, now, phases, max_duration_s) -> SnapshotClock(deadline_at, paused_at, phase_index, reset_s, next_phase_at)`, all epoch ms or None, per D9, built on `core.clock` (`elapsed_since_start_ms`, `phase_index`, `reset_seconds`, `next_phase_at`);
  - `public_status(status)`: FULFILLED / FORFEITED → AWARDED; DRAFT raises (the caller answers `error NOT_FOUND`).

### 2.3 `app/shared`

- `config.py`: the settings in §3.7, with guards:
  - staging and production need `LIVE_WS_URL` set explicitly, with `wss://`;
  - production needs `GATEWAY_DATABASE_URL` set explicitly (no dev default, like the other database URLs);
  - `GATEWAY_VALIDATE_OUTGOING` is refused outside dev and test (`jsonschema` isn't in the image).
- `ratelimit.py`: `Limits.ticket_user` and `Limits.ticket_ip`.

### 2.4 Modules (imports only through `interface.py`)

**New `app/modules/live/`** (D17; no tables):

| File | What |
|---|---|
| `README.md`, `interface.py` | What other code may use: the router, `Hub`, `RedisFeed`, `DbLiveSource`, tickets |
| `router.py` | `POST /live/ticket` (§3.1) |
| `tickets.py` | `issue(redis, user, ttl)`: `SET wst:<sha256> {u, s} PX NX`; `redeem(redis, ticket)`: format check first, then `GETDEL` |
| `messages.py` | Outgoing shaping (`serverTime`), the phone-mask guard, client-message parsing, `pong` and `error` builders, close codes |
| `coalesce.py` | `BidCoalescer`, `RegisteredCoalescer`: pure state machines with an injected clock (§3.4) |
| `snapshot.py` | `build_snapshot(...)` (pure, from the reads) and `read_public_snapshot(conn, drop_id)` (one REPEATABLE READ, READ ONLY transaction) |
| `source.py` | The DB side behind a `LiveSource` protocol: snapshot reads, the post-snapshot `you` (`bids.interface.you_payload`), recounts, session checks, DB-clock samples |
| `feed.py` | `RedisFeed` behind a `Feed` protocol: one pub/sub connection, subscribe-and-confirm, health checks, reconnect |
| `hub.py` | One process's state: channels ↔ sockets, the per-drop coalescers and snapshot cache, each socket's subscriptions (syncing / live), `you` routing, feed loss, the session recheck |
| `connection.py` | One socket: the receive loop (size, rate, parsing), its bounded send queue and sender task, close codes |
| `clock_sync.py` | The DB-clock offset (lowest RTT) and `server_time()` (D8) |
| `validate.py` | Dev/test runtime validation; imports `jsonschema` lazily (D15) |

**Read functions added to existing modules** (each module's README updated):
- `drops.interface.live_view(conn, drop_id) -> LiveDrop | None`: status; the times, including `paused_at`, `paused_total_ms` and `closed_at`; ladder, phases, entry fee, safety stop, `last_seq`, `leader_user_id`; the DB clock in the same statement. None for a missing or DRAFT drop.
- `bids.interface.recent_bids(conn, drop_id, limit=20) -> list[RecentBid(seq, user_id, handle, accepted_at)]`, on the UNIQUE `(drop_id, seq)` index.
- `users.interface.public_identities(conn, user_ids) -> dict[UUID, BidIdentity]`: B06's `bid_identity` rule for many users at once. The MSISDN never leaves the module; only masks do.
- `auth.interface.live_sessions(conn, pairs) -> set[UUID]`: the sessions among `(session_id, user_id)` pairs that are not revoked, are within `SESSION_MAX_AGE_S`, and whose user is ACTIVE.
- `registrations.interface.counts` already exists.

### 2.5 Entrypoints and tooling

- `app/entrypoints/gateway.py` (rewritten):
  - `create_app(settings=None, *, resources=None)`, like the API;
  - the lifespan builds the read-only engine (`GATEWAY_DATABASE_URL`, `assert_deployment_env`), the Redis clients (tickets with `REDIS_OP_TIMEOUT_MS`; the feed on its own connection), the hub, and the clock-sync and session-recheck tasks;
  - `ProxyHeadersMiddleware` outermost (ADR-011);
  - routes `/healthz` (liveness), `/readyz` (503 while the feed is down) and `/v1/live`.
- `app/entrypoints/api.py`: include the live router; version 0.6.0.
- `tools/dev.sh`: the gateway runs with `--no-proxy-headers --no-access-log --ws-per-message-deflate false --ws-max-size 4096` (D18).
- `.env.example`: the new settings.

### 2.6 Tests and helpers

- `tests/_gateway.py`:
  - `GatewayRig`: the gateway on `127.0.0.1:<free port>` through `uvicorn.Server` in the test's loop, with the read-only engine, the test Redis and settings overrides;
  - `LiveClient`: a `websockets` client that validates every frame, collects messages by type, and has `wait_for(...)`;
  - ticket helpers for spectators, bidders and sessions.
- `tests/concurrency/_ws_load_client.py`: the load client, run as a subprocess.
- The test files in §1. `tests/unit/test_gateway_ws.py` changes for tickets (a fake ticket store) and the routes list.

### 2.7 Docs

- `docs/decisions/ADR-014-live-gateway.md`: tickets, the read-only role, the no-gap rule, coalescing with `fromSeq`, resync on feed loss, `serverTime` from the DB clock.
- `app/modules/live/README.md`; the READMEs of drops, bids, users and auth.
- `infra/README.md`, a gateway section:
  - the command and its flags;
  - the LB routes `/v1/live` with WebSocket upgrade, and an idle timeout above uvicorn's 20 s ping;
  - `GATEWAY_DATABASE_URL` on the primary;
  - `/readyz`;
  - Redis's `client-output-buffer-limit pubsub` (risk 5).
- `docs/tasks/B08/report.md`; hand-offs written into the B12 spec.

## 3. Behaviour (so you can veto)

### 3.1 The ticket (`POST /v1/live/ticket`, API process)

1. Optional session (`optional_user`). No Authorization header → a spectator ticket. A header that doesn't verify → 401. A suspended or closed account → 403. No consent and no Idempotency-Key needed (D5).
2. Rate limit: per user, 30 per 60 s. Without a session, per client IP, 600 per 60 s (carrier NAT shares IPs). A 429 stores nothing.
3. `secrets.token_urlsafe(32)` → `SET wst:<sha256 hex> {"u": user_id | null, "s": session_id | null} PX 60000 NX`. Redis down or slower than `REDIS_OP_TIMEOUT_MS` → 503 + `Retry-After: 1`.
4. 200 `{ticket, url: "<LIVE_WS_URL>?ticket=<ticket>", expiresAt}`, with `Cache-Control: no-store` (the existing middleware).

### 3.2 A connection (`/v1/live?ticket=…`, gateway process)

1. Accept the socket. Then close it:
   - with 4401 if there is no ticket, the ticket is malformed, or `GETDEL wst:<sha256>` finds none;
   - with 1013 if Redis fails, the feed is down, or this process already has `GATEWAY_MAX_SOCKETS` sockets.
2. A ticket with a user: one read checks that the session is live and the user ACTIVE (`auth.interface.live_sessions`); otherwise 4401. A user's 6th socket on this process closes their oldest one with 4409.
3. A signed-in socket has its user's channel `user:<id>` subscribed (and confirmed) before it can `sub`, so no `you` is lost between its post-snapshot read and the stream.
4. The receive loop:
   - a frame over 4,096 bytes → 1009 (uvicorn's `--ws-max-size` enforces it too);
   - more than 30 messages in 10 s → 1008;
   - text that isn't a valid `ClientMessage` → ignored (B01);
   - `ping` → `pong`, queued in order with the socket's other messages.
5. Every `GATEWAY_SESSION_RECHECK_S` (60 s), one batched query rechecks the session of every signed-in socket. An ended session or a user who is no longer ACTIVE → 4401.
6. Each socket has a bounded send queue (256 messages) drained by its own task. A full queue (the client reads too slowly) → 1013.

### 3.3 `sub` → snapshot → stream, with no gap

Each drop has an **epoch** in each process: a counter bumped every time a message for that drop arrives from Redis.

1. More than 10 subscriptions on the socket → `error TOO_MANY_SUBSCRIPTIONS`.
2. Make sure the process is subscribed to `drop:<id>` (the confirmation has arrived).
3. Attach the socket's subscription in **syncing** state. From now on, messages for the drop are buffered for it.
4. Get the public snapshot. Use the cached one only if its read began at or after this socket's attach epoch, i.e. no message arrived between the start of the read and the attach. Otherwise wait for a read in flight that began at this epoch, or start one. There is at most one read per drop per epoch (single-flight), so a connect storm costs one read.
   - The read is one REPEATABLE READ, READ ONLY transaction on the read-only role: the DB clock and the drop (`drops.live_view`), the ACTIVE count, and the last 20 bids with their bidders' handles and current masks. The clock fields come from `core.live.snapshot_clock`.
   - A missing or DRAFT drop → `error NOT_FOUND`, and the socket is detached.
5. A signed-in socket also gets `bids.interface.you_payload`, in its own read-only transaction (with bounded concurrency), which gives `isRegistered`. An anonymous socket has `isRegistered: false`.
6. Send the `snapshot` (with `serverTime` and `isRegistered`), then the `you` (same seq), only if the user is registered.
7. Flush the buffer in order, dropping only what the snapshot already covers:
   - a `bid` whose seq ≤ the snapshot's seq (a coalesced one that is only partly covered goes out: the client's dedupe and gap rule handle it);
   - a lifecycle message whose seq < the snapshot's seq. A bid committed after it, so the snapshot already shows its effect. One with an equal seq is forwarded, and applying it again is harmless.
   - a `you` whose seq ≤ the snapshot's seq (the post-snapshot `you` is at least as new);
   - a `registered` counted before the snapshot read began.

   Then the subscription is **live**: its messages go straight to the send queue.

**Why there is no gap.**
1. The socket receives every message delivered after it attached.
2. The snapshot read began after the attach.
3. Anything committed before the read began is in the snapshot.
4. Anything committed after it is published after its commit, so after the read began, so it is delivered after the attach.

The one hole is Redis losing a message, covered in §3.5.

A `sub` for a drop the socket already has = a fresh snapshot (steps 3–7). `unsub` detaches it. When a drop's last local socket leaves, the process unsubscribes its channel.

### 3.4 Fan-out and coalescing

**From `drop:<id>`.** Each payload is parsed once. Unknown types are logged by type and dropped, never forwarded.
- **`bid`** → the drop's `BidCoalescer`.
  - A bid is sent at once if the drop sent no `bid` in the last 200 ms.
  - Otherwise it is held with the window's other bids and goes out when the window ends, as one message: the highest-seq bid, with its deadline, leader, `bidCount`, `phaseIndex` and `resetS`, plus `fromSeq` and `recentBids` (the last ≤ 5 it covers).
  - A seq at or below the last one sent is dropped (the relay delivers at least once).
- **`registered`** → the drop's `RegisteredCoalescer`. At most one per second; when it goes out the count is read again (`registrations.interface.counts`, on the read-only role). If that read fails, the latest count received goes out.
- **Lifecycle** (`started`, `phase.soon`, `paused`, `resumed`, `closed`, `cancelled`, `postponed`): the held bid, if any, goes out first, then this message, at once. Never deduped.

**From `user:<id>`.** A `you` goes to that user's sockets on this process that are subscribed to `you.dropId`. One older than the last `you` sent to that socket for that drop is dropped.

**Every outgoing message**:
- is built and serialized once per drop, with `serverTime`; the same text goes into every socket's queue;
- has its `phoneMask` / `leaderPhoneMask` checked: a mask or null, anything else becomes null and is logged without the value (D15);
- with `GATEWAY_VALIDATE_OUTGOING`, is validated against the schema first.

**`serverTime`** is this process's estimate of the DB clock (D8). Every 10 s a `SELECT clock_timestamp()` is timed; the lowest-RTT sample of the last 6 gives the offset to the wall clock. Until the first sample, the wall clock stands in.

### 3.5 Feed loss (D12)

Redis pub/sub delivers at most once: when a subscriber's connection breaks, its messages are gone. When the feed connection fails:
1. The gateway reconnects (backoff 100 ms → 1 s), and `/readyz` answers 503.
2. Back within `GATEWAY_FEED_GRACE_MS` (2 s): it resubscribes every channel (confirmed), then resyncs every subscription as if its socket had sent `sub` again (a fresh snapshot, and the `you`).
3. Not back within the grace: it closes every socket with 1013, and closes new ones with 1013 until the feed is back. Clients show "Reconnecting… Your bids are safe" (PRD S4).

### 3.6 Limits and close codes (D11, D16)

| Close code | When | What the client does |
|---|---|---|
| 4401 | No ticket, or a malformed, used, expired or unknown one. The session ended or the user is no longer active (at connect or at a recheck). | Get a new ticket (`POST /live/ticket`). If that answers 401/403, sign in again. |
| 4409 | The same user opened a 6th socket on this gateway; this, their oldest, is closed. | Don't reconnect automatically. |
| 1008 | More than 30 messages in 10 s. | Reconnect with backoff. |
| 1009 | A message over 4,096 bytes. | A client bug: don't resend it. |
| 1012 | The gateway is shutting down (uvicorn). | Reconnect (another gateway takes it). |
| 1013 | The feed was lost past the grace; the gateway is full; the client reads too slowly; Redis failed at connect. | Reconnect with backoff and a new ticket. |

Messages: `error NOT_FOUND` (a `sub` to a missing or DRAFT drop) and `error TOO_MANY_SUBSCRIPTIONS` (an 11th subscription). Unparseable text is ignored.

### 3.7 Settings (defaults)

| Setting | Default | Notes |
|---|---|---|
| `LIVE_WS_URL` | `ws://localhost:8001/v1/live` | Staging and production: explicit, `wss://` |
| `LIVE_TICKET_TTL_S` | 60 | TDD §6; 10–300 |
| `RATE_LIMIT_TICKET_USER_COUNT` / `_WINDOW_S` | 30 / 60 | Per user |
| `RATE_LIMIT_TICKET_IP_COUNT` / `_WINDOW_S` | 600 / 60 | Without a session, per client IP |
| `GATEWAY_DATABASE_URL` | `postgresql+asyncpg://drop_readonly:drop@localhost:5432/drop` | The primary, read-only role (D14); production: explicit |
| `GATEWAY_BID_INTERVAL_MS` | 200 | At most 5 `bid` messages per second per drop |
| `GATEWAY_REGISTERED_INTERVAL_MS` | 1000 | |
| `GATEWAY_FEED_GRACE_MS` | 2000 | |
| `GATEWAY_SESSION_RECHECK_S` | 60 | |
| `GATEWAY_CLOCK_SYNC_S` | 10 | |
| `GATEWAY_MAX_SOCKETS` | 20000 | Per process |
| `GATEWAY_MAX_SOCKETS_PER_USER` | 5 | Per process |
| `GATEWAY_MAX_SUBSCRIPTIONS` | 10 | Per socket |
| `GATEWAY_CLIENT_MSG_LIMIT` / `_WINDOW_S` | 30 / 10 | Per socket |
| `GATEWAY_SEND_QUEUE_MAX` | 256 | Per socket |
| `GATEWAY_READ_CONCURRENCY` | 8 | Reads at once (snapshots, `you`, recounts) |
| `GATEWAY_VALIDATE_OUTGOING` | on in dev and test | Refused in staging and production |

## 4. Conflicts and decisions (not resolved silently)

Small ones the contract already settles: TDD §6.1 lists `sub` and `ping`, and the schema also has `unsub`; TDD §6.2
gives `bid` a "phase" and `paused` / `resumed` a "deadline", where the schema has `phaseIndex` / `resetS`, `reason`
and `deadlineAt` / `pausedTotalMs`. The schema wins (as in B07 D12); nothing to change.

| # | Topic | What the sources say | Proposal |
|---|---|---|---|
| D1 | The snapshot's `you` | TDD §6.2: `snapshot` includes `you {bidsUsed, spent, nextFee, balance, tokens, isLeader}`. The schema's `snapshot` has no `you`. B06: "build the snapshot's `you` with `you_payload`". | Send it as its own `you` message right after the `snapshot`, with the snapshot's seq. That keeps one shape and one client rule for `you` (already in 0.5.0), and spectators simply get none. The schema wins over the TDD table. Alternative: a nullable `snapshot.you`. |
| D2 | Who is a spectator | Spec: "auth optional → spectator". TDD §6.2 v1.1: `isRegistered` false = spectator ("Watch live", no bid bar). | Both: an anonymous socket, and a signed-in socket of a user who isn't registered in that drop (or whose registration was REFUNDED). Neither gets a `you`. A user who joins while watching sends `sub` again to get theirs (CHANGELOG **Frontend**). Live `you` events exist only for bidders and outbid leaders, so they always reach registered users. |
| D3 | Coalescing vs the gap rule | Spec: at most 5 `bid` per second per socket under load, always the latest deadline and leader. Contract 0.5.0: a `bid` whose seq jumps by more than 1 means a gap → send `sub` again. | Under the 0.5.0 rule every coalesced message would make every client re-`sub`, five times a second, at load. So `bid` gains `fromSeq` and `recentBids` (≤ 5) when it stands for several bids, and the gap rule uses `fromSeq`.<br>Coalescing is per drop in each gateway process. All of a process's sockets on a drop share one stream, so this equals per-socket coalescing at a fraction of the CPU: at most one `bid` message per 200 ms. Quiet drops never wait; in a burst a bid waits at most 200 ms. `recentBids` keeps the "last 5" feed exact (PRD S4).<br>Alternative: `fromSeq` only, and the feed shows one bid per message. |
| D4 | `registered` counts | B05: counts can lag when joins commit together; coalesce per drop; "prefer the count from a fresh snapshot, or recount when coalescing". Joins **and leaves** send it, so counts also go down (taking the highest would be wrong). | At most one `registered` per drop per second per process, with the count read from the DB when it goes out (one indexed count), or the latest received count if that read fails. |
| D5 | `/live/ticket` and the Idempotency-Key rule | The contract's conventions: every state-changing POST except `/auth/*` and webhooks needs an `Idempotency-Key`. The ticket operation declares none. The meta tests require a rate limit on every user write. | Exempt, and the conventions will say so. Every call mints a new one-time ticket: replaying a stored answer would hand back a ticket that may already be used, and nothing durable changes. Rate limited per user (30 a minute) or, without a session, per client IP (600 a minute). |
| D6 | The ticket parameter and `url` | TDD §6: `?token=<ticket>`. The contract and the schema: `?ticket=`. The 200 body's `url` has no description. | `?ticket=` (the contract). `url` = the full URL to open, ticket included (`LIVE_WS_URL` + `?ticket=…`); `ticket` alone for clients that build it. `LIVE_WS_URL` must be set explicitly, with `wss://`, in staging and production. |
| D7 | What a ticket is bound to; sockets that outlive a session | TDD §8.3: "ws-ticket binding" against bots. A socket lives for hours, an access token 15 min, and a refresh reuse revokes the session at once (B04). | Bound to the user and the session, not the IP (mobile networks change it; carrier NAT shares it). The gateway checks the session at connect and every 60 s in one batched read, and closes the sockets of an ended session or an inactive user with 4401. Tickets are stored as sha256 (like refresh tokens) and redeemed with `GETDEL`, so each one works once. |
| D8 | Where `serverTime` comes from | TDD §6.3: clients sync to `serverTime` and render `deadline − (now + offset)`. ADR-002: deadlines are DB-clock times. B01's `pong` uses the gateway's wall clock. | The gateway's estimate of the DB clock: the offset is sampled every 10 s and the lowest RTT wins, as the engine does for its timers. A gateway host with a skewed clock then can't shift every user's countdown. Alternative: the wall clock, relying on NTP. |
| D9 | Snapshot clock fields per status | Spec: for PAUSED, the phase at `now = paused_at`; POSTPONED and CANCELLED have no live clock; CLOSED is never stored. The snapshot's `status` enum lacks FULFILLED and FORFEITED (B10 will produce them). A PAUSED snapshot has no pause time, so the client can't show the time left. | `core.live.snapshot_clock`:<br>• SCHEDULED, POSTPONED, CANCELLED → `deadlineAt`, `phaseIndex`, `resetS` and `nextPhaseAt` are null.<br>• LIVE → computed at the DB clock.<br>• PAUSED → frozen at `paused_at` (the `core.clock` rule), plus the new `pausedAt`: time left = `deadlineAt − pausedAt`, time to the next phase = `nextPhaseAt − pausedAt`.<br>• AWARDED and NO_WINNER → frozen at `closed_at` (`deadlineAt` = the close); `nextPhaseAt` null.<br>FULFILLED and FORFEITED are shown as AWARDED (the auction's outcome; claims are B10's). CANCELLED → `leaderHandle` null (like B07 D22's `isLeader`). |
| D10 | `recentBids` order and masks | Not specified. Spec: the mask comes from `show_masked_phone` at build time; live `bid` masks are computed at bid time (B06). | Ascending by seq (the public log's order), the last 20. A snapshot uses each bidder's **current** opt-in, so opting out hides their earlier bids from new snapshots too (messages already sent can't be recalled). Live `bid` messages forward B06's mask unchanged. |
| D11 | Telling a client something went wrong | The schema has no error message, so a `sub` to an unknown drop would go unanswered. | A new `error {code, dropId, serverTime}` with `NOT_FOUND` and `TOO_MANY_SUBSCRIPTIONS`; everything else is a close code (§3.6, also written in the schema). Unparseable text stays ignored (B01). |
| D12 | Messages Redis pub/sub loses | TDD §5.4: the relay delivers at least once to Redis. Pub/sub itself drops a subscriber's messages when its connection breaks, also when Redis cuts a slow subscriber (`client-output-buffer-limit pubsub`). A lost `closed` can't be detected as a seq gap. | §3.5: back within 2 s → resubscribe and resync every subscription with a fresh snapshot (the schema will say the server may send one at any time); otherwise close every socket with 1013. Alternative: always close on feed loss. Simpler, but every Redis blip then causes a reconnect storm, with 5,000 new tickets per 5,000 sockets. |
| D13 | `you` after a cancel or postpone | B07: no per-user `you` follows; clients refetch `GET /drops/{id}/me`; "consider sending a fresh `you` to each registered socket". | Not in B08. Building one `you` per registered socket costs the same reads as the refetches it saves, all at once on the gateway's pool. CHANGELOG **Frontend**: refetch after a random 0–2 s delay. Alternative: the gateway builds them, with bounded concurrency. |
| D14 | The gateway's database role | The gateway is internet-facing and needs no writes. `DATABASE_READONLY_URL` may point at a reporting replica. | A new `GATEWAY_DATABASE_URL`: the `drop_readonly` role **on the primary** (a lagging replica would break §3.3's argument). Production must set it explicitly. A compromised gateway can't move money or write anything. Alternative: `DATABASE_URL` (the app role), like the API. |
| D15 | Runtime schema validation | Spec: validate every outgoing message in tests, "optionally in dev mode at runtime". `jsonschema` is a dev dependency, and the image has no dev dependencies. | `GATEWAY_VALIDATE_OUTGOING`: on by default in dev and test, refused in staging and production. An invalid message is logged by type and not sent. In every environment the phone-mask guard runs (a mask or null, nothing else). |
| D16 | Gateway limits | Not specified. TDD §10.1: 20,000 viewers per drop; 2 gateways at launch. | Per process: 20,000 sockets. 5 per user, where a 6th evicts the oldest with 4409: a reconnect after a network change must not be refused while the old socket lingers. 10 subscriptions per socket; 30 client messages per 10 s; 256 queued messages per socket. All are settings. |
| D17 | Where the code lives | TDD §12 (superseded layout): a gateway app with tickets, subscriptions, fan-out and coalescing. Module rules: other modules only through `interface.py`; entrypoints wire. | `app/modules/live` (tickets, snapshot, coalescing, hub; no tables), wired by `entrypoints/gateway.py` and the API's router. New read functions in the `drops`, `bids`, `users` and `auth` interfaces. The per-status clock view goes to `app/core/live.py` (pure, 100 % covered). |
| D18 | WebSocket transport flags | ADR-011 / B06: `--no-proxy-headers` and `--no-access-log` (the access log would print `?ticket=`). uvicorn's defaults: permessage-deflate on, 16 MiB frames. | Also `--ws-per-message-deflate false` (compressing each message for each socket would cost more CPU than the fan-out itself, for messages of a few hundred bytes) and `--ws-max-size 4096`. `/readyz` for the LB (503 while the feed is down); `/healthz` stays a liveness check. |
| D19 | How criterion 3 is measured | "commit → client". The DB (in the Docker VM) and the clients (on the host) share no clock. | As in §1: from `accepted_at` (the DB clock just before COMMIT, which overstates slightly) to the client's receive time, through a measured offset; every bid a coalesced message covers counts at that message's arrival. One gateway process and 5 client processes. If one process can't hold the p95 on this laptop, the report says so and runs two (the launch footprint) rather than loosening the target. |
| D20 | Contract version | README: breaking → minor while < 1.0. | **0.6.0**, with "Breaking for the mini-app" and **Frontend** notes, as in 0.3.0–0.5.0. |

## 5. Risks

1. **Fan-out CPU in one Python process** (criterion 3). At 50 bids/s coalesced to 5 messages/s, 5,000 sockets mean
   25,000 sends a second. Each message is serialized once per drop; queues are per socket, on uvloop. If it isn't
   enough, D19.
2. **The latency clock.** The DB clock lives in Docker Desktop's VM. The min-RTT offset is good to about ±1 ms here;
   the report gives the offset, the drift over the run and the RTT.
3. **uvicorn's WebSocket implementation and backpressure.** `auto` picks `websockets` (sans-I/O or legacy); whether a
   send waits for the socket to drain differs. The bounded per-socket queue (§3.2) handles a slow reader either way;
   the implementation checks which one runs and the slow-reader test covers it.
4. **Reconnect storms** (a gateway restart, or a feed loss past the grace): every socket needs a new ticket, a snapshot
   (cached per drop) and, if registered, a `you` (about six reads each). The 5,000-socket test measures the connect
   storm; 20,000 is B12.
5. **Redis cuts slow subscribers** (`client-output-buffer-limit pubsub`, default 32 MB hard, 8 MB over 60 s). A
   gateway that falls behind loses its feed and goes through §3.5. The infra README gives the setting to check.
6. **Timing tests under load.** Criterion 3 and the coalescing tests are timing-sensitive; when `make verify` runs next
   to other heavy work they can fail, so they are rerun alone first (as for B07) and their guards are generous.
7. **`make verify` time** grows by about 2 minutes (the 30 s load run with its setup, the feed tests).
8. **The read-only URL must point at the primary** (D14). Nothing can check this at runtime; the infra README and the
   setting's name say so.

## 6. Follow-ups (outside B08)

- **B12:** 20,000 sockets at 200 bids/s with this test's knobs; two or more gateways; kill a gateway (a ticket storm);
  restart Redis (§3.5 at scale); the LB's WebSocket settings; OpenTelemetry for the gateway (sockets, fan-out lag,
  coalescing ratio, resyncs, close codes). If CPU is short: frame each message once and write the same bytes to
  every socket.
- **drop-frontend:** contract 0.6.0 and every item marked **Frontend** in the CHANGELOG.
- **If refetch load on cancel turns out to matter:** D13's alternative.

## 7. After approval: changes found by the tests (22 Nov 2026)

Each came from a test failing on the real stack; each is fixed, tested and in ADR-014.

| # | Found by | Problem | Change |
|---|---|---|---|
| D30 | `test_opted_out_bidder_has_phone_mask_null` | A cached snapshot kept a bidder's mask after they opted out: an opt-out sends no drop event, so the epoch never moved, and on a quiet or finished drop the cache could serve the number for as long as anyone watched (rule 11). | The cache serves new sockets only `GATEWAY_SNAPSHOT_CACHE_MS` (1 s) after its read began. An opt-out reaches new snapshots within a second; the contract says "within about a second". A connect storm still costs one read per second per drop. |
| D31 | `test_slow_reader_closed_1013` | Messages already buffered come out of redis-py's `get_message` without yielding, so a burst filled every socket's queue before any sender ran and healthy clients were closed as slow (1013). | The feed reader yields after every message; only a client that really reads slowly fills its queue. |
| D32 | the 5,000-socket run | 70 of 5,000 ticket redemptions timed out at the limiter's 100 ms Redis budget (`REDIS_OP_TIMEOUT_MS`) during the connect storm, and were refused with 1013. | Tickets get `LIVE_REDIS_TIMEOUT_MS` (1 s) for issue and redeem. The API's Redis client socket timeout is the longer of the two; the limiter still bounds its own calls at 100 ms. |

Also during implementation, without a decision attached: the gateway's ticket redemption runs before the
socket is admitted (so a refused ticket never costs a session read); the feed is one pub/sub connection per
process with confirmed subscriptions and pings (§3.5); `/readyz` is the LB health check.

## 8. After approval: changes from the three reviews (22 Nov 2026)

ledger-money wasn't run: B08 moves no money and writes nothing. Every change below is fixed and tested.

| # | Review | Finding | Change |
|---|---|---|---|
| D33 | concurrency, HIGH | redis-py reconnects a dropped pub/sub connection on the next read or write and resubscribes by itself, so a write failing between two reads (a burst, a `CLIENT KILL`, a slow-subscriber cut) could lose messages with no `on_down` and no resync. | No read or write reaches a connection that isn't connected; redis-py's resubscribe callback is deregistered; a failed SUBSCRIBE/UNSUBSCRIBE tears the connection down. SUBSCRIBEs are counted per channel, so a resubscribe after an unsubscribe waits for its own confirmation. `tests/unit/live/test_feed.py` (fake pub/sub). |
| D34 | contract, MEDIUM | The root text said any message "ahead of" the last bid is a gap, but a bidder's own `you` routinely arrives before its held `bid`; and a coalesced `bid` can overlap a fresh snapshot, so "put `recentBids` in the feed" duplicated rows. | Only a lifecycle message ahead is a gap (`you` and `registered` aren't); add to the feed only rows above your last seq. CHANGELOG **Frontend** notes. |
| D35 | contract, LOW | A hole inside a coalesced window (out-of-order delivery) looked gap-free and the late bid was dropped for good; a huge `ping` `t0` crashed the receive loop; the close-code and rate texts were incomplete or read as hard limits; the ticket `url` change wasn't under Breaking; small OpenAPI wording. | `fromSeq` starts the consecutive run that ends at the latest seq (a hole shows as a gap); an unrepresentable `t0` echoes 0; the schema and CHANGELOG list every close cause, say "about" and "server setting", move `url` to Breaking, name the 401. |
| D36 | security, MEDIUM | uvicorn logs `<ip> - "WebSocket /v1/live?ticket=…" [accepted]` on `uvicorn.error` at INFO; `--no-access-log` doesn't cover WebSocket upgrades. A ticket logged before a failed redeem stays usable for up to 60 s. | `WebSocketRequestLineFilter` drops that line (installed at `create_app` and again at startup); tested with uvicorn at INFO, and the test fails without the filter. |
| D37 | security, MEDIUM | Anonymous sockets could make the gateway do expensive work: `sub` to random ids (a SUBSCRIBE and a read each), the read permits shared with session checks, the subscription cap checked before an await, `/readyz` 200 while full, an unbounded ticket Redis pool. | Unknown ids answered from memory for 10 s; a socket closed (1008) after 5 `NOT_FOUND`; the slot reserved before any await; session checks on their own 2 permits; `/readyz` 503 above 95 % of `GATEWAY_MAX_SOCKETS`; the ticket pool capped at 64 connections. A per-IP spectator cap is left to the edge (carrier NAT): B12. |
| D38 | security, MEDIUM | "Read-only on the primary" was assumed, not checked; `drop_readonly` reads every column (MSISDNs, names, DOBs). | At startup the gateway refuses a replica (`pg_is_in_recovery()`) or a role with any write privilege; every connection is `default_transaction_read_only`, with `statement_timeout` 5 s and `idle_in_transaction_session_timeout` 10 s. A column-restricted gateway role (masks without reading MSISDNs) needs a migration and ops: B12. |
| D39 | security, LOW | Outgoing messages were forwarded as the producer wrote them: a field added by mistake (say a user id) would reach every spectator. | `messages.trim` keeps only each type's schema fields, nested rows too; the allow-list is pinned to the schema by a test. |
| D40 | concurrency, LOW | A `you` didn't bump its drop's epoch (two relays could let a cached snapshot predate it); the flush skipped the "not older than the last `you`" rule; the socket cap was counted after an await; a late window timer stayed armed after `offer` flushed; superseded syncs still read `you`; `serverTime` followed the wall clock. | All fixed; `serverTime` = the monotonic clock + the DB offset; the clock sample excludes the BEGIN round trip. |

Accepted, not changed: the ticket's stored claims aren't signed (someone who can write to Redis can also publish
fake events to every socket: Redis must stay private and authenticated; production config refuses a
`REDIS_URL` without credentials, and keeping Redis off public networks is an infra setting); a failed session
recheck closes nobody (a DB blip mustn't disconnect everyone; it is logged every time).
