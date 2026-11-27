# B13f report — `make gate`: a helper's tables through its file's constants, a `DATA_TABLES` line runs its tables' tests

Branch `task/B13f` (from `main` `d96a5ed`), in its own worktree alongside B16a (parallel mode, /pm). Plan auto-approved
(chain mode) with the owner's answers: D2 = B and D4 = B (B13e's gate, 26 Nov 2026), **D1 = A** (27 Nov 2026, "File
wide as you recommended", asked at this plan gate after measuring it).

## What changed (`tools/selection.py`)
- **A helper's SQL with its file's constants** (criterion 1): every Python file under `tests/` and `tools/` now
  carries `constants` (`_constants`: what its top-level assignments bind, inside a top-level `if`/`try`/`with`/`for`
  too, never inside a `def` or `class`, each read with the file's other top-level names; a name it can't tell is left
  out). The table rule's naming walk reads a helper symbol's SQL with them (`_with_constants`); a name the symbol
  binds itself, loops over or takes as a parameter is its own.
- **D4 = B:** in a helper symbol's text a `TRUNCATE` names no table (`_names_at(…, skip=)`). A test file's own
  `TRUNCATE` still counts; `table_owners` (app and `tools/` code) is unchanged.
- **D2 = B, a `DATA_TABLES`-only change** (`_data_tables_only`): when the only changed symbol of `tests/_db.py` is
  `DATA_TABLES` and both versions read (`data_table_names`), the selection is the migration tests, the slow tests that
  name a table it adds or removes, and the readers of `DATA_TABLES` other than the cleanup (`reached_symbols(…, cut=)`
  never enters `admin_truncate`); a note says so. Anything else in the file keeps B13e's rule.
- **The meta test** (D2 = B): `RESEEDED` and `data_tables_check` in `tools/selection.py`;
  `tests/meta/test_data_tables.py` (fast, no DB) holds `tests._db.DATA_TABLES` to every table the migrations create
  but `RESEEDED`, `RESEEDED` to what `admin_truncate` deletes, and the selection's reading of `DATA_TABLES` to the
  value the `TRUNCATE` runs.
- **D1 = A:** a `tools/` table owner still reaches file-wide (no code change; a unit test and the docstring).
- **Found on the way, taken:** the naming walk (route and table rules) skipped every module named `test_*`, so a
  `tools/test_*.py` tool went unread (B16a's new tool was going to be `tools/test_credit.py`; B16a renamed it to
  `tools/demo_credit.py` after my note, the fix stays). And the prose `NOT_TIMED["deployment"]` ("its trigger on
  ledger_entries") read as `ON ledger_entries`, making `tools/selection.py` an owner of `ledger_entries` (the lead's
  find, folded).
- The module docstring states each rule (criterion 7).

## Criteria ↔ evidence
Unit tests in `tests/unit/test_selection.py` on their own small tree (`B13F_TREE`: B13e's, plus a migration creating
six tables, a cleanup that also deletes `feature_flags`, a helper `tests/_counts.py` naming `notes` through its file's
constant and through names that only look like it, and tests that name tables); B13b's, B13d's and B13e's 111 tests
unchanged and passing.

| Criterion | Evidence |
|---|---|
| 1. a helper naming a table only through its file's constant names it; its users selected, not the file's other users | `test_helper_names_a_table_through_its_files_constant` (a new migration on `notes` selects `test_notes.py`, "names table notes through tests._counts.count_notes", not `test_one.py`); `test_a_parameter_or_local_shadows_the_files_constant` (`count_given(conn, NOTES)` and a local `NOTES = conn.table` aren't the constant); `test_module_constants_read_the_files_top_level_names` (top-level, inside `if`/`try`/`except`/`for`, `+=`; nothing inside a `def`; an unreadable value left out) |
| 2. D4 = B: a helper's `TRUNCATE` names no table; the cleanup's literal reseeds count | `test_a_helpers_truncate_names_no_table` (`admin_truncate`'s `TRUNCATE {DATA_TABLES}` reads as `users`, `wallets` with the constant and as none without `TRUNCATE`; a new migration on `wallets` selects the migration test and `test_wallets.py` only, no `clean_db` user); `test_the_cleanups_reseeded_tables_still_count` (a new migration on `feature_flags`: every `clean_db` user, "names table feature_flags through tests._db.app_engine"); a test file's own `TRUNCATE notes` still selects it (criterion 1's test) |
| 3. D2 = B: `DATA_TABLES`-only (added; removed) → the migration tests + the tests naming those tables, with the reason; another changed symbol keeps B13e's reach | `test_data_tables_only_change` (parametrized: `+wallets`, `-notes`, `its order`: the migration test "DATA_TABLES only (+wallets): a migration test" and the namers, no other `clean_db` user, and the note); `test_data_tables_with_another_symbol_keeps_symbol_reach` (with `insert_user` changed too: every `clean_db` user, through `admin_truncate → DATA_TABLES (changed)`); `test_data_tables_it_cant_read_keeps_symbol_reach` (a computed value at the base); `test_data_tables_other_readers_still_count` (a test importing `DATA_TABLES` itself) |
| 4. the meta test passes on the real tree; its check fails on a missing table and on a name no migration creates | `tests/meta/test_data_tables.py`: `test_data_tables_is_every_created_table_but_the_reseeded`, `test_the_cleanup_reseeds_exactly_the_reseeded_tables`, `test_the_selection_reads_data_tables_as_the_cleanup_runs_it` (fast, ~2 s with pytest's start; no DB, no mark); unit `test_data_tables_check` (parametrized: none wrong, an upper-case name, missing, unknown, repeated, a reseeded one listed) |
| 5. D1's answer, pinned | `test_tools_table_owner_reaches_file_wide` (D1 = A: a `tools/` file naming `notes` selects its importer that imports only `FLAG_KEYS`, "notes → tools/dev_flags.py: imports tools.dev_flags") |
| 6. replays | §Replays; the script `docs/tasks/B13f/replay.py.txt`, its output `replays.txt` |
| 7. the docstring | the migration bullet's B13f and D1 = A sentences and the bullet "A `DATA_TABLES`-only change"; `test_docstring_states_the_table_rules` |
| found on the way: `tools/test_*.py` | `test_a_tool_named_like_a_test_is_read_as_code` |
| the folded `:128` prose | §Replays (a new migration on `ledger_entries`); `test_every_created_table_is_named_by_code` still green |

## Replays (criterion 6)
(filled in below)

## Review
**concurrency-clock** on `4cb5e16` (the panel the lead named; read-only, fast unit tests and small probes on tiny
trees with `main`'s `tools/selection.py` for comparison): **0 BLOCKER, 0 MAJOR, 1 MINOR, 4 NITs**; fixed in `d1571d1`.

| Finding | Outcome |
|---|---|
| m1 the `TRUNCATE` skip took every helper, but D4's argument holds only for the cleanup (`CASCADE`, `session_replication_role = replica`, run before every DB test): a plain helper's `TRUNCATE outbox` breaks on a new `REFERENCES outbox` or a truncate guard trigger, and `main` selected its user where B13f didn't (probe-confirmed; no such helper in the tree today) | **fixed**: only `tests._db.admin_truncate`'s `TRUNCATE` names no table (the naming walk's `text` gets the symbol); `test_another_helpers_truncate_still_names_its_tables`. D4 stands as decided: the cleanup was the only helper it was about |
| n1 the constants' scoping is looser than Python's (a class attribute, a comprehension name shadow; `with … as`, `except … as`, `:=`, a function-level import don't), never narrower than `main` | **docstring** says so (`_with_constants`); no behaviour change |
| n2 a rename trips the meta test (`known_tables` keeps the old name) | **hint** names renames as well as drops; it fails loudly, never misses |
| n3 the D2 note leaves out the other readers | **fixed** |
| n4 tests claimed more than they checked: the unreadable value only at the base; the `TRUNCATE` skip only in one spelling; shadowing without `global`/class/comprehension cases | **fixed** for the first two (both ends; `TABLE`, `ONLY`, lower case, a DO block, a statement after it: `test_the_truncate_skip_keeps_the_statements_other_names`); the third is n1's looseness, stated, not pinned |

What the reviewer checked and found sound: reading constants only adds tables to a helper (unread is dropped, as
before), so it never names fewer than `main`; the `TRUNCATE` skip is exact; D2 is safe because the meta test checks
both directions and the source reading equals the runtime value, a typo or extra name fails `admin_truncate` in
`test_db_roles.py` (always selected), and the cut stops only `admin_truncate`; the route rule is unchanged (both new
defaults are the identity, as `main`'s `own or text`); after the `:128` reword `table_owners` gives only
`tools/dev_flags.py` and `tools/seed.py`. No nondeterminism.

## Gate
(filled in below)

## Deviations from the plan

## Follow-ups

## Board changes for the merge

## Gates that didn't run
