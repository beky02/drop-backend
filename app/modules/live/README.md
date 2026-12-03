# modules/live

WebSocket tickets, live snapshots, the lobby and the gateway's fan-out (TDD §6; ADR-014 and its B21a amendment,
ADR-019 §3). **Task:** B08, B21a (players only), B21g (connect checks batched), B30 (bounded reads, the
self-probe) · **Status:** done.
No tables: tickets live in Redis, and the gateway only reads, through the owners' interfaces (drops, bids,
registrations, users, auth). Import `app.modules.live.interface` only; `app/entrypoints/gateway.py` wires it.

| Route | Process | What |
|---|---|---|
| `POST /live/ticket` | API | One-time ticket, 60 s, bound to the session (B21a: a session is needed). No Authorization header or a bad one → 401; suspended → 403. No consent, no Idempotency-Key. Rate limited per user (30/min). Redis down → 503 + `Retry-After: 1`. `url` = `LIVE_WS_URL?ticket=…`. |
| `/v1/live?ticket=…` | gateway | `sub` / `unsub` / `ping`. A player's `sub`: the room (`snapshot`, the drop's stream, the user's own `you`); anyone else's: a LIVE or PAUSED drop's `lobby` then `lobby.tick` and lifecycle messages, a SCHEDULED drop's `started` / `cancelled` / `postponed` (then a `lobby`), an ended drop's `snapshot`. Close codes below. |
| `/healthz`, `/readyz`, `/livez` | gateway | `/healthz`: the process answers (constant). `/readyz` (routing): the event feed is up, the process is below 95 % of `GATEWAY_MAX_SOCKETS` and the self-probe of a socket's steps passed recently (B30; 503 otherwise). `/livez` (restart, Render's check; B30): 503 only once no probe has passed for `GATEWAY_STUCK_AFTER_S` (30 s). All three answer from memory. |

**Files**
- `tickets.py`: `issue` (`SET wst:<sha256> {u, s} PX NX`) and `RedisTickets.redeem` (format check, then `GETDEL`).
  Both wait at most `LIVE_REDIS_TIMEOUT_MS`.
- `hub.py`: one per gateway process. Channels follow sockets (`drop:<id>` with a drop's first local socket,
  `user:<id>` with a signed-in user's first socket); per drop an epoch, a snapshot cache and the coalescers.
  `sub` attaches the socket (buffering), gets a snapshot whose read began at or after the attach (cache ≤
  `GATEWAY_SNAPSHOT_CACHE_MS` old, or the read in flight, or a new one), sends `snapshot`, the `you` if the user
  is registered, then the buffer minus what the snapshot covers. B21a: after the read each subscription is a
  `Mode` (ROOM: a player; ENDED: an ended drop the user wasn't in, its snapshot then lifecycle messages;
  LOBBY: a LIVE or PAUSED drop the user isn't in; WAITING: a SCHEDULED one), and takes only its mode's message
  types, live and at the flush. A lobby is rebuilt
  at most once per `LOBBY_TICK_MS` (1 s) per drop when its stream moved or its clock reached the next phase or
  0:00 (one timer per drop on the DB-clock estimate), and `lobby.tick` goes to each lobby socket whose fields
  differ, never from an older read than the one it holds, and never from a read that began before a lifecycle
  message. `started` turns WAITING subscriptions into lobbies (what arrived meanwhile flushed after the
  `lobby`), and feed loss resyncs the outsiders' ones, without a member read unless the client sent `sub` since. Feed down → everyone buffers; back within
  `GATEWAY_FEED_GRACE_MS` → everyone resyncs; else everyone is closed 1013. A socket or subscription slot is
  reserved before any await; a drop id found missing is answered from memory for 10 s, and a socket's 6th
  unknown id closes it (1008).
- `coalesce.py`: `BidCoalescer` (one `bid` per `GATEWAY_BID_INTERVAL_MS`; a held window → the latest bid +
  `fromSeq` + `recentBids` ≤ 5) and `RegisteredCoalescer` (one per `GATEWAY_REGISTERED_INTERVAL_MS`, the count
  read again when it goes out; B21g: not read when no socket here on the drop takes it, all outsiders). Pure, with the caller's clock.
- `snapshot.py`: `read_public_snapshot` (one REPEATABLE READ, READ ONLY transaction: `drops.live_view`, the
  ACTIVE count, `bids.recent_bids`, `users.public_identities`) and `build_snapshot` (pure; the clock fields from
  `core.live.snapshot_clock`). `lobby.py`: `build_lobby` (pure: the card's clock and counts from a snapshot at a
  DB time, `core.live.lobby_clock`; no bid, handle or mask).
- `source.py`: `DbLiveSource`, everything the hub reads, at most `GATEWAY_READ_CONCURRENCY` at once (session
  checks on their own `SESSION_READS` = 2 permits: the connects' batch on one, the recheck on the other); the post-snapshot `you` is `bids.interface.you_payload`
  labelled with the snapshot's seq and leader, or None without an ACTIVE registration (`registered_among` first:
  a non-player costs one indexed read). B30: every read (snapshot, `you`, recount, session checks, clock
  sample, probe) runs as its own task, its permit wait included, and its caller stops waiting after
  `GATEWAY_READ_TIMEOUT_S` (10 s; `ReadTimeoutError`; `live_read_timeout` at most once per 10 s per read, with
  the count): the hub closes the socket(s) waiting on a snapshot or `you` read with 1013. The cancelled read's
  cleanup goes on without anyone waiting; the engine's asyncpg `command_timeout` (5 s, the server's
  `statement_timeout`) bounds it, then SQLAlchemy throws the dead connection away, so the pool heals without a
  restart.
- `health.py` (B30): `SocketPathProbe`, every `GATEWAY_PROBE_S` (every second while failing, and once before
  serving): the feed is up, a `PING` on the ticket store's pool, the session path by evidence
  (`DbLiveSource.sessions_wedged`: both permits taken, none back for twice the bound; no permit taken), a read
  through the snapshot path (not while a storm is being served: `DbLiveSource.storm_served`), each bounded
  (`live_probe_failed` by step, at most once per 10 s with the count; `live_probe_recovered`; `live_stuck` once). `passing` → `/readyz`, `stuck` →
  `/livez`. `run_loop_watch`: `live_loop_stalled` (count, worst lag; at most one per 10 s) when the event loop
  wakes a second or more late.
- `sessions.py` (B21g): `SessionChecks`, the connects' session checks batched (group commit, no timer): one
  `live_sessions(pairs)` read at a time, with every check that arrived before it began (at most 500 pairs, one
  user id per session id); a check that arrives during a read waits for the next one, so it is never answered
  by a read older than its ticket. A failed read, or one past 20 s (a hung connection), refuses each socket
  in it (1013), logged once; shutdown refuses every check waiting.
- `feed.py`: `RedisFeed`, one pub/sub connection: subscriptions confirmed before `subscribe` returns (counted per
  channel), a ping when idle (no answer → down), never reused after a failure: no read or write reaches a
  connection that isn't connected, redis-py's resubscribe callback is removed, and a failed SUBSCRIBE or
  UNSUBSCRIBE tears it down (redis-py would reconnect and resubscribe silently and hide the loss); a yield after
  every message (a burst must not fill every socket's queue before the senders run).
- `connection.py`: `serve` (redeem the ticket, admit, the receive loop) and `Conn` (a bounded send queue and its
  own sender task). `messages.py`: client-message parsing, `pong` / `error`, `serverTime`, the phone-mask guard,
  `trim` (each type's schema fields only, nested rows too), close codes. `clock_sync.py`: the DB-clock estimate
  behind `serverTime` (the monotonic clock plus the lowest-RTT offset). `validate.py`: dev/test validation of
  every outgoing message (`GATEWAY_VALIDATE_OUTGOING`).

**Close codes**: 4401 (no valid ticket, or the session ended: at connect and at every
`GATEWAY_SESSION_RECHECK_S`), 4409 (a user's 6th socket on this process replaces their oldest), 1008 (more than
`GATEWAY_CLIENT_MSG_LIMIT` messages per `GATEWAY_CLIENT_MSG_WINDOW_S`, or more than 5 `NOT_FOUND`; B21b: settings
that would close a client pinging every `LIVE_MIN_PING_INTERVAL_MS` (one ping late) with a `sub` in every slot
refuse to load, `Settings.client_ping_budget`), 1009 (over
4,096 bytes), 1012 (shutdown), 1013 (feed lost past the grace, process full, client too slow, Redis failed at
connect, a database read past `GATEWAY_READ_TIMEOUT_S`). `error` messages: `NOT_FOUND`, `TOO_MANY_SUBSCRIPTIONS` (over `GATEWAY_MAX_SUBSCRIPTIONS`).

**Rules this module keeps**: it never publishes and never writes (the relay is the only publisher; the gateway's
role is `drop_readonly`, and the gateway refuses to start on a replica or as a role that can write:
`tests/meta/test_gateway_readonly.py`, `tests/integration/test_gateway_sessions.py`,
`tests/unit/test_gateway_ws.py`); a mask goes out only as
`+251 9•• ••• •NN` or null; no ticket, token, number or payload is logged, uvicorn's WebSocket request line
included (`test_no_pii_in_logs.py::test_b08_flows_log_no_pii`,
`test_gateway_sessions.py::test_uvicorn_logs_no_ticket_and_no_client_ip`).

Measured (B08 report): 5,000 sockets, 50 bids/s, one process → commit → client p95 387 ms.
