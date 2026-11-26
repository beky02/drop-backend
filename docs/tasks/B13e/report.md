# B13e report — `make gate`: a changed test helper selects the tests that use what changed

Branch `task/B13e` (from `823d7aa`; `main` with B16 merged in at `92ac05a`). Plan approved by the owner, 26 Nov 2026,
"Yes, as recommended": D1 = A, D2 = B and D4 = B (both B13f's), D3 left with the owner, BACKLOG §4 row 1 left, row
2's conftest half folded in. Split: criteria 3 and 4 → B13f (plan §0, §7).

## What changed
- **`tools/selection.py`, "symbols (B13e)":** a changed test helper (`tests/**/_*.py`) or `tools/` file is read by
  symbol. `changed_symbols` compares each top-level name's AST at the base and the head (decorators in, docstrings
  and positions out; each name an import binds is its own symbol) and adds the module-level variables a changed one
  writes. A change outside any symbol, a new or deleted file, or one that doesn't parse counts whole: today's
  importers plus every user the walk finds. Comments, blank lines, docstrings and moved code select no slow test,
  and the selection says so.
- **The symbol graph** (`read_module`, `SymbolGraph`, `symbol_graph`, built once per tree, ~2 s on the real one: 320
  modules, ~9,300 names): every Python file under `tests/` and `tools/`. A symbol reads the names of its file it
  names, what an import binds (inside a function too), a module imported as a name by attribute (whole when bare),
  the fixtures its parameters ask for (by name), and a `tests.`/`tools.` module a string names (a process it starts,
  `"tools.telebirr_mock_server:app"`; an `importlib.import_module("tests._x")`). `reached_symbols` walks backwards
  to a fixed point; `symbol_reasons` gives each slow test file that imports a reached symbol, asks for one as a
  fixture a conftest above it binds or defines (parameter, `usefixtures`, `getfixturevalue`), or has one as an
  autouse fixture of a conftest above it, with the chain.
- **The naming walk** (the route rule, B13d's table rule) moved to the same graph, forwards: inline conftest
  fixtures (the folded half of BACKLOG §4 B13e row 2), fixture parameters, `tools/`, function-local and
  module-style imports now count. `helper_symbols`, `_helper_imports`, `_conftest_fixtures` are gone.
- **`edits_of`** reads both versions with `git show` (the merge base and the working tree, or both ends of
  `DIFF=A..B`); `main` and `tools/gate.py`'s `scoped()` pass them to `select(…, edits=)`.
- The module docstring states the rule (criterion 6).

## Criteria ↔ evidence
Unit tests in `tests/unit/test_selection.py` on their own small tree (`B13E_SOURCES`: `_db`, `_api`, `_bidders`,
`_engine`, `tools/dev_flags.py`, `tools/seed.py`, a conftest that imports fixtures, two that define them, one
autouse); 19 new, and B13b's and B13d's 85 unchanged and passing (the naming walk's move kept their reasons).

| Criterion | Evidence |
|---|---|
| 1. one function → its users (by import, through another helper, through a conftest fixture), no other importer | `test_helper_function_selects_its_users_only` (`insert_user`: its importer and the `api` users; not `test_settings`, which imports `tests._api`, nor `test_engine`, which asks for `app_engine` from `tests._db`), `test_helper_symbol_through_another_helper` (`_engine.wait_until` through `_bidders.wait_closed`, read as `_engine.wait_until`; a bare module name and a star import count whole), `test_inline_conftest_fixture_reaches_its_tests` |
| 1. a module-level constant → the users of its readers | `test_helper_constant_selects_the_users_of_its_readers` (`TIMEOUT` → `wait_until` → `test_close`, not `test_edge`) |
| 1. outside any symbol, deleted, new → every importer, with the reason | `test_helper_change_outside_any_symbol_reaches_every_importer` (`if __name__ == "__main__":`), `test_deleted_or_new_helper_reaches_every_importer` (a deleted `from tests import _engine` still reaches its users) |
| 1. the edges (plan §2, the lead's risks 1–6) | `test_decorator_change_counts`, `test_comment_or_docstring_only_change_selects_nothing` (and moved code), `test_import_line_selects_the_readers_of_its_names`, `test_usefixtures_and_autouse_count`, `test_fixture_parameters_link_fixtures`, `test_module_state_writer_reaches_its_readers` (`pg_url` → `_PG` → `postgres_log`), `test_a_process_a_helper_starts_counts` (`"tools.mock:app"`), `test_without_an_edit_a_helper_keeps_file_reach`, `test_changed_symbols_reads_the_code_not_the_text`, `test_edits_of_reads_both_versions` (a git repo in `tmp_path`: base vs working tree and `A..B`, deleted and new files) |
| 2. a function-local import (`tools/dev_flags.py`) | `test_function_local_import_selects_the_function_users` (`set_flags` → `set_test_flags` → `paid_flags_on`, asked by `usefixtures`, and `tools/seed.py`'s users; not `FLAG_KEYS`'s importer); on the real tree `tests/meta/test_b13_gate.py::test_a_helper_symbol_reaches_its_users_on_the_real_tree` (slow: `set_flags` reaches `test_join_api.py` by `usefixtures`, `test_invariants.py` through `tools.seed`, not `test_ingress.py`; `set_flags`, `_bidders.snapshot_counts` and `_api.api` each reach fewer files than their file) |
| 5. replays | §Replays; full output in `docs/tasks/B13e/replays.txt`, the script in `replay.py.txt` |
| 6. the docstring | the module docstring's bullet "A test helper … or `tools/` file, by symbol"; `test_docstring_states_the_symbol_rule` |
| §4 row 2, the conftest half | `test_inline_conftest_fixture_reaches_its_tests` (the change walk), `test_route_rule_through_an_inline_conftest_fixture` (the naming walk) |

## Replays (criterion 5)
B13d's selection (`main` `bfcbfe7`'s `tools/selection.py`) against B13e's, on the same tree (this branch, 126 slow
test files, 1,987 slow tests) and the same paths. Each dropped file is in `replays.txt` with what it uses from the
changed files.

| Change | B13d | B13e | Dropped (why) |
|---|---|---|---|
| B18a's merge, `afb6d7c^1..afb6d7c` (69 paths: app code, migration 0013, `_bidders.post_bid`, `_public_log` ×5, `dev_flags` ×4) | 125 files, 1,985 | 125, 1,985 | none: its app code and 0013 (`feature_flags`, which the cleanup reseeds before every DB test) reach them all |
| B16's merge, `f42f3b7^1..f42f3b7` (65 paths: app code, 0014, `_api` ×4, `DATA_TABLES`, a new `_sms.py`) | 126, 1,987 | 125, 1,985 | `test_containers_smoke.py` (2): asks only for `pg_url`, which nothing changed reaches |
| one symbol: `tools/dev_flags.py` `set_flags` | 121, 1,962 | 83, 1,445 (−517) | 38 files that import `tests/_db.py` but never set flags (no `paid_flags_on`, `set_test_flags`, `pay`, `tools.seed`): `test_ingress.py` (105), `test_otp_api.py` (53), `test_b07_db_guards.py` (38), `test_auth_api.py` (34), `test_b09j_bodies.py` (32), … |
| one symbol: `tests/_bidders.py` `register` | 50, 730 | 50, 738 | 2 that import `_bidders` but not its bidding (`test_engine_leader.py`, `test_outbox_relay.py`); 2 added (below) |
| one symbol: `tests/_api.py` `stop_api` | 96, 1,500 | 93, 1,389 | 4 that import `tests._api` for a constant (`test_ingress.py` 105, `test_api_startup.py`, `test_reminders.py`, `test_reconcile_smoke.py`) |
| one line of `DATA_TABLES` (before B13f) | 124, 1,979 | 118, 1,848 | 7 that never use the cleanup (`pg_url`/`redis_url`/`alembic_config` only: `test_ingress.py`, `test_migrations.py`, …); B13f's D2 = B narrows this to the migration tests and the tests naming the table |

Per symbol (`replays.txt`, "per-symbol reach"): `tests/_db.py`'s 32 names reach 6–1,977 tests (median 1,534;
`pg_url`/`db_urls` are every DB test's root); `tests/_bidders.py` 0–737 (median 607; `snapshot_counts` 89);
`tests/_api.py` 404–1,502 (`ApiRig` is one symbol: method-level reach would split it); `tools/dev_flags.py` 1,439
for any name `set_flags` reads, 0 for `_main` and `PAID_FLAGS`; `tests/_drops.py` 117–1,504.

**B13b's floor holds:** every changed slow test file in both merges stays selected (16 in B18a, 12 in B16).

**Where B13e reaches more than B13d** (its rule is wider there, by design):
- a test file that imports another test file: `test_b09e_replayed_sheet.py` imports `_forbid` from
  `test_b09_review_sheets.py`, which calls `_bidders.register` (B13d's walk never entered a test file);
- `tests/meta/test_b13_gate.py` (3 slow tests) loads helpers by name (`importlib.import_module("tests._wallet_wait")`,
  `tests.concurrency.test_b09d_flood`), which the string rule reads as uses of those modules as a whole;
- the table rule, for the three tables the cleanup reseeds (`feature_flags` 83 → 120 files, `deployment` 82 → 119,
  `notification_cursor` 81 → 118): ~37 files reach `clean_db` only through a fixture parameter (`api(app_engine,
  clean_db, …)`), which B13d's walk didn't follow although its report meant to count every DB test ("What the
  numbers say"). The route rule grows only by `test_b13_gate.py`.

`make gate DRY=1 DIFF='afb6d7c^1..afb6d7c'` (38 s) prints the same selection with the chains, e.g. `tools/dev_flags.py:
asks for fixture pay (tests/conftest.py) → tests._payments.pay → tests._payments.pay_rig → tests._db.set_test_flags →
tools.dev_flags.set_flags (changed)`.

## Reviews
**concurrency-clock** on `88d42d9` (the panel the lead named): 0 BLOCKER, 1 MAJOR, 3 MINOR, 9 NIT; fixed in
`787971f`, each with a unit test:

| Finding | Outcome |
|---|---|
| M1 module state a reached symbol writes wasn't reached: `tools/sms_sink.py` registers its handlers with `@app.post(…)`, so a change to its `Sms` model missed `test_notifications.py` (27) and `test_reminders.py` (5) | **fixed**: a reached symbol reaches what it writes (decorators count; a list of read-only methods doesn't); the real tree now selects both |
| m1 `from __future__ import annotations` read as a name nothing reads | **fixed**: outside any symbol, the whole file |
| m2 a name bound inside a top-level `try`/`if` wasn't a top-level name | **fixed**: it is, with the statement as its code (which still counts the whole file when it changes) |
| m3 a `tools/` script run by its path (`ROOT / "tools" / "verify_hash_chain.py"`) wasn't seen (older than B13e) | **fixed**: a path or `"tools/x.py"` string names the module; the verifier's change now selects `test_public_log_api.py` |
| NITs: a conftest's `pytest_*` hook; a class's fixture methods; a fixture imported under its `name=`; a `usefixtures` mark held by a helper; a rebound local alias; a dotted monkeypatch string; a deleted helper imported as a module; moved decorated definitions; a module reading its `__doc__`; `git show` decoded by locale; the graph cache | **fixed** (the cache: a docstring note) |
| B13d `07df797` re-read (BACKLOG §1's B13d row): n1, n2 | **closed**; two NITs left on it (an inline `/* */` comment before a DO block's statement; `LEFT JOIN {t}` / `WHERE … FROM {t}` fragments), none in the tree today → BACKLOG |

The reviewer agreed with every file the replays drop and found the fallback never narrower than `main`, the naming
walk losing nothing `main` selected, and the output deterministic.

**Re-read of `787971f`** (the same reviewer): M1, m1, m2, m3 and every NIT closed (on the real tree `Sms` → 4 files,
40 tests; removing `from __future__` from `tests/_api.py` → 97 files; `verify_daily_root.main` →
`test_daily_root.py`). Two new points, fixed in `ef76fc2`:
- n1 (MINOR) `get` in the read-only method list made `@app.get(…)` handlers write nothing (`tools/sms_sink.py`'s
  `healthz`, `list_messages`, `list_pushes` lost their two tests; no test missed today): a decorator now registers
  on its object whatever the method; the unit test has an `@app.get` case; the three reach both tests again.
- n2 (NIT) the order rule took every decorated definition (`@pytest.fixture`, `@dataclass`), so moving `DbUrls`
  ran every DB test: only a decorator on a module-level variable (a registration) makes order code now.
No BLOCKER or MAJOR is open.

## Gate
**`make gate` on `ef76fc2` (the final code commit), 26 Nov 2026 22:35, all passed, 219 s**, on AC power: ruff, format,
mypy, import-linter, contract drift, golden, bandit, pip-audit ok; 2,947 fast tests passed (1 skipped, 14 xfailed),
app/core at 100 %; slow tests: 2 of 126 files, 8 of 1,987 (`tests/meta/test_b13_gate.py`, `test_gates_catch_violations.py`:
`tools/` → `tests/meta`, and the importers of `tools.selection`); perf skipped (no perf path). Log: `build/b13e-gate.log`.

## Deviations from the plan
- **The AST, not the hunks** (spec "from the hunks"; plan §2, stated there): each symbol is compared at the base
  and the head, so a decorator, a docstring or a blank line needs no placing.
- **Wider than the plan in places**, each a link the narrower walk would have missed: test files that import test
  files; a module a string names (processes, `importlib`, monkeypatch targets) or a path names (scripts); the
  review's rules (module state a reached symbol writes, names a top-level block binds, `from __future__`, hooks,
  decorated order, `__doc__`). The naming walk on the same graph widens the table rule for the three reseeded
  tables (~37 files, B13d's under-reach) and the route rule by `test_b13_gate.py`.
- **Test names:** the plan's `test_helper_symbol_through_a_conftest_fixture`, `test_tools_reach_through_tools`,
  `test_star_import_uses_every_symbol` and `test_module_style_import_by_attribute_or_whole_module` are inside
  `test_helper_function_selects_its_users_only`, `test_function_local_import_selects_the_function_users` and
  `test_helper_symbol_through_another_helper`; D2 = B leaves no `DATA_TABLES` pin here (B13f's).
- The replay script is `docs/tasks/B13e/replay.py.txt` (a `.py` under `docs/` would fail `ruff check .`).

## Follow-ups
1. **B13f** (plan §7, the owner's D2 = B and D4 = B): criteria 3 and 4 — a helper symbol's table names through its
   file's constants, with the cleanup's `TRUNCATE` naming none; a `DATA_TABLES`-only change runs the migration
   tests and the tests naming those tables, with a fast meta test that `DATA_TABLES` is every created table but the
   three reseeded; whether a `tools/` table owner (`dev_flags.py`) reaches through its symbols instead of file-wide;
   the `DATA_TABLES` replay (B13e alone: 1,848 of 1,987).
2. **Method-level reach for a class**, if B16c/B16a/B19's gates show `tests/_api.py` changes at near-full reach:
   `ApiRig` is one symbol (every `_api` name reaches ~1,389 tests; the `api` fixture alone 404).
3. **B13d `07df797`'s two NITs** (an inline `/* */` comment before a DO block's statement is unread; `LEFT JOIN
   {t}` / `WHERE … FROM {t}` fragments aren't SQL) — `tools/selection.py`, none in the tree today.
4. **The walk's named gaps** (docstring "Not seen"): `setattr` on another module (`tests/_deadlines.py`'s opt-in
   wraps), names through computed strings or `getattr`, a hook inside a conditional block.
5. **`tools/board.py:211`** counts any `report.md` as finished, even one whose Gates section still says "(filled
   in", which made B16 look finished before its gate (/pm's row for the close).

## Gates that didn't run
- `make verify`: at the owner's word only. `make perf`: not required (no perf path).
- The project lead's close (README "Next up", BACKLOG: §1's B13d row closed by the re-read, §3's ticked B13b row
  removed, the `tools/board.py:211` row, B13f's spec from plan §7): not run, the usage limit was reached; /pm or the
  next session runs it.
