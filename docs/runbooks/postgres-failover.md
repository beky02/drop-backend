# Postgres failover

PostgreSQL is the only source of truth (TDD §1.1). Production runs a primary and a **synchronous** replica
(TDD §1.4), and every process reaches "the primary" through one address that the failover manager moves
(a VIP or a DNS name, e.g. Patroni with HAProxy, or the provider's managed failover).

**Synchronous is required.** With `synchronous_standby_names` set, a commit returns only once the replica has
it, so a bid the API answered 201 for survives the primary's death. With an asynchronous replica, a failover can
lose acknowledged bids, the debits of them, and the outbox rows that announced them: a fairness problem, not
just a data problem.

Exercised by `make chaos` → `test_c3_postgres_failover`: the primary is killed (SIGKILL), nothing answers at
its address for 3 s, then its synchronous replica is promoted and the address switched. The API answers 201,
409, 429 and 503 (B12 D5: an unreachable database is 503 + `Retry-After`), and 500 only for a request whose
COMMIT was in flight (below), which the bidders retry with the same key; every answer matches what was
stored for its key; no acknowledged bid is missing on the new primary; both engines survive and one leads
again; the gateways and the relay recover; and a drop that falls due during the outage closes with
`closed_at = deadline_at` within 5 s after the new primary takes connections. The numbers of the last run are
in `docs/tasks/B12/report.md`.

## How you notice
- The API's `db_unavailable` warnings and a wave of 503s (clients retry them with the same Idempotency-Key).
- `engine_leader_lock_lost` on the leader; the gateways' snapshot reads failing.
- Your failover manager's own alerts.

## What happens by itself
- **Requests in flight** answer 503 + `Retry-After: 1`; nothing was changed by them, and the client retries
  with the same key. One kind answers 500: a request whose COMMIT was in flight when the connection died
  (`db_commit_outcome_unknown` in the log). It may have committed; the client's retry with the same key gets
  the stored answer if it did (contract 0.12.2). A refresh token in that position may be used up: that user
  logs in again (seamless in the mini-app).
- **The engines:** the leader's lock session dies with the old primary, so it steps down; whichever engine
  reaches the new primary first takes lock 42 there (advisory locks aren't replicated, so no stale lock
  blocks it). Drops whose deadline passed during the outage are closed by its boot sweep with
  `closed_at = deadline_at`.
- **The gateways** reconnect their read pool (they refuse a replica only at startup) and resync.
- **The relay** publishes the outbox rows that were committed before the failover and not yet sent (they were
  replicated with their transactions); delivery is at least once, and clients dedupe on `seq`.
- **One gap in "a commit survives":** the worker's payment jobs run with a 5 s `statement_timeout`. If the
  synchronous standby stalls, a statement timeout during COMMIT ends Postgres's wait for the replica with only
  a warning, and the COMMIT reports success: that credit is then on the old primary alone, and a failover
  drops it. Nothing is lost for good: the order's own state is lost with it, and the reconciler applies the
  payment again from telebirr's answer. B12c decides whether those jobs turn the timeout off for the COMMIT.

## Act
1. Make sure the old primary is **fenced**: it must never come back as a primary (two primaries means two
   histories). The failover manager does this; check it did.
2. Check the new primary:
   ```sql
   SELECT pg_is_in_recovery();          -- f
   SHOW synchronous_standby_names;      -- what the new primary waits for
   SELECT application_name, state, sync_state FROM pg_stat_replication;
   ```
   Right after a failover there is often no standby yet. Decide, and write down, whether to run without one
   for a while: with `synchronous_standby_names` naming a standby that isn't there, every commit **waits
   forever** (bids stall). Patroni's `synchronous_mode` (non-strict) relaxes it while no standby is up; with a
   hand-run setup, clear it and set it again when the new standby streams.
3. Rebuild the old primary as a standby of the new one (`pg_rewind`, or a fresh `pg_basebackup`), and set
   `synchronous_standby_names` again once it streams.
4. If a drop was LIVE during the outage, look at it: nobody could bid while the database was gone, and its clock
   kept running (its deadline is a time, not a countdown). If it closed during or just after the outage, the
   result stands by the rules; if users complain, handle it as a support case with the bid log.

## Confirm
- `make invariants` exits 0 on the new primary.
- `GET /healthz` on every API process; `/readyz` 200 on every gateway.
- The engines' logs: one `engine_leader_acquired` after the failover.
- The public bid log of each drop that ran across the failover verifies (`tools/verify_hash_chain.py`).

Configuration that makes this work (`infra/README.md`): every process connects to the primary's address, the
engine directly or through a session-mode pool only, the gateway as `drop_readonly` **on the primary**.
