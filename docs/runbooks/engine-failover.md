# Engine failover

The drop engine starts drops, closes them at their deadline, announces `phase.soon` and sends the outbox to
Redis (ADR-012; no funding gate since B25a). One engine leads; a standby waits. They elect the leader with the session-level Postgres
advisory lock 42 (`pg_try_advisory_lock(42)`). Every action re-checks the drop under `FOR UPDATE`, so two
engines acting at once are still safe; the lock only keeps the work in one place.

Exercised by `make chaos` → `test_c1_engine_leader_killed` (SIGKILL of the leader with a drop overdue, as when
it dies right before a deadline: the standby leads within about a second and its sweep closes the drop with
`closed_at = deadline_at`, at most 3 s after the deadline; B07's `tests/concurrency/test_engine_failover.py`
and `tests/integration/test_engine_leader.py` cover the parts).

## How you notice
- `engine_work_overdue` in a standby's log (work overdue by more than 10 s; it names the pid and the role of
  the session that holds lock 42): the leader is hung, or one of its actions fails every tick.
- `engine_action_failed` again and again for one drop. (Until B25a a known case was the funding gate's postpone
  whose refund would take a balance past the ETB 2,000 ceiling; the gate is gone. A cancel with such a refund
  answers the admin 409 `BALANCE_CAP`: see [cancel-a-drop.md](cancel-a-drop.md).)
- Close drift above 1 s (the `drop.closed` audit row's `driftMs`), or viewers saying a drop "never ends".
- No engine process running (your process supervisor), or `engine_leader_lock_lost` without a following
  `engine_leader_acquired` on any engine.

## Check
1. Who holds lock 42, from Postgres itself:
   ```sql
   SELECT a.pid, a.usename, a.client_addr, a.backend_start, a.state, a.query_start
   FROM pg_locks l JOIN pg_stat_activity a USING (pid)
   WHERE l.locktype = 'advisory' AND l.classid = 0 AND l.objid = 42 AND l.granted;
   ```
   One row, `usename = drop_app`, the address of an engine host: that is the leader. Its log shows
   `engine_leader_acquired` with its `engine_id`; every transition it wrote carries that id in
   `audit_log.data.engineId`.
2. Drops that should have ended and haven't:
   ```sql
   SELECT id, status, deadline_at, clock_timestamp() - deadline_at AS late
   FROM drops WHERE status = 'LIVE' AND deadline_at < clock_timestamp() - interval '5 seconds';
   ```

## Act
- **No engine runs:** start one (`python -m app.entrypoints.engine` with the app role). It takes lock 42 within
  `ENGINE_STANDBY_POLL_S` (1 s), sweeps the overdue drops at boot (each closes with `closed_at = deadline_at`,
  so a late close never changes who won), then rebuilds its timers.
- **The leader crashed or its host is gone:** nothing to do. Postgres ends its session (at once for a crash;
  within about 10–15 s for a host that dropped off the network, through the TCP keepalives and
  `tcp_user_timeout` of the lock session), the lock is free, and the standby takes it. Start a new standby.
- **The leader hangs** (alive, not ticking): its lock session ends by itself after `ENGINE_LOCK_IDLE_TIMEOUT_S`
  (30 s; every tick runs a statement on it). Kill the hung process if you can; the standby takes over.
- **A session that isn't an engine holds lock 42** (any role can take an advisory lock): end it.
  ```sql
  SELECT pg_terminate_backend(<pid from the query above>);
  ```
- **An action fails every tick for one drop:** read its `engine_action_failed` lines (error type, never the
  text). Fix the cause; never change the drop's row by hand. A drop past its deadline waits safely: when it
  closes, its `closed_at` is still its deadline.

Never put the engine behind a transaction-mode pooler (pgbouncer `pool_mode = transaction`): the lock's server
session would be handed to other clients, giving two leaders or a lock that never goes (`infra/README.md`).

## Confirm
- Exactly one row in the lock query above, and `engine_leader_acquired` in that engine's log.
- The overdue query returns nothing.
- `make invariants` exits 0 (no `close_time_wrong`, `award_missing`, `award_winner_wrong`).
