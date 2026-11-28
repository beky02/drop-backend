# B27b — Dev data on demand: `make dev` migrates, `make seed-drop` makes a fresh drop

**Status:** proposed 28 Nov 2026 by /pm from drop-frontend's real-backend smoke on main (drop-backend 87f2b41,
0.13.13; drop-frontend `docs/tasks/BACKLOG.md`, "Real-backend smoke on main, 28 Nov 2026"). Not approved yet:
approved at its plan gate (D1–D3, the owner's standing approval).
**Depends on:** none (B27 and B26a are merged)
**Blocks:** no task in this repo. drop-frontend's real-backend smoke (`pnpm smoke`, F26a's
`e2e/live-backend.smoke.ts`, F27): it can't list, join or bid without a migrated database and a drop that is
upcoming or live.
**Read first:** CLAUDE.md (rules 2, 4, 9, 10, 11; "Commands"), `tools/dev.sh`, `tools/dev_preflight.py` (B27),
`tools/seed.py` (its guard, `_drop`, `_register`, `_bids`, `_product`, the `seed()` marker), `tools/dev_flags.py`,
the Makefile (`migrate`, `seed`), `migrations/env.py` (how it reads `DROP_ENV` and the migrator URL),
`app/modules/lifecycle/service.py` (`check_funding`: the T−30 min gate, which the engine runs at its next tick for a
start under 30 min away), `app/core/clock.py` (`DEFAULT_PHASES`, `start_deadline`, `new_deadline`),
`app/core/schedule.py` (`join_open`), `tests/unit/test_dev_stack.py`, `tests/integration/test_invariants.py` (how
the seed is tested), `docs/tasks/B27/report.md`, `docs/tasks/B26b/spec.md` (seed's phase kinds land there)

## Goal
On the owner's dev stack, `make dev` serves a database at the migration head, and one command gives a SCHEDULED
drop that starts in a few minutes and a LIVE one, so the frontend's smoke can list, join and bid on any day.

## What happened (28 Nov 2026)
1. `tools/dev.sh` never runs `alembic upgrade head`. The dev database stayed at 0014, so every
   `GET /v1/drops?status=…` answered 500 (`ProgrammingError`, sqlstate 42703: a column from 0015 or 0016) until
   `make migrate`.
2. `make seed` does nothing once its first user exists, and its drops are timed from when it first ran: an old
   seed leaves no upcoming or live drop.
3. On an empty dev database (no tables), `make dev` exited at the API's startup (`relation "deployment" does not
   exist`): the migrations must run before the API starts, not only before its first request (drop-frontend's
   finding, relayed by /pm, 28 Nov 2026).

## Scope
1. **Migrations in `make dev` (`tools/dev.sh`).** After `docker compose up --wait` and before the four processes:
   D1. Either way it runs as `make migrate` does (it reads `.env`: `migrations/env.py` needs `DROP_ENV` and
   `DATABASE_MIGRATOR_URL`), never downgrades, and a database at a revision this checkout doesn't know (a
   worktree's migration applied to the shared dev database) stops the script before the processes with a message
   saying so. Assumed: a few lines in the script, or a small `tools/` module if the plan wants it unit-tested.
2. **`make seed-drop` (dev/test only).** Each call adds one SCHEDULED drop starting `MINUTES` after the database
   clock (default 5, at least 1) and one LIVE drop, both on the seed phone (`Seed phone`), and prints their codes,
   start and deadline. Rules, all from `tools/seed.py`:
   - refuses unless `DROP_ENV` and the `deployment` row are `dev` or `test` (seed's guard, reused);
   - runs `seed()` first (idempotent), so a fresh database needs only this command;
   - switches `PAID_BIDDING_ENABLED` ON as the migrator first, as `make seed` does (ADR-009);
   - the ladder, `DEFAULT_PHASES`, the genesis hash and the bid hash chain from `app/core`, times from
     `db_now_ms` and `core.clock` (ms-aligned), money through `modules/wallet`, one transaction per call;
   - the SCHEDULED drop passes the funding gate the engine runs at once: D2;
   - the LIVE drop has a deadline at least 4 minutes ahead when it is created: D3;
   - additive, not idempotent: a second call adds two more drops. Seed users' balances and daily limits must not
     run out over repeated calls (the plan says how, e.g. a `TEST_CREDIT` top-up below the fee).
   Where it lives is the plan's call. Recommended: a new `tools/seed_drop.py` that imports seed's helpers (not
   copies), so `tools/seed.py` keeps its one-shot shape and B26b's phase kinds reach both through `_drop`.
3. **Tests.** (1): a fast unit test that `tools/dev.sh` migrates after compose and before the first process (read
   from the script, beside `tests/unit/test_dev_stack.py`), and the unknown-revision message if it is in Python.
   (2): an integration test (Testcontainers, the `paid_flags_on` fixture or the tool's own switch).
4. **Docs.** README.md's Setup (`make dev` migrates; `make seed-drop` and `MINUTES=`), CLAUDE.md "Commands" (the
   `make dev` line; a `make seed-drop` line), the Makefile's `help` text and `.PHONY`.

Not here: phase kinds in the seed (B26b, with V14); admin create's 30-minute start rule (it stays for
`POST /admin/drops`; this is a dev fixture insert, as `make seed`'s drops are); removing the funding gate (B25);
the preflight's port warning (BACKLOG "No task yet", only if D1 = B puts the check in `tools/dev_preflight.py`);
the tests reading the developer's `.env` (BACKLOG "No task yet"). No contract, migration (head 0016) or golden
change.

## Criteria
1. `make dev` migrates: the unit test passes. By hand once, with the owner's stack stopped: a dev database at an
   older revision, and an empty one (What happened 3: the API starts), comes up at head and
   `GET /v1/drops?status=SCHEDULED` answers 200 (quoted in the report, or owed
   to the owner: a worktree has no `.env` and the owner's stack holds the ports). A database at a revision this
   checkout doesn't know stops before the four processes with the message (by hand or a unit test).
2. `make seed-drop` on a migrated, empty database (integration test): seed data created; one SCHEDULED drop with
   `start_at` = the database time the tool read + `MINUTES` exactly, and one LIVE drop whose `deadline_at` follows
   from `core.clock` (D3); both are listed by `GET /v1/drops?status=SCHEDULED` / `?status=LIVE` and `join_open`
   holds for both; `check_funding` at that time passes the SCHEDULED one (not POSTPONED); a second call adds two
   more drops; every `modules/invariants` check passes after two calls. `MINUTES=0` and a non-number are refused.
3. Refusals: `DROP_ENV=staging` and a `deployment` row of `staging` or `production` each refuse with nothing
   written (tests).
4. Output: drop codes, ids, start and deadline; no phone number, token or key (rule 11; a test reads it).
5. Docs read as built; `make help` lists `seed-drop`. No new dependency.

The tests compare with the database time the tool returns, never a bound on elapsed time (B13a). If
`tools/timing_scan.py` still flags a read (the LIVE deadline minutes ahead), it goes in `tests/meta/timed_in_verify.py`
with its bound and the worst seen.

## Open decisions (the owner's, at the plan gate)
- **D1** — the dev database behind head: **A** `tools/dev.sh` runs `alembic upgrade head` (recommended: the dev
  database is disposable, and the smoke needs one command; it is what `make migrate` does); **B** it stops with a
  message naming `make migrate` (nothing changes the database without the owner, at the cost of the manual step).
- **D2** — the SCHEDULED drop's funding gate (`min_registrations` ≥ 1 in admin create; the engine runs the gate at
  once for a start under 30 min): **A** two seed users registered and paid (ETB 10 entry fee, `min_registrations`
  2), as `make seed`'s SCHEDULED drop (recommended: the gate passes as built and the drop looks like a real one);
  **B** inserted with `funding_checked_at` set and no registrations (fewer rows, but its record says a gate passed
  that never ran).
- **D3** — the LIVE drop: **A** started ~1 min before the database time with two seed bids through seed's `_bids`
  (a leader to outbid and a bid log; rows written once at creation like `make seed`'s, never later: rule 10, no
  bot), free entry as seed's LIVE drop (recommended); **B** started at the database time, no bids (5:00 to the
  close; the smoke's first bid leads, and its second is `ALREADY_LEADING` with no rival).

## Gates
`make gate` (B13b): the new integration test and the slow tests that use a changed `tools/seed.py` symbol
(`test_invariants`, `test_db_roles`, `test_b19_migration` today, by the symbol walk). The Makefile and
`tools/dev.sh` are not on the fallback list (assumed: `make gate DRY=1` prints the pick). **`make perf AB=main` not
required**: no perf path (`tools/`, the Makefile and docs). Load and chaos: none. Review: **security-privacy** (the
dev/test refusal on both the setting and the database row, the migrator URL only from `.env` in dev, nothing
personal printed) and **ledger-money** (entry fees and bid debits through `modules/wallet`, ADR-009's flag, the
invariants); **concurrency-clock** for the clock lines (times from the database clock and `core.clock`, the
engine sweeping beside it: a drop it sees is whole, one transaction). No contract-keeper.

## Size
S (~1 h + gates): `tools/dev.sh` (a few lines), a new `tools/seed_drop.py` (~100 lines on seed's helpers), the
Makefile (a target and `.PHONY`), one unit and one integration test file, README.md and CLAUDE.md lines; no
contract, migration or golden. Run it in its own worktree: the main checkout serves the owner's `make dev`, and a
branch switch there reloads the owner's API. It shares no file with B23e (`.env.example`, `app/modules/drops`,
`app/modules/public_log`, `app/shared/config.py`, `contracts/`, nginx, `tests/ingress`) or B21a (`app/modules/live`,
`app/core/live.py`, `app/shared/ratelimit.py`, `contracts/`). The Makefile and CLAUDE.md may be touched by
others: a one-line merge on `.PHONY` or "Commands". B26b (waiting on V14) later changes `tools/seed.py`'s `_drop`.
