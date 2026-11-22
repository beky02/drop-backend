# B08 — WebSocket gateway — report

**Branch:** `task/B08` (from `main` 9cc38c5) · **Status:** done, `make verify` green
**PR:** not opened: the repo has no git remote and `gh` isn't installed (same as B01–B07). Title when it is
opened: `B08: WebSocket gateway`.

## What changed

- **Contract 0.5.0 → 0.6.0** (committed before the code; CHANGELOG with **Frontend** notes):
  - WS `bid`: optional `fromSeq` + `recentBids` (≤ 5) when one message stands for several bids; the gap rule uses
    `fromSeq`. New `error` message (`NOT_FOUND`, `TOO_MANY_SUBSCRIPTIONS`). `snapshot.pausedAt` and the clock
    fields per status. Close codes 4401, 4409, 1008, 1009, 1012, 1013. Unasked snapshots after a feed loss. Who
    gets `you` (signed-in registered users: right after each snapshot, after their bids and outbids). `registered`
    at most once a second with a fresh count. Masks in snapshots follow an opt-out within about a second. The
    contract review (below) tightened it: only a lifecycle message ahead of the last bid is a gap, a coalesced
    window adds only rows above the client's last seq, `fromSeq` starts the consecutive run ending at the latest
    (a hole shows as a gap), every close cause listed, the ticket `url` under Breaking. While writing the docs I
    found the 1008 close after more than 5 `NOT_FOUND` (security review) missing from the contract; it is in the
    schema and the CHANGELOG now.
  - `POST /live/ticket`: described (spectator without a session, bound to the session with one, no consent, no
    Idempotency-Key, rate limited), responses 401 / 403 / 429 / 503; the conventions list it.
  - Golden CSVs unchanged (`make golden` clean).
- **`app/core/live.py`** (tests first, 100 % covered): the snapshot's clock fields per status (D9) on `core.clock`;
  every `phase_cases.csv` row and `clock_cases.csv`'s `paused_shifts_phase` replayed through it.
- **`app/modules/live`** (new, no tables): tickets (Redis, sha256 keys, `GETDEL`), `POST /live/ticket`, the hub
  (channels follow sockets; epoch-cached single-flight snapshots; the no-gap attach → snapshot → flush; fan-out
  serialized once per drop; `you` per user and never older; coalesced `bid` and `registered`; feed loss → resync
  within the grace or 1013; caps, close codes, the session recheck), the Redis feed (confirmed subscriptions,
  pings, never reused after a failure, a yield per message), the DB source on the read-only role, the DB-clock
  `serverTime`, the phone-mask guard, dev/test runtime validation.
- **From the reviews** (plan §8, D33–D40): the feed never lets redis-py reconnect or resubscribe silently (no I/O
  on a disconnected connection, its resubscribe callback removed, a failed SUBSCRIBE/UNSUBSCRIBE tears it down,
  confirmations counted per channel); anonymous sockets bounded (unknown ids answered from memory for 10 s, 1008
  after 5 `NOT_FOUND`, slots reserved before any await, session checks on their own read permits, `/readyz` 503
  near the socket cap, the ticket Redis pool capped at 64); the gateway refuses to start on a replica or as a
  role that can write, and every connection is read-only with statement and idle timeouts; outgoing messages
  trimmed to the schema's fields; uvicorn's WebSocket request line (client IP and `?ticket=`) filtered out; a
  `you` bumps the epoch, the flush never sends an older `you`, `serverTime` runs on the monotonic clock.
- **Read functions** through the owners' interfaces: `drops.live_view`, `bids.recent_bids`,
  `users.public_identities` / `active_user_ids`, `auth.live_sessions`.
- **`app/entrypoints/gateway.py`** rewritten: resources in the lifespan, `/healthz`, `/readyz`, `/v1/live`,
  `ProxyHeadersMiddleware` (ADR-011). `api.py`: the live router, version 0.6.0, the Redis client's socket timeout.
- **Settings** (`app/shared/config.py`): `LIVE_WS_URL`, `LIVE_TICKET_TTL_S`, `LIVE_REDIS_TIMEOUT_MS`,
  `RATE_LIMIT_TICKET_*`, `GATEWAY_DATABASE_URL`, `GATEWAY_*` (intervals, grace, recheck, clock sync, snapshot cache
  age, caps, queue, read concurrency, validation), with staging/production guards (explicit `wss://` URL, an
  explicit gateway DB URL, no runtime validation outside dev/test).
- **Tooling and docs:** `tools/dev.sh` runs the gateway with `--no-proxy-headers --no-access-log
  --ws-per-message-deflate false --ws-max-size 4096`; ADR-014; the live README; notes in the drops, bids, users and
  auth READMEs; `infra/README.md` (gateway section); `.env.example`; the B12 hand-off; plan §7 and §8.
- **Tests** (new): `tests/unit/core/test_live.py`, `tests/unit/live/` (coalescing, hub with fakes, messages,
  snapshot build, clock sync, the feed against a fake pub/sub), `tests/property/test_live_view_props.py`,
  `test_coalesce_props.py`, `test_hub_props.py` (the no-gap rule over random interleavings),
  `tests/integration/test_live_reads.py`, `test_live_ticket_api.py`, `test_gateway_live.py`,
  `test_gateway_sessions.py`, `test_gateway_feed.py`, `test_no_pii_in_logs.py::test_b08_flows_log_no_pii`,
  `tests/contract/test_b08_*`, `tests/meta/test_gateway_readonly.py`,
  `tests/concurrency/test_gateway_fanout_load.py`; helpers `tests/_gateway.py`, `tests/_tcp_proxy.py`,
  `tests/concurrency/_ws_load_client.py`. About 255 tests in the B08 files. Changed: `tests/unit/test_gateway_ws.py`
  (tickets, the startup role check), `test_health.py`, `test_shared_basics.py`, `test_ratelimit.py`,
  `tests/meta/test_write_routes_gated.py`.

## Acceptance criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| 1 | Every message type produced in tests validates against the schema | `tests/contract/test_b08_ws_messages_match_schema.py::test_every_server_message_type_is_produced_and_valid`: one real-stack scenario (API, engine with relay, gateway on a real port) produced all 13 `ServerMessage` types (`snapshot`, `registered`, `started`, `bid` single and coalesced, `phase.soon`, `paused`, `resumed`, `closed`, `cancelled`, `postponed`, `you`, `pong`, `error`); the set seen equals the branch list read from the schema. Every gateway test's client validates every frame (`tests/_gateway.LiveClient`), and the gateway runs with runtime validation on; each fixture asserts 0 invalid on both sides. `tests/unit/live/test_messages.py` (every builder; client messages exactly as the schema allows). `tests/contract/test_b08_responses_match_contract.py`: `/live/ticket` 200 / 401 / 403 / 429 / 503. |
| 2 | Spectator receives public events but no `you` | `tests/integration/test_gateway_live.py::test_spectator_gets_public_events_but_no_you[anonymous\|signed_in_not_registered]`: the spectator's public stream (3 bids, `paused`, `resumed`) equals the two bidders'; `isRegistered: false`; no `you`; no `user:` channel for the anonymous socket. `::test_you_goes_only_to_its_owner` (each bidder's `you` matches its own `/drops/{id}/me` and wallet, never the other's: different balances), `::test_older_you_is_not_forwarded`; unit `test_hub.py::test_spectators_never_get_you`, `::test_you_routing_and_order`. |
| 3 | 5,000 sockets, 50 bids/s → p95 commit → client < 1 s | `tests/concurrency/test_gateway_fanout_load.py::test_5000_sockets_50_bids_per_s_p95_under_1s`, one gateway process, 5 client processes, 30 s. Three runs (two alone, one inside the final `make verify`): **p95 386 / 387 / 384 ms** (p50 192 / 185 / 191, p99 447 / 442 / 461, max 529 / 519 / 872), each 1,503 bids at 50.1/s and 7,515,000 deliveries; every socket got every bid, none closed; ≤ 6 `bid` messages per socket per second; commit → relay publish p50 41–42 ms; the coalescing wait is most of the rest; the gateway used 32 % of one core (253 MiB RSS in the first run); 5,000 connects in 0.6–0.8 s (p95 477–514 ms each); DB-clock offset drift 0.5 ms. Numbers in `build/gateway_fanout.json` (the last run). |
| 4 | Opted-out bidder appears with `phoneMask: null` | `test_gateway_live.py::test_opted_out_bidder_has_phone_mask_null`: the opted-out bidder's rows are `null` in live `bid` messages, coalesced `recentBids` and snapshots, `leaderPhoneMask` null while they lead; the opted-in bidder shows `+251 9•• ••• •NN`; after that bidder opts out, new snapshots show `null` within the cache age (D30); no frame contains any bidder's number. `tests/unit/live/test_messages.py::test_phone_mask_guard` (anything but a mask or null goes out as null, never logged). |

**Spec scope beyond the criteria**: tickets (`test_live_ticket_api.py`: 10 tests; gateway side in
`test_gateway_sessions.py`), `sub`/`unsub`/`ping` and snapshots by status
(`test_gateway_live.py::test_snapshot_by_status[7 statuses]`,
`::test_sub_to_unknown_or_draft_drop_gets_error_not_found`, `::test_resub_sends_a_fresh_snapshot_and_unsub_stops`,
`::test_too_many_subscriptions_error`), lifecycle messages from the real engine and admins, never deduped
(`::test_lifecycle_messages_forwarded[6]`), no gap mid-burst
(`::test_subscribing_during_a_burst_never_leaves_a_gap`, `tests/property/test_hub_props.py`), coalescing
(`::test_burst_is_coalesced`, `::test_registered_coalesced_with_the_exact_count`, unit and property tests),
`serverTime` vs the DB clock (`::test_ping_pong_server_time_tracks_the_db_clock`: within 50 ms), proxy headers and
the dev flags (`tests/unit/test_gateway_ws.py`), feed loss (`test_gateway_feed.py`: 4 tests;
`tests/unit/live/test_feed.py`: 6), sessions and caps (`test_gateway_sessions.py`: 13 tests), read-only role
(`test_live_reads.py`, `test_gateway_sessions.py::test_gateway_runs_as_the_readonly_role` /
`::test_gateway_refuses_a_role_that_can_write`,
`tests/unit/test_gateway_ws.py::test_gateway_refuses_a_replica_or_a_writer`, `tests/meta/test_gateway_readonly.py`),
no PII in logs (`test_no_pii_in_logs.py::test_b08_flows_log_no_pii`,
`test_gateway_sessions.py::test_uvicorn_logs_no_ticket_and_no_client_ip`).

## Full gates

`make verify` after the reviews, with nothing else heavy running: **green** (exit 0, about 13 min). It ran on
`9880dad`; the commit after it changes docs, contract descriptions and one test file, so `make check`, `make
golden`, `make openapi` and `tests/contract` + `tests/unit/live` + `tests/unit/test_gateway_ws.py` (198 passed, 18
xfailed) ran again on the final tree, all green.

| Gate | Result |
|---|---|
| ruff check / ruff format | clean (391 files) |
| mypy strict (`app tools tests migrations/env.py`) | no issues (306 files) |
| pytest (all tiers: unit, property, golden, contract, meta, Testcontainers integration and concurrency) | **2,216 passed, 19 xfailed** in 12 min 9 s. The xfails: 18 contract operations not built yet (later tasks) and B06's 5 ms bid-transaction criterion (unchanged) |
| coverage `app/core` | **100 %** (723 statements, 276 branches) |
| contract drift (`make openapi`) | OK (18 contract operations not implemented yet; `POST /live/ticket` is built now) |
| import-linter | 6 contracts kept, 0 broken |
| bandit | clean |
| pip-audit | no known vulnerabilities (no dependency added) |
| `make golden` | the eight files regenerate with no diff |

The fan-out test inside this run gave p95 384 ms and max 872 ms (the two runs alone: max 519–529 ms). It
reported the gateway's RSS as 21 MiB: macOS was compressing memory during the full suite, and `ps` counts only
resident pages, so that number is not the process's size (253 MiB in the first run, alone).

The first `make verify` (while the reviews ran) had two failures, both handled:
- `test_bid_http_p95_reported` (B06): p95 217 ms against its 150 ms guard while three reviewer agents ran
  alongside. Rerun alone: 50.8 ms. Unchanged code; it passed in the final run.
- `test_slow_reader_closed_1013` (B08) timed out: with the same three reviewers running, the healthy client
  hadn't received all 30,000 small messages within 60 s. It now sends 3,000 messages of about 3 KB, which fill
  the socket buffers just as well (the slow socket is still closed with 1013, the healthy one keeps everything),
  and passes in about 8 s.

## Reviews

Three reviewers ran on the finished branch (before §8). Every finding was fixed and retested except the two
accepted below; the commits are `86bb70a` (contract) and `9880dad` (security and concurrency).

| Reviewer | Findings | Outcome |
|---|---|---|
| contract-keeper | 2 MEDIUM (D34: a `you` ahead of its held `bid` read as a gap; a coalesced `bid` overlapping a fresh snapshot duplicated rows), several LOW (D35: a hole inside a coalesced window looked gap-free; a huge `ping` `t0` crashed the receive loop; close-code and rate texts incomplete or read as hard limits; the ticket `url` change not under Breaking; OpenAPI wording) | All fixed in the schema, the CHANGELOG and the code (`fromSeq` = start of the consecutive run; `t0` echoes 0 when unrepresentable) |
| security-privacy | 3 MEDIUM (D36 uvicorn logged `<ip> - "WebSocket /v1/live?ticket=…"`; D37 anonymous sockets could make the gateway do expensive work; D38 "read-only on the primary" assumed, not checked, and the role reads every column), 1 LOW (D39 outgoing messages not trimmed to the schema) | D36, D37, D39 fixed; D38 fixed at startup (replica / write-privilege refusal, read-only transactions, timeouts). Left to B12: the column-restricted gateway role and a per-IP spectator cap at the edge. **Accepted:** the stored ticket claims aren't signed (whoever can write Redis can also publish to every socket; production requires Redis credentials) |
| concurrency-clock | 1 HIGH (D33: redis-py silently reconnects and resubscribes a dropped pub/sub connection, so messages could be lost with no resync), several LOW (D40: a `you` didn't bump the epoch; the flush skipped the "never older `you`" rule; the socket cap was counted after an await; a late window timer stayed armed; superseded syncs still read `you`; `serverTime` followed the wall clock) | All fixed; D33 with `tests/unit/live/test_feed.py` (a fake redis-py pub/sub: a dropped connection or a failed write is never reused, a resubscribe waits for its own confirmation). **Accepted:** a failed session recheck closes nobody (logged every time; B12 alerts on it) |
| ledger-money | not run | B08 moves no money and writes nothing; the gateway's role can't write (checked at startup) |

## Deviations from the approved plan

- **Three changes found by tests after approval** (plan §7, ADR-014): D30 the snapshot cache serves new sockets
  for at most 1 s (an opt-out sends no event, so a cached mask could outlive it); D31 the feed reader yields after
  every message (a burst closed healthy clients as slow); D32 tickets wait up to `LIVE_REDIS_TIMEOUT_MS` (1 s) for
  Redis, not the limiter's 100 ms (70 of 5,000 connects failed in the storm).
- **Eight changes from the reviews** (plan §8, D33–D40; table above), all after approval. None changes the
  approved design; D37's `NOT_FOUND` budget adds a 1008 cause to the contract.
- **ledger-money review not run**: B08 moves no money and writes nothing (the gateway's role can't write); the
  other three reviewers cover the touched areas (auth, privacy, gateway concurrency and clock, the contract).
- **Test names** differ a little from the plan: the ticket-at-the-gateway cases are
  `test_ticket_from_the_api_is_single_use`, `test_expired_ticket_4401` and one
  `test_unknown_malformed_or_missing_ticket_4401`; resub and unsub are one test; the B01
  `tests/unit/test_gateway_ws.py` cases now connect with a ticket (fake store).
- **One gateway process** held criterion 3 here; the two-process fallback (D19) wasn't needed.

## Follow-ups (outside B08)

- **drop-frontend (CLAUDE.md rule 8):** sync contract **0.6.0** and every item marked **Frontend** in the
  CHANGELOG: the `fromSeq` gap rule, the `error` type, unasked snapshots, close codes (a new ticket per
  connection; 1008 also after more than 5 `NOT_FOUND`), `pausedAt`, `sub` again after joining, refetch with jitter
  on `cancelled` / `postponed`; add only `recentBids` rows above the last applied seq. Golden CSVs unchanged.
- **B12** (in its spec): 20,000 sockets at 200 bids/s with the test's knobs on the target hardware, two or more
  gateways; kill a gateway (ticket storm) and restart Redis; the LB's WebSocket settings and `/readyz`;
  OpenTelemetry for the gateway; ticket storms at 20,000; from the security review, a per-IP cap on anonymous
  sockets at the edge, a column-restricted gateway role (masks without reading MSISDNs), and an alert on
  `live_session_check_failed`.
- **D13 alternative** if refetch load after a cancel turns out to matter: the gateway sends each registered socket
  a fresh `you`.
