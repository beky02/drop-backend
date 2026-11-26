# B13b report — the change-scoped gate

**Branch:** `task/B13b` from main `747b297`. **Gate answers:** the owner's D1–D4, the fallback list, this task's own
gate and the rules wording, given up front through `/pm` (25 Nov 2026; plan "The owner's answers"). **Contract:**
unchanged. **Golden:** unchanged. **Migration:** none. **App code:** none. **New dependency:** `grimp==3.20` in the
dev group, for the import graph `make gate` selects by. It was already installed at 3.20 behind import-linter;
`uv.lock` changes by two lines (grimp listed as a direct dev dependency) and no package version moves.

## What changed

- **`make gate`** (`tools/gate.py --scoped`, the Makefile): ruff, ruff format, mypy, import-linter, contract drift,
  `make golden`, bandit, pip-audit, then every fast test as verify runs them (500 property examples,
  `--cov-fail-under=100` on app/core), then the slow tests the diff reaches (no coverage), then
  `tools/perf.py --ab main --rounds 2 --settle 180 --select <ids>` when a perf path changed. Every step runs, then one
  table with each step's time. A step with nothing to do is "skipped" and says why; a required perf that doesn't run
  is red (`PERF=0`, a replayed range, or no perf id collected). It prints what it picked and why (changed file →
  test file). Its junit files are `build/gate-fast-junit.xml` and `build/gate-junit.xml`, so verify's stays its own.
  Options: `EXTRA=` adds tests, `DIFF=A..B` replays a range, `BASE=`, `DRY=1` only prints, and `NOT_CODE=` counts a
  path as no code change for one run, at the owner's word.
- **`tools/selection.py`** (new): a pure `select(changed, tree)`, and `load_tree` to read the repo. Its rules:
  - **Fallback:** the owner's list runs every slow test; a folder's own `conftest.py` runs that folder.
  - **Path rules:** `contracts/` → `tests/contract`, `infra/deploy/` → `tests/ingress`, `tools/` and `tests/meta/`
    → `tests/meta`. `infra/postgres/` counts as `tests/_db.py`, which reads it.
  - **The import graph** (grimp over `app`, `tests`, `tools`): a test counts if it imports a file of the changed
    module, or imports another module's `interface.py` whose walk through modules reaches it. A shared, core or
    adapter file ends the walk; `app.entrypoints` and test helpers are never walked through. Test code
    (`tests/**/_*.py`, `tools/`) also counts through other helpers, and for the conftest fixtures it hands out.
  - **The route rule**, for what the cut misses: a changed `app/modules/<m>/` file selects the tests that name one
    of `<m>`'s routes, in their own source or through a helper function, class or fixture they use.
  - **Perf** (after concurrency-clock's review): a perf-path file reaches the perf tests whose whole import
    closure holds it, with no cuts, plus the entrypoints their test code starts as processes. The HTTP stack
    reaches `HTTP_PERF` only (the owner's example, plus three HTTP-timed wallet-wait tests); `logging.py` also
    reaches the engine's and the gateway's perf tests. A perf path nothing reaches runs every perf test.
- **`tools/perf.py`:**
  - `--select <ids or files>` runs only those perf tests, on both sides of the A/B. A name that matches no perf
    test refuses (exit 2), as an empty collection does.
  - `--settle <s>` first waits, bounded, for the 1-minute load to fall to 4 or below.
- **The rules** (diff below): CLAUDE.md "How to work" and "Commands", `.claude/commands/task.md` steps 4 and 6
  and chain mode, `.claude/commands/pm.md`'s merge lines, `.claude/agents/project-lead.md`'s GATES line.

## Replays (criterion 2)

Each replay ran `tools/selection.py` on the diff's own tree (a throwaway worktree at the range's end, the module
copied in), so the graph, the routes and the collected tests are those of that commit.

### B18 (`26f3677..c41e52f`, 39 files)
- **As is:** every slow test (114 files, 1,882 tests), because `tests/conftest.py` changed (the autouse
  flag-cache fixture). So the selection holds all 39 slow files B18's own gate ran. That gate's script survives in
  the B18 session's scratchpad (`b18_gate.sh`): its DB step ran 39 slow files, 775 slow tests (plus the fast tests
  of `tests/contract`, `tests/meta` and `tests/integration/test_bid_round_trips.py`, which `make gate` runs in its
  fast step).
- **With `tests/conftest.py` counted as no change** (to see what the graph alone would miss): 38 files, 570 tests.
  23 of the 39 hand-picked files are in it; 15 it selects that the hand pick left out (`app/core/schedule.py`
  through the lifecycle, drops, claims, notifications and bids interfaces; `app/shared/config.py` imported by
  `test_db_helpers.py` and `test_free_tokens.py`). The 16 it leaves out, and why the hand pick took them:

| Left out | Slow tests | Why B18 ran it | Why the gate doesn't reach it |
|---|---|---|---|
| `concurrency/test_bid_wallet_wait.py` | 6 | asserts Retry-After through the response-headers middleware | the HTTP stack: no import or route ties a test to `api.py`'s middlewares |
| `integration/test_auth_api.py` | 32 | asserts the headers (Cache-Control, X-Request-ID) | the HTTP stack |
| `integration/test_b09_review_reconcile.py` | 13 | asserts the headers | the HTTP stack |
| `integration/test_db_unreachable.py` | 8 | asserts Retry-After on the 503 | the HTTP stack |
| `integration/test_live_ticket_api.py` | 10 | asserts the headers | the HTTP stack |
| `integration/test_payment_webhook.py` | 38 | asserts the headers | the HTTP stack |
| `integration/test_public_log_api.py` | 22 | asserts Cache-Control | the HTTP stack |
| `integration/test_rate_limits.py` | 22 | asserts Retry-After | the HTTP stack |
| `integration/test_review_fixes.py` | 6 | asserts the headers | the HTTP stack |
| `integration/test_support_api.py` | 37 | asserts the headers | the HTTP stack |
| `integration/test_wallet_api.py` | 21 | asserts the headers | the HTTP stack |
| `integration/test_admin_drops_api.py` | 62 | admin create checks the phases (`validate_phases` moved into `config.py` / `app/core/schedule.py`) | reaches `config.py` only over HTTP, through the admin route; the route rule follows a changed module's own routes, not those of every module that imports a shared file |
| `integration/test_admin_lifecycle_api.py` | 37 | the same (admin create) | the same |
| `integration/test_join_api.py` | 31 | admin create and join (`AppResources`) | the same, and `AppResources` is `api.py` |
| `integration/test_bids_api.py` | 54 | the flag-cache fixture, the phases | the fixture is `tests/conftest.py` (the fallback on the real diff); the phases as above |
| `integration/test_b09d_webhooks.py` | 17 | the statement count (the autouse fixture's query) | `tests/conftest.py` (the fallback on the real diff) |

So on B18's real diff nothing is missed (the fallback), and without the conftest change the misses are two kinds:
the HTTP stack's middlewares (11 files) and a shared file reached only over another module's route (4 files).
The handling: `EXTRA=` for the task's author when the task is about them (B18's was), the HTTP stack's perf tests
on every `api.py` change, and the full `make verify` at the owner's word.

### B09l (`5221653..dfec354`, 30 files: wallet, bids, registrations, `api.py`, the contract, `tests/meta`)
- No fallback path. 85 of 110 slow files, 1,430 tests (on dfec354's tree; 88 files and 1,545 tests on today's).
- **The floor holds:** every slow test file B09l changed is selected (`concurrency/test_bid_wallet_wait.py`,
  `test_join_concurrency.py`, `test_join_wallet_wait.py`, `contract/test_b09j_bodies.py`,
  `integration/test_reports.py`). `integration/test_b15_clock_step.py` and `test_bid_round_trips.py` (in the
  lead's floor) have no slow test: the fast step runs them. `test_gateway_fanout_load.py` and `test_bid_perf.py`
  hold only perf tests there: perf selects them.
- **Perf:** before the review fix, 16 of the 18 perf tests (the bid path, the HTTP stack, the registrations' wallet
  wait), not the two reconcile perf tests. After it, all 18 (the timed run's selection): `bids/service.py`'s closure
  reaches every perf file through `app.entrypoints.api`.
- **Not selected:** 25 files that test what B09l didn't change: auth (`test_auth_api.py`,
  `test_auth_concurrency.py`, `test_consent_gate.py`), users and preferences, limits and break, the audit, the
  worker queue, migrations and roles, the outbox relay, the engine leader, gateway sessions, idempotency, free
  tokens, `test_live_ticket_api.py`, `test_review_fixes.py`, `test_db_helpers.py`, `test_containers_smoke.py`.

## Selection sizes of recent merges (today's tree)

`python -m tools.selection --diff <range>`, with and without the paths that ran every slow test. Today: 115 slow
files, 1,883 slow tests, 18 perf tests.

| Task | Range | Files | As merged | Without its fallback paths | Perf tests (before the review fix) |
|---|---|---|---|---|---|
| B18 | `26f3677..c41e52f` | 39 | every slow test (`tests/conftest.py`) | 38 files, 570 tests | 3 |
| B17 | `52d8ed6..07b22d6` | 27 | every slow test (`tests/conftest.py`) | 22 files, 252 tests | 3 |
| B12 | `91845d5..940a203` | 74 | every slow test (`pyproject.toml`) | 97 files, 1,604 tests | 14 |
| B09l | `5221653..dfec354` | 30 | 88 files, 1,545 tests | — | 16 |
| B13a | `066d181..60cd8b2` | 41 | every slow test (`pyproject.toml`, `tests/conftest.py`) | 22 files, 167 tests | 0 |
| B15 | `396db4a..107fecf` | 16 | 67 files, 1,229 tests | — | 16 |
| B14 | `e5bb207..91a576c` | 7 | 25 files, 392 tests | — | 0 |
| B13 | `4314c1d..70daeb1` | 26 | every slow test (`pyproject.toml`) | 9 files, 55 tests | 0 |
| B09c | `a071179..d2b5038` | 26 | 100 files, 1,681 tests | — | 16 |

The perf column is from before the review fix. Since then a module perf path reaches all 18 perf tests, the same
set `make perf AB=main` ran before B13b. What the table shows:
- **Bid-path and money diffs** (B09l, B15, B09c) select 1,200–1,700 slow tests. About 50 test files bid over HTTP
  through `tests._bidders.post_bid` or the claims and public-log helpers, and the route rule finds them.
- **Narrow diffs** select a few hundred.
- **Five of the last nine merges** touched `tests/conftest.py` or `pyproject.toml`, so they would have run every
  slow test.

## Reviews

**concurrency-clock**, asked by the plan to read the perf trigger and the order of the steps, on `a56f898`. It
re-read the fixes on `ffdcb28`. The verdict on sequencing: within one gate, perf never runs alongside pytest
(`run_all` blocks on each step, and perf is last).

| # | Finding | Status |
|---|---|---|
| BLOCKER 1 | `app/entrypoints/engine.py` and `gateway.py` reached no perf test (started as processes, reached through helpers), so the gate skipped perf and stayed green | **closed** `ffdcb28`. Perf reach is each perf file's whole closure plus the entrypoints its test code starts (`STARTED`). A perf path nothing reaches runs every perf test. A perf path with no perf id is red (`013b334`). `test_every_perf_path_reaches_its_perf_tests` pins the pairs on the real tree |
| MAJOR 2 | lifecycle missed close latency; registrations missed the bid perf tests | **closed** `ffdcb28` (the same fix) |
| MAJOR 3 | the code inside the bid transaction (drops, wallet, limits, flags, free_tokens, users, `shared/db.py`, outbox, idempotency) is on no perf path | **open, your call:** CLAUDE.md's B13 list ("the bid path (`app/modules/bids`, `app/modules/registrations`)") is narrower than the bid transaction. With the closure reach, the fix is the list alone |
| MAJOR 4 | `ratelimit.py` (the webhook's QueuedCap, the bid route's limit) and `json_body.py` are left out of the HTTP stack; three wallet-wait tests time HTTP bids | **closed** `ffdcb28`: both added to `HTTP_STACK` and CLAUDE.md (`dd23943`), the three ids added to `HTTP_PERF` |
| MAJOR 5 | a migration or a `uv.lock` bump never triggers perf | **open, your call** (CLAUDE.md doesn't list them) |
| MINOR 6 | a changed perf test or perf helper never runs | **named, not run:** the selection prints "a changed perf test file" / "test code perf tests use … not run (no perf path changed)"; running them is a change to the trigger, your call |
| MINOR 7 | the reconcile's own files (`topups/reconcile.py`, `worker.py`'s `reconcile_topups`, `repo.py`'s claim, `adapters/telebirr/signing.py`) aren't perf paths | **open, your call** (payments are phase 2) |
| MINOR 8 | the outbox relay (commit → broadcast, the fanout's p95) isn't a perf path | **open, your call** |
| MINOR 9 | perf starts while the load is still up after the slow tests; nothing reads the numbers before a merge | **partly closed:** `--settle 180` (`ffdcb28`). Open, your call: red on a loaded run, a bound against main, or chain mode stopping for you when perf ran |
| NIT 10 | a deleted perf-path file reached nothing | **closed:** every perf test |
| NIT 11 | `DIFF=` would time the working tree, not the range | **closed:** perf refuses (red) on a replay |
| re-read MINOR | `logging.py` narrowed to the HTTP perf tests, though every process logs through it | **closed** `013b334`: it also reaches close latency and fanout |
| re-read MINOR | every module perf path now runs all 18 perf tests (~15–20 min of A/B) | **left as is:** it is what `make perf AB=main` ran before B13b. A cut (not following `tests._api` → `app.entrypoints.api` for perf) is an option for you |
| re-read NIT | the real-tree pairs test is `slow`, so it re-runs only when `tools/` or `tests/meta` changes | left |
| Q3 | nothing stops another session's gate, verify or reviewer from overlapping perf | **open, your call:** a lock in `build/` shared by verify, gate, perf, load and chaos |

No BLOCKER is open. **Two MAJORs are open, and both are yours to decide:** MAJOR 3 and MAJOR 5 would widen CLAUDE.md's
perf-trigger list beyond the wording you approved. B13b doesn't make them worse: before B13b, a wallet-only change
or a migration didn't require `make perf` either.

## Deviations from the plan
- **Perf reach** uses each perf test file's whole import closure, not the slow tests' rules (BLOCKER 1, MAJOR 2).
  So a module perf path runs all 18 perf tests, as before B13b. The HTTP stack keeps the owner's narrow list.
- **The HTTP stack** gained `app/shared/ratelimit.py` and `app/shared/json_body.py`, and `HTTP_PERF` gained three
  `test_bid_wallet_wait.py` tests (MAJOR 4). CLAUDE.md's perf paths name both files (the meta pin requires it). The
  owner's example said an `api.py` change reaches "only" the three HTTP tests; it now reaches six. The three added
  tests time HTTP bids through the same middlewares.
- **A perf path nothing reaches** runs every perf test instead of skipping (the plan said "skipped and says so").
  A perf path with no perf id is red. `DIFF=` refuses perf.
- **Perf waits, bounded, for the load** (`--settle 180`).
- **The plan's "fallback list" reading of `infra/postgres/`** is as planned (it counts as `tests/_db.py`).

## Found in passing (not this task's)
- **Two DB test files carry no `slow` mark:** `tests/integration/test_wallet_wait.py` (10 tests, the `pay` fixture)
  and `tests/integration/test_bid_round_trips.py` (1). They run in every fast step and in `make check`, so `make check`
  needs Docker. No test is missed: the gate's fast step runs them. A meta test could require `slow` on every test
  that asks for a DB fixture.

## Gates
- **`make gate NOT_CODE="pyproject.toml uv.lock"` on B13b's diff, `dd23943`, AC power:** green, 171 s. The selection
  printed `pyproject.toml` and `uv.lock` as "counted as no code change (--not-code)", at the owner's word (the
  grimp line, same locked version). The first run on `013b334` was red at its fast step: the new meta pin found
  CLAUDE.md not yet naming `ratelimit.py`, which the gate had just gained. Fixed in `dd23943`.

| Step | Result | Time |
|---|---|---|
| ruff, format, mypy, import-linter, contract drift, golden, bandit, pip-audit | ok | 4.2 s |
| fast tests (500 property examples, coverage) | 2,821 passed, 1 skipped, 17 xfailed; app/core 100 % | 153.6 s |
| slow tests: `tests/meta/test_b13_gate.py` (the new real-tree perf-reach test), `tests/meta/test_gates_catch_violations.py` | 6 passed | 12.8 s |
| perf | skipped: no perf path changed | — |
| **Total** | **all passed** | **171 s** |

- **The timed run (criterion 3):** `make gate DIFF=5221653..dfec354 PERF=0` (B09l), on `dd23943`, AC power. The
  1-minute load was 4–8 for the first half of the run, with another session's Playwright run (headless Chromium,
  node) on the machine, and 2–3 after that. Selected: 89 of 115 slow files, 1,546 tests (each file and why in
  `build/b13b-gate-b09l.log`); perf required, 18 tests.

| Step | Result | Time |
|---|---|---|
| ruff, format, mypy, import-linter, contract drift, golden, bandit, pip-audit | ok | 4.5 s |
| fast tests | 2,821 passed, 1 skipped, 17 xfailed; app/core 100 % | 147.2 s |
| slow tests | 1,545 passed, 1 skipped (the smoke test, which needs `DROP_SMOKE=1`), 0 failed | 1,438.2 s |
| perf | NOT RUN: required (18 tests), not run (PERF=0): red, as designed | — |
| **Total** | **every test green; exit 1 for the perf not run** | **1,590 s (26.5 min)** |

  **Criterion 3 is not met on this diff:** 26.5 minutes, not about 15. The slow step's tests took 688 s; their
  fixtures took the other ~750 s (per test 0.93 s against B18's 0.52 s under a lower load). The time by folder:
  concurrency 184 s of calls, integration 396 s, contract 96 s. The largest file is `test_bid_soak.py` (66 s). On
  a quiet machine at B18's rate this selection would be about 13 minutes of slow tests and 16 in all (an
  estimate, not measured). A diff that selects up to ~700 slow tests (B14, B17, B13a, B13 above) fits in 15
  minutes at the loaded rate. B09l is the bid path, the wallet and the HTTP stack at once, and the gate selects
  most of the suite for it. The cut that would bring it near 15 minutes is to drop the route rule's helper
  symbols (−22 files, −427 tests on B09l). That would also drop the tests that bid over HTTP through
  `post_bid`. I left the rule in; it is your call (asks).
- **Not run, at the owner's word:** the full `make verify` and `make perf` (B13b touches no perf path). BACKLOG §3's
  full `make verify` on main after B18 stays owed, at the owner's word (D2).
- **Reviews:** concurrency-clock, before the gates (above). No other reviewer: no money, auth, contract or privacy
  path.

## Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| 1 | The selection is a pure function with unit tests: a module change selects its importers and its interface users; a shared-ground path selects every slow test; a docs-only diff selects none | `tests/unit/test_selection.py`, 45 tests, all green in both gate runs: `test_direct_import_of_any_file_of_the_module`, `test_through_another_modules_interface`, `test_walk_ends_at_a_shared_file`, `test_walk_never_enters_entrypoints_or_helpers`, `test_shared_ground_selects_every_slow_test`, `test_docs_only_selects_no_slow_test`, `test_route_rule_own_source_and_helper_symbols`, … |
| 2 | B18's replay holds every file its hand-picked gate ran, or names each it leaves out and why; the same on B09l | "Replays": B18 as merged holds all 39 (every slow test); without the conftest change it leaves out 16, each named with its reason; on B09l the floor holds |
| 3 | On a typical task diff the gate runs in about 15 minutes, each step timed | **not met on B09l:** 26.5 min under load ("Gates"); narrow diffs fit. Each step timed in the table |
| 4 | `tools/perf.py --select` passes the selection to both sides of an A/B; the gate calls perf only for the perf paths and the HTTP stack | `test_perf_tool.py::test_select_runs_the_same_ids_on_both_sides`, `::test_select_takes_a_file_for_its_perf_tests`, `::test_select_matching_nothing_refuses`; `test_selection.py::test_perf_only_for_perf_paths`, `::test_perf_paths` (14 cases), `::test_http_stack_selects_the_http_perf_tests`, `::test_readme_on_a_perf_path_needs_no_perf` |
| 5 | A red step makes the gate exit non-zero after every step ran | `test_gate.py::test_scoped_gate_runs_every_step_after_a_failure`, `::test_perf_required_but_not_run_is_red`, `::test_a_perf_path_with_no_perf_id_is_red`; seen live: the first self-run, red at its fast step, ran every step and exited 1 |
| 6 | The rules files say which gate a task runs and when the full `make verify` runs | the diff below; `tests/meta/test_b13_gate.py::test_claude_md_names_make_gate_and_its_perf_paths`, `::test_gate_pins_its_marks`, `::test_http_perf_ids_are_perf_tests`; B13's pins (`make perf AB=main`, `tests/meta/timed_in_verify.py`) kept |

## The rules diff (the owner's pre-approved wording)
```diff
diff --git a/.claude/agents/project-lead.md b/.claude/agents/project-lead.md
index 3ae1551..7b51366 100644
--- a/.claude/agents/project-lead.md
+++ b/.claude/agents/project-lead.md
@@ -137,7 +137,9 @@ LEAVE IN THE BACKLOG:
 - <row> — <reason>
 CONTRACT: <operations and schemas, bump kind, frontend note, requests answered> | none
 SCHEMA: <new migration NNNN_<name>, tables> | none
-GATES: make verify · make perf AB=main: <required, why | not required> · load/chaos: <scenario | none>
+GATES: make gate (the slow tests the diff reaches; make verify only at the owner's word) · make perf AB=main:
+  <required (a perf path: the bid path, engine, gateway, webhook, HTTP stack), why | not required> ·
+  load/chaos: <scenario | none>
 REVIEW PANEL (expected): <ledger-money | concurrency-clock | security-privacy | contract-keeper, each with its
   reason: the paths or rules it touches> | none
 DOC CONFLICTS (for plan.md): <conflict, sources> | none
diff --git a/.claude/commands/pm.md b/.claude/commands/pm.md
index ff98190..a3e4553 100644
--- a/.claude/commands/pm.md
+++ b/.claude/commands/pm.md
@@ -14,8 +14,9 @@ Rules of the chain:
 - One task at a time, in this checkout, with no worktree: `/task` switches branches here, and two `make verify`
   runs on one laptop fail each other's timing guards. This session runs no git command and no gate while a
   task session works.
-- A task session merges its own branch into local `main` when `make verify` is green, `make perf AB=main` ran
-  where required and no BLOCKER or MAJOR is open (`/task`, chain mode). Never push.
+- A task session merges its own branch into local `main` when `make gate` is green, `make perf AB=main` ran
+  where required and no BLOCKER or MAJOR is open (`/task`, chain mode; B13b). The full `make verify` runs only
+  at the owner's word. Never push.
 - Anything that is the owner's call stops the chain: an open D-decision nobody answered, a doc conflict, a
   breaking contract change, a golden change, an open BLOCKER, a red gate after its attempts, a merge conflict.
 
@@ -26,7 +27,7 @@ Rules of the chain:
    Otherwise tell the owner what is in the way and stop.
 2. **Pick.** Launch `project-lead` with mode `next` in the foreground.
    - OPEN names a finished branch: merge it (`git merge --no-ff`, then `make check`) if its report shows a green
-     `make verify` and no open BLOCKER or MAJOR. Otherwise stop and ask.
+     `make gate` (perf where required) and no open BLOCKER or MAJOR. Otherwise stop and ask.
    - OPEN names a task in progress: it is the pick, resumed.
    - No NEXT: stop, and list the owner's asks and what is waiting.
    - The pick needs owner decisions at its gate (its spec's open D-decisions, OWNER DECISIONS, an ask that names
diff --git a/.claude/commands/task.md b/.claude/commands/task.md
index d12a7c0..c25c4bb 100644
--- a/.claude/commands/task.md
+++ b/.claude/commands/task.md
@@ -12,7 +12,7 @@ the reviewers review it. Never end a task without saying what comes next.
 
 **Chain mode.** When `/pm` started this session (its first message says so): run as `auto`, and the owner's
 answers in that message count as gate answers. Stop only where auto mode stops (below); then ask and end your
-turn, since `/pm` hears of you only when your turn ends. Step 6 merges without asking when `make verify` is
+turn, since `/pm` hears of you only when your turn ends. Step 6 merges without asking when `make gate` is
 green, `make perf AB=main` ran where required, and no BLOCKER or MAJOR is open. Never start another task. The
 first sentence of your last message is the outcome: "<ID> done, merged into main `<sha>`.", "<ID> waiting for
 you: <question>." or "<ID> blocked: <why>."
@@ -42,18 +42,21 @@ needs a breaking contract change, a golden CSV changes, or something irreversibl
    Commit `<ID>: plan`.
 3. **Implement** on branch `task/<ID>`: tests first for `app/core`, money, locking and engine code; small
    commits `<ID>: <what>`.
-4. **Verify**: run `make verify` on AC power (check `pmset -g batt`, `df -h`, `uptime` first). Fix until
-   green. If the task touches the bid path, the engine, the gateway or the webhook, also run
-   `make perf AB=main` on AC power and put the numbers in the report (B13): timing is never judged from
-   `make verify`. For changes touching wallet, registrations, bids, engine, telebirr, auth or privacy, run the
-   reviewer agents (`ledger-money`, `concurrency-clock`, `security-privacy`, `contract-keeper` as relevant;
-   the lead's panel) and address findings. Run reviewers before or after `make verify`, never alongside it:
-   they load the machine and its timing guards fail. One `make verify` on the final commit.
+4. **Verify**: run `make gate` on AC power (check `pmset -g batt`, `df -h`, `uptime` first): the static steps,
+   every fast test, the slow tests the diff reaches, and, when the task touches a perf path (the bid path, the
+   engine, the gateway, the webhook, the HTTP stack: CLAUDE.md "How to work"), `make perf AB=main` on the perf
+   tests it reaches, after pytest (B13, B13b). Fix until green. Put the gate's selection, its table and the perf
+   numbers in the report: timing is never judged from `make verify` or the gate's pytest. The full
+   `make verify` runs only at the owner's word. For changes touching wallet, registrations, bids, engine,
+   telebirr, auth or privacy, run the reviewer agents (`ledger-money`, `concurrency-clock`, `security-privacy`,
+   `contract-keeper` as relevant; the lead's panel) and address findings. Run reviewers before or after
+   `make gate`, never alongside it: they load the machine and its timing guards fail. One `make gate` on the
+   final commit.
 5. **Report** → `docs/tasks/<ID>/report.md`: what changed, criteria ↔ evidence (test output, numbers),
    deviations, follow-ups, and every gate that didn't run. Then launch `project-lead` with mode `close <ID>`
    in the foreground, and check its edits (`git diff --stat`): only `docs/tasks/BACKLOG.md`, README's Next up,
    and any new follow-up spec. Undo anything else. Commit `<ID> report`.
-6. **Finish.** Tell the owner briefly: what was built, the evidence (verify, perf), the findings fixed or
+6. **Finish.** Tell the owner briefly: what was built, the evidence (gate, perf), the findings fixed or
    left, **Next:** the lead's pick in one line, and **Your asks**. Then ask one question: "Merge `task/<ID>`
    into main?" ("Merge" / "Not yet"); in chain mode, merge when the rule above holds. On a yes:
    `git switch main`, `git merge --no-ff task/<ID> -m "Merge task/<ID>: <summary>"`, then `make check`. A
diff --git a/CLAUDE.md b/CLAUDE.md
index 60cfa7c..9d281c9 100644
--- a/CLAUDE.md
+++ b/CLAUDE.md
@@ -27,9 +27,19 @@ Read before any task: `docs/tdd.md` (technical design, v1.2 — the source of tr
 ## How to work
 - Use `/task <ID>` (see `.claude/commands/task.md`): plan → (approval) → implement → verify → report. One task = one branch = one merge into local `main` on the owner's yes.
 - The `project-lead` agent (project manager + senior backend engineer) picks, scopes and closes tasks and keeps `docs/tasks/README.md` "Next up" and `docs/tasks/BACKLOG.md`. `/next` = what's next (read-only), `/task next` = run that one here, `/pm` = run the queue, each task in its own session. `make board` is the state of every task, worked out from git.
+- **Every task's gate is `make gate`** (B13b): the static steps, every fast test, the slow tests the diff against
+  `main` reaches (`tools/selection.py`: the import graph, the routes, the path rules; every slow test when the diff
+  touches `tests/conftest.py`, `pyproject.toml`, `uv.lock`, `migrations/` or `docker-compose*`), and perf on perf
+  paths. It prints what it picked and why, and the report quotes it. The full `make verify` runs only at the
+  owner's word. Chain mode merges on a green `make gate`, perf where the perf paths require it, and no open
+  BLOCKER or MAJOR.
 - **Timing is measured by `make perf`, not `make verify`** (B13). A task that touches the bid path
-  (`app/modules/bids`, `app/modules/registrations`), the engine, the gateway (`app/entrypoints/gateway.py`,
-  `app/modules/live`) or the webhook runs `make perf AB=main` on AC power before its report, and the report carries
+  (`app/modules/bids`, `app/modules/registrations`), the engine (`app/entrypoints/engine.py`,
+  `app/modules/lifecycle`), the gateway (`app/entrypoints/gateway.py`, `app/modules/live`), the webhook
+  (`app/modules/topups/webhooks.py`, `app/modules/topups/router.py`) or the HTTP stack in front of them
+  (`app/entrypoints/api.py` and its middlewares, `app/shared/logging.py`, `app/shared/ratelimit.py`,
+  `app/shared/json_body.py`) runs `make perf AB=main` on AC power on
+  the perf tests the change reaches (`make gate` does, as its last step, after pytest), and the report carries
   the numbers. A new clock read or deadline in a test (B13a) is marked `perf` (or `load` / `chaos`: B12, run only
   by `make load` / `make chaos`), or is listed in
   `tests/meta/timed_in_verify.py` with its bound and the worst seen under a loaded `make verify`, at least 4× apart:
@@ -43,7 +53,8 @@ Read before any task: `docs/tdd.md` (technical design, v1.2 — the source of tr
 ## Commands
 - `make dev` — docker compose (postgres, redis, telebirr-mock) + api, gateway, engine, worker with reload
 - `make check` — ruff, mypy (strict) on changed files, unit tests, golden tests, import-linter (~5 s)
-- `make verify` — full gate: all tests but `perf`, `load` and `chaos` (incl. Testcontainers integration + concurrency), contract drift, WS schema, invariants, bandit/pip-audit. Every step runs even after one fails, then a table (`tools/gate.py`)
+- `make gate` — the change-scoped gate, every task's gate (B13b): ruff, mypy, import-linter, contract drift, `make golden`, bandit/pip-audit, every non-slow test as verify runs them (500 property examples, app/core at 100 %), the slow tests the diff against `main` reaches (no coverage), then `make perf AB=main` on the perf tests a perf-path change reaches. Prints what it picked and why; every step runs, then a table (`tools/gate.py --scoped`). `EXTRA=` adds tests the graph can't see, `DIFF=A..B` replays a range, `DRY=1` only prints
+- `make verify` — the full gate, at the owner's word (B13b): all tests but `perf`, `load` and `chaos` (incl. Testcontainers integration + concurrency), contract drift, WS schema, invariants, bandit/pip-audit. Every step runs even after one fails, then a table (`tools/gate.py`)
 - `make load [SCENARIO=s1|s2|s3|s4|k]` / `make chaos` — B12's load and chaos runs (`tests/load`, `tests/chaos`): the processes as at launch, numbers to `build/load_*.json` / `build/chaos_*.json`; refuse on battery and below 3 GiB free (`tools/heavy.py`). All load scenarios take ~70 min, chaos ~10 min
 - `make perf` — the `perf` (timing) tests without coverage; refuses on battery, marks results above load 4, writes `build/perf.json`. `make perf AB=main` alternates `main` and the working tree (`ROUNDS`, default 2) and prints both (`tools/perf.py`)
 - `make check-changed` — ruff + mypy on changed files only (runs automatically after edits via the hook)
```

**Not reworded (beyond the approved spots), for the owner:**
- `.claude/agents/project-lead.md:37–39` still says "`make verify` takes about 30 minutes … Both are required
  before a report". It is now stale: the lead's GATES line says `make gate`.
- `.claude/commands/pm.md:14–15` says two `make verify` runs fail each other's timing guards. That is still true,
  and true of two gates.

## Follow-ups
1. **The owner's calls on the perf trigger** (concurrency-clock MAJOR 3, MAJOR 5, MINOR 6–9, Q3):
   - widen the perf paths to the bid transaction's code (drops, wallet, limits, flags, free_tokens, users,
     `shared/db.py`, outbox, idempotency), the reconcile's files and the outbox relay;
   - let a migration or a `uv.lock` change trigger every perf test;
   - run changed perf tests and perf helpers;
   - read the perf numbers before a merge: red on a loaded run, a bound against main, or chain mode stopping for
     you;
   - add a cross-session lock on the heavy runs;
   - optionally, cut perf's walk at `tests._api` → `app.entrypoints.api`, so a module change doesn't run all 18.
   - B13b's open MAJORs wait on these.
2. **The `slow` mark on the two unmarked DB test files**, and a meta test that requires it (found in passing).
3. **B13c:** B13a's follow-up 1 (88 `asyncio.sleep` calls, sleep-paced polls, server-side bounds not scanned).
   B13a's plan called it "B13b"; that ID is now this task's.
4. **`project-lead.md:37–39`'s stale gate wording**, at the owner's word.
5. **Shared ground is often hit:** most tasks touch `tests/conftest.py` or `pyproject.toml`, so they run every slow
   test (no coverage, ~16–18 min estimated, not measured). If that stays common, the fallback list may want a
   finer rule for `pyproject.toml` (a `[tool.*]` table that isn't pytest's). Your call.
