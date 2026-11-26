# B13b — The change-scoped gate: run the tests the change touches

**Status:** asked for by the owner (through `/pm`, 25 Nov 2026: "test should be related to task description and the
changes. we should not run the same test for every task", about 15 minutes for testing; asked to run it next: "Yes,
next"). Spec written at B18's close. Approved at its plan gate: the owner's D1–D4 given through `/pm` (25 Nov
2026), plan auto-approved in chain mode.
**Depends on:** B13a
**Blocks:** nothing formally. Every later task runs the gate, so this sets the cost of each of them. Runs before
[B18a](../B18a/spec.md) by the owner's word.
**Read first:** CLAUDE.md (Commands, How to work), `Makefile` (`check`, `verify`, `perf`), `tools/gate.py`,
`tools/perf.py`, `pyproject.toml` (pytest markers, `addopts`, the `importlinter` contracts),
`tests/meta/timed_in_verify.py`, `.claude/commands/task.md` (step 4, step 6, chain mode), `.claude/commands/pm.md`
(the merge rule), `docs/tasks/B18/report.md` ("Gates": the worked example), `docs/tasks/B13/spec.md` and
`docs/tasks/B13a/report.md` (why timing lives in `make perf`)

## Why
`make verify` runs every test but the timed ones on every task: about 30 minutes on this laptop, whatever the
change. B18 ran a hand-picked gate instead, at the owner's word: the static steps ≈ 30 s, `make check` 59 s, every
non-slow test with coverage 176 s, the 1,167 DB, Docker and nginx tests related to the diff 601 s, ≈ 14.4 min in all
(report "Gates"). Its selection was picked by hand from the diff and lived in a session scratch script that is not
in the repo. This task makes that selection a tool, so every task gets it the same way.

## Scope
- **A `make` target, the change-scoped gate** (its name is D4), built on `tools/gate.py`'s step table: every step
  runs, then one table.
  - Always: ruff, ruff format, mypy, import-linter, contract drift, the WS schema checks (where verify runs them today), `make golden`, bandit,
    pip-audit, and every non-slow test as verify runs them (500 property examples, coverage, `app/core` at 100 %).
    No step runs twice (B18 ran `make check` and the fast tests both).
  - Selected: the `slow` tests (DB, Docker, nginx) related to the diff against `main` (merge base), by the method
    D1 picks.
  - **Fallback to the full `slow` set** when the diff touches shared ground: `tests/conftest.py` or any
    `conftest.py`, `tests/_*.py` helpers, `pyproject.toml`, `uv.lock`, `migrations/`, `app/shared/`,
    `app/entrypoints/`, `docker-compose*`, `infra/`. The plan confirms or trims this list (each entry with why).
  - Always selected when their ground changes: `tests/contract` when `contracts/` changes, `tests/ingress` when
    `infra/deploy/nginx/` changes, `tests/meta` when `tools/`, `tests/meta/` or a route changes.
  - Prints what it picked and why (changed file → test file), so the report can quote it.
- **Perf where it matters.** `tools/perf.py` gets a test-selection option (e.g. `--select <nodeids or paths>`), and
  the gate runs `make perf AB=main` on the related `perf` tests only when the diff touches CLAUDE.md's perf paths
  (`app/modules/bids`, `app/modules/registrations`, the engine, `app/entrypoints/gateway.py`, `app/modules/live`,
  the webhook) or the HTTP stack in front of them (`app/entrypoints/api.py`, its middlewares). Never at the same time
  as the pytest step (timing guards fail under load). `tools/perf.py`'s battery and load refusals stay.
- **B13a's timing list:** the bounds in `tests/meta/timed_in_verify.py` were measured under a loaded full
  `make verify`; the plan says whether a smaller selection changes that (it should only lower the load).
- **The rules updated** (the owner approves the wording at the gate): CLAUDE.md "Commands" (the new target) and "How
  to work" (which gate a task runs); `.claude/commands/task.md` step 4 (the gate), step 6 and chain mode's merge rule
  ("merge when the gate is green, perf ran where required, no BLOCKER or MAJOR"); `.claude/commands/pm.md`'s merge
  rule; `.claude/agents/project-lead.md`'s gate lines (the `scope` brief's `GATES:` line).
- **When the full `make verify` still runs** (D2): the owner decides at this task's gate.

## Acceptance criteria (draft, for the plan to confirm)
1. The gate's selection is a pure function of the changed paths (and the import graph or the testmon data, per D1),
   with unit tests: a change under `app/modules/<m>` selects the tests that import `<m>` (directly or through
   another module's interface); a shared-ground path selects the full `slow` set; a docs-only diff selects no `slow`
   test.
2. Replayed on B18's diff (`26f3677..c41e52f`), the selection holds every test file B18's hand-picked gate ran
   (report "Gates") or names each one it leaves out and why; the same on one more merged task's diff the plan
   names (one that touched money or the engine).
3. On a typical task diff (B18's) the gate runs in about 15 minutes on AC power, measured, with each step's time in
   the table.
4. `tools/perf.py`'s selection option: a test that it passes the selection to both sides of an A/B; the gate calls
   it only for the perf paths and the HTTP stack (a test on the path rules).
5. A red step makes the gate exit non-zero after every step ran (as `tools/gate.py` does today).
6. The rules files say which gate a task runs and when the full `make verify` runs (D2), in the owner's approved
   words.

## Open decisions (the owner's, at the plan gate)
- **D1 — how tests are picked.** A: the import graph (grimp, already in `uv.lock` behind import-linter; it becomes a
  direct dependency): changed modules → the test files that import them, transitively. B: pytest-testmon (a new
  dependency; picks by recorded coverage; keeps a `.testmondata` file that must match `main`; `addopts` has
  `-p no:cacheprovider`). C: a kept map of path globs → test folders. The plan says why for the one it proposes.
- **D2 — when the full `make verify` still runs.** E.g. before the demo, before a paid flag goes ON in a deployment,
  on a shared-ground change (the fallback already does), every N merges, or only by the owner's call.
- **D3 — chain mode's merge rule** with the scoped gate: merge on a green scoped gate, or also require a full
  `make verify` for some paths (money, migrations).
- **D4 — names.** A: a new target (e.g. `make gate`) and `make verify` stays the full gate. B: `make verify` becomes
  scoped and the full one is renamed (e.g. `make verify-all`).

## Not in this task
- Changing what `make check`, `make load` or `make chaos` run. Moving tests between markers.
- Making `make verify` itself faster.

## Gates
This task touches `tools/`, `Makefile`, the rules files and tests; no money, clock or contract path. The plan says
whether its own gate is one full `make verify` (the selection is new, so a full run compares with it) or the new
gate on itself. No `make perf` (no perf path). Review: none required by path; the plan may ask concurrency-clock to
read the perf-selection rule.
