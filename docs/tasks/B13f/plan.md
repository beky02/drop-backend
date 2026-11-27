# B13f plan — `make gate`: a helper's tables through its file's constants, a `DATA_TABLES` line runs its tables' tests

Auto-approved (chain mode, /pm), with the owner's answers given up front: **D2 = B** and **D4 = B** (B13e's gate, 26 Nov
2026, "Yes, as recommended"). **D1 = A** (the owner, 27 Nov 2026, "File wide as you recommended"), asked at this gate
(§6) after the measurement; nothing D1 decides was built before the answer. Found after the plan, taken: the naming walk
read a `tools/test_*.py` module as a test file and skipped it (B16a's tool was going to be one; it renamed it).

## 0. Scope (the project lead, `scope B13f`)
READY TO PLAN: yes. **Size M** (~1.5 h + gate + one review round; the spec's S was B13e's estimate): 7 criteria, 3 files,
4 rule changes (file constants, `TRUNCATE`, the `DATA_TABLES`-only branch, D1), 2 replays. No split. No contract,
migration (head stays `0014_phone_login`), golden, perf path, dependency or clock read.

What the lead and this plan checked on the real tree (pure reads, no test run):
- `known_tables` gives 40 tables; `DATA_TABLES` holds 37, no repeats; the difference is exactly `deployment`,
  `feature_flags`, `notification_cursor`. The spec's regex count holds.
- Every `DROP TABLE` in a migration is in a `downgrade()` or a module-level `DOWNGRADE` tuple (0011, 0012): no upgrade
  drops a table today.
- Only two helper symbols have SQL whose table is computed: `tests/_db.py` `admin_truncate` (`TRUNCATE {DATA_TABLES}`,
  a module constant) and `tests/_claims.py` `counts` (`FROM {name}`, a loop over a parameter: not a module constant,
  stays unread). So criterion 1 meets one symbol on the real tree, and D4 = B takes it out: **criteria 1–2 should change
  no real-tree selection** (the replays check it).
- The `tools/` table owners are three, not one: `tools/dev_flags.py` (`deployment`, `feature_flags`), `tools/seed.py`
  (`awards`, `bids`, `deployment`, `drops`, `products`, `registrations`, `user_limits`, `users`), and
  `tools/selection.py` (`ledger_entries`, from the prose string at `tools/selection.py:128`, "its trigger on
  ledger_entries", read as `ON ledger_entries`).
- B16a (the parallel task) names no new migration or `DATA_TABLES` line in its spec; if it adds one, the meta test
  catches a missing line after the merge.

BACKLOG §4 "### B13f" rows:
| Row | Here |
|---|---|
| the finer `pyproject.toml` rule | **left** (the owner's call; it changes CLAUDE.md's fallback list) |
| trigger links one level | **left** (the migration rule's `trigger_links`, its own change) |
| B13d `07df797`'s two NITs | **left** (the lead: ~+20 min, nothing in the tree hits them) |
| method-level reach for `ApiRig` | **left** (its condition, a `tests/_api.py` change at near-full reach, isn't met) |
| the walk's named gaps | **left** (none misses a test today) |
| new: the prose at `tools/selection.py:128` | **folded** (one string reworded; a file this task edits; `tools/selection.py` stops owning `ledger_entries`) |

## 1. Criteria → tests
All in `tests/unit/test_selection.py` (pure `select` on a small tree, `B13F_TREE`, built on B13e's), unless named.

| Criterion | Test(s) |
|---|---|
| 1. a helper naming a table only through its file's module-level constant names it: a new migration on that table selects its users, not the helper's other users | `test_helper_names_a_table_through_its_files_constant`; `test_a_parameter_or_local_shadows_the_files_constant` (a parameter or a local binding of the same name is not the constant) |
| 2. D4 = B: a helper's `TRUNCATE` names no table; the cleanup's literal `DELETE`/`INSERT` of the three reseeded tables still count | `test_a_helpers_truncate_names_no_table` (a new migration on `wallets`: no `clean_db` user through `admin_truncate`); `test_the_cleanups_reseeded_tables_still_count` (a new migration on `feature_flags`: every `clean_db` user, "names table feature_flags through tests._db.clean_db"); `test_a_test_files_own_truncate_still_counts` |
| 3. D2 = B: a `DATA_TABLES`-only change (a name added; removed) selects the migration tests plus the tests naming those tables, with the reason; with another changed symbol of `tests/_db.py`, B13e's reach | `test_data_tables_only_change` (parametrized: added, removed, reordered); `test_data_tables_with_another_symbol_keeps_symbol_reach`; `test_data_tables_it_cant_read_keeps_symbol_reach` (a computed value at either end); `test_data_tables_other_readers_still_count` (a test that imports `DATA_TABLES` itself) |
| 4. the meta test passes on the real tree; its check fails on a missing table and on a name no migration creates | **`tests/meta/test_data_tables.py`** `test_data_tables_is_every_created_table_but_the_reseeded`, `test_the_cleanup_reseeds_exactly_the_reseeded_tables` (fast: no DB, not `slow`); unit `test_data_tables_check` (parametrized: missing, unknown, repeated, a reseeded one listed, none) |
| 5. D1's answer, pinned | A: `test_tools_table_owner_reaches_file_wide`; B: `test_tools_table_owner_reaches_through_its_symbols` (and a file that doesn't parse stays file-wide) |
| 6. replays, numbers in the report | §Replays of the report; the script as `docs/tasks/B13f/replay.py.txt` (B13e's pattern); `make gate DRY=1 DIFF=f42f3b7^1..f42f3b7` |
| 7. the docstring states the rules | `test_docstring_states_the_table_rules` |
| the folded row (`:128`) | `test_every_created_table_is_named_by_code` stays green; the replay names `ledger_entries`' reach before and after |

## 2. Design
**2.1 A helper's SQL with its file's bindings (criterion 1).** `table_reasons` reads each non-test-file symbol's text
(`naming_reasons`' `text`) with its file's module-level bindings: `module_bindings(source)` holds the names a top-level
assignment binds (inside a top-level `if`/`try`/`with`/`for` too, never inside a `def` or `class`), and a symbol's own
bindings and its functions' parameters shadow them (Python's scoping, conservatively). `naming_reasons`' `text` gets the
module as well as the text; the route rule ignores it. Test files keep reading their own source whole (they already
see every binding). `strings()` and `_values()` are unchanged: `_tables_named` takes `bindings=` and merges them under
the snippet's own.

**2.2 D4 = B, a helper's `TRUNCATE`.** In a helper symbol's text, a `TRUNCATE` names no table (the `_AT_TABLE` match
that starts with `TRUNCATE` is skipped). Why it's safe: a `TRUNCATE` can fail only on a table that is gone, and a
dropped or renamed table must change `DATA_TABLES` (the meta test) or every DB test fails, the migration tests too
(`test_db_roles.py` asks for `app_engine` → `clean_db` → `admin_truncate`). A test file's own `TRUNCATE` still counts
(the test depends on that table's triggers, as `test_db_roles.py::test_owner_cannot_truncate_append_only` does).
`table_owners` (app and `tools/` code) is unchanged: no app code truncates.

**2.3 D2 = B, a `DATA_TABLES`-only change.** In `_select_one`, for `tests/_db.py` with both versions, when
`changed_symbols` is exactly `{DATA_TABLES}` and its value reads at both ends (`data_table_names(source)`: the
module-level assignment's strings through `_values`; None when it can't be told): select `migration_tests(tree)`
("a migration test"), `table_reasons(added ∪ removed)` ("names table X"), and the readers of `DATA_TABLES` other than
the cleanup (the symbol walk from `DATA_TABLES` that never enters `admin_truncate`: `reached_symbols(…, cut=)`; none on
today's tree but a module-as-a-whole user, which any change reaches). A note says which names changed. Anything else
(another symbol, a value it can't read) keeps B13e's rule. The added safety net (other readers) is wider than the
spec's two parts on purpose: D2's argument covers the cleanup only.

**2.4 The meta test (D2 = B).** `tools/selection.py` gets `RESEEDED` (the three tables the cleanup deletes and
reseeds) and `data_tables_check(names, tree) -> list[str]` (a repeated name, a created table that isn't listed or
reseeded, a listed name no migration creates, a reseeded table listed). `tests/meta/test_data_tables.py` (fast)
imports `tests._db.DATA_TABLES` (what the `TRUNCATE` really runs), feeds the migrations' sources, asserts no problem;
a second test reads `admin_truncate`'s `DELETE FROM` names and asserts they are `RESEEDED`, so the constant can't drift
from the cleanup. Known limit (the lead's risk): `known_tables` never removes a table an upgrade drops (none today);
such a migration makes the check fail loudly, and its message says to teach it.

**2.5 D1 (after the answer).** A: as today (`graph_reasons` of the file: its importers, the helpers that import it,
the fixtures a conftest imports from it). B: a `tools/` owner (`is_carrier`) reaches through the symbols of that file
whose SQL names one of the tables, read with its file's bindings, a statement it can't tell counting as every table
(as `table_owners`), by `symbol_reasons` with the reason "names <tables>"; a file that doesn't parse stays file-wide.
`app/` owners outside the modules (`app/shared/db.py`, `idempotency.py`, `outbox.py`) stay on the import graph either
way: the symbol rule is B13e's for test helpers and `tools/` only.

**2.6 The folded row.** `NOT_TIMED["deployment"]`'s text says "its trigger guards ledger_entries" (no SQL keyword
before the name).

## 3. Files
- `tools/selection.py`: `module_bindings`, `_tables_named(…, bindings=, truncate=)`, `naming_reasons`' `text`
  signature, `reached_symbols`/`symbol_reasons` `cut=` (and `end=` for the D1 reason), `data_table_names`,
  `RESEEDED`, `data_tables_check`, the `DATA_TABLES` branch in `_select_one`, D1 in `_select_migration`, the `:128`
  string, the module docstring.
- `tests/unit/test_selection.py`: `B13F_TREE` and the tests of §1.
- `tests/meta/test_data_tables.py`: new, fast.
- `docs/tasks/B13f/{plan,report}.md`, `replay.py.txt`, `replays.txt`.
Not touched: `tests/_db.py`, `docs/tasks/README.md`, `BACKLOG.md` (B16a's session keeps them), the Makefile,
`contracts/`, `app/`, CLAUDE.md (the fallback list doesn't change).

## 4. Gates and review
`make gate` once on the final commit (~4 min, B13e: 219 s): `tools/` and `tests/meta/` select `tests/meta` and the
importers of `tools.selection`. No perf path, so no `make perf`. Every run beyond unit tests is cleared with B16a's
session first ("starting X now", its reply, "X ended"); nothing runs during its perf run. Review: **concurrency-clock**
(it reviewed B13b's, B13d's and B13e's selection), run before or after the gate, never alongside.

## 5. Risks and doc notes
- D2 = B leans on the meta test: it must stay fast and unmarked (it is: sources only, and `tests/_db.py` imports no
  container at import time).
- Reading a helper with its file's bindings can widen the table reach (a constant naming many tables); on today's tree
  only `admin_truncate` qualifies and D4 removes it. The replays measure it.
- The `DATA_TABLES` branch trusts that the cleanup is `DATA_TABLES`' only effect; the other-readers walk covers a new
  reader, the meta test a wrong line.
- **Doc conflicts:** none between documents. The spec's size (S) and the lead's (M) differ; M is taken.

## 6. Decisions for the owner
- **D2 = B, D4 = B:** decided (26 Nov 2026), not reopened.
- **D1, the `tools/` table owner.** Measured on today's tree (this branch, 131 slow files, 2,079 slow tests; the
  script `probe_d1.py` in the session's scratchpad: a new migration `ALTER TABLE <t> ADD …` on each table a `tools/`
  file names, selected as today and with every `tools/` owner taken out, B's floor):

  | table | today (A) | without the `tools/` owner | A adds |
  |---|---|---|---|
  | awards | 56 files, 999 | 56, 999 | none |
  | bids | 67, 1,202 | 67, 1,202 | none |
  | deployment | 128, 2,073 | 128, 2,073 | none |
  | drops | 79, 1,366 | 79, 1,366 | none |
  | feature_flags | 127, 2,068 | 127, 2,068 | none |
  | products | 116, 1,915 | 116, 1,915 | none |
  | registrations | 72, 1,298 | 72, 1,298 | none |
  | user_limits | 85, 1,342 | 85, 1,342 | none |
  | users | 122, 2,036 | 122, 2,036 | none |

  So B can't select less than A on today's tree for any table (B lies between the two columns): every test that
  imports `tools.dev_flags` or `tools.seed` already names those tables through the cleanup, a fixture or its own SQL.
  **A (recommended):** keep it file-wide, pinned by a unit test; no code, no new way to miss a test. **B:** through the
  symbols that name the table (§2.5), ~30 lines and a unit test, a saving only for a future `tools/` file naming a
  table no test names otherwise. Either way D1 covers every `tools/` owner (`dev_flags.py`, `seed.py`; `selection.py`
  owned `ledger_entries` only through the prose fixed in §2.6), and `app/shared/` owners stay on the import graph.
- **Folds:** the `:128` prose fix taken (one string); the `07df797` NITs left (the lead).
