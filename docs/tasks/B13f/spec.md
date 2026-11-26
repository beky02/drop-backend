# B13f — `make gate`: a helper's tables through its file's constants, and a `DATA_TABLES` line runs its tables' tests

**Status:** listed from B13e's plan gate (the split, B13e plan §0 and §7) and B13e's report (Follow-ups 1). Answers
given at B13e's gate (the owner, 26 Nov 2026, "Yes, as recommended"): D2 = B and D4 = B, written below as decided.
D1 open: approved at its plan gate.
**Depends on:** B13e (the symbol graph, `changed_symbols`, the naming walk on the same graph)
**Blocks:** nothing outright. It shortens the gate of every task that adds a table, each with a new `DATA_TABLES`
line (B13e alone: 1,848 of 1,987 slow tests for that line)
**Read first:** `tools/selection.py` (the docstring's table and symbol rules; `_tables_named`, `table_reasons`,
`naming_reasons`, `table_owners`, `migration_tests`, `known_tables`, `changed_symbols`, `SymbolGraph`),
`tests/unit/test_selection.py`, `docs/tasks/B13e/plan.md` (§0 the split, §6 D2 and D4, §7),
`docs/tasks/B13e/report.md` (Replays: the `DATA_TABLES` row and the table rule's growth; Follow-ups),
`docs/tasks/B13d/report.md` (Review m2, Follow-ups 3), `tests/_db.py` (`DATA_TABLES`, `admin_truncate`),
`tools/dev_flags.py`

## Goal
A change that only adds or removes `DATA_TABLES` names runs the migration tests and the slow tests that name those
tables, not every DB test. A helper symbol that names a table only through a module-level constant of its file is
read as naming it, except the cleanup's `TRUNCATE`, which names none. A fast meta test keeps `DATA_TABLES` equal to
the tables the migrations create, so the narrower rule can't hide a forgotten line.

Where the minutes are today (B13e report, Replays): a one-line `DATA_TABLES` change selects 118 of 126 slow test
files, 1,848 of 1,987 tests (`DATA_TABLES` → `admin_truncate` → `clean_db` → every DB fixture). The migration
rule's `tools/` owner (`tools/dev_flags.py` for `feature_flags`, B13d's `table_owners`) still reaches file-wide.

## Scope (`tools/selection.py`, its unit tests, a fast meta test, the docstring)
- **A helper symbol's computed table names** (B13d review m2; B13e spec criterion 3), with **D4 = B**: a helper
  symbol's SQL is read with its file's module-level bindings, so a table named only through a constant counts for
  that symbol. A `TRUNCATE` in a helper names no table: it can fail only on a table that is gone, and a dropped or
  renamed table must change `DATA_TABLES` (D2's rule; if it doesn't, every DB test fails, the migration tests too).
  The cleanup's literal `DELETE` / `INSERT` of `feature_flags`, `deployment`, `notification_cursor` stay counted, as
  B13d decided.
- **A `DATA_TABLES`-only change**, with **D2 = B**: a diff whose only changed symbol in `tests/_db.py` is
  `DATA_TABLES` selects the migration tests (`migration_tests`) plus the slow tests that name the added or removed
  tables (`table_reasons`), with the reason. Any other changed symbol in the file keeps B13e's rule.
- **The `DATA_TABLES` meta test** (D2 = B): a fast test (no DB, not `slow`) that `DATA_TABLES` is every table the
  migrations create minus the three the cleanup reseeds. Nothing checks it today; a regex count on `c707c4f` gives
  37 data tables + 3 reseeded = 40 created (assumed equal until the test reads it).
- **D1 (open): a `tools/` table owner** reaches the migration rule's tests file-wide (today) or through the symbols
  that name the table.
- **Replays:** a one-line `DATA_TABLES` change (B13e: 118 files, 1,848 tests) and B16's merged diff
  (`f42f3b7^1..f42f3b7`, B13e: 125 files, 1,985), by `make gate DRY=1 DIFF=…` or `select` on the real tree.
- **The rule's text:** the module docstring. CLAUDE.md "How to work" unchanged (the fallback list doesn't change).

Not in this task unless the plan gate takes them: BACKLOG §4's B13f rows (the finer `pyproject.toml` rule, the
owner's call; trigger links one level; B13d `07df797`'s two NITs; method-level reach for `ApiRig`; the walk's named
gaps). B13b's criterion 3 stays with the owner (B13e D3, BACKLOG §3). This task doesn't change `perf_reach`,
`BID_TABLES` or the fallback list.

## Criteria
1. `tests/unit/test_selection.py` (pure `select` on a small `Tree`): a helper function that names a table only
   through its file's module-level constant is read as naming it: a new migration on that table selects the tests
   that use that function, and not the helper's other users.
2. D4 = B: a helper's `TRUNCATE` through a constant names no table, so a new migration on a data table doesn't
   select every `clean_db` user through `admin_truncate`; the cleanup's literal `DELETE` / `INSERT` of the three
   reseeded tables still count (a unit test).
3. D2 = B: a `DATA_TABLES`-only change (a name added; a name removed) selects the migration tests plus the tests
   that name those tables, with the reason; the same change with another changed symbol of `tests/_db.py` keeps
   B13e's reach (unit tests).
4. The meta test passes on the real tree and its check fails on a missing table and on a name no migration
   creates (the check fed a small tree in a unit test).
5. D1's answer, pinned by a unit test.
6. Replays, numbers in the report: both changes above, the count against the full set, every slow test file B13e
   gave and B13f drops named with why, and B13b's floor (every changed slow test file stays selected).
7. The docstring states the rules.

## Gates
`make gate`: `tools/` selects `tests/meta` and the tests that import `tools.selection` (B13e: 8 of 1,987 slow tests,
219 s). No perf path, no contract, no migration, no golden, no new dependency, no new clock read (B13a). Review:
**concurrency-clock** (it reviewed B13b's, B13d's and B13e's selection): a narrower walk can miss a test a table
change breaks.

## Risks
- D2 = B leans on the meta test: a forgotten `DATA_TABLES` line leaves rows between tests that only the tests
  naming that table can see, and the narrower selection would no longer run every DB test to notice.
- Reading a helper symbol with its file's bindings can widen the table reach (a constant that names many tables);
  the replays measure it.
- If the meta test finds `DATA_TABLES` wrong today, fixing `tests/_db.py` makes this diff a DB-helper change and
  the gate's slow set grows (the regex count above says it matches; assumed).

## Open decisions (the owner's, at the plan gate)
- **Decided at B13e's gate (26 Nov 2026), not reopened:** D2 = B and D4 = B, as above.
- **D1:** the migration rule's `tools/` table owner (`tools/dev_flags.py`, `feature_flags`): A, file-wide, as
  today; or B, through the symbols that name the table (`set_flags`), on B13e's symbol graph. For scale (B13e
  Replays, one symbol `set_flags`): file reach 121 files, 1,962 tests; symbol reach 83, 1,445. The cleanup's literal
  `DELETE` / `INSERT` already makes every `clean_db` user name `feature_flags` (B13e: 120 files), so D1 may change
  little for that table; the plan measures it.
