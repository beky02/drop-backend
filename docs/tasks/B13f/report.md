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
`main`'s selection (B13e, `tools/selection.py` at `d96a5ed`) against B13f's (`d1571d1`), on the same tree (this
branch: 131 slow test files, 2,079 slow tests) and the same paths. The script is `docs/tasks/B13f/replay.py.txt`
(64 s, one `load_tree`); its output `replays.txt` names every file either rule selects and the other doesn't, with
the reason. The spec's B13e numbers (118 files, 1,848) were on B13e's tree (126 files, 1,987); on today's tree `main`
gives 123 files, 1,940 for the same one-line change.

| Change | main (B13e) | B13f | Dropped / added, and why |
|---|---|---|---|
| a new table's `DATA_TABLES` line (`+otp_sends`, B16's first) | 123 files, 1,940 | **11, 263** | −115 files (1,700 tests), each a `clean_db` user that `main` reached only through `admin_truncate → DATA_TABLES` (the chains are in `replays.txt`); +3 migration tests `main` didn't run (`test_migrations.py` 9, `test_b09g_migration.py` 12, `test_b18a_migration.py` 2: they run the migrations, not the cleanup). Kept: the 5 that name `otp_sends` (`test_otp_api.py` 53, `test_invariants.py` 49, `test_idempotency.py` 9, `test_no_pii_in_logs.py` 8, `test_otp_sweep.py` 4), the migration tests (`test_db_roles.py` 105, `test_b16_migration.py` 9 and the 3 above), and `tests/meta/test_b13_gate.py` (3: `tools/selection.py` names `"tests/_db.py"`, B13e's string rule, so the selection's own real-tree tests count) |
| a line removed (`-extra`, B13e's replay) | 123, 1,940 | **8, 198** | −118 (1,765); +the same 3 migration tests; `test_idempotency.py` and `test_invariants.py` kept: their own SQL has a computed table they can't tell, which names every table (B13d's whole-file rule) |
| `DATA_TABLES` and `admin_truncate` both changed | 123, 1,940 | 123, 1,940 | none: another changed symbol keeps B13e's rule |
| B16's merge, `f42f3b7^1..f42f3b7` (65 paths: app code, 0014, `_api` ×4, `DATA_TABLES`, a new `_sms.py`) | 130, 2,077 | 129, 2,073 | −`test_engine_leader.py` (4): `main` reached it only through `admin_truncate → DATA_TABLES`; nothing else B16 changed reaches it |
| B16c's merge, `4140155^1..4140155` (55 paths, a new `_signup.py`) | 119, 1,901 | 119, 1,901 | none |
| a new migration on `wallets` (D4) | 81, 1,387 | 81, 1,387 | none: `main` couldn't read `admin_truncate`'s `TRUNCATE {…}`; B13f reads it and skips it |
| a new migration on `ledger_entries` (the `:128` prose) | 97, 1,721 | 97, 1,721 | none: `tools/selection.py` is no longer named as an owner (its migration lines lose it), and its importers come through other owners |
| D1, before the ask (plan §6): a new migration on each of the 9 tables a `tools/` file names | — | — | the `tools/` owner's file-wide reach adds no test for any; D1 = A keeps it |

**B13b's floor holds:** every changed slow test file in both merges stays selected (12 in B16, 9 in B16c). Criteria 1
and 2 change no real-tree selection, as the plan expected: `admin_truncate` is the only helper naming tables through a
constant, and D4 takes it out.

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
**`make gate` on `de7e5e7` (the code as `d1571d1`, plus the replays and this draft), 27 Nov 2026 07:48–07:52, all
passed, 234 s**, on AC power, 12 cores, load ~5 (a browser, no tests), 20 GiB free; cleared with B16a's session
before ("starting gate now") and after ("gate ended").

```
make gate: 7 changed paths (the working tree against its merge base with main)
slow tests: 2 of 131 files, 8 of 2079 tests
  tests/meta/test_b13_gate.py  [3]
      tests/meta/test_data_tables.py: in tests/meta/
      tools/selection.py: in tests/meta/
      tools/selection.py: imports tools.gate, the module as a whole
  tests/meta/test_gates_catch_violations.py  [5]
      tests/meta/test_data_tables.py: in tests/meta/
      tools/selection.py: in tests/meta/
perf: no perf path changed

  ruff ok 0.1 s · format ok 0.1 s · mypy ok 3.7 s · import-linter ok 4.1 s · contract drift ok 2.7 s · golden ok 0.1 s
  bandit ok 4.5 s · pip-audit ok 17.7 s · fast tests ok 175.9 s · slow tests ok 25.2 s · perf skipped (no perf path)
```
3,098 fast tests passed (1 skipped, 11 xfailed), `app/core` at 100 %; the 8 slow tests passed. Log:
`build/b13f-gate.log`. The new meta test is among the fast tests (~2 s with pytest's start).

## Deviations from the plan
- **The `TRUNCATE` skip is the cleanup's only** (review m1), where the plan (and the spec's wording, "a `TRUNCATE` in
  a helper") took every helper. D4 was decided about `admin_truncate`, the only helper that truncates; another
  helper's `TRUNCATE` can fail on a new foreign key or truncate guard, so it names its tables. Today's selection is
  the same either way.
- **D2 keeps `DATA_TABLES`' other readers** (plan §2.3, on purpose): the spec named the migration tests and the
  namers; the walk without the cleanup adds `tests/meta/test_b13_gate.py` (3) on the real tree.
- **Taken after the plan:** the `tools/test_*.py` naming fix (found checking B16a's new tool).
- **The meta test imports `tests._db`** (the lead suggested reading it by AST): it checks the value the `TRUNCATE`
  really runs, and a third test holds the selection's AST reading to it.
- `naming_reasons`' `text` now takes the source, its file and the symbol (`own` the test file's source); the route
  rule passes the identity as before.
- **Size M**, as the lead scoped it (the spec said S).

## Follow-ups
1. `known_tables` never takes out a table an upgrade drops, or the old name of one it renames (none today: every
   `DROP TABLE` is in a downgrade): the meta test fails loudly then, and its message says to teach it.
2. `_with_constants`' scoping is rough (review n1: a class attribute or a comprehension name shadows; `with … as`,
   `except … as`, `:=`, a function-level import don't); never narrower than `main`.
3. `tests/_claims.py` `counts` names its tables through a parameter or a default tuple, which the helper rule can't
   read (older than B13f): a test that counts `prize_claims` through it names that table only if its own SQL does.
4. `table_owners` reads table names from strings that aren't SQL (the `:128` kind: "on <table>" in prose), so such a
   string makes its file an owner; harmless over-reach.
5. BACKLOG §4's B13f rows stay as they were (the `pyproject.toml` rule, the owner's call; one-level trigger links;
   B13d `07df797`'s two NITs; `ApiRig` method-level reach; the walk's named gaps).

## Board changes for the merge
The project lead's close (`close B13f`, 27 Nov 2026), written here instead of on the board: B16a's session keeps
`docs/tasks/README.md` and `BACKLOG.md` in this parallel run; /pm applies these after `task/B13f` merges.

**README "## Next up"** (every other line is B16a's session's):
- Updated line: `Updated 27 Nov 2026, main \`<B13f merge sha>\` (B13f merged).`; the M1 order sentence stays.
- **Alongside, own session:** the B13f bullet becomes `none. B19 (migration 0015) bumps the contract, as B16a and
  B16d do (info.version, CHANGELOG), and shares app/modules/admin with B16a.`
- **Your asks:** "B13f D1" goes (answered 27 Nov 2026: D1 = A).

**BACKLOG**
- §1, add: `- [ ] **B13f** — review on \`4cb5e16\`: concurrency-clock 0 BLOCKER, 0 MAJOR, 1 MINOR, 4 NIT; fixed in
  \`d1571d1\` (m1: only \`admin_truncate\`'s TRUNCATE names no table; n3, n4 fixed; n1, n2 stated), not re-read;
  \`make gate\` green on \`de7e5e7\` (234 s). No BLOCKER or MAJOR open`
- §1, the B13e row: "its two NITs left: §4 B13f" → "§4 `tools/selection.py`".
- §4: the heading `### B13f` becomes `### tools/selection.py (no task yet: the next task that changes it)`; its intro
  paragraph goes (B13f is done); its five rows stay as they are. Under it, add:
  - `- [ ] \`known_tables\` keeps a table an upgrade drops and a renamed table's old name, so
    \`tests/meta/test_data_tables.py\` fails loudly (never a miss) — B13f review n2 — when the first drop or rename
    lands`
  - `- [ ] \`_with_constants\`' scoping is looser than Python's (class attributes, comprehension names, \`with/except
    … as\`, \`:=\`, a function-level import); never narrower than main — B13f review n1 — the table rule`
  - `- [ ] \`tests/_claims.py\` \`counts\` names its tables through \`*tables\` and a default tuple, which the helper
    rule can't read (older than B13f) — B13f report Follow-ups — with the walk's named gaps`
  - `- [ ] \`table_owners\` reads "on <table>" in a string that isn't SQL (the old :128 kind) as SQL, so prose makes
    its file an owner; over-reach only — B13f report Follow-ups — the table rule's SQL reading`
- §4 "No task yet", the sealing row: "(migration 0015)" → "(a new migration)" (B19 is named for 0015).
- §3: nothing (B13f owes no run); rows ticked 0, removed 0.

**Next** (the lead): when B16a merges, B16d (the README's M1 order and B16d's Blocks line; M; its D1, reserved names,
open for its plan gate); then B19 / 0015 in the main checkout, not alongside (both change the contract); B19's plan
gate takes the §3 row on B13d D2 (a migration on `drops` runs every perf test). If B19 is meant to go before B16d,
an Owner's note in the README should say so (it departs from the M1 order).

## Gates that didn't run
- `make verify`: at the owner's word only. `make perf`: not required (no perf path). `make load` / `make chaos`: not
  touched.
