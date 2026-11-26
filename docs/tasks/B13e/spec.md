# B13e — `make gate`: a changed test helper selects the tests that use what changed, not every importer

**Status:** listed from B13d's plan gate (D4: "a follow-up B13e", the owner, 26 Nov 2026) and its concurrency-clock
review (m2, the part left). Not approved yet: approved at its plan gate.
**Depends on:** B13d
**Blocks:** nothing outright. It shortens the gate of every task that changes a test helper or `tools/dev_flags.py`,
or adds a table (a new `DATA_TABLES` line): B16c, B16a, B19, … Without it B16's gate stays close to full (its
`auth/` and `users/` code alone select ~1,405–1,464 of ~1,899 slow tests, B13d plan §1)
**Read first:** `tools/selection.py` (the docstring's "import graph" rule: a changed helper or `tools/` file counts
for every test that imports it, through other helpers too; `_helper_closure`, `graph_reasons`, `fixture_users`,
`helper_symbols`, `naming_reasons`, `_tables_named`, `table_reasons`), `tests/unit/test_selection.py`,
`docs/tasks/B13d/report.md` ("What the numbers say", Review m2, Follow-ups 1, 3 and 4), `docs/tasks/B13d/plan.md` §1,
`docs/tasks/B13b/report.md` (the route rule, criterion 3), `tests/_db.py`, `tests/_api.py`, `tests/_bidders.py`,
`tools/dev_flags.py`

## Goal
A diff that changes one function, fixture or constant of a test helper runs the slow tests that use that symbol
(directly, through another helper, or through a `conftest.py` fixture), not every test that imports the helper's
file. A change the walk can't place on a symbol keeps today's reach, and the reason says so.

Where the minutes are today (B13d report; import counts by `git grep` on `cdee4fc`, a rough count):
- `tests/_db.py` (359 lines) is imported by ~103 test files; a one-line `DATA_TABLES` change selects 1,875 of 1,881
  slow tests (B13d plan §1). `infra/postgres/` counts as it.
- `tools/dev_flags.py` (75 lines) is imported only inside `tests/_db.py`'s `set_test_flags` (a function-local
  import, line 228), yet reaches every importer of `tests/_db.py` (~110 files). Since B13d it is also the code
  that names `feature_flags`, so every migration on that table reaches them too.
- `tests/_api.py` (274 lines, ~72 importers) and `tests/_bidders.py` (262 lines, ~53 importers).

## Scope (`tools/selection.py`, its unit tests, the docstring)
- **A changed helper, by symbol:** the top-level names of a `tests/**/_*.py` or `tools/` file whose lines the diff
  changes (against the base, from the hunks), and the slow tests that use one of them: imported by name, reached
  through another helper's symbol, or asked for as a fixture a `conftest.py` imports. A module-level constant
  counts through the functions that read it. A change outside any symbol (imports, a top-level statement, a
  deleted file) → every importer, as today, with the reason.
- **Function-local imports** (`tools.dev_flags` inside `set_test_flags`): the symbol that imports it, not the file.
- **Helper symbols' computed names** (B13d report Follow-ups 3, review m2): a helper function that names a table
  only through a module-level constant of its file (`f"TRUNCATE {', '.join(DATA_TABLES)}"`) is read as naming
  those tables, as B13d does for a test file's own SQL.
- **`tests/_db.py`'s cleanup** (D2): `admin_truncate` runs before every DB test (`clean_db`), so a change to it
  reaches every DB test by the symbol rule. How a `DATA_TABLES` line is treated is the owner's call.
- **The rule's text:** the module docstring; CLAUDE.md "How to work" only if the fallback list changes (the
  owner's words, at the plan gate).

Not in this task unless the plan gate takes them: the finer `pyproject.toml` rule and the inline `conftest.py`
fixtures and one-level trigger links (BACKLOG §4, B13e); B13b's criterion 3 call, cut the route rule's helper
symbols or keep them, and perf's walk cut at `tests._api` → `app.entrypoints.api` (BACKLOG §3, the owner's).
This task doesn't change perf reach (`perf_reach`) or `BID_TABLES`.

## Criteria
1. `tests/unit/test_selection.py` (pure `select` on a small `Tree`): a change to one function of a helper selects
   the tests that use that function (by import, through another helper, through a conftest fixture), and no other
   importer of the file; a changed module-level constant selects the users of the functions that read it; a
   change outside any symbol, or a deleted helper → every importer, with the reason.
2. A function-local import: a changed `tools/dev_flags.py` selects the tests that use `set_test_flags` or the
   fixtures built on it, not every importer of `tests/_db.py` (a unit test, and the real tree in the replay).
3. A helper function naming a table through its file's module-level constant is read as naming it (a unit test).
4. `DATA_TABLES` per D2 (a unit test of the answer the owner gives).
5. Replayed with `make gate DRY=1 DIFF=…`: B18a's diff (1,881 of 1,883 slow tests before), a one-line
   `DATA_TABLES` change, and B16's diff if it is merged by then: the count against the full set and the reasons.
   Every slow test file B13d's selection gave and B13e's drops is named with why (B13b's floor: every slow test
   file the diff changes stays selected). Numbers in the report.
6. The docstring states the new rule.

## Gates
`make gate`: `tools/` selects `tests/meta` and the tests that import `tools.selection`; no perf path, no contract,
no migration, no golden. Review: **concurrency-clock** (it reviewed B13b's and B13d's selection): a narrower walk
can miss a test a helper change breaks.

## Risks
- A fixture's side effect reaches tests that never name it: `clean_db` truncates and reseeds before every DB test;
  an autouse fixture (in `tests/conftest.py`, already in `FULL`) or a folder's conftest can do the same.
- Module state one helper sets and another reads (a cache, a module global): the symbol walk must follow reads of
  module-level names, or the plan names the gap.
- A changed function's signature or return breaks its callers' callers in other helpers: the walk goes through
  helpers transitively, as `_helper_closure` does today.
- The hunk-to-symbol mapping: a decorator, a docstring or a blank line between symbols must land on one of them,
  or on "outside any symbol" (today's reach).

## Open decisions (the owner's, at the plan gate)
- **D1:** the unit of a helper change: the changed top-level symbols (from the diff's hunks), or the file (today)
  with only `tests/_db.py` and `tools/dev_flags.py` split by hand.
- **D2:** a change that only adds or removes names in `tests/_db.py`'s `DATA_TABLES`: every DB test (today; the
  `TRUNCATE` runs before each), or the migration tests plus the tests that name those tables (a misspelled name
  fails the `TRUNCATE` in any test that uses `clean_db`; a removed one leaves rows between tests).
- **D3:** fold B13b's criterion 3 call (cut the route rule's helper symbols, −22 files, −427 tests on B09l, or keep
  them: BACKLOG §3), or leave it with the owner.
