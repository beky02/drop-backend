# B13b plan — the change-scoped gate

**auto-approved** (chain mode: `/pm` started this session; the owner's answers of 25 Nov 2026, given through `/pm`,
count as the gate answers). No open decision is left; the readings below state how the plan applies the answers.

## The owner's answers (25 Nov 2026, through `/pm`)
- **D1** = the import graph plus path rules, with grimp (already in `uv.lock` behind import-linter; a direct dev
  dependency at the locked 3.20). A test counts for a changed module m only if it imports m directly or through
  another module's `interface.py`; the walk stops at `app.entrypoints`. Path rules for ground that isn't Python:
  `contracts/` → `tests/contract`, the nginx template/infra → `tests/ingress`, `tools/` → `tests/meta`. The
  plan handles what the cut misses (criterion 2).
- **D2** = the full `make verify` runs only at the owner's word. BACKLOG §3's "full `make verify` on main after
  B18" stays owed, at the owner's word.
- **D3** = chain mode merges on a green `make gate`, plus perf where the perf paths require it, and no open
  BLOCKER or MAJOR.
- **D4** = a new `make gate`; `make verify` stays the full run.
- **Fallback list** = only `tests/conftest.py`, `pyproject.toml`, `uv.lock`, `migrations/`, `docker-compose*`
  run every slow test. `app/shared/*`, `app/entrypoints/*`, `tests/_*.py` resolve file by file through the graph;
  a folder's own `conftest.py` selects that folder; `infra/` narrows to `infra/deploy/` plus the compose files.
- **This task's gate** = `make gate` on its own diff, the grimp line in `pyproject.toml`/`uv.lock` counted as no
  code change (same locked version); then one timed run on a past merged diff this plan names. No full
  `make verify`, no `make perf`.
- **Rules wording** pre-approved for: CLAUDE.md "Commands" and "How to work" (the B13 perf trigger gains the HTTP
  stack), `.claude/commands/task.md` steps 4, 6 and chain mode, `.claude/commands/pm.md`'s merge rule,
  `.claude/agents/project-lead.md`'s GATES line. Only wording that states these answers and the perf-path list.

## How the selection works (`tools/selection.py`)
`select(changed_paths, tree) -> Selection` is pure; `load_tree()` builds the `Tree` (grimp graph of `app`,
`tests`, `tools`; the slow tests by file and the perf ids from `pytest --collect-only`; the source of every `.py`
under `app/` and `tests/`). For each changed path, in this order:

1. **Every slow test** for `tests/conftest.py`, `pyproject.toml`, `uv.lock`, `migrations/*`, `docker-compose*`.
2. **A folder's `conftest.py`**: that folder's slow tests.
3. **Path rules**: `contracts/*` → `tests/contract/`, `infra/deploy/*` → `tests/ingress/`, `tools/*` and
   `tests/meta/*` → `tests/meta/`. A changed slow test file selects itself.
4. **The graph.** The unit of an `app/modules/<m>/` file is module `<m>` (CLAUDE.md's "module"); any other file
   is its own unit. A test counts if it imports a file of the unit directly, or imports another module's
   `interface.py` whose walk reaches the unit. **The walk** (reading of "through another module's
   interface.py"): from the interface into its module's files, from those into the interfaces they import and
   those modules' files, and so on; a file in `app/shared`, `app/core` or an adapter is reached when a module
   file imports it and ends the walk there; `app.entrypoints` is never entered, and neither is a test helper.
   *Why the walk ends at shared files:* every module reaches `app/shared/db.py`, which imports `config.py`, which
   imports `app/core/schedule.py`; a walk through them selects ~60 % of the slow tests for any `config.py` or
   `app/core` change (B18 replay: 69 files instead of 38).
   **Test code** (`tests/**/_*.py` helpers, `tools/`): also counts for the tests that import it through other
   helpers, and for the tests that ask for a fixture a `conftest.py` imports from it (`clean_db`, `api`, `pay`…
   are used by name, not imported).
5. **Routes** (the cut's miss, reading (d)): a changed `app/modules/<m>/` file also selects the slow tests that
   name one of `<m>`'s routes (`/v1` + the `APIRouter` prefix + each `@router.<method>` path, parsed from the
   source): in the test's own source, or in a helper function, class or constant it imports or asks for as a
   conftest fixture, or one that those name (helper symbols, through helpers). So a bid-path change selects the
   tests that bid through `tests._bidders.post_bid` but not those that only import `live_drop` from it.
6. **Data a module reads** counts as that module: `infra/postgres/*` → `tests/_db.py` (reading 2).
7. Anything else (docs, READMEs, `.claude/`, `CLAUDE.md`, `Makefile`, `.env.example`) selects no slow test; the
   non-slow tests always run.

**Perf** only when a changed `.py` file is on a perf path: the perf tests that steps 2–6 reach from those files,
and for the HTTP stack the perf tests that time an HTTP answer. Perf paths (CLAUDE.md's list, as globs, reading
3): `app/modules/bids/*`, `app/modules/registrations/*`, the engine `app/entrypoints/engine.py` and what it runs
`app/modules/lifecycle/*`, the gateway `app/entrypoints/gateway.py` and `app/modules/live/*`, the webhook
`app/modules/topups/webhooks.py` and its route `app/modules/topups/router.py`; the HTTP stack
`app/entrypoints/api.py` (RawPathGuard, SurfaceGuard, GuardedCORSMiddleware, ResponseHeadersMiddleware) and
`app/shared/logging.py` (RequestIdMiddleware; ProxyHeadersMiddleware is uvicorn's). The HTTP stack's perf tests
(the owner's example): `test_bid_perf.py::test_bid_http_p95_reported` and the two `test_b09d_flood` honest-bid
tests. A perf path no perf test reaches: the step is skipped and says so. A full slow set doesn't widen perf.

**Overrides, printed in the selection:** `--not-code PATH` (`make gate NOT_CODE=…`) counts a changed path as no
code change, for one run, at the owner's word (this task's own run); `--extra TEST` (`EXTRA=…`) adds slow tests
the task's description points at, which the graph can't see (reading (d)); `--no-perf` (`PERF=0`) prints the perf
tests and doesn't run them, and then the gate is red ("perf required, not run"): a gate without its required
perf is not a merge gate. `--dry-run` (`DRY=1`) prints the selection and the steps.

## The gate (`make gate` → `python -m tools.gate --scoped`)
Steps in this order, each once, every step runs, then one table (as `make verify`): ruff, ruff format, mypy,
import-linter, contract drift, `make golden`, bandit, pip-audit, **fast tests** (`-m "not slow and not perf and not
load and not chaos"`, 500 property examples, `--cov --cov-fail-under=100`: app/core at 100 % from the fast tests
alone, as B18's run showed), **slow tests** (`-m "slow and not perf and not load and not chaos"` on the selected
files, no coverage; all of them on a fallback; skipped when none), **perf** (`python -m tools.perf --ab main
--rounds 2 --select <ids>` when required; after pytest, never alongside). junit files `build/gate-fast-junit.xml`
and `build/gate-junit.xml`, so `build/verify-junit.xml` stays verify's. The diff: the working tree (untracked files
included) against its merge base with `main`; `DIFF=A..B` replays a past range.

**B13a's timing list** stays valid: the bounds were measured under a loaded full `make verify`; the gate runs
the same tests serially, the slow ones without coverage, so the load can only be lower. `timing_scan --measured`
checks only what ran, so the margins are re-measured with `DROP_MEASURE_DEADLINES=1 make verify`, as today.

## Acceptance criteria → tests and evidence
| # | Criterion | Evidence |
|---|---|---|
| 1 | Selection is a pure function with unit tests: a module change selects its importers and interface users; a shared-ground path selects every slow test; a docs-only diff selects none | `tests/unit/test_selection.py`: `test_direct_import_of_any_file_of_the_module`, `test_through_another_modules_interface`, `test_walk_ends_at_a_shared_file`, `test_walk_never_enters_entrypoints_or_helpers`, `test_entrypoint_file_selects_its_direct_importers`, `test_shared_ground_selects_every_slow_test`, `test_docs_only_selects_no_slow_test`, `test_folder_conftest_selects_its_folder`, `test_path_rules`, `test_helper_change_reaches_through_helpers_and_fixtures`, `test_route_rule_own_source_and_helper_symbols`, `test_route_pattern_*`, `test_routes_parsed_from_a_router`, `test_data_read_by_a_helper`, `test_not_code_and_extra_are_printed`, `test_api_prefix_matches_the_app` |
| 2 | B18's replay holds every file its hand-picked gate ran or names each left out and why; same on B09l (money, bid path) | report "Replays": B18 (`26f3677..c41e52f`) as is (every slow test: `tests/conftest.py`) and with `tests/conftest.py` counted as no change, against the file list of B18's own gate script (found in that session's scratchpad: `b18_gate.sh`, not a rebuild); B09l (`5221653..dfec354`) on dfec354's tree (a worktree), with its changed slow test files as the floor |
| 3 | On a typical task diff the gate runs in about 15 minutes, each step timed | report "Timed run": `make gate DIFF=5221653..dfec354 PERF=0` on AC power, the table; reading (a) |
| 4 | `tools/perf.py --select` passes the selection to both sides of an A/B; the gate calls perf only for perf paths and the HTTP stack | `tests/unit/test_perf_tool.py::test_select_runs_the_same_ids_on_both_sides`, `::test_select_matching_nothing_refuses`; `tests/unit/test_selection.py::test_perf_only_for_perf_paths`, `::test_http_stack_selects_the_http_perf_tests`, `::test_readme_on_a_perf_path_needs_no_perf` |
| 5 | A red step makes the gate exit non-zero after every step ran | `tests/unit/test_gate.py::test_scoped_steps_in_order_once_each`, `::test_scoped_gate_runs_every_step_after_a_failure`, `::test_perf_required_but_not_run_is_red`, `::test_skipped_steps_are_ok_and_say_why` |
| 6 | Rules files say which gate a task runs and when the full `make verify` runs | the diff in the report; `tests/meta/test_b13_gate.py::test_claude_md_names_make_gate_and_its_perf_paths` (every perf glob and HTTP-stack file named in CLAUDE.md), `::test_gate_pins_its_marks`; the B13 pins (`make perf AB=main`, `tests/meta/timed_in_verify.py`) kept |

## Files
- new `tools/selection.py`, `tests/unit/test_selection.py`
- `tools/gate.py` (the scoped step table, skipped and not-run outcomes, `--scoped`), `tests/unit/test_gate.py`
- `tools/perf.py` (`--select`), `tests/unit/test_perf_tool.py`
- `Makefile` (`gate`), `tests/meta/test_b13_gate.py`
- `pyproject.toml`, `uv.lock`: `grimp==3.20` in the dev group. **Why:** the import graph (D1); grimp is already
  installed at 3.20 behind import-linter; pinning the locked version installs nothing new.
- rules: `CLAUDE.md`, `.claude/commands/task.md`, `.claude/commands/pm.md`, `.claude/agents/project-lead.md`
- No migration, no contract change, no golden change, no `app/` change.

## Readings (the lead's scope points; none changes an owner answer)
- **(a) Criterion 3's diff.** B18's diff changes `tests/conftest.py` (the autouse flag-cache fixture), which the
  fallback list sends to every slow test, so B18 can't show the 15 minutes. The timed run is on B09l
  (`5221653..dfec354`, 30 files: wallet, bids, registrations, `api.py`, the contract, `tests/meta`), with `PERF=0`
  (it touches perf paths; the owner said no perf inside the timed run). B09l is a wide diff for this repo (the bid
  path, the wallet and the HTTP stack at once), so its time is near the top of what a task sees; the report also
  gives the selection sizes of the last merges.
- **(b) B18's hand pick.** Its gate script survives in the B18 session's scratchpad; the replay uses its file
  list. Its DB step ran all of `tests/contract`, `tests/ingress`, `tests/meta` (fast tests too); the replay
  compares slow files.
- **(c) This task's own run** passes `NOT_CODE="pyproject.toml uv.lock"`; the gate prints it; nothing in the
  rules makes it standing.
- **(d) HTTP-level tests.** The route rule (step 5) brings in the tests that drive a module only over HTTP. What
  it can't see: a change to the HTTP stack's middlewares reaches every HTTP answer, and no import or route ties a
  test to it (B18's header tests). Those are named in the replay; the task's author adds them with `EXTRA=` when
  the task is about them; the full `make verify` at the owner's word catches the rest.

## Doc conflicts and gaps (listed, not picked silently)
1. Spec criterion 3 (B18's diff in ~15 min) vs the fallback list (`tests/conftest.py` → every slow test): reading
   (a).
2. `infra/`: the owner narrowed it to `infra/deploy/` plus the compose files, and the lead read `infra/postgres/`
   as read by no test. But `tests/_db.py:136` reads `infra/postgres/init/01-roles.sql` into every test database.
   The plan maps `infra/postgres/*` to what `tests/_db.py` selects (file by file through the graph, as the owner
   said for `tests/_*.py`); it adds no full fallback. `infra/README.md` selects nothing.
3. CLAUDE.md names "the engine" and "the webhook" without paths: the globs above are the plan's reading
   (`app/modules/lifecycle/*` for what the engine runs, the close the close-latency perf tests time).
4. The spec's "WS schema checks where verify runs them": inside pytest. Schema validity is fast (always runs);
   messages vs schema (`test_b08_ws_messages_match_schema`) is slow (when selected). `make golden` isn't a verify
   step; the gate adds it.
5. Lines that say `make verify` beyond the approved spots: `.claude/agents/project-lead.md:37–39` ("Both are
   required before a report"), `.claude/commands/pm.md:14–15` (two `make verify` runs fail each other: still
   true, and true of two gates). The plan rewords pm.md's merge lines (:17, :28–29) as its merge rule, and leaves
   project-lead.md:37–39 for the owner (an ask in the report, it doesn't block).
6. B13a's plan named its follow-up 1 "B13b" (`docs/tasks/B13a/plan.md:72`, `:155`); the ID is this task's. At
   close that follow-up gets a §4 row as B13c.

## Gates (this task)
- `make gate NOT_CODE="pyproject.toml uv.lock"` on B13b's diff: static steps, fast tests, `tests/meta`'s slow file,
  `tests/unit`'s slow test if reached; no perf path.
- Then once, timed: `make gate DIFF=5221653..dfec354 PERF=0` (criterion 3).
- No full `make verify`, no `make perf` (the owner's word; no perf path in B13b).
- Review: none required by path. concurrency-clock reads the perf-trigger list and the "perf after pytest, never
  alongside" order, before the gate runs.
- At close (the owner's word): BACKLOG §1's ticked B17 row and §4's "### B18" heading with its five ticked rows
  go; §3's B18 row says "at the owner's word"; README "Next up" names B18a; B13a's follow-up 1 becomes B13c.

## Risks
- **Under-selection** stays possible (HTTP-stack tests, anything reached only through `app.entrypoints`, a
  helper used by attribute through an object): misses pile up until a full `make verify`, which now runs only at
  the owner's word. The report lists what the replays miss.
- **Bid-path diffs are large**: the route rule finds ~50 tests that bid through `post_bid`, so a bid-path change
  selects 1,200–1,550 slow tests; the timed run says whether that fits.
- **Four of the last five merges** touched `tests/conftest.py` or `pyproject.toml`: they would run every slow
  test (no coverage: shorter than `make verify`, not 15 minutes).
- `tools/perf.py`'s `pytest_argv` refuses an empty list; `--select` matching nothing refuses (exit 2), and the
  gate skips perf when nothing is selected.
