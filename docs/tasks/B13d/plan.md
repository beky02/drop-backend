# B13d plan — `make gate`: a new migration runs its own tables' tests, not every slow test

**Approved at the plan gate** (26 Nov 2026, the owner in this session, after "Let's discuss"). Every recommended answer:
- **D1** = worked out each run (from the SQL in `app/`; trigger links from the migrations).
- **D2** = the bid transaction's tables (plus the webhook's and the engine close's) run every perf test.
- **D3** = fold in the `slow` mark on `test_wallet_wait.py` and the meta test; the `pyproject.toml` rule stays out.
- **D4** = a follow-up B13e (the walk through the test helpers, `tests/_db.py` included).
- **D5** = through the helper functions (the route rule's walk).
- **CLAUDE.md wording** = approved as written in §3.

The sections below were written before the answers. Each states its recommended answer, which is now the decision.

## 1. What this gives, measured first (prototype on `main` `cdee4fc`, 117 slow files, 1,881 slow tests)
The rule below ran against the real tree (`load_tree()`, a scratch script, not committed). Slow tests selected:

| diff | tables read (+ trigger links) | owners by SQL | slow tests |
|---|---|---|---|
| a new table nothing names yet | the new table | none | **125** (the 4 migration test files) |
| `notifications` only | notifications | notifications | **258** |
| 0013 (B18a), no trigger links | feature_flags, free_tokens | flags, invariants | 586 |
| 0013 (B18a), with links (recommended) | + bids, ledger_entries, prize_claims, topup_orders | + bids, claims, public_log, registrations, reports, support, topups, wallet | **1,669** |
| 0009 (B09b) | topup_orders + ledger_entries, return_refunds | invariants, reports, topups, wallet | 1,361 |
| 0004 (B06) | bid_attempts, bids + free_tokens | bids, invariants, public_log, registrations, reports, support | 1,156 |
| 0012 (B11) | daily_roots, daily_root_drops, drops, support_cases, users + free_tokens, registrations | 7 modules | 1,734 |
| `users` only | users | reports, support, users | 1,597 |

At ~0.5 s a slow test (16 min for 1,881 quiet), that is 1 to 14 min against 16. **A migration on the core tables
(users, drops, bids, wallets, ledger_entries) stays at 60–90 % of the slow set.** Those tables are read by many
modules, and each module's existing rules (the graph, the routes) reach far: D4's helper walk is where most of the
minutes are.

**What B16 gets from B13d: almost nothing.** B16's own code selects 1,405 (`auth/`) to 1,464 (`users/`) slow tests
without any migration. Its new table also needs a line in `tests/_db.py`'s `DATA_TABLES`, and `tests/_db.py` alone
selects 1,875. B16's gate stays close to full until B13e (D4) narrows the helper walk, including `tests/_db.py`.

## 2. The rule (recommended answers)
For each changed path under `migrations/`:
- `migrations/env.py`, `alembic.ini` (new in `FULL`: today a changed `alembic.ini` selects nothing, a gap), and **an
  applied migration**: a `migrations/versions/*.py` that exists at the base (edited, deleted or renamed) → every slow
  test, as today. `changed_paths` gains `--no-renames` (today a renamed migration shows only its new name), and a new
  `added_paths` gives the paths added since the base (`--diff-filter=A`, plus untracked files). `select` takes
  `added=`; its default (none) treats every migration as applied, so nothing narrows by accident.
- Any other file under `migrations/` (`script.py.mako`, a README) → no slow test.
- **A new migration** (added since the base) → the tables it touches, read from its source (pure: `Tree.sources`
  gains `migrations/**/*.py`):
  - its SQL strings only (the docstrings and comments are prose): the name after `CREATE/ALTER/DROP TABLE`,
    `INSERT INTO`, `UPDATE`, `DELETE FROM`, `TRUNCATE`, `REFERENCES`, `FROM`, `JOIN`, `ON` (triggers, indexes,
    grants, revokes), `RENAME TO`, `public.`-qualified or not, and the table arguments of any `op.*` helper
    (`create_table`, `add_column`, `create_index`, `create_foreign_key`, …), kept only if a migration in the tree
    creates that table;
  - a computed name (`ON {t}`, 0001/0006/0012 build their grants and triggers over tuples): every string constant in
    the file that is a known table. When a name is computed and no constant is a known table, or **no table at all**
    can be read → every slow test, and the reason says so.
  - **trigger links** (the spec's risk, derived, not hand-kept): from every migration in the tree, the tables named
    in each `CREATE FUNCTION … $$ body $$`, and the tables each `CREATE TRIGGER … ON t … EXECUTE FUNCTION f` is on.
    A touched table named in `f`'s body adds the tables `f` guards (`feature_flags` → `bids`, `ledger_entries`,
    `prize_claims`, `topup_orders`); a migration that redefines or drops `f` adds them too. One level: a trigger's
    own writes aren't followed further.
- **The selection** for those tables, each reason naming the migration and the table
  ("migrations/versions/0014_x.py: touches users → app/modules/users: imports app.modules.users.service"):
  1. **the migration tests**: `tests/integration/test_db_roles.py` (every table's grants) and every slow test file
     that runs migrations itself (`alembic_config(` in its source: `test_migrations.py`, `test_b09g_migration.py`,
     `test_b18a_migration.py` today). The spec's `test_b09e_schema.py` is a contract test, not one of them;
  2. **the owners (D1)**: each `app/modules/<m>/` folder, or each file outside the modules (`app/shared/idempotency.py`,
     `app/shared/db.py`), whose SQL names a touched table: the slow tests the existing rules give a changed file of
     it (the import graph and the routes);
  3. **the tests that name a touched table in their SQL (D5)**: in their own source, or through a helper function
     they import or ask for as a fixture (the route rule's walk, with the table instead of the route).
- **Perf (D2)**: a new migration that touches a table of the bid transaction runs every perf test; any other
  migration none (a unit test holds both).

## 3. Decisions for the owner
- **D1, how a table's owners are found.** Recommended: **worked out each run** from the SQL in `app/` (module
  folders and files outside them), with a unit test on the real tree that fails on any table created in
  `migrations/versions/` that no code names (today: none; `deployment`, `idempotency_keys` are named in
  `app/shared/db.py`, `app/shared/idempotency.py`). Trigger links are derived from the migrations either way.
  The lead's view: a hand-kept table → paths map, readers included, with a unit test for created tables and derived
  links. I differ because a hand map goes stale silently when a module starts reading a table (no test can see a
  missing reader without working the readers out, and then the map is that list kept twice). B13b works out the
  graph and the routes each run the same way.
- **D2, perf on a migration (B13b MAJOR 5, the migration half).** Recommended: **B**, the bid transaction's tables:
  `drops`, `registrations`, `wallets`, `spend_counters`, `user_limits`, `ledger_entries`, `bids`, `bid_attempts`, `outbox`,
  `feature_flags` (its triggers read it), plus the webhook's (`webhook_messages`, `payment_events`, `topup_orders`)
  and the engine close's (`awards`). Such a migration runs every perf test (`make perf AB=main`, ~15–20 min, so in
  chain mode it waits for your yes like any run over 15 min). A: only the tables a perf-path module's SQL names
  (misses a new trigger on `ledger_entries` or `wallets`, which runs inside every bid: the lead's finding). C: leave
  it (MAJOR 5 stays open; a migration never requires perf, as today). The `uv.lock` half of MAJOR 5 stays open.
- **D3, the `slow` marks row (BACKLOG §4).** Recommended: **fold it**: `pytestmark = pytest.mark.slow` on
  `tests/integration/test_wallet_wait.py` (the one unmarked DB file left; `test_bid_round_trips.py` is marked
  already), and `tests/meta/test_slow_marks.py`: a collect-only run (a probe plugin, `tests/meta/_db_probe.py`)
  fails on any test outside `slow`/`perf`/`load`/`chaos` whose fixtures (pytest's own closure) reach `pg_url` or
  `redis_url` (the containers). ~5 s in the fast tests. Leave the finer `pyproject.toml` rule (§4) out.
- **D4, the near-full walk through the test helpers.** Recommended: **leave it to a follow-up B13e** with its own
  spec (B13d stays M; folding makes it L). B13e should take `tests/_db.py` too (above: B16's gate stays ~full
  without it). Whether B16's gate waits for B13e is your call to /pm.
- **D5 (the lead's), seeding helpers.** `tests/_db.py`, `tests/_bidders.py`, `tests/_drops.py` INSERT into `users`,
  `wallets`, `drops`, `registrations`, `ledger_entries` directly; a NOT NULL column without a default breaks every
  test that seeds through them. Recommended: **through the helper functions**, as §2 item 3 (users: 1,127 tests that
  way, feature_flags 1,295, bids 364, notifications 112; it widens little where the owners already reach far).
  Other options: the tests' own SQL only (the gap is caught at the next full `make verify`), or every importer of a
  seeding helper (close to every slow test).
- **CLAUDE.md "How to work", the fallback words** (draft, with D2 = B): "every slow test when the diff touches
  `tests/conftest.py`, `pyproject.toml`, `uv.lock`, `docker-compose*`, `migrations/env.py`, `alembic.ini` or a
  migration already on `main`; a new migration runs the migration tests and the slow tests of the code and the tests
  that name the tables it touches, with the tables their triggers guard (every slow test when none can be read), and
  every perf test when one is a table the bid transaction uses". The same rule goes into `tools/selection.py`'s
  docstring. The perf sentence of "Timing is measured…" gains "or a new migration on those tables".

## 4. Criteria → tests
| criterion | test(s) |
|---|---|
| 1 an added migration altering `users` selects the migration tests and users' slow tests, no other module's | `test_selection.py::test_new_migration_selects_its_tables_owners` (fake tree: `users` named by `app/modules/users/repo.py`, `wallets` by `wallet`), `::test_new_migration_selects_the_migration_tests` |
| 1 no readable table → every slow test, with the reason | `::test_new_migration_without_a_table_runs_every_slow_test`, `::test_computed_name_with_no_known_constant_runs_every_slow_test` |
| 1 a modified migration that exists at the base → every slow test | `::test_applied_migration_runs_every_slow_test` (changed, not in `added`; also a deleted one), `::test_select_defaults_to_applied` |
| 1 `migrations/env.py`, `alembic.ini` → every slow test; `tests/conftest.py`, `pyproject.toml`, `uv.lock`, `docker-compose*` unchanged | `::test_shared_ground_selects_every_slow_test` (amended: the list without `migrations/*`, plus `env.py`, `alembic.ini`), `::test_other_migrations_files_select_nothing` |
| (the reading) | `::test_migration_tables_reads_sql_not_prose`, `::test_migration_tables_computed_names`, `::test_migration_tables_op_helpers`, `::test_trigger_links`, `::test_redefined_function_adds_its_tables`, `::test_tables_named_in_test_sql_and_helpers` (D5) |
| (D1) every table a migration creates has an owner | `::test_every_created_table_is_named_by_code` (the real `migrations/` and `app/`) |
| (git) added vs applied | `test_selection.py::test_added_paths_and_renames` (a temp git repo: an added, a modified and a renamed migration) |
| 2 replayed: 0013 and one older migration | `make gate DRY=1 DIFF=da8da7b^..da8da7b` (0013 + its test) and `DIFF=730c711^..730c711` (0009 + `test_migrations.py`): reasons, count against 1,881, the migration tests in it (report) |
| 3 perf | `::test_migration_on_a_bid_table_runs_every_perf_test`, `::test_migration_on_other_tables_runs_no_perf` (D2 = B; with C: `::test_migration_never_runs_perf`) |
| 4 the docstring and CLAUDE.md | `tests/meta/test_b13_gate.py::test_claude_md_states_the_fallback_list` (new: CLAUDE.md names each `FULL` entry), review |
| (D3) | `tests/meta/test_slow_marks.py::test_every_db_test_is_marked_slow` |

## 5. Files
- `tools/selection.py`: `FULL` (+`migrations/env.py`, `alembic.ini`, −`migrations/*`), `MIGRATIONS`, `MIGRATION_TESTS`,
  `BID_TABLES` (D2), `migration_tables`, `known_tables`, `trigger_links`, `table_owners`, `table_reasons` (the route
  walk generalised to a name pattern: `route_reasons` keeps its behaviour), `_select_migration`, `added_paths`,
  `--no-renames`, `select(…, added=…)`, `describe` names each migration's tables and owners, the docstring.
- `tools/gate.py`: `scoped()` passes `added_paths`.
- `tests/unit/test_selection.py`: the cases above; the fake tree gains two migrations, a function, a trigger.
- D3: `tests/integration/test_wallet_wait.py` (`pytestmark`), `tests/meta/test_slow_marks.py`, `tests/meta/_db_probe.py`.
- `CLAUDE.md` "How to work" (agreed with B16 first: it edits rule 5); `docs/tasks/B13d/report.md`.
- No dependency, no contract, no migration, no golden.

## 6. Backlog rows taken (the lead's scope)
- §3 B13b MAJOR 5, the migration half (D2). §4 the `slow` marks row (D3). Left: §4 the finer `pyproject.toml` rule;
  §3 MAJOR 3, MINORs 6–9, Q3; D4 → B13e.

## 7. Gates and review
- `make gate`: the diff is `tools/`, `tests/unit`, `tests/meta`, `CLAUDE.md`, docs (+ `test_wallet_wait.py` with D3):
  `tests/meta` and the tests that import `tools.selection`, and the marked file itself. No perf path, no contract,
  no migration, no golden. Expected short (a few minutes). Told to B16 before it starts, and when it ends.
- `make perf`: not required (no perf path; the selection reads no clock). load/chaos: none.
- Review: **concurrency-clock** (it reviewed B13b's selection): a narrower selection can miss what a migration breaks
  elsewhere (triggers, helpers, D2's reach). Run before or after `make gate`, never alongside.

## 8. Risks
- **Under-selection is the cost of narrowing.** What a migration breaks outside its tables' readers (a function a
  CHECK calls, a view, a trigger two levels away) is caught only at the next full `make verify`, which runs at the
  owner's word. The reasons print every table and owner, so a reviewer sees what was left out.
- **Regex over SQL**: a name in an unusual position (a quoted identifier, a `WITH` alias that shadows a table) may be
  missed or over-read. Kept safe by intersecting with created tables, by falling back to every slow test when nothing
  is read, and by the computed-name rule.
- **Owners by SQL** include readers (`bids` is named by 6 modules), so the saving is small on core tables (§1).

## 9. Doc conflicts (not resolved here)
- CLAUDE.md:31–33 and the `tools/selection.py` docstring ("every slow test … `migrations/`") against the owner's
  "Yes, narrow it" (26 Nov 2026): the rule this task changes; the new words are the owner's at this gate.
- The spec's fallback list has `alembic.ini` "as today", but `FULL` lacks it: today it selects nothing. The plan adds
  it (a gap closed, not a narrowing).
- The spec names `test_b09e_schema.py` as a migration test; it is in `tests/contract/` and runs no migration.
