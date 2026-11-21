# ADR-012 — The drop engine: one leader, ticks and timers, the relay off the clock path

Nov 21, 2026 · B07 (plan D13, D15, D16, D17) · Status: accepted

## Context
TDD §5.3 asks for one active engine with a hot standby (`pg_try_advisory_lock(42)`), a closer with in-memory
timers "updated from outbox events", a sweeper every second that runs first on boot, the funding gate at
T−30 min, the start at `start_at`, and `phase.soon` 60 s before each phase boundary. TDD §5.4 adds the outbox
relay, and §1.3 says clock-critical work never depends on Redis. Criterion 1 wants the close within 1 s of the
deadline (p95). Criteria 2 and 3 want a killed engine replaced and two engines to still award each drop once.

## Decision
- **Leader.** `python -m app.entrypoints.engine` takes `pg_try_advisory_lock(42)` on a dedicated connection. A
  standby retries every `ENGINE_STANDBY_POLL_S`. The lock belongs to that session, so it goes when the process
  or the connection dies. The session asks Postgres to end it when the leader is gone without closing it (TCP
  keepalives and `tcp_user_timeout`: about 10-15 s) or stops checking in (`idle_session_timeout` =
  `ENGINE_LOCK_IDLE_TIMEOUT_S`, 30 s), so an unplugged or frozen leader can't hold the lock for the ~2 h of the
  OS keepalive defaults (review). Every tick checks the connection (`SELECT 1`, within 2 ticks or 2 s); if it is
  gone or hangs, the engine stops its work, arms and launches nothing more, and goes back to standby. A standby
  that sees work overdue by more than 10 s logs `engine_work_overdue` with the lock holder's pid. Until then a second engine may already act, which is safe because every
  action re-checks its state under the drop's `FOR UPDATE` and the DB guards hold the rest (one award per drop
  is the `awards` primary key).
- **The tick is the sweeper** (`ENGINE_TICK_S`, 1 s; the first one runs as soon as the engine leads). One
  unlocked read (`lifecycle.due_work`, with `clock_timestamp()`) lists the SCHEDULED and LIVE drops: what is due
  now runs at once (bounded by `ENGINE_MAX_CONCURRENCY`, one action per drop at a time); what is due before
  the next tick gets a one-shot timer: the close at `deadline_at + ENGINE_CLOSE_DELAY_MS` (50 ms, TDD §5.3),
  the start at `start_at`, the gate at `start_at − 30 min`, `phase.soon` at the boundary − 60 s. DB times
  become local times through an offset measured on one warm round trip against the event loop's monotonic
  clock (the clock `call_later` uses), so a wall-clock jump can't move a timer; a "not due yet" answer re-arms
  at least 10 ms ahead, so an early timer never spins on the row.
- **Timers come from the database, not the outbox.** Deadlines only move later (a bid never shortens the
  clock; a resume adds the paused time), so a timer armed from an older deadline fires early at worst: the close
  finds "not due" under the lock and re-arms at the deadline it read. Re-reading the DB every tick also covers
  drops another engine started. Reading the outbox would add an ordering problem (ids are taken at insert, not
  at commit) and nothing else.
- **State the engine needs is in the DB**: `drops.funding_checked_at` (the gate ran once, at T−30) and
  `drops.phase_soon_index` (each boundary is announced once; a resume lowers it so a moved boundary is
  announced again). A restart or a second engine neither repeats nor misses them.
- **Transactions.** Every engine action is one transaction: the drop `FOR UPDATE`, the DB clock after the
  lock, the state re-checked with `core.lifecycle`, the writes, the outbox, the audit row last. Lifecycle
  transactions use a 5 s `lock_timeout` (`LIFECYCLE_LOCK_TIMEOUT_MS`), longer than a join's 2 s: a join that
  waits on a wallet while holding the drop `FOR SHARE` can't time out a start, cancel or postpone. A 55P03 is
  BUSY: nothing was written and a later tick retries.
- **Late is late.** A start the engine missed (it was down) happens when it is back, with `lateByMs` in the
  audit row; a missed funding gate runs inside that start first. At T−30 registration is still open, so joins
  (`FOR SHARE`) can keep the gate's `FOR UPDATE` waiting and the gate comes back BUSY; at worst it runs inside
  the start (review: accepted).
- **The relay** (`modules/outbox`) runs as its own task in the engine process: `FOR UPDATE SKIP LOCKED` on
  unpublished rows → `PUBLISH` to `drop:<id>` / `user:<id>` / `drops` with the stored payload unchanged →
  `published_at`. A failed publish marks the prefix that went out; one warning per outage; a 2 s budget per
  batch. A Redis outage delays events, never a close.

## Consequences
- Close latency on this laptop, measured at the `drop.closed` audit row (after the global audit lock, just
  before the commit): p95 65–74 ms over 100 drops with spread deadlines, 102–133 ms with 100 drops on one
  deadline (`build/close_latency.json`, B07 report).
- The engine needs a direct, session-mode DB connection for the advisory lock: a transaction-mode pooler would
  hand the lock's session to someone else (`infra/README.md`).
- Delivery is at least once and across two relays not strictly in id order. Clients dedupe `bid` messages on
  `seq` and resync on gaps; lifecycle messages carry the last bid's seq and are never deduped on it (WS schema,
  contract 0.5.0). Workers that must not miss a `drops` event read the outbox table (B10).
- Rejected: a timer heap fed from the outbox (ordering pitfalls, no gain); a 50 ms sweep (the TDD's design is
  timers plus a 1 s safety net, and the latency target is met).
