# modules/outbox

The outbox relay (TDD §5.4, ADR-006, ADR-012). **Task:** B07 · **Status:** done. Writers keep using
`app.shared.outbox.enqueue` inside their own transaction; this module only publishes committed rows. Import
`app.modules.outbox.interface` only. It runs in the engine process as its own task.

- `relay_once(engine, publisher, batch=500)`: `SELECT … WHERE published_at IS NULL ORDER BY id LIMIT 500 FOR
  UPDATE SKIP LOCKED` → `PUBLISH` each in id order → `UPDATE … published_at = clock_timestamp()` for the ones that
  went out. A failed publish stops the batch and marks the prefix; a batch stops after a 2 s budget. A row with an
  unknown topic (only possible around `enqueue`) is marked and logged, never stuck.
- `run_relay(...)`: loops; at once while batches are full, every `RELAY_IDLE_MS` when idle, every second while
  Redis (or the DB) fails. One `relay_redis_unavailable` warning per outage, `relay_redis_back` after; no payload is
  ever logged.
- Topics → channels (`channel_for`): `drop.<id>` → `drop:<id>`, `user.<id>` → `user:<id>`, `drops` → `drops`.
  **B31a:** every public API process with the shared-read cache on subscribes `drops` (a `RedisFeed`) and ends its
  drop copies on each message, so start, pause, resume and postpone now write one too (`drop.started`,
  `drop.paused`, `drop.resumed`, `drop.rescheduled`) beside publish, cancel and close. A few per drop; bids never.
  The message is the stored payload (JSON) unchanged; the gateway (B08) adds `serverTime`.
- `RedisPublisher` (`PUBLISH` with `RELAY_REDIS_TIMEOUT_MS`); `Publisher` is the protocol tests fake.
- At least once: a crash between PUBLISH and COMMIT republishes those rows; with two relays (an engine handover)
  rows are split by `SKIP LOCKED`, so order across relays isn't strict. Clients dedupe on `seq`.
- Published rows stay in the table (purge job: B12 follow-up). **B10:** `drops_events_after(conn, after, limit)`
  reads the `drops` topic from the table (partial index `outbox_drops_topic_idx`, 0011) for
  `modules/notifications`; the purge must keep `drops` rows above `notification_cursor.outbox_id`.

- A failed publish is logged once per outage as `relay_redis_unavailable` with the error's type (an outage, or
  an auth / ACL / TLS problem), never its message (review).
