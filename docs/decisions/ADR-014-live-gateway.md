# ADR-014 — The live gateway: tickets, a read-only snapshot path, no gaps, coalescing, feed loss

Nov 22, 2026 · B08 (plan D1–D20, D30–D32) · Status: accepted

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
  can't serve a snapshot older than the stream after it.
- **No gap between a snapshot and the stream.** Per drop and process an *epoch* counts the messages that
  arrived. A subscription is attached first (from then on its messages are buffered), then served a snapshot
  whose read began at or after its attach epoch: the cached one, a read in flight, or a new read (one per drop
  per epoch, single-flight). After the `snapshot` (and the user's `you`) the buffer is flushed minus what the
  snapshot covers (`bid`/`you` with seq ≤ the snapshot's, lifecycle messages with a lower seq, `registered`
  counted before the read). Everything committed before the read is in it; everything after is published after,
  so delivered after the attach. Tested as a Hypothesis property over random interleavings.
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
- **`serverTime` is the database clock**, estimated from the lowest-RTT `clock_timestamp()` sample of the last
  6 (every 10 s), so a gateway host's clock skew can't shift every countdown.
- **Masks are guarded on the way out**: anything but `+251 9•• ••• •NN` or null goes out as null, logged without
  the value. In dev and test every outgoing message is also validated against the schema.

## Consequences
- On the development laptop (one gateway process, Docker Desktop): 5,000 sockets on one drop at 50 bids/s →
  commit → client p50 185–192 ms, p95 386–387 ms, p99 442–447 ms, max 519–529 ms; at most 6 `bid` messages per
  socket per second; the gateway at 32 % of one core, 253 MiB (`build/gateway_fanout.json`). About 120 ms of the
  median is the coalescing wait, 41 ms the relay's poll. The 5,000 connects took 0.8 s (p95 514 ms each).
- The snapshot's masks can lag an opt-out by up to `GATEWAY_SNAPSHOT_CACHE_MS`; `bid` messages already sent
  can't be recalled (D10).
- A reconnect storm (a gateway restart, a feed loss past the grace) costs one ticket and one snapshot per socket
  (snapshots are shared per drop) and one `you` read per registered socket. Measured at 5,000; 20,000 is B12.
- uvicorn must run the gateway with `--no-proxy-headers --no-access-log --ws-per-message-deflate false
  --ws-max-size 4096` (`infra/README.md`); per-message deflate would compress every message once per socket.
- Redis's `client-output-buffer-limit pubsub` cuts a subscriber that falls behind: that is a feed loss, handled
  as above.
