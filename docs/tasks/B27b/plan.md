# B27b — plan

**auto-approved** (chain mode, /pm). D1–D3 taken at **the owner's standing approval (27 Nov 2026)**, "Yeah lets
accept there recommendations": **D1 = A**, **D2 = A**, **D3 = A**.

## Decisions
- **D1 = A.** `make dev` runs `alembic upgrade head` itself, through a new `tools/dev_migrate.py`, after
  `docker compose up --wait` and before the four processes. It:
  - refuses unless `DROP_ENV` is dev or test, and, when the `deployment` table exists, its row is dev or test
    (a fresh database has none yet: 0001 creates it from `DROP_ENV`). A protection added, none removed;
  - reads the database's `alembic_version` first; a revision this checkout's `migrations/versions` doesn't
    know (a worktree's migration applied to the shared dev database) exits 1 with a message naming it, before
    any process starts; `upgrade head` never downgrades;
  - prints `database at <rev> → head <rev>` (or `already at head`), never a URL or password (rule 11);
  - uses `Settings` as the processes do (the environment over `.env`), so `DATABASE_MIGRATOR_URL` comes from
    the same place the app reads.
- **D2 = A.** The SCHEDULED drop: ETB 10 entry fee, `min_registrations` 2, two seed users registered and paid
  through `modules/wallet.spend` (seed's `_register`), so the engine's funding gate passes at its next tick.
- **D3 = A.** The LIVE drop: started 60 s before the database time, free entry, two seed users registered, two
  bids at +20 s and +40 s through seed's `_bids` (rows written once, at creation; nothing bids later: rule 10).
  Deadline = last bid (now − 20 s) + 300 s = now + 4:40 (≥ 4 min, criterion D3).

## Money (seed money moves only; the same rules as `make seed`)
Each call spends, per pair of seed users: ETB 10 entry each (SCHEDULED) + ETB 2 per bid (LIVE). To keep
balances and limits from running out over repeated calls:
- each call picks the next pair of seed users in rotation (pair = number of drops this tool made before, mod 3:
  users 1–2, 3–4, 5–6), spreading the daily limit (ETB 300 default) over three pairs: 25 calls a day per pair,
  75 a day in all;
- before spending, each spender gets a `TEST_CREDIT` equal to what this call will spend (ETB 12), so balances
  stay level. TEST_CREDIT is refused by the database outside dev/test/staging (0001), and the tool refuses
  outside dev/test first.
The monthly limit (ETB 2,000 default) allows ~166 calls per user, ~500 a month across the pairs; on the seed day
pair 1 has 23 calls left (seed spent ETB 15 each). A spend refused by a limit or the balance cap fails with the
wallet's own error and rolls the whole call back (one transaction, the rotation does not advance); the message
names the code with its own hint (tomorrow, next month, the cap) and says the paid flag is ON (ledger-money review).

## Criteria → tests
| # | Criterion | Test(s) |
|---|---|---|
| 1 | `make dev` migrates after compose, before the first process | `tests/unit/test_dev_stack.py::test_dev_migrates_after_compose_before_processes` |
| 1 | an unknown revision stops with the message | `tests/unit/test_dev_migrate.py::test_unknown_revision_is_named`, `::test_known_revisions_pass`; `tests/integration/test_b27b_dev_data.py::test_migrate_refuses_unknown_revision` |
| 1 | an older / empty database comes up at head | `test_b27b_dev_data.py::test_migrate_brings_an_older_database_to_head`, `::test_migrate_on_an_empty_database` |
| 1 | by hand: older dev DB → head, `GET /v1/drops?status=upcoming` 200 | owed to the owner after the merge (worktree has no `.env`; the owner's stack holds the ports) |
| 2 | seed-drop on an empty DB: seed data, SCHEDULED at now+MINUTES exactly, LIVE deadline from core.clock, listed, join_open, funding gate passes, second call adds two, invariants clean | `test_b27b_dev_data.py::test_seed_drop_on_an_empty_database`, `::test_seed_drop_twice_adds_two_more` |
| 2 | `MINUTES=0` and a non-number refused | `tests/unit/test_dev_migrate.py` → `tests/unit/test_seed_drop.py::test_minutes_is_a_positive_int` |
| 3 | DROP_ENV=staging, deployment row staging/production refuse, nothing written | `test_b27b_dev_data.py::test_seed_drop_refuses_outside_dev_test` (parametrized), `::test_migrate_refuses_outside_dev_test` |
| 4 | output: codes, ids, start, deadline; no phone, token or key | `tests/unit/test_seed_drop.py::test_summary_lines_hold_nothing_personal`; integration test reads the printed lines |
| 5 | docs as built, `make help` lists seed-drop, no new dependency | `tests/unit/test_dev_stack.py::test_make_help_lists_seed_drop`; read in review |

Times compare with the database time the tool returns (`SeedDropSummary.now`), never an elapsed bound (B13a).

## Files
- `tools/dev.sh` — one line: `uv run --frozen python -m tools.dev_migrate` after compose.
- `tools/dev_migrate.py` (new) — the guard, the revision check (pure `unknown_revisions()`), `upgrade head`.
- `tools/seed_drop.py` (new) — imports `tools.seed`'s helpers (`_drop`, `_register`, `_bids`, `seed`,
  `ALLOWED_ENVS`, `ENTRY_FEE`, `FREE`); `tools/seed.py` unchanged.
- `Makefile` — `seed-drop` target (`MINUTES ?= 5`), `.PHONY`, help text.
- Tests: `tests/unit/test_seed_drop.py`, `tests/unit/test_dev_migrate.py`, `tests/unit/test_dev_stack.py` (two
  tests added), `tests/integration/test_b27b_dev_data.py` (slow).
- `README.md` Setup, `CLAUDE.md` "Commands" (B21a told first).
No contract change, no migration (head 0016), no golden change, no new dependency.

## Gates and review
`make check`, the new unit and integration tests, `make gate DRY=1` (the owner, 27 Nov 2026: no `make gate` /
`perf` / `verify` for now; `make gate` owed). No perf path. Review: **security-privacy** (both env guards, the
migrator URL only from settings, nothing personal printed) and **ledger-money** (the seed money moves).

## Risks
- The engine sweeps beside the tool: one transaction per call, so a drop it sees is whole.
- `tools/seed.py`'s private helpers become shared: B26b changes `_drop` later, and both tools get it.
- Doc conflicts: none found. (The smoke's `?status=SCHEDULED` wording is the contract's `upcoming`.)
