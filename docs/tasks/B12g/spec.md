# B12g — When the database stops answering

**Status:** split from B12c at its plan gate (3 Dec 2026, the project-lead's split, the owner's standing approval
of 27 Nov 2026; B12c's plan §0). Not started.
**Depends on:** none.
**Read first:** CLAUDE.md, ADR-002, `app/shared/db.py` (`tx`, `snapshot`, the commit-outcome mapping),
`app/entrypoints/api.py` (the engine), `docs/tasks/B12/report.md` (the concurrency review M2, L3, money F10, the
contract review I4), `tests/chaos/` (the `Switch`), `docs/runbooks/postgres-failover.md`

## Goal
A database that stops answering, or a COMMIT whose fate is unknown, gives a bounded, honest answer (a 503 with
`Retry-After`, or "outcome unknown" only when it is unknown), never a hang past the ingress or a retried
programming error.

## Scope (B12c criterion 6, from the B12 reviews)
- **A statement timeout** (concurrency review M2): the API bounds the connect (2 s) but not a statement, so packets
  dropped without a reset hang a request until TCP gives up, past the ingress's 30 s (a 504 with no problem body).
  Decide asyncpg's `command_timeout` (about 10 s, under the ingress's 30 s; a COMMIT that hits it is already
  "outcome unknown"), and add a black-hole mode to the chaos `Switch` (accept, then forward nothing) with a C3
  variant on it. asyncpg's `command_timeout` raises a bare `TimeoutError` (from a statement and from the
  pre-ping), and nothing maps that any more: mark it where it's raised, or it is a 500. Folds BACKLOG §4 No task
  yet's row "`api_engine` sets no asyncpg `command_timeout`" (B31 concurrency-clock re-read, "with B12c").
- **A COMMIT that never left** (concurrency review L3): asyncpg's `InterfaceError('connection is closed')` before
  COMMIT is sent is "outcome unknown" (500) today, though it certainly didn't commit; it could be a 503. And test an
  in-flight COMMIT for real (a deferred trigger that sleeps, created by the test, its backend terminated
  meanwhile): today only the never-sent case is tested.
- **`tx()` lost SQLAlchemy's guard** (concurrency review): `await conn.begin()` isn't entered as a context, so a
  body that called `conn.commit()` would go on in a new transaction without `lock_timeout`. No body does; a guard
  (or a meta test) keeps it so.
- **A read-only transaction's 25006** (contract review I4): a write inside `snapshot()` fails with the standby's
  SQLSTATE, so it answers 503 and clients retry a programming error forever. Re-raise it as a plain error there.
- **The worker's payment jobs and a stalled synchronous standby** (money review F10): their 5 s
  `statement_timeout` can end the wait for the replica during COMMIT, so a credit can exist on the primary alone
  and a failover drops it (the reconciler applies it again). Turn the timeout off for the COMMIT, or accept it and
  say so in the runbook (it does today). Payments are parked (`TOPUP_ENABLED` off): documenting is enough now.
- Optional: `/config` under a saturated pool (B18 security-privacy, M4's nit): a single-flight refill, reusing
  B31's `SharedReadCache` bounded single-flight.

## Acceptance criteria
1. A statement on a black-holed connection ends within the chosen timeout with a 503 + `Retry-After` and a problem
   body (tests at the unit level and the chaos C3 variant; the chaos run only at the owner's word, ~10 min).
2. A COMMIT that never left answers 503; an in-flight one stays "outcome unknown" (500), both tested for real.
3. `tx()`'s guard and the 25006 re-raise exist with their tests.
4. F10 is fixed or written down in the runbook, with the reason.

**Size:** L; if it doesn't fit, split off the COMMIT items (L3, the `tx()` guard, 25006). Perf required if the 503
mapping lands in `app/entrypoints/api.py` (the HTTP stack). **Panel:** concurrency-clock; contract-keeper if a
problem code changes. **Owner decisions:** the timeout value (recommended 10 s); F10 accept-and-document (FYI: a
credit can exist on the primary alone). Before the pilot (assumed).
