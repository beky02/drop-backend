# ADR-014 — The live gateway: tickets, a read-only snapshot path, no gaps, coalescing, feed loss

Nov 22, 2026 · B08 (plan D1–D20, D30–D40) · Status: accepted

## Context
TDD §6 asks for a WebSocket endpoint behind one-time 60 s tickets, `sub` → `snapshot`, the public stream of each
drop and a private `you` per user, coalescing to at most 5 `bid` messages per second per socket under load, and
`pong {t0, serverTime}` for time sync. TDD §10.1: event fan-out p95 (commit → client) ≤ 1 s with 20,000 viewers
per drop. The relay (B07, ADR-012) publishes committed outbox rows to Redis pub/sub at least once; pub/sub
itself delivers at most once to a subscriber whose connection breaks. Phone masks must never show a hidden
number (rule 11).

## Decision
- **Tickets** (`POST /live/ticket`, API process): `secrets.token_urlsafe(32)`, stored as `wst:<sha256>` with the
  issuing session (none for a spectator), 60 s TTL; the gateway redeems with `GETDEL`, so each works once.
  Optional session (no header → spectator; a bad header → 401), no consent, no Idempotency-Key (each call mints
  a new ticket), rate limited per user or per client IP. Storing and redeeming wait at most
  `LIVE_REDIS_TIMEOUT_MS` (1 s), not the limiter's 100 ms (D32).
- **Sessions outlive tokens.** A socket is bound to its session, checked at connect and every
  `GATEWAY_SESSION_RECHECK_S` (60 s) in one batched read; an ended session or an inactive user → 4401.
- **The read path is read-only and on the primary.** The gateway's engine is `GATEWAY_DATABASE_URL`, the
  `drop_readonly` role on the primary: a compromised internet-facing process can't write, and a lagging replica
  can't serve a snapshot older than the stream after it. Checked, not assumed (D38): at startup the gateway
  refuses to run on a replica (`pg_is_in_recovery()`) or as a role holding any write privilege on the app
  tables, and every connection is `default_transaction_read_only` with `statement_timeout` 5 s and
  `idle_in_transaction_session_timeout` 10 s. The role can still read every column, MSISDNs included; a
  column-restricted gateway role needs a migration and ops work (B12).
- **No gap between a snapshot and the stream.** Per drop and process an *epoch* counts the messages that
  arrived, a user's `you` included (D40). A subscription is attached first (from then on its messages are
  buffered), then served a snapshot whose read began at or after its attach epoch: the cached one, a read in
  flight, or a new read (one per drop per epoch, single-flight). After the `snapshot` (and the user's `you`) the
  buffer is flushed minus what the snapshot covers (`bid`/`you` with seq ≤ the snapshot's, a `you` older than
  the one just sent, lifecycle messages with a lower seq, `registered` counted before the read). Everything
  committed before the read is in it; everything after is published after, so delivered after the attach.
  Tested as a Hypothesis property over random interleavings.
- **A cached snapshot is served for at most `GATEWAY_SNAPSHOT_CACHE_MS` (1 s)** after its read began (D30): an
  opt-out of the phone mask sends no drop event, so without an age bound a quiet drop's cache could show a
  hidden number indefinitely.
- **Fan-out** is serialized once per message per drop; the same text goes to every socket's bounded queue,
  drained by the socket's own task (a slow client delays nobody; a full queue → 1013). The feed reader yields
  after every message (D31): buffered Redis messages otherwise come out without yielding, a burst fills every
  queue before any sender runs, and healthy clients are closed as slow.
- **Coalescing per drop per process** (= per socket, at a fraction of the CPU): at most one `bid` message per
  200 ms; a held window goes out as the highest-seq bid plus `fromSeq` and the last 5 rows (`recentBids`). The
  contract's gap rule uses `fromSeq` (0.6.0), else every coalesced message would trigger a re-`sub`. Lifecycle
  messages flush a held bid first and are never coalesced or deduped. `registered`: at most one per second, with
  a fresh count from the database.
- **Feed loss.** The feed is one pub/sub connection per process, subscriptions confirmed before use, pinged
  when idle. A failed connection is never reused or silently resubscribed: every subscription goes back to
  buffering, and if Redis is back within `GATEWAY_FEED_GRACE_MS` (2 s) every socket gets a fresh snapshot;
  otherwise every socket is closed with 1013 and new ones are refused (`/readyz` 503) until it is back.
  redis-py would otherwise reconnect a dropped pub/sub connection on the next read or write and resubscribe
  by itself, losing what was published in between with no signal (D33). So no read or write reaches a
  connection that isn't connected, redis-py's resubscribe callback is removed, a failed SUBSCRIBE or
  UNSUBSCRIBE tears the connection down, and confirmations are counted per channel (a resubscribe after an
  unsubscribe waits for its own).
- **Anonymous sockets are bounded** (D37): an unknown drop id is remembered for 10 s and answered from memory
  (no SUBSCRIBE, no read); a socket gets 5 `NOT_FOUND`s, then 1008; a subscription or socket slot is reserved
  before any await, so a burst can't overshoot the caps; session checks have their own 2 read permits, so
  snapshot reads can't starve them (B21g: connects batch theirs, one read at a time, so the recheck always has
  the other); `/readyz` is 503 above 95 % of `GATEWAY_MAX_SOCKETS`, so the load balancer
  sends new sockets elsewhere before this process refuses them; the ticket Redis pool is capped at 64
  connections. A per-IP spectator cap belongs at the edge (carrier NAT puts many users behind one IP): B12.
- **`serverTime` is the database clock**, estimated from the lowest-RTT `clock_timestamp()` sample of the last
  6 (every 10 s), so a gateway host's clock skew can't shift every countdown. Between samples it advances on
  the monotonic clock, so a wall-clock step on the host doesn't move it either; the timed query runs after a
  warm-up statement, so its round trip excludes the BEGIN (D40).
- **Masks are guarded on the way out**: anything but `+251 9•• ••• •NN` or null goes out as null, logged without
  the value. Every outgoing message is trimmed to its type's schema fields, nested rows too (D39), so a field
  added upstream by mistake (a user id, say) can't reach spectators; the allow-list is pinned to the schema by
  a test. In dev and test every outgoing message is also validated against the schema.

## Consequences
- On the development laptop (one gateway process, Docker Desktop): 5,000 sockets on one drop at 50 bids/s →
  commit → client p50 185–192 ms, p95 386–387 ms, p99 442–447 ms, max 519–529 ms (inside a full `make verify`:
  p95 384 ms, max 872 ms); at most 6 `bid` messages per socket per second; the gateway at 32 % of one core,
  253 MiB (the test writes `build/gateway_fanout.json`). About 120 ms of the median is the coalescing wait, 41 ms
  the relay's poll. The 5,000 connects took 0.6–0.8 s (p95 477–514 ms each).
- The snapshot's masks can lag an opt-out by up to `GATEWAY_SNAPSHOT_CACHE_MS`; `bid` messages already sent
  can't be recalled (D10).
- A reconnect storm (a gateway restart, a feed loss past the grace) costs one ticket and one snapshot per socket
  (snapshots are shared per drop) and one `you` read per registered socket. Measured at 5,000; 20,000 is B12.
- uvicorn must run the gateway with `--no-proxy-headers --no-access-log --ws-per-message-deflate false
  --ws-max-size 4096` (`infra/README.md`); per-message deflate would compress every message once per socket.
  `--no-access-log` doesn't cover WebSocket upgrades: uvicorn still logs `<ip> - "WebSocket /v1/live?ticket=…"`
  on `uvicorn.error` at INFO, so the gateway installs `WebSocketRequestLineFilter` to drop that one line (D36);
  every other uvicorn line is kept.
- Redis's `client-output-buffer-limit pubsub` cuts a subscriber that falls behind: that is a feed loss, handled
  as above.
- Accepted: the ticket's stored claims aren't signed. Anyone who can write to Redis can also publish fake events
  to every socket, so Redis must stay private and authenticated (production config refuses a `REDIS_URL`
  without credentials; keeping Redis off public networks is an infra setting); signing the claims wouldn't
  close that hole. A session recheck that fails (a database blip) closes nobody and is logged every
  time; disconnecting every socket on a blip would be the worse failure.

## Amendment (B21a, 28 Nov 2026): no spectators
ADR-019 §3 (no watching without paying) changes the ticket and `sub`; everything else here stands.
- **Tickets need a session.** `POST /live/ticket` takes a session (no header → 401), rate limited per user only;
  a stored ticket without a user (minted before the deploy) redeems as none (4401). Every socket is signed in, so
  every one holds its user's channel and is covered by the session recheck. The per-IP ticket policy has no
  caller (its settings stay until `app/shared/config.py` drops them: BACKLOG §4).
- **`sub` decides a mode after the snapshot read** (`hub.Mode`): ROOM for a player (or anyone, once the drop has
  ended), LOBBY for a LIVE or PAUSED drop the user isn't in, WAITING for a SCHEDULED one. The member read that
  decides it is the room's `you` read (a non-player costs one indexed read: `registered_among`), after the
  snapshot read, as before. Each mode takes its own message types, live and at the flush: a lobby never gets a
  `bid`, `registered` or `you`. The no-gap rule is for rooms; a lobby is eventually exact.
- **The lobby** is built from the drop's public snapshot (`live/lobby.py`, `core.live.lobby_clock`) at the
  gateway's estimate of the DB clock. A dirty lobby (any message on the drop's channel, or its clock reaching the
  next phase or 0:00) is rebuilt at most once a second per drop per process from a snapshot read after it was
  marked (the existing cache and single-flight read), and goes out as `lobby.tick` to each lobby socket whose
  fields differ, never from an older read than the one it holds. The cost is bounded by drops × processes, not by
  lobby sockets, with no Redis traffic.
- **The start and feed loss**: on `started`, a WAITING subscription resyncs into a LOBBY without a member read
  (one snapshot read for the drop); after feed loss, LOBBY and WAITING subscriptions resync without one too. A
  user who joins sends `sub` again for the room (the contract).
- **An ended drop the user wasn't in** is its own mode (ENDED): its snapshot, then lifecycle messages only, so
  "an outsider never gets a bid, `registered` or `you`" holds by design, not because nothing follows an end.
- **A client's `sub` always reads who the user is**, even when the resync that serves it is one the feed's
  return or the start spawned (`member_read_due`, cleared only once a sync applies a member read): a user who
  joined and sent `sub` during an outage or as the drop started gets the room.
- **A lobby build whose read began before a lifecycle message is dropped** (`lifecycle_epoch`): a `lobby.tick`
  never shows the drop LIVE after `paused`, `closed` or `cancelled` reached the socket; the next build decides
  (none once the drop has ended). The interval runs from when a tick goes out, so a slow read can't put two
  ticks less than a second apart. A buffered tick is stamped when it goes out.
- **The edge cap** (above, and `infra/README.md`) is the per-address `limit_conn` on every `/v1/live` socket; a
  connect without a valid ticket is closed 4401 before any database read (a well-formed unknown ticket costs one
  Redis `GETDEL`). Every socket now also costs a session read (on the 2 session permits; batched since B21g,
  below) and its user's channel SUBSCRIBE at admit: the owed fan-out A/B and the K re-measure show the connect
  cost.
- **Deploy the API before the gateways:** an old API still mints spectator tickets, which a new gateway refuses
  (4401), so its clients would loop on new tickets until the API is new too.

## Amendment (B21g, 28 Nov 2026): connect-time session checks, batched
The owed A/B of 28 Nov 2026 measured connect-and-snapshot at 5,000 sockets p95 515 → 10,095 ms after B21a: each
admit read its own session on the 2 session permits. Now an admit joins a batch (`live/sessions.py`):
- **Group commit, no timer.** With no read in flight a read starts at the event loop's next pass with every
  check waiting; checks that arrive during a read wait for the next one, which starts when it ends. A lone
  connect waits no longer than before; a storm costs one read per read time. At most 500 pairs per read.
- **The check is as strict as one read per socket.** A read takes its pairs when it starts and answers only the
  checks waiting then, so a session revoked before a socket's ticket was redeemed is refused (4401), even for a
  second socket of a session already in a read in flight. A read never holds one session id with two user ids
  (`auth.live_sessions` answers with session ids): the second pair waits for the next read.
- **One connect read at a time**, so the 60 s recheck (one read for every socket already) always has the other
  session permit: a storm never delays closing a revoked session. A failed read, or one past 20 s (the
  server's `statement_timeout` doesn't bound a hung connection), refuses each socket in it with 1013, logged
  once; `_admitting` still counts every waiting socket toward `GATEWAY_MAX_SOCKETS`, and the feed is checked
  again after the read.
- **Left:** each player socket still costs its `you` read (`GATEWAY_READ_CONCURRENCY` permits) and its user's
  SUBSCRIBE; `user:<id>` for ROOM sockets only stays a BACKLOG row. The connect p95 after B21g is owed
  (`make perf AB=788b43c` on `test_gateway_fanout_load.py`).
- **The `registered` recount** is skipped for a drop whose sockets here are all outsiders (none takes it); one
  still syncing, or a ROOM one, keeps it (B21a concurrency m5).

## Amendment (B30, 3 Dec 2026): every read bounded, a self-probe, `/livez`
On 2 Dec 2026 the staging gateway on Render accepted sockets and sent nothing until a manual restart, with
`/healthz` and `/readyz` both 200. Reproduced (B30 plan §1): a pooled connection that stops answering (its peer
gone without a reset, or a hung server) hangs a snapshot read with no client-side bound (the server's
`statement_timeout` can't end it; asyncpg sets no TCP keepalive; `pool_pre_ping`'s ping has no timeout), and the
shared read per drop silences every socket subscribing it, pongs still flowing.
- **Every read on a socket's path is bounded** (`live/source.py`): snapshot, `you`, recount, the session checks,
  the clock sample and the probe run as their own task, permit wait included; the caller stops waiting after
  `GATEWAY_READ_TIMEOUT_S` (10 s) and the hub closes the waiting sockets with 1013 (the contract's "couldn't
  reach its database": reconnect). The caller doesn't wait for the cancelled read's cleanup: SQLAlchemy 2.1
  finishes an `AsyncConnection`'s close even when cancelled. That cleanup (a ROLLBACK, the pre-ping's
  rollback, the wait for a cancel's acknowledgement, a close) is bounded by asyncpg's `command_timeout`, which
  the gateway sets to the server's `statement_timeout` (5 s); without it any of those could wait forever on a
  dead connection and keep its permit (B30 concurrency review, MAJOR 1). **asyncpg 0.32 or later**
  (`pyproject.toml`): 0.31 waits for a cancel's acknowledgement and in `close()` with no bound at all. SQLAlchemy then throws the connection
  out of the pool, so the next read gets a fresh one: no restart. Dead idle connections are cleared one per
  read (about 8 s each for the probe: the 5 s ping, a 2 s close, a 1 s retry), so a whole pool of them can
  keep the probe failing for a minute; the sockets' own reads clear them in parallel. The engine waits
  `DB_POOL_TIMEOUT_S` / `DB_CONNECT_TIMEOUT_S` (2 s) as the API does. B21g's 20 s on the connect batch stays
  as an outer layer.
- **A self-probe** (`live/health.py`) every `GATEWAY_PROBE_S` (5 s; every second while failing; once before
  serving): the feed, a `PING` on the ticket store's pool, the session path by evidence (it fails when both
  session permits are taken and none came back for twice the read bound; it takes none itself, so the recheck
  keeps its own), and a read through the snapshot path (skipped while every snapshot permit is taken and a
  snapshot or `you` read succeeded within the bound: a storm being served, not a stuck gateway). **Three checks:**
  `/healthz` the process answers; `/readyz` (routing) also needs the last probe passed recently; `/livez`
  (restart) is 503 only once no probe has passed for `GATEWAY_STUCK_AFTER_S` (30 s). Render has one health
  check that stops routing after 15 s and restarts after 60 s, so it checks `/livez`: a blip shorter than about
  90 s never restarts the gateway, and a stuck one is replaced in about 1.5 min. A long Redis or Postgres outage
  does restart it, harmlessly.
- **Loop stalls** are logged (`live_loop_stalled`: a 0.5 s ticker waking a second or more late), to measure the
  free plan's 0.1 CPU against the client's rule (a socket whose pongs stop for 4–6 s is replaced): B30 part B.
