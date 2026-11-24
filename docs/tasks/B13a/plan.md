# B13a — The gate: what B13's review found — plan

Branch `task/B13a` from `main` at 066d181 (B13, B14, B15, B10 and B11 merged). **Plan approved 24 Nov 2026 at
15:58 with the readings in §1 and A on D1 and D2.** No contract,
migration or dependency change (`--junitxml` is built into pytest).

## In short
- **H1:** the coarse join test requires the misses: at least half of its 20 joins must answer 503. The old join
  never answers 503. The bid's chain test gets the same rule (B09l finding 2).
- **H2:** `test_many_users_join_paid_drop` retries a 503 with the same key after its `Retry-After`, as the
  contract tells a client to. It then asserts 100 × 201, 100 debits and nothing extra.
- **M1:** a new scanner, `tools/timing_scan.py`, with unit tests on small snippets. It finds every clock read,
  aliases and `_ns` variants included, and `loop.time()` and `datetime.now()`. It also finds every explicit
  deadline: `wait_for`, `asyncio.timeout`, `timeout=`/`within=` arguments, SQL `interval '… ms/s'` and
  `deadline_in=timedelta(…)`. It doesn't skip `tests/meta`. Only an exact `pytest.mark.perf` exempts a test.
  - Each test it finds is in a hand-made list with its kind, its bound and the worst value measured under a
    loaded `make verify`.
  - The meta test checks bound ÷ worst seen ≥ 4.
  - The callers of a helper that measures are listed too.
  - Every newly found test under 4× gets fixed or moves to `perf`.
- **M2:** `test_final_second_bid_is_not_decided_by_anothers_wallet` moves to `perf`. No deadline gives it 4× and
  still tells the designs apart (§1, R6).
- **M3/M4:** `make perf AB=main` runs the same ids in both arms, in ABBA order, and the tree-only ids in a run of
  their own. Every perf test writes numbers, tagged with its id. The table names any test that wrote none, adds
  `bid_ms` and `max`, and shows each test's pass or fail per arm (from junit). `_tight` ids map to their old names
  on refs older than B13.
- **M5:** the flood guard asserts the flood:
  - replays get only 200s;
  - forged bodies get only 4xx;
  - no transport errors;
  - the flood was still running when the bid was answered (the test marks that moment on the client's stdin, so
    no clock crosses the process boundary).
- **Folded in:**
  - B11 follow-up 12: a reset is a closed socket in `test_cut_body_closes_the_socket`.
  - B15's tight-chain flake: the tool side only (R10).
  - The low findings, if you say A on D1.

## 1. Readings (say if you want another)
1. **H1: how many misses.** The spec proposes "require the misses". B09c saw 20 of 20 joins → 503 under the
   chain, and the old join (a plain lock wait) never answers 503: it gets the wallet after about 250 ms, well
   inside its 2 s `lock_timeout`. I require **at least `TRIALS // 2` (10) misses**, far from both 0 and 20.
   Under load the chain writers hold longer (they share the test's event loop), so misses get more likely, not
   less. The 300 ms cap stays. The bid chain test requires **at least `TRIALS` `BUSY` tries in all**, which is
   B09l's "one per trial on average". The old bid has no `BUSY` outcome at all.
2. **H2: retry how often.** The spec says "once". I allow **up to 3 tries per user**, each after its
   `Retry-After`, since that is what the contract tells a client. Each 503 must carry `Retry-After: 1` and code
   `INTERNAL`. The test prints how many retries it needed. The money assertions are unchanged: 100 registrations,
   100 debits, 200 counter rows, 100 outbox events, `check_all` clean. They prove a 503 stored nothing.
3. **Criterion 2's "five times in a row under the load of a full `make verify`":** the test runs 5 times in a loop
   **while** the first of criterion 6's two `make verify` runs is going. That run is the load, which saves three
   extra 19-minute runs. Both verify runs also run it once each, so it has 7 passes in all.
4. **What the scan counts** (criterion 3), per top-level test function or method. Nested functions and lambdas
   belong to the function they're in. A test is exempt only if `pytest.mark.perf` is on the function, its class
   `pytestmark` or its module `pytestmark`.
   - Clock reads:
     - `time.{time, monotonic, perf_counter, process_time, thread_time, clock_gettime}` and their `_ns`
       variants, through `import time`, `import time as t` or `from time import x as y`;
     - any zero-argument `.time()` call on something that isn't the `time` module (`loop.time()`,
       `asyncio.get_running_loop().time()`);
     - `datetime.now()`, `.utcnow()` and `date.today()`.
   - Deadlines:
     - `asyncio.wait_for`, `asyncio.timeout(_at)`, and `.wait(…)` with a timeout;
     - any call with a `timeout=`, `within=`, `timeout_s=` or `deadline=` argument;
     - a SQL string with `interval '<n> ms|milliseconds|s|seconds'`;
     - a `timedelta(milliseconds=…|seconds=…)` passed as a `*_in` / `*_ago` / `deadline*` argument, or used in
       a comparison (`started_at - start_at < timedelta(milliseconds=500)`).
   - Callers: a helper listed as `measures` makes every caller outside `perf` timed too. A helper listed as
     `perf-only` (the flood and fan-out clients, run as processes) may only be referenced from `perf` tests.
     Calls are resolved through imports and same-module names. Scripts are found by their file name in a string.
   - `tests/smoke/` stays out: the scan asserts it is skipped without `DROP_SMOKE=1`, so `make verify` never runs
     it.
   - **Not counted** (a named gap, follow-up B13b if you want it): `asyncio.sleep` used to let something happen
     (88 calls), `for _ in range(n): … sleep` polls, and server-side bounds such as the join's 50 ms
     `statement_timeout`, the 2 s `lock_timeout`, rate-limit windows and in-flight caps. A test can still go red
     on those under load. H2 is one such case, and I fix the same shape where I see it: concurrent paid joins
     that expect all 201.
5. **How a margin is measured.** The list stores per function a kind and a reason. For `bound`, `guard` and `race`
   it also stores `bound_ms` and `seen_ms`, the worst seen under a loaded `make verify`. The meta test asserts
   `bound_ms / seen_ms >= 4`. Where `seen_ms` comes from:
   - each test's **call** time from junit, in a full `make verify` I run first as the measuring run (load as it
     comes);
   - for a helper, the longest call among its callers.
   - A whole test's call time is an upper bound on any one wait inside it, so this errs low. Where it gives under
     4×, I measure that window by hand and say so.
   - The gate's pytest step gains `--junitxml=build/verify-junit.xml -o junit_duration_report=call`, so every
     later verify leaves these numbers for the next author.
   - Other kinds carry no numbers. `scaled` means the bound is computed from a measured time, as in the
     gateway's coalescing counts, so slowness can only lower the count. `data` is a clock read used as a value,
     such as JWT claims, an offset, or "the estimate equals the wall clock within 1 s".
6. **M2 goes to `perf`.**
   - The spec says: "A longer deadline if the outcome still tells the designs apart, else `perf`."
   - The old design makes the rival wait for the busy bid's 2 s `lock_timeout`, so only a deadline under 2 s
     tells them apart.
   - The budget (three tries, two pauses of 20 + 50 ms, two in-process HTTP bids) reached 545 ms under coverage
     in B09d. 4× of that is 2.2 s, past the 2 s.
   - So it moves, unchanged, and reports `rival_bid_ms`.
   - `make verify` still fails the old design in `test_busy_wallet_is_503…` (coarse 150 ms against about 2 s) and
     the chain test (150 ms against 209–275 ms, plus the misses).
7. **M3: ABBA and the tree-only ids.**
   - Round 1 runs the ref then the tree, round 2 the tree then the ref, and so on.
   - Both arms get the ids present in both. A `_tight` id missing in the ref uses its old name there when that
     name exists.
   - The tree-only ids run once, after the A/B, as the column `working (tree only)`. They never share a pytest
     session with the compared ids.
8. **M4: numbers per test.**
   - `tests/_perf.py::report(name, figures, key=None)` writes or merges `build/<name>.json`. It adds the id of
     the test that wrote it (`PYTEST_CURRENT_TEST`) to the file's `_tests` list.
   - All 15 perf tests use it. The 7 that already write keep their file names and keys, so the table still lines
     up with `main`.
   - The tool reads junit per run, for each test's outcome. It names every working-tree perf test that ran
     without numbers ("no numbers: <id>").
   - The headline adds `max` and `bid_ms` to p50/p95/p99, plus the new tests' `*_ms` keys. `criterion_*` keys
     stay out.
   - On `main` (B13) the 8 new number sets show `-`. That is expected for this A/B only.
9. **M5: what "the flood it claims to be" means.**
   - Replay: answers are only `"200"`, at least 100 of them.
   - Forged: only 4xx codes.
   - Neither has a non-numeric key, which would be a transport error.
   - `after_mark > 0`: the test writes `mark` to the client's stdin when the bid is answered, and the client
     counts the answers after it.
   - The checks are a function, `assert_flood(kind, answers)`, unit-tested with bad floods so they're seen to
     fail (criterion 5).
   - L7 comes with it: the client is killed if it never says `ready`.
10. **Folded in from later reports (not in the spec):**
    - **B11 follow-up 12:** `_closed_after_answer` counts `ConnectionResetError` while reading as "closed",
      because a reset means the socket closed. Its 1.5 s window and its `< 1.0 s` bound get listed like any
      other.
    - **B15:** `test_wallet_chain_never_holds_the_drop_tight` failed at a load of 3–7, with a BUSY hold of
      37–82 ms against 25 ms. I change the tool side only:
      - the load is sampled before and after each run (L3);
      - each run is marked `loaded` on its own maximum;
      - the per-test outcome row shows which test went red.
      The 25 ms guard stays (B13: no threshold changes). Why the app-side `hold_ms` is that high (it is read on
      the same event loop as six chain writers and the probe) is a follow-up, not guessed at here.
    - **B09l finding 2** is closed by R1. B09l's criterion 3 is then met: I add one line to B09l's spec.

## 2. Decisions for you (A is recommended)

### D1 · The low findings (the spec: "low and optional here")
- **A:** do all of them. Each is a few lines in a file I'm already changing:
  - L1: `collect_perf_ids` fails on pytest's exit code, and an empty id list is refused instead of running the
    whole suite;
  - L2: no stale results (one file per writer, `_tests` per run, `since` per run);
  - L3: the load sampled per run;
  - L4: `-p no:cov`;
  - L5: `make check` runs `-m "not slow and not perf"`, so its `_tight` copy no longer runs there;
  - L6: the new constants are pinned;
  - L7: the flood client is killed on a failed start;
  - L8: the three wrong comments are fixed.
- **B:** only L1 and L5, the two that can mislead (an empty id list runs everything; `make check` runs a timing
  test).
- **C:** none (they stay listed in B13's report).

### D2 · The scan's gap (R4: sleeps, polls, server-side bounds)
- **A:** out of B13a, named in the report, with a B13b spec drafted at the end. This is about 88 sleeps plus the
  server bounds, mostly a reading job.
- **B:** in B13a. The list roughly doubles, and so does the time.

## 3. Criteria → tests

| # | Criterion | Test(s) / evidence | Fails today because |
|---|---|---|---|
| 1 | Reverting B09c's join fails `make verify` | `test_join_wallet_wait_is_a_true_50_ms_under_a_chain` (≥ 10 of 20 → 503, cap 300 ms). Evidence: the join reverted to `wallet_wait_ms=None`, a plain lock wait (a scratch edit, not committed), and the test run with `make verify`'s options → red; with the code back → green. Same for the bid chain test (≥ 20 `BUSY`) if the bid revert is a one-line change; else the report says so | the old join passes at 218–277 ms |
| 2 | `test_many_users_join_paid_drop` survives load | the test with the contract retry; 5 passes in a loop during verify run 1 (R3); one pass in each verify run | one 503 fails it (B09d's run) |
| 3 | Every clock read and deadline in `make verify` is `perf` or listed at ≥ 4×, by a scan that catches aliases, `loop.time()` and `_ns` | `tests/unit/test_timing_scan.py`: one snippet each for `import time as t`, `from time import monotonic as m`, `perf_counter_ns`, `time.time`, `loop.time()`, `get_running_loop().time()`, `datetime.now()`, `wait_for(…, timeout=)`, `asyncio.timeout(…)`, `within=`, SQL `interval '700 milliseconds'`, `deadline_in=timedelta(milliseconds=800)`, a `timedelta` comparison, a nested function, a class method; `usefixtures("perf_db")` not exempt, `mark.perf` on function, class and module exempt; a caller of a `measures` helper found, a script found by file name. `tests/meta/test_b13_gate.py`: `test_timing_outside_perf_is_listed` (nothing unlisted, nothing stale), `test_listed_margins_are_at_least_4x`, `test_measuring_helpers_callers_are_listed`, `test_perf_only_helpers_have_only_perf_callers`, `test_smoke_is_skipped_without_drop_smoke`, `test_moved_tests_are_perf` (+ M2 and any newly moved) | the old scan misses all but direct `time.monotonic`/`perf_counter`; `test_final_second_bid…` at 1.3× |
| 4 | `make perf AB=main`: same tests both arms, ABBA, a number for every perf test | `tests/unit/test_perf_tool.py`: `test_ab_order_is_abba` (2 rounds: ref, tree, tree, ref; 3 rounds adds ref, tree), `test_both_arms_run_the_same_ids`, `test_tree_only_ids_run_apart_after_the_ab`, `test_tight_ids_map_to_old_names_on_an_older_ref`, `test_headline_has_max_and_bid_ms`, `test_tests_without_numbers_are_named`, `test_outcome_per_test_from_junit`; D1-A: `test_collect_fails_on_a_pytest_error`, `test_an_empty_selection_is_refused`, `test_stale_results_are_not_gathered`, `test_load_is_sampled_per_run`, `test_argv_disables_cov`. Evidence: a real `make perf AB=main` on AC with no "no numbers" line | ref always first; different id sets; 8 of 15 without numbers |
| 5 | The flood guard fails for a wrong flood | `tests/unit/test_flood_check.py`: replays answering 400 → fails; a transport error → fails; forged answering 200 → fails; `after_mark == 0` → fails; a good flood → passes. The two perf flood tests call `assert_flood` | nothing is asserted about the flood |
| 6 | `make verify` exits 0 twice in a row on AC power | the two runs' tables in the report | (B13 had one, on battery) |

Tests first: the unit tests for the scanner, the perf tool and the flood check, and the meta tests, go in red
before their code. I commit them with `xfail(strict=True)` in the first commit and remove the marks as each part
lands, so the red state is on record (B13's deviation, not repeated).

## 4. Files

| File | Change |
|---|---|
| `tools/timing_scan.py` | new: the scanner (pure `ast`); `python -m tools.timing_scan` prints what it finds and what's unlisted |
| `tests/meta/timed_in_verify.py` | new: the hand-made list (`Timed(kind, why, bound_ms, seen_ms)`), moved out of `test_b13_gate.py` and grown |
| `tests/meta/test_b13_gate.py` | the scan's checks (§3 row 3); new pins (L6) |
| `tests/unit/test_timing_scan.py`, `tests/unit/test_flood_check.py` | new |
| `tools/perf.py`, `tests/unit/test_perf_tool.py` | M3, M4, L1–L4 |
| `tools/gate.py`, `tests/unit/test_gate.py` | `--junitxml=build/verify-junit.xml -o junit_duration_report=call` |
| `tests/_perf.py` | new: `report()` |
| `tests/concurrency/test_join_wallet_wait.py` | H1 misses; `report()` in the tight test |
| `tests/concurrency/test_bid_wallet_wait.py` | the bid chain's `BUSY` count; M2 `perf`; `report()` in the tight, colluding and final-second tests |
| `tests/concurrency/test_join_concurrency.py` | H2 contract retry |
| `tests/concurrency/test_b09d_flood.py`, `_flood_client.py` | M5 (`assert_flood`, stdin mark, `after_mark`), L7, `report()` |
| `tests/integration/test_b09b_reconcile.py`, `test_wallet_wait.py`, `tests/concurrency/test_bid_perf.py`, `test_engine_close_latency.py`, `test_gateway_fanout_load.py` | `report()` (same files and keys) |
| `tests/integration/test_b09d_socket.py` | a reset counts as closed (B11 follow-up 12) |
| tests the scan finds under 4× (not known until the measuring run) | for each, in this order of preference: drop the bound if the outcome already proves it (B13 reading 3); set the deadline just before the action instead of before the setup; lengthen it; move it to `perf`. Candidates already visible: `test_bid_vs_closer.py` (the T−5 ms race with its 600 ms deadline and 500 ms lead cap; the 300 ms and 500 ms deadlines set before `make_bidders`), `test_bid_concurrency.py::test_bid_waiting_on_drop_lock_past_deadline_is_too_late` (800 ms), `test_join_concurrency.py::test_join_not_blocked_by_user_limits_lock` (1.5 s against the 2 s lock timeout) and `test_joins_racing_start…` (< 500 ms on the DB clock). The report lists each one and what was done |
| `Makefile` | `check`: `-m "not slow and not perf"` (L5) |
| `pyproject.toml` | the `perf` marker's text: "measures time or depends on it" (a race test may move there) |
| `CLAUDE.md` | "How to work": the list's new path (`tests/meta/timed_in_verify.py`) and the rule "bound ÷ worst seen ≥ 4" |
| `tests/concurrency/README.md` | which tests are `perf` and why |
| `docs/tasks/B09l/spec.md` | one line: criterion 3 met by B13a |
| `docs/tasks/B13a/report.md` | at the end |

## 5. How it runs
1. Tests first (strict xfail), then the code, in small commits.
2. **The measuring run:** one full `make verify` with junit, load as it comes. The meta test is expected red
   (`seen_ms` not filled yet). I take `seen_ms` from its junit, fill in the list, and fix or move what's under
   4×.
3. **Verify run 1** (AC) with the H2 loop beside it (R3), then **verify run 2** (AC).
4. `make perf AB=main` (ROUNDS=2, AC) for criterion 4. This task doesn't touch the bid path, so D2 of B13
   doesn't require it, but criterion 4 needs a real run.
5. Reviews: `concurrency-clock`, on the bounds, the moved tests and the A/B's fairness. No contract, money or
   privacy change, so the others aren't needed.
6. The report, and a PR if a remote exists (B13 had none).

**Time:** about 5 h, of which about 1.5 h is machine runs (three verify runs of ~20 min each, one perf A/B of
~25 min). **The Mac is on battery right now (84%).** Steps 2–4 need it plugged in, and `make perf` refuses on
battery.

## 6. Risks
- `seen_ms` comes from one loaded run on this Mac. A slower machine can still cross 4×. The list records where
  each number came from, and junit in every verify makes the next measurement cheap.
- Tests that move to `perf` run only when someone runs `make perf`, which B13's D2 asks for in bid, engine,
  gateway and webhook tasks. The report names what each moved test still has in `make verify`.
- The scan is static. A clock read through `getattr`, or a deadline built at runtime, escapes it. The unit tests
  pin what it does catch.
- D2-A leaves sleeps, polls and server-side bounds unscanned, so `make verify` can still be red on one of those
  under load. B13b would list them.
- ABBA with 2 rounds still leaves an order effect inside each round. More rounds lower it (`ROUNDS=4`), at about
  7 min per round.
- The measuring run may turn up more under-4× tests than the candidates above. If it's more than about 10, I stop
  and show you the list before fixing them all.

## 7. Conflicts between docs
1. **CLAUDE.md names the list's place** (`tests/meta/test_b13_gate.py`). It moves to `timed_in_verify.py`, and
   CLAUDE.md is edited to match (§4).
2. **B13a H2 says "retry once"; the contract says retry after `Retry-After`** with no count. I follow the
   contract, up to 3 (R2).
3. **B13 criterion 5 ("no threshold is changed")** still holds: M2 moves a test without touching its deadline,
   and the newly found tests' deadlines aren't perf thresholds. Each change is listed with its before and after.
4. **Scope added by later reports:** B11 follow-up 12, B15's flake and B09l finding 2 aren't in B13a's spec. They
   are in R10 and R1, for your approval.
