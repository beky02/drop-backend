# B13e plan — `make gate`: a changed test helper selects the tests that use what changed

**Status: approved by the owner, 26 Nov 2026: "Yes, as recommended"** (§6): D1 = A (computed symbols), D2 = B
(B13f), D3 left with the owner (separate), D4 = B (B13f), BACKLOG §4 B13e row 1 (`pyproject.toml`) left, row 2's
conftest half folded in (its trigger half left), CLAUDE.md unchanged. The split (§0) stands. Chain mode (/pm), main
checkout, branch `task/B13e` from `823d7aa`; `main` (B16, `f42f3b7`, and its board commit `bfcbfe7`) merged in before
the code.

## 0. Split (the project lead's scope: L, ~3–3.5 h + gate + one review round)
/pm's pick said: if the plan finds it L, split it. The lead and this plan both find it L, so:
- **B13e (this task, M ~2 h):** the reach side: criteria 1, 2 and 6, criterion 5's replays of those rules, and the
  conftest half of BACKLOG §4 B13e row 2 (if the owner folds it in).
- **B13f (new, S ~45 min–1 h; spec written at B13e's close from §7):** the table side: criteria 3 and 4 (a helper
  symbol's table names read through its file's constants; `DATA_TABLES` per D2), D4, the `DATA_TABLES` replay.

If the owner picks D2 = A (every DB test), criterion 4 needs no code: it falls out of B13e's walk (`DATA_TABLES` →
`admin_truncate` → `clean_db` → every DB fixture), and B13e pins it with one unit test.

## 1. Criteria → tests (B13e)

All in `tests/unit/test_selection.py` (pure `select` on the small `Tree`) unless named otherwise.

| Criterion | Test(s) |
|---|---|
| 1. One function of a helper selects the tests that use it (by import, through another helper, through a conftest fixture), no other importer | `test_helper_function_selects_its_users_only`, `test_helper_symbol_through_another_helper`, `test_helper_symbol_through_a_conftest_fixture` |
| 1. A changed module-level constant selects the users of the functions that read it | `test_helper_constant_selects_the_users_of_its_readers` |
| 1. A change outside any symbol, a deleted or an added helper → every importer, with the reason | `test_helper_change_outside_any_symbol_reaches_every_importer`, `test_deleted_or_new_helper_reaches_every_importer` |
| 1. (D1's edges, lead risks 1–6) | `test_decorator_change_counts`, `test_comment_or_docstring_only_change_selects_nothing`, `test_import_line_selects_the_readers_of_its_names`, `test_usefixtures_and_autouse_count`, `test_fixture_parameters_link_fixtures`, `test_module_state_writer_reaches_its_readers`, `test_module_style_import_by_attribute_or_whole_module`, `test_tools_reach_through_tools`, `test_star_import_uses_every_symbol`, `test_without_an_edit_a_helper_keeps_file_reach` |
| 2. A function-local import: `tools/dev_flags.py` → the users of `set_test_flags` and the fixtures on it, not every importer of `tests/_db.py` | `test_function_local_import_selects_the_function_users` (unit); `tests/meta/test_b13_gate.py::test_a_helper_symbol_reaches_its_users_on_the_real_tree` (slow, real tree: `set_flags`, one `_bidders` function, one `_api` function) |
| 5. Replays, the count against the full set, every file B13d gave and B13e drops named with why | report §Replays: `make gate DRY=1 DIFF=afb6d7c^1..afb6d7c` (B18a), B16's merged diff, and one-symbol changes through `select` on the real tree (a scratch script, its output in the report); B13b's floor checked (every changed slow test file stays selected) |
| 6. The docstring states the rule | `test_docstring_states_the_symbol_rule` (as B13d's docstring test) |
| §4 row 2, conftest half (if folded) | `test_inline_conftest_fixture_reaches_its_tests` (the change walk), `test_route_rule_through_an_inline_conftest_fixture` (the naming walk) |

Criteria 3 and 4 → B13f (§7), except D2 = A's pin `test_data_tables_line_reaches_every_db_test` here.

## 2. Design (as D1 = A, the recommendation)

**Which files.** A *carrier* is a test helper (`tests/**/_*.py`) or a `tools/` module. Its change is read by symbol;
everything else keeps its rule (`tests/conftest.py` and the fallback list: every slow test; a folder's conftest: its
folder; app code: the graph and the routes; a changed slow test file: itself).

**What changed (pure, from both versions).** `select` takes `edits`: changed path → its source at the base and at
the head (`git show <fork>:<path>` and the working tree; with `DIFF=A..B`, both from git). Each version's top-level
statements become bindings: a `def`/`class` (decorators included), an assignment's names, and each name an import
binds. A binding changed when its AST (no docstrings, no positions) differs, or it exists on one side only. So:
- comments, blank lines, docstrings and moved code change nothing: the helper selects no slow test, and the
  selection says why ("no code change");
- an import line counts for the names it binds: the users of the symbols that read them;
- any other top-level statement (an `if`, a call, `if __name__ == "__main__":`), a new or deleted file, or a file
  that doesn't parse → every importer, as today (`graph_reasons`), plus what the walk below finds for the whole
  file, with the reason.
- A changed symbol that writes module state (`global`, `X[...] =`, `X.attr =`, `X.method(…)` on a module-level
  variable: `pg_url` fills `_PG_CONTAINER`, which `postgres_log` reads) counts that variable as changed too.

This compares symbols instead of reading hunks (the spec says "from the hunks"): the AST already places a decorator,
a docstring or a blank line, and line shifts don't matter. A deviation, stated in the report.

**Who uses it: one symbol graph** of every carrier and every `conftest.py` (its imports and its inline fixtures),
from the head's sources. A symbol reads:
- the module-level names its code names (own file);
- what an import binds: `from tests._db import clean_db` → `tests._db.clean_db`, at module level or inside the
  function (`set_test_flags`'s `from tools.dev_flags import set_flags`: criterion 2);
- a module imported as a name (`from tests import _bidders`, `import tools.sms_sink as sink`): the attribute it
  reads (`_bidders.post_bid`), or the whole module when the name is used bare;
- a fixture's parameters: the fixtures of that name (pytest links them by name: `app_engine(clean_db)`), wherever
  defined or imported (wider than pytest's scope, never narrower).

The walk goes backwards to a fixed point: a symbol is reached when it changed or reads one that is. A slow test file
counts when it imports a reached symbol (anywhere in the file, `*` = all), or asks for one as a fixture: a parameter
of any function in it, a `usefixtures("…")` string (24 sites today, lead risk 1), or an autouse fixture of a
conftest above it; a fixture name resolves to the conftests above the file and to every fixture of that name. The
reason prints the chain: `tests/_db.py: asks for fixture app_engine (tests/conftest.py) → tests._db.app_engine →
tests._db.clean_db → tests._db.admin_truncate (changed)`.

**The naming walk** (the route rule, the table rule) moves to the same graph: a test names a route or table in its
own source or through any symbol it reaches forwards. That is the folded conftest half (inline fixtures:
`tests/ingress/conftest.py`'s `edge`, `fresh`), and it also adds fixture-parameter, `tools/`, function-local and
module-style links. It can only widen the route and table reach; the replays show by how much.

**Unchanged:** perf (`perf_reach`, `perf_reasons`, the perf note), `BID_TABLES`, the migration rule's owners
(`table_owners`: a `tools/` owner still reaches through `graph_reasons`, file-wide: B13f), `READERS`
(`infra/postgres/` still counts as all of `tests/_db.py`: its one reader, `_roles_sql`, feeds `db_urls`, the root
of every DB fixture), the fallback list, CLAUDE.md.

**Gaps accepted (named in the docstring):** `tests/_deadlines.py` rebinds `_bidders`/`_engine`/`_gateway`
attributes with `setattr` (only under `DROP_MEASURE_DEADLINES=1`, installed by `tests/conftest.py`, which is in the
fallback list); `getattr`/`importlib` by string (none in the carriers today); a class is one symbol (`ApiRig`'s
methods aren't told apart: method-level reach is a follow-up if the replays show it matters); an import's own side
effects (a slow session imports the whole app through `tests/conftest.py` anyway); replays read today's tree for the
users (as B13b and B13d).

## 3. Files
- `tools/selection.py`: `Edit`; `changed_symbols`; the symbol graph (`SymbolGraph`, built once per `Tree`); the
  backward walk and the test files' uses; `select(…, edits=)`; `_select_one` for a carrier with an edit;
  `naming_reasons` on the graph (replaces `helper_symbols`/`_helper_imports`/`_conftest_fixtures`, or keeps thin
  wrappers); `edits_of` (git); `main`; the module docstring.
- `tools/gate.py`: `scoped()` passes `edits`.
- `tests/unit/test_selection.py`: the tests in §1; the small tree gets base versions of its helpers.
- `tests/meta/test_b13_gate.py`: the slow real-tree test (criterion 2).
- No migration, no contract, no golden, no new dependency (`ast`, `copy` from the standard library).

## 4. Gates and review
- `make gate`: `tools/` → `tests/meta` and the importers of `tools.selection`/`tools.gate`; ~24 slow tests, ~4 min
  (B13d: 240 s). Not a perf path: no `make perf`. No new clock read (B13a).
- Review: **concurrency-clock** (reviewed B13b and B13d: a narrower walk can miss a test a helper change breaks). It
  also re-reads B13d's `07df797` (n1, n2), which closes BACKLOG §1's B13d row (the lead).
- Parallel with B16: every run (unit tests, `DRY=1` replays, the gate) announced to B16 first ("starting X now", its
  reply, "X ended"); idle during B16's `make perf AB=main`; B16 merges first, then `main` into `task/B13e`, B16's
  merged diff replayed, the gate on the final commit.

## 5. Risks and doc notes
- **A narrower walk misses a test** (the reason for the review): the edges in §2 each get a unit test; the real-tree
  test pins three one-symbol changes; the gaps are named.
- **Wider naming walk:** the route and table reach can grow (fixture-parameter links); measured on the replays.
- **Merge with B16:** B16 adds lines to `NOT_TIMED` (`tools/selection.py:104–110`) and `DATA_TABLES`
  (`tests/_db.py`); B13e's edits fall elsewhere. B16 merges first; B13e merges `main` and re-runs the gate.
- **Doc conflicts:** none among the PRD, TDD, ADRs and contract. On the spec: (a) "from the hunks" → the AST
  comparison (§2, a deviation); (b) its Blocks line says B16's gate stays near full without B13e: B16's gate ran on
  B13d's rules and its app code alone selects ~1,405–1,464, so B13e shortens B16c, B16a and B19, not B16; (c)
  criterion 3 as written meets B13d's table rule badly on the real tree: D4.

## 6. Decisions for the owner (recommendations first)
- **D1, the unit of a helper change:** **A (recommended)** the changed top-level symbols, computed by comparing
  each one at the base and the head, as §2 (a comment- or docstring-only change selects none; an import counts for
  the names it binds; any other top-level statement → every importer). B: the file, as today, with only
  `tests/_db.py` and `tools/dev_flags.py` split by hand (leaves `_api.py`, ~72 importers, and `_bidders.py`, ~53,
  file-wide; a list to keep).
- **D2, a change that only adds or removes `DATA_TABLES` names** (B13f): **B (recommended)** the migration tests plus
  the tests that name those tables, with a fast meta test that `DATA_TABLES` is every table the migrations create
  minus the three the cleanup reseeds (nothing checks it today). A misspelled name fails the `TRUNCATE` in every
  test that uses `clean_db`, the migration tests among them; a missing one leaves rows that only the tests naming
  that table can see. A: every DB test (~1,875 of ~1,883): every new table needs that line, so A undoes B13d's saving
  on new tables (125 tests for a table nothing names yet).
- **D3, B13b's criterion 3** (cut the route rule's helper symbols: −22 files, −427 tests on B09l): **leave it with
  the owner, separate (recommended)**: it narrows the app-code reach (the tests that bid through `post_bid`), its own
  safety call and numbers. Or fold it in: cut, or keep (and close the row).
- **D4, new (B13f): criterion 3 on the real tree.** The only helper naming tables through a module constant is
  `admin_truncate`'s `TRUNCATE {DATA_TABLES}`, run before every DB test. Read as criterion 3 says, every DB test
  names every data table, so every new migration on any of the ~34 data tables runs every DB test: B13d's narrowing
  gone. **B (recommended):** a `TRUNCATE` in a helper names no table (it can fail only on a table that is gone: a
  dropped or renamed table must change `DATA_TABLES`, which is D2's rule, and if it doesn't, every DB test fails,
  the migration tests too); criterion 3 holds for every other statement. The cleanup's literal `DELETE`/`INSERT` of
  `feature_flags`, `deployment`, `notification_cursor` stay counted, as B13d decided. A: read it as written.
- **BACKLOG §4 B13e row 1, the finer `pyproject.toml` rule** (a `[tool.*]` table that isn't pytest's runs no slow
  test): **leave it (recommended**, the lead): it changes the fallback list CLAUDE.md names, a rule of its own.
  Taking it would add ~30 min (both versions read with `tomllib`; FULL unless only `tool.ruff`/`mypy`/
  `importlinter`/`coverage`/`bandit` changed) and CLAUDE.md's wording.
- **BACKLOG §4 B13e row 2, inline conftest fixtures and one-level trigger links:** **fold the conftest half
  (recommended)**: the same graph does it (§2); leave the trigger half (the migration rule's `trigger_links`).
- **CLAUDE.md:** no change unless the pyproject row is taken.

## 7. B13f (for its spec, at B13e's close)
Criterion 3 (pass the file's module-level bindings to a helper symbol's `_tables_named`; D4's `TRUNCATE` answer),
criterion 4 (D2's answer; with B, the `DATA_TABLES` meta test), whether a `tools/` table owner (`dev_flags.py`)
reaches through the symbols that name the table instead of file-wide, and the replays of a one-line `DATA_TABLES`
change and of B16's merged diff. Gate as B13e's; review concurrency-clock.
