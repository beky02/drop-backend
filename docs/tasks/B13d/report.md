# B13d report — `make gate`: a new migration runs its own tables' tests, not every slow test

Branch `task/B13d` from main `cdee4fc`. Plan approved by the owner at the plan gate (26 Nov 2026, in this session):
D1 worked out each run, D2 the bid transaction's tables, D3 folded, D4 → B13e, D5 through the helper functions,
CLAUDE.md's words as written.

## What changed
- **`tools/selection.py`**
  - `FULL` lost `migrations/*` and gained `migrations/env.py` and `alembic.ini` (a changed `alembic.ini` used to
    select nothing: a gap closed). Every slow test also for a `migrations/versions/*.py` that exists at the base
    (edited, deleted or renamed) and for any other Python under `migrations/` (what migrations can import).
    `script.py.mako` and other non-Python files there select none.
  - **A new migration** (`added_paths`: `--diff-filter=A` plus untracked; `changed_paths` and it have no rename
    detection, so a renamed migration is its old path, applied, plus its new one) runs:
    1. the migration tests: `tests/integration/test_db_roles.py`, and every slow file that runs migrations
       (`alembic_config`): `test_migrations.py`, `test_b09g_migration.py`, `test_b18a_migration.py` today;
    2. the slow tests of the code whose SQL names its tables (D1, worked out each run): each `app/modules/<m>/` as
       a changed file of `<m>` (graph and routes); each file outside the modules by its own rules (`app/shared/…`,
       `tools/dev_flags.py`, `tools/seed.py`), and for an `app/shared` file also the modules importing it, with
       their routes (review M6);
    3. the tables its DDL links to, from every migration: a touched table read in a function's body adds the
       tables whose DDL calls that function (a trigger's `ON t`, a CHECK in `CREATE TABLE t`), and so does
       creating, replacing, altering or dropping the function. One level;
    4. the tests that name a table in their SQL: their own (computed names resolved from the file; one it can't
       tell names every table) or a helper function's they import or get as a fixture (D5, the route rule's walk);
    5. every perf test when a table is in `BID_TABLES` (D2), or when the migration can't be read.
  - **Reading a migration** without running it: its strings minus docstrings (comments aren't in the AST), each
    computed part a hole that resolves through what its names are bound to in the file (module tuples, dicts,
    loops, comprehensions, `", ".join(…)`, `.items()`); `op.*` helpers' string arguments, a dotted foreign key
    (`"users.id"`) as its table. A name is kept only if a migration creates that table. **Unreadable** → every slow
    test and every perf test, with the reason: a name it can't tell (table or function), an `op.*` helper naming
    no known table, a statement past any one table (`ALTER ROLE`, `CREATE TYPE`/`EXTENSION`, schema or
    `ALL TABLES` grants, dynamic SQL `EXECUTE format(…)`), a changed function no table's DDL calls, no table at all.
  - **An applied migration** (edited or deleted) also decides perf by the same reading (review M2).
  - `BID_TABLES` (D2): `drops`, `products`, `registrations`, `wallets`, `spend_counters`, `user_limits`,
    `ledger_entries`, `bids`, `bid_attempts`, `users`, `idempotency_keys`, `idempotency_claims`, `outbox`,
    `feature_flags`, `awards`, `audit_log`, `auth_sessions`, `webhook_messages`, `payment_events`, `topup_orders`,
    `finance_cases`, `settlement_items`. `NOT_TIMED` names the 3 other tables the perf paths' code names, each with
    why (`admin_idempotency_keys`, `deployment`, `refresh_tokens`); a unit test holds the perf paths' whole import
    closure to the two lists.
  - `describe` prints each new migration's tables, links, code, and "N of M tests".
- **`tools/gate.py`**: passes `added_paths`.
- **D3**: `pytestmark = pytest.mark.slow` on `tests/integration/test_wallet_wait.py` (10 tests) and
  `tests/integration/test_b15_clock_step.py` (7: the meta test found it; BACKLOG named only the first).
  `tests/meta/test_slow_marks.py` with the probe plugin `tests/meta/_db_probe.py`: a collect-only run fails on any
  fast test whose fixture closure (pytest's own) reaches `pg_url` or `redis_url`; a second test proves the probe
  sees a DB test. ~8 s in the fast tests.
- **CLAUDE.md** "How to work": the owner's words in the `make gate` bullet, and "or adds a migration on a table the
  bid transaction uses" in the perf bullet. Commands untouched. Rule 5 is B16's (agreed by message; no overlap).
- `tests/meta/test_b13_gate.py`: CLAUDE.md names every `FULL` entry and the migration rule; a slow real-tree test
  that 0013, as if new, reaches its own test and the migration tests (the `load_tree` now shared by a fixture).

## Criteria ↔ evidence
| criterion | evidence |
|---|---|
| 1 a new migration altering `users` → the migration tests, users' slow tests, no other module's | `test_selection.py::test_new_migration_selects_its_tables_code_and_tests` (exact set: the 2 migration tests, `test_users`, and the two tests naming `users` in their SQL, D5), `::test_new_migration_selects_the_migration_tests` |
| 1 no readable table → every slow test, with the reason | `::test_new_migration_it_cant_read_runs_every_slow_and_perf_test` (10 cases: no table, `CREATE EXTENSION`, computed names it can't tell, an `op.*` helper on no known table, `ALTER ROLE`, `ALL TABLES` grants, dynamic SQL, a function no DDL calls, a computed function name) |
| 1 a modified migration at the base → every slow test | `::test_applied_migration_runs_every_slow_test`, `::test_added_paths_and_renames` (a temp git repo: edited, renamed, new, untracked; `--diff` too) |
| 1 `env.py`, `alembic.ini` → every slow test; the rest of `FULL` unchanged | `::test_shared_ground_selects_every_slow_test`, `::test_other_migrations_files_select_nothing`, `::test_other_python_under_migrations_runs_every_slow_test` |
| 2 replays | below |
| 3 perf | `::test_migration_on_other_tables_runs_no_perf` (none on `notes`), `::test_a_trigger_link_selects_the_guarded_tables_code_and_perf`, `::test_applied_migration_decides_perf_by_its_tables`, `::test_bid_tables_hold_what_the_perf_paths_name` (real tree, grimp), `tests/meta/test_b13_gate.py::test_a_new_migration_reaches_its_own_tests` (slow, real tree) |
| 4 the rule's text | the docstring; CLAUDE.md; `tests/meta/test_b13_gate.py::test_claude_md_states_the_fallback_list` |
| D1 | `::test_code_owners_by_sql`, `::test_every_created_table_is_named_by_code` (real tree: all 37 tables named by code) |
| reading | `::test_migration_tables_reads_sql_not_prose`, `::…_merge_using_and_aliased_lists`, `::…_computed_names`, `::…_op_helpers`, `::test_op_helper_foreign_keys`, `::test_known_tables_include_created_and_renamed`, `::test_trigger_links`, `::test_redefined_function_adds_its_tables`, `::test_a_function_named_by_a_computed_name`, `::test_a_check_function_selects_its_table`, `::test_a_table_only_shared_code_names_selects_the_modules_using_it`, `::test_tests_name_tables_through_computed_names`, `::test_every_applied_migration_reads` (real: 0002–0013 read with nothing unread; 0001's schema/database grants unread, as they should be) |
| D3 | `tests/meta/test_slow_marks.py` (2 tests) |

### Criterion 2: replays (`make gate DRY=1 DIFF=…`, on today's tree: 119 slow files, 1,899 slow tests)
| diff | tables (+ links) | slow tests | perf | migration tests in it |
|---|---|---|---|---|
| 0013, B18a `da8da7b^..da8da7b` | feature_flags, free_tokens (+ bids, ledger_entries, prize_claims, topup_orders) | 114 files, **1,886** | 18 (bid tables) | all 4 (125 tests), `test_b18a_migration.py` too |
| 0009, B09b `730c711^..730c711` | topup_orders (+ ledger_entries, return_refunds) | 80 files, **1,409** | 18 | all 4 |
| 0004, B06 `2674d8e^..2674d8e` | bid_attempts, bids (+ free_tokens) | 64 files, **1,182** | 18 | all 4 |
| 0012, B11 `c17bbbc^..c17bbbc` | daily_roots, daily_root_drops, drops, support_cases, users (+ …) | 118 files, **1,897** | 18 | all 4 |

Before B13d each of these ran every slow test and no perf. Each selection takes ~18–27 s to compute.

**What the numbers say.** The saving is large only where a table's code is a small module: a new table nothing names
yet runs the 4 migration test files (125 tests), `notifications` 258 (plan §1). On the core tables it is 0–38 %:
those tables are named by many modules, and two test-side reaches are near-full by nature: `tools/dev_flags.py`
(`feature_flags`) is imported by ~110 test files, and `tests/_db.py`'s cleanup fixture deletes and reseeds
`feature_flags`, `deployment` and `notification_cursor` before every DB test (D5 counts that, correctly: a NOT NULL
column there breaks every test). That walk is B13e's (D4). With D2 as decided, every one of these migrations also
requires every perf test (~15–20 min), and so will B16's (`users`).

## Gate
**Final: `make gate` on `07df797` (the final code commit), 26 Nov 2026 16:14, all passed, 240 s**: the same 24 slow
tests, 2,855 fast tests passed (1 skipped, 17 xfailed), app/core at 100 %, perf skipped (no perf path). It ran on
**battery** (the laptop was unplugged by then); nothing else ran (B16 held), and nothing failed, so no re-run on AC.

The run before the re-read's fixes: `make gate` on `a4a0feb`, AC power, 15:51, **all passed, 260 s**. B16's slow run
overlapped its first ~2 min (15:52:58, stopped on /pm's word); nothing failed, so nothing was re-run alone.

The selection it printed: 12 changed paths; slow tests 4 of 119 files, 24 of 1,899 tests:
`tests/integration/test_b15_clock_step.py` [7] and `tests/integration/test_wallet_wait.py` [10] (changed: D3's
mark), `tests/meta/test_b13_gate.py` [2] and `tests/meta/test_gates_catch_violations.py` [5] (`tools/` → `tests/meta`);
perf: no perf path changed; select no slow test: CLAUDE.md, the docs, `tests/unit/test_selection.py` (a fast test).

| step | result | s |
|---|---|---|
| ruff, format, mypy, import-linter, contract drift, golden, bandit | ok | 3.5 |
| pip-audit | ok | 34.0 |
| fast tests | ok: 2,853 passed, 1 skipped, 17 xfailed; app/core at 100 % | 159.3 |
| slow tests | ok: 24 passed | 62.9 |
| perf | skipped: no perf path changed | 0 |

## Review (concurrency-clock)
First read on `1e37988` plus the then-uncommitted `tools/` owners (`b1c2904`): no BLOCKER, seven MAJOR, three
MINOR, all fixed in `a4a0feb`. **Re-read of `a4a0feb`: all ten closed, no new BLOCKER or MAJOR**; it re-ran each
scenario (e.g. a trigger on `audit_log`: 18 perf tests, was 0; `idempotency_keys` NOT NULL: all 21 keyed-write test
files, was 0 of them) and ran B16's real `0014_phone_login.py` through `select` (reads cleanly: 1,854 of 1,899 slow
tests, every perf test: `users`, `auth_sessions`). Two new MINORs, fixed in `07df797`: **n1** a role or type
statement inside a one-line `DO` block was dropped (now read after `BEGIN`/`THEN`/`ELSE`/`LOOP`/a dollar quote);
**n2** an upper-case `FROM {t}` fragment with a computed table named no owner (now SQL; prose stays lower case).
| finding | outcome |
|---|---|
| M1 `BID_TABLES` missed tables inside the timed paths (`audit_log` in every close, `users` in every bid, `auth_sessions` in the gateway's sweep); no test tied it to the code | **fixed**: + `users`, `audit_log`, `auth_sessions`, `products` (the close's drop lock holds it FOR SHARE), `finance_cases`, `settlement_items` (the webhook's `cases`/`settle`); `NOT_TIMED` with reasons; `test_bid_tables_hold_what_the_perf_paths_name` |
| M2 an unreadable migration ran no perf test; an edited applied one neither | **fixed**: unreadable → every perf test; an applied one decides perf by its tables (a deleted one: every perf test) |
| M3 an `op.*` foreign key (`"users.id"`) wasn't read | **fixed** |
| M4 a computed function name wasn't resolved (`IF EXISTS {name}` read as `if`) | **fixed**: names resolve like tables; unresolved → unread |
| M5 a statement past any one table was dropped once a table was read; a CHECK's function linked nothing | **fixed**: unread (roles, types, extensions, schema/ALL grants, dynamic SQL); a function links to the tables whose DDL calls it; a changed function no DDL calls → unread |
| M6 a table only `app/shared` names reached only that file's importers, not the keyed-write HTTP tests | **fixed**: the importing modules count, with their routes |
| M7 `tools/timing_scan.py`'s prose f-strings made it "name every table", so the D1 test couldn't fail | **fixed**: unread counts as every table only in a SQL statement; the D1 test ignores an owner naming every table |
| m1 `MERGE INTO`, `USING`, aliased lists | **fixed** |
| m2 the test side didn't resolve computed names | **fixed for a test file's own SQL**; a helper symbol's module-level constants are not resolved (follow-up 3) |
| m3 other Python under `migrations/` selected nothing | **fixed**: every slow test |

## Deviations from the plan
- **`BID_TABLES` is wider than the plan's list** (review M1): + `users`, `products`, `audit_log`, `auth_sessions`,
  `finance_cases`, `settlement_items`, `idempotency_keys`, `idempotency_claims` (the join stores its answer
  there). It applies D2's "the bid transaction's tables (plus the webhook's and the engine close's)" as the code
  shows them, held by a test. Consequence: B16's migration on `users` requires `make perf AB=main`.
- **D2 also covers an edited applied migration and an unreadable one** (review M2); the plan said "any other
  migration none".
- **`tools/` code counts as a table's code** (`dev_flags.py`, `seed.py`), and an `app/shared` file's importing
  modules too (review M6). Both widen the selection.
- **D3 marked two files**, not one: the meta test found `test_b15_clock_step.py` (7 tests). Both now run only when
  selected (they did run in every gate's fast tests).
- Replays run on today's tree, not the tree at each commit (B13b's `DIFF=` does the same).

## Follow-ups
1. **B13e (D4):** the walk through the test helpers. `tools/dev_flags.py` (~110 test files), `tests/_db.py` (a new
   table's `DATA_TABLES` line selects 1,875 of 1,881; its cleanup reseed reaches every DB test), `tests/_api.py`,
   `tests/_bidders.py`. Without it B16's gate stays near full (its `auth/`, `users/` code alone: ~1,405–1,464).
2. **D2's cost, the owner's to revisit after B16:** with the widened list nearly every migration on a core table
   runs every perf test (~15–20 min, at the owner's yes in chain mode).
3. **Helper symbols' computed names** (review m2, the rest): a helper that names a table only through a
   module-level constant of its file isn't seen; for B13e.
4. **Inherited from B13b:** a fixture defined inline in a `conftest.py` (not imported from a helper) isn't walked
   for routes or tables; trigger links are one level.

## Gates that didn't run
- `make verify`: at the owner's word only.
- `make perf`: not required (the diff has no perf path; the selection reads no clock). load/chaos: none.
