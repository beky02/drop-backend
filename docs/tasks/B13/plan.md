# B13 — A `make verify` that tells the truth, and a `make perf` that measures — plan

Branch `task/B13` from `main` at 4314c1d. Spec approved 23 Nov 2026 with D1, D2 and D3 = A. **Plan approved 23 Nov
2026 with the readings in §1.** Time limit 2 h, counted from the approval.

## In short
- A `perf` pytest marker. Every timing test listed in §2 either moves under it or stays in `make verify` with at
  least 4× margin.
- `make verify` deselects `perf` and runs every step even after one fails. It fails at the end and prints which
  steps failed.
- `make perf` runs the `perf` tests without coverage.
  - It refuses on battery. Above a load of 4 it warns and marks the numbers.
  - It writes `build/perf.json`.
  - `make perf AB=<ref>` alternates `<ref>` and the working tree and prints both.
- The B09d flood tests are rebuilt with the API in its own process. The flood comes from another process, and
  the bid goes over a real socket.
- D2: CLAUDE.md and `/task` require `make perf AB=main` for tasks that touch the bid path, the engine, the
  gateway or the webhook.
- No threshold changes. No contract, migration or dependency change.

## 1. Conflicts and readings (not resolved silently)
1. **The soak test isn't a timing test.** The spec's table lists `test_bid_soak.py` under `perf`, but it asserts
   invariants and "no 5xx", never a time. It stays in `make verify`.
2. **What moves with a timing test.** `test_bid_tx_p95_under_5ms_at_200_per_s` also asserts "every paced bid
   accepted, invariants clean". The gateway fan-out test also asserts "every socket got every bid". Both move to
   `perf` whole, so `make verify` keeps the soak test for invariants under interleaving and the gateway feed and
   session tests for delivery. Say if you want either one split instead.
3. **Two tests that stay have 2× margin, not 4×.** `test_join_concurrency.py` (< 1.0 s against the 2 s lock
   timeout) and `test_review_fixes.py::test_user_lock_does_not_block_child_inserts` (< 1.0 s, same). In both, the
   outcome already proves the property: a join or insert that waited would hit the 2 s `lock_timeout` and fail.
   So I remove the time bound and let the outcome decide. For the join test, the `wait_for` rises from 1 s to 5 s,
   so a waiting join shows up as its 503, not as a timeout. These are proxies, not perf thresholds, so criterion
   5 ("no threshold is changed") isn't touched. Say if you'd rather move them to `perf`.
4. **Where the A/B tree lives.** The spec says "a worktree in the scratchpad", but a repo tool can't know a
   session's scratchpad. It goes in `build/perf-ab/<ref>` (gitignored, removed after the run).
5. **A/B against a ref without the marker.** `main` before B13 has no `perf` marker. So `make perf AB=<ref>`
   collects the node ids in the working tree and runs those that exist in `<ref>`. Tests new on the branch are
   reported as "not in ref".
6. **D1's coarse bounds** are new assertions in `make verify`, not changed thresholds. The tight ones (25 ms,
   75 ms) stay as they are, under `perf`. Rule for a coarse bound: at least 4× above today's value, and below what
   the old design measured, so it still tells the two apart.
7. **The CLAUDE.md edit (D2)** goes in "How to work" and "Commands". The rule-3 lock-order edit proposed in B09d
   is not part of this task.

## 2. The tests, one by one

| Test | Asserts on time | Goes to | Note |
|---|---|---|---|
| `concurrency/test_bid_perf.py` (both tests) | hold p95 < 15 ms, HTTP p95 < 150 ms, 5 ms xfail | `perf` | conflict 2 |
| `concurrency/test_gateway_fanout_load.py` | p95 < 1 s, ≤ 5 messages a second | `perf` | conflict 2; also the longest test in `make verify` |
| `concurrency/test_engine_close_latency.py` (both) | p95 < 1 s, burst < 3 s | `perf` | |
| `integration/test_b09b_reconcile.py::test_3000_due_asked_in_one_run_with_stale_stats` | 3,000 asked within one run's 45 s | `perf` | it failed from load before (memory) |
| `integration/test_b09b_reconcile.py::test_claim_cost_with_a_large_backlog` | build < 3 s, claim < 50 ms | `perf` | |
| `concurrency/test_b09d_flood.py` (the two bid tests) | bid decided in 1.2 s | `perf`, rebuilt (§3.4) | skipped today |
| `concurrency/test_bid_wallet_wait.py::test_wallet_chain_never_holds_the_drop` | probe < 25 ms | D1: `perf` as `…_tight`; `make verify` keeps it at < 150 ms | before B09c: 224–275 ms |
| `concurrency/test_bid_wallet_wait.py::test_busy_wallet_is_503_records_nothing_and_the_key_works_after` | probe < 25 ms | D1, same split | failed in B09d's verify at 25.98 ms |
| `concurrency/test_join_wallet_wait.py::test_join_wallet_wait_is_a_true_50_ms_under_a_chain` | < 75 ms | D1: `perf` as `…_tight`; `make verify` < 300 ms | before B09c: 2 s per wait |
| `integration/test_wallet_wait.py::test_a_held_wallet_is_busy_within_the_bound` | 0–25 ms, 45–75 ms | D1: `perf` as `…_tight`; `make verify` keeps the lower bounds, upper < 150 / < 300 ms | the lower bound proves it waited |
| `concurrency/test_bid_wallet_wait.py::test_colluding_…_too_late`, `::test_final_second_bid_…` | deadlines 400 and 700 ms | stay if their margins measure ≥ 4×, else `perf` | measured in implementation, stated in the report |
| `concurrency/test_join_concurrency.py` (< 1.0 s), `integration/test_review_fixes.py` (< 1.0 s) | 2× | stay, time bound removed | conflict 3 |
| `concurrency/test_engine_locks.py` (< 0.5 s against 2 s) | 4× | stay | |
| `integration/test_b09d_socket.py` (< 1.0 s against 5 s keep-alive) | 5× | stay | |
| `unit/test_shared_basics.py` (`lock_alive` < 1 s against a 0.1 s timeout) | 10× | stay | |
| `concurrency/test_bid_soak.py` | none | stay | conflict 1 |

## 3. Design

### 3.1 The marker
`perf` in `pyproject.toml`, described as: "measures time; run by `make perf` without coverage, never by
`make verify`". Perf tests stay `slow` too, so `make check` keeps skipping them.

### 3.2 `make verify` → `tools/gate.py`
- A list of named steps: the same commands as today, with pytest getting `-m "not perf"`.
- Each step runs, its exit code and duration are recorded, and the next one starts whatever happened.
- At the end it prints a table, step → result → seconds, and exits 1 if any step failed.
- `make verify` calls it. The commands are unchanged apart from `-m "not perf"`.

### 3.3 `make perf` → `tools/perf.py`
- **Before running:** power from `pmset -g batt` on macOS, `/sys/class/power_supply` on Linux, "unknown"
  otherwise. On battery it exits 2 before running anything. Above a 1-minute load of 4 it warns, and every result
  is marked `loaded: true`.
- **The run:** `pytest -m perf` without `--cov`. Then it gathers the `build/*.json` files the tests already write
  (`bid_perf`, `gateway_fanout`, `close_latency`, B09b's capacity, and the flood test's new one) into
  `build/perf.json`, with the commit, power and load.
- **The A/B (`AB=<ref>`, `ROUNDS=2`):**
  - `git worktree add build/perf-ab/<ref>`;
  - collect the working tree's perf node ids;
  - per round, run the ref's copy, then the working tree's, alternating, each with the same node ids (conflict 5);
  - print a side-by-side table of the headline numbers, then remove the worktree.
- Typed, under mypy, with unit tests on fakes (power, load, runner). No real pytest run inside its unit tests.

### 3.4 The flood tests, rebuilt
- **Shared launcher:** `tests/_processes.py`, the subprocess launcher lifted from
  `tests/smoke/test_reconcile_smoke.py` (API, telebirr mock, optionally the worker), which then uses it.
- **The API process** runs as in production (uvicorn, the app role's pool of 10 + 10, default webhook slots).
- **The flood process:** `tests/concurrency/_flood_client.py`, a separate Python process (like
  `_ws_load_client.py`). It keeps 120 webhook requests in flight over real sockets with one body: a processed
  notify, or the forged one.
- **The honest bid** is made from the test process over a real socket, against a deadline 1.5 s out. It must get
  201 and win at the close.
- **The pool** is sampled from `pg_stat_activity` for the app role (the API is another process now). The peak is
  reported.
- **Run on 19320be too**: copy the test, the launcher and the client into a worktree. If it passes there, the
  report says it is a guard and not evidence of B09d's fix (spec scope 4).

### 3.5 D1 splits
Each split test becomes two test functions sharing their body through a parameter: the coarse one unmarked, and the
tight one `perf`. Thresholds are as in §2, and the tight ones are unchanged.

### 3.6 Docs
- **CLAUDE.md, "Commands":** `make verify` (no timing tests; every step reported) and `make perf` (AB, ROUNDS,
  power, load).
- **CLAUDE.md, "How to work", and `.claude/commands/task.md` step 4:** a task touching `app/modules/bids`,
  `app/modules/registrations`, `app/entrypoints/engine.py`, `app/entrypoints/gateway.py`, `app/modules/live` or
  the webhook runs `make perf AB=main` on AC power, and its report carries the numbers.
- **The memory note** on verify timing: updated after the task.

## 4. Criteria → tests

| # | Criterion | Evidence |
|---|---|---|
| 1 | `make verify` exits 0 twice in a row on AC power, no `perf` test in it | two runs in the report (times, load); `tests/meta/test_b13_gate.py::test_verify_selects_no_perf_test` (what `-m "not perf"` collects contains none of the marked ids) |
| 2 | Every timing assertion left in `make verify` has ≥ 4× margin, listed | `tests/meta/test_b13_gate.py::test_timing_outside_perf_is_listed` (scans `tests/` for `time.monotonic`/`perf_counter` in tests not marked `perf`, and requires each such test to be in a list in that file with its margin); the report's table |
| 3 | `make verify` runs every step even after one fails | `tests/unit/test_gate.py::test_every_step_runs_after_a_failure`, `::test_exit_is_1_if_any_step_failed`, `::test_exit_is_0_when_all_pass` |
| 4 | `make perf`: no coverage, refuses on battery, `build/perf.json`, AB alternates and prints both | `tests/unit/test_perf_tool.py::test_refuses_on_battery`, `::test_marks_results_above_load_4`, `::test_never_passes_cov`, `::test_merges_build_json`, `::test_ab_alternates_ref_and_tree`, `::test_ab_skips_ids_missing_in_ref`; one real `make perf` and one `make perf AB=main` in the report |
| 5 | No threshold changed; quiet-machine numbers, `main` against B13 | `tests/meta/test_b13_gate.py::test_perf_thresholds_unchanged` (pins every threshold constant at its value on 4314c1d); `make perf AB=main` numbers in the report |
| 6 | The rebuilt flood tests: honest bid accepted under a replay and a forged flood, API in its own process; result on 19320be reported | `tests/concurrency/test_b09d_flood.py::test_honest_bid_accepted_under_a_replay_flood`, `::…_forged_flood` (`perf`); the 19320be run in the report |
| 7 | CLAUDE.md and `/task` say what D2 decided | the diff; `tests/meta/test_b13_gate.py::test_claude_md_names_make_perf` (both files mention `make perf AB=main`) |

Tests first: `test_gate.py`, `test_perf_tool.py` and `test_b13_gate.py` land as strict xfails that fail on the
behaviour (the tools don't exist yet, so their unit tests fail on import: I'll say so, as this is new code, not a
fix). The meta tests fail on today's tree: perf tests are collected by `make verify`, and timing is unlisted.

## 5. Files

| File | Change |
|---|---|
| `pyproject.toml` | the `perf` marker |
| `Makefile` | `verify` → `tools/gate.py`; `perf` target (`AB`, `ROUNDS`) |
| `tools/gate.py`, `tools/perf.py` | new |
| `tests/_processes.py`, `tests/concurrency/_flood_client.py` | new |
| `tests/smoke/test_reconcile_smoke.py` | uses `tests/_processes.py` (behaviour unchanged; run once) |
| the tests in §2 | markers, D1 splits, the two removed time bounds |
| `tests/concurrency/test_b09d_flood.py` | rebuilt |
| `tests/meta/test_b13_gate.py`, `tests/unit/test_gate.py`, `tests/unit/test_perf_tool.py` | new |
| `CLAUDE.md`, `.claude/commands/task.md` | D2 |
| `docs/tasks/B13/report.md` | at the end |

## 6. Risks
- **Perf regressions can land unseen** if a task skips `make perf`. D2's rule and the `/task` step are the guard.
  B12 adds load tests against a deployed stack.
- **Coverage could drop below 100%** if a perf test was the only one reaching some `app/core` line. I check that
  first: if it happens, a unit test covers the line. Coverage is never lowered.
- **Two verify runs and a perf A/B take time:** about 15 minutes per verify (it loses the fan-out and perf tests),
  and an A/B of about 2 × 2 × 6 minutes. The 2 h limit covers one A/B. At the limit I stop and report.
- **The rebuilt flood may pass on 19320be.** The spec accepts that, and the report says so.
- **`pmset` is macOS only.** On Linux or CI, power is read from sysfs or reported "unknown", which warns but
  doesn't refuse.

## 7. Order of work
1. Failing tests (meta, gate, perf tool).
2. Marker and moves, D1 splits, the removed bounds. Check coverage.
3. `tools/gate.py` and `make verify`.
4. `tools/perf.py` and `make perf`.
5. Launcher and flood rebuild (most of the time). Run on 19320be.
6. CLAUDE.md and `/task`.
7. `make verify` twice, then `make perf AB=main`.
8. `concurrency-clock` review, one pass, then the report.
