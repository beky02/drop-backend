# B13d — `make gate`: a new migration runs its own tables' tests, not every slow test

**Status:** listed from B18a's close (26 Nov 2026): the owner, to /pm, answered "Yes, narrow it" to narrowing
`make gate`'s migration fallback before B16. Not approved yet: approved at its plan gate.
**Depends on:** B13b
**Blocks:** B16 (the owner: before B16), and the short gate of every task that adds a migration (B16, B16a, B19,
…): today each one runs every slow test (~1,880: 16 min quiet, ~29 min at load 4–8, B18a plan §5)
**Read first:** CLAUDE.md "How to work" (`make gate`), `tools/selection.py` (its docstring states the owner's rules;
`FULL`), `tests/unit/test_selection.py`, `docs/tasks/B13b/plan.md` (D1, the fallback list), `docs/tasks/B13b/report.md`
(Reviews: MAJOR 5; Follow-ups 5), `docs/tasks/B18a/plan.md` §1 and §5 (1,881 of 1,883 slow tests), a few files in
`migrations/versions/` (raw SQL through `op.execute`)

## Goal
A diff that **adds** a migration runs the migration tests and the slow tests of the modules that own the tables the
migration touches, not every slow test. Only `migrations/env.py`, `alembic.ini`, or an **edited applied migration**
(a file under `migrations/versions/` that exists at the base, `main`) keeps the full slow set. The rest of `FULL`
(`tests/conftest.py`, `pyproject.toml`, `uv.lock`, `docker-compose*`) doesn't change.

## Scope (`tools/selection.py`, its unit tests, the text that states the rule)
- **The tables a new migration touches**, read from its source (pure: the `Tree`'s sources): the names after
  `CREATE TABLE`, `ALTER TABLE`, `DROP TABLE`, `INSERT INTO`, `UPDATE`, `DELETE FROM`, `REFERENCES`,
  `CREATE TRIGGER … ON`, `CREATE INDEX … ON`, `GRANT` / `REVOKE … ON`, and any `op.*` helper a migration uses. A
  migration where no table can be read falls back to the full slow set, and the reason says so.
- **The modules that own a table** (D1): the `app/modules/<m>/` whose SQL names it, or a map kept by hand. A table
  no module writes (e.g. `free_tokens` after B18a, read only by `invariants`) selects the modules that name it.
- **The selection:** the migration tests (`tests/integration/test_migrations.py` and the per-migration files, e.g.
  `test_b18a_migration.py`, `test_b09e_schema.py`: the plan lists them all), plus, for each owning module, the slow
  tests the existing rules give a changed file of that module (the import graph and the routes). The printed reason
  names them: "migration 0014 touches `users` → module users".
- **An edited applied migration** (present at the base and modified), `migrations/env.py` and `alembic.ini` → every
  slow test, as today. `changed_paths` then needs each path's status, or a check that the path exists at the base.
- **The rule's text:** the module docstring, and CLAUDE.md "How to work"'s fallback list (the owner's words, at the
  plan gate).

Not in this task unless the plan gate takes them (D2, D3): B13b MAJOR 5 (a migration or a `uv.lock` bump triggers
perf: BACKLOG §3); the finer `pyproject.toml` rule (BACKLOG §4); `slow` on `tests/integration/test_wallet_wait.py`
and a meta test that requires `slow` on every test asking for a DB fixture (BACKLOG §4).

## Criteria
1. `tests/unit/test_selection.py` (pure `select` on a small `Tree`): an added migration that alters `users` selects
   the migration tests and the users module's slow tests, and no other module's; an added migration with no
   readable table → every slow test, with that reason; a modified migration that exists at the base → every slow
   test; `migrations/env.py` and `alembic.ini` → every slow test; `tests/conftest.py`, `pyproject.toml`, `uv.lock`
   and `docker-compose*` unchanged.
2. Replayed on history with `make gate DRY=1 DIFF=…`: migration 0013 alone (B18a's `da8da7b^..da8da7b`) and one
   older migration diff the plan picks: the selection's reasons, its count against the full set, and the
   migration's own tests in it (numbers in the report).
3. A migration still triggers no perf test, unless D2 says otherwise (a unit test holds it).
4. The docstring and CLAUDE.md state the new rule.

## Gates
`make gate`: `tools/` selects `tests/meta` and the tests that import `tools.selection`; no perf path, no contract,
no migration, no golden. Review: **concurrency-clock** (it reviewed B13b's selection and perf reach): a narrower
selection can miss what a migration breaks elsewhere.

## Risks
- A trigger or function on one table that reads another: 0004's `bids_free_token_flag` on `bids` reads
  `feature_flags`, so a migration touching only `feature_flags` changes what a bid does, and the bids tests are not
  owned by `flags`. The plan says how those are found (the tables a trigger body names, from earlier migrations),
  or names the gap for the owner.
- A table renamed or dropped: the old name's owners are the ones to run.

## Open decisions (the owner's, at the plan gate)
- **D1:** how a table's owner is found: worked out each run from the modules' SQL, or a hand-kept map with a unit
  test that fails on a table the map lacks.
- **D2:** fold B13b MAJOR 5 here, in this form: a migration touching a table a perf-path module owns runs that
  module's perf tests (`make perf AB=main`, ~15–20 min when it reaches all 18).
- **D3:** fold the finer `pyproject.toml` rule and the `slow` marks row (both BACKLOG §4), or leave them.
- **D4:** fold the near-full selection on bid-path diffs, or leave it: B18a's diff reached 1,881 of 1,883 slow tests
  without its migration (`tools/dev_flags.py` alone 110 files, `users/router.py` 91), because the test helpers
  (`tests/_bidders.py`, `tests/_db.py`, `tests/_api.py`) import nearly everything. A narrower walk through the
  helpers, or leave it (the owner's question to /pm, 26 Nov 2026).
