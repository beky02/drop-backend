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

## Amendment · 28 Nov 2026 (B20a, plan D1: the owner, "choose the best"): how a join holds the drop
Joins are open until 0:00 (ADR-019), so they meet the bids, the close and the start on the drop row while it runs.
Postgres grants a new `FOR SHARE` at once when only share lockers hold the row, even while a `FOR UPDATE` waits,
so a steady stream of share-locking joins could keep a bid (2 s `lock_timeout`: 503), the close or the start
(5 s: BUSY, retried) waiting for as long as it lasted: in a 0:10 Last call, a bid sent in time could end 503 or
TOO_LATE (the B26a concurrency-clock review).
- **From the drop's start time on, a join takes the drop `FOR UPDATE`** (`core.schedule.join_exclusive`: LIVE, or
  SCHEDULED at or past `start_at`), like a bid. `FOR UPDATE` requests queue in turn, so a join never jumps a
  waiting bid, close, start or pause, and it decides against the deadline they decide against. **Before the start
  time joins keep `FOR SHARE`**: the pre-start burst stays parallel, and the start, fired at `start_at`, waits
  only for the share holders that peeked just before it. The mode is chosen on the unlocked peek's database
  clock; a join that peeked before `start_at` and got its share lock after the start committed follows the live
  rules below (never waiting while it holds the drop; its share lock still conflicts with every bid's and the
  close's `FOR UPDATE`).
- **A join holding the drop `FOR UPDATE` never waits on anything else**: the wallet `NOWAIT` and no savepoint (a
  bid's options), and the user's row `FOR KEY SHARE NOWAIT` in the clock statement (else its INSERT's foreign-key
  check would wait behind the user's own rename). A miss rolls the whole try back, so the drop is free, then two
  retries after 20 ms and 50 ms (the bid path's, B09c), each first a hit of the per-user join limit (B09l's
  rule), then 503 + `Retry-After`, nothing charged or stored. A `FOR SHARE` join keeps B09c's true 50 ms wallet
  wait and answers 503 at once.
- **The unlocked peek refuses** a LIVE drop past its deadline and a PAUSED one before any lock, so a burst at
  0:00 never queues in front of the close (as B05 did at the start).
- Every bids', close's, start's and pause's lock is unchanged. Each live join holds the drop for about a bid's
  time (a dozen round trips): a burst of N late joins delays the bids that arrive after it by about N of them, in
  lock order (each join also holds a pooled connection while it queues, so a burst large enough to fill the pool
  makes bids wait there too). The number is `test_bid_perf.py::test_bid_p99_under_a_join_burst` (`make perf`),
  owed with B20a's perf run (BACKLOG §3): until it runs, how long a bid waits behind a burst is not measured.
- Rejected: bids `FOR NO KEY UPDATE` with joins `FOR KEY SHARE` (no join–bid conflict, but `KEY SHARE` jumps a
  waiting `FOR UPDATE` too, so the start and pause could still starve, and a join would decide against a
  deadline a concurrent bid may be moving: a false JOIN_CLOSED near 0:00); every join `FOR UPDATE`, also before
  the start (the pre-start burst serialised, and B09c's 50 ms wait would then hold the drop exclusively).

## Amendment · 3 Dec 2026 (B25a; the owner's O6, ADR-020 §4): no funding gate
- The engine no longer runs a funding gate: the "gate" action, the gate at `start_at − 30 min` and the missed gate
  run inside the start are gone. The sweep lists starts, closes and `phase.soon` only, and its horizon has no
  30 minutes added. A start moves the drop to LIVE whatever its registrations and writes no registration, wallet
  or ledger row (it no longer refunds anything); only an admin's cancel refunds.
- `drops.funding_checked_at` is read and written by nothing any more (old POSTPONED rows keep theirs, which My
  drops and the reports read). The joins-vs-gate wait above (BUSY at T−30) is gone with the gate.
