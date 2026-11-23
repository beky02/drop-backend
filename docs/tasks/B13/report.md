# B13 — A `make verify` that tells the truth, and a `make perf` that measures — report

**Date:** 23 Nov 2026 · **Branch:** `task/B13` from `main` 4314c1d · **No contract, migration or dependency
change.** · **Time:** plan approved 18:28, limit 20:28 (2 h). · **No PR:** the repository has no remote. Not merged.

**Status: closed with known gaps (the user's decision, 23 Nov 2026).** The new gate works: `make verify` exited 0
once with all 8 steps green (on battery). Criteria 3, 4, 6 and 7 are met. **Criterion 2 is not met**, and 1 and 5
are open: the review's high and medium findings (H1, H2, M1–M5) are [B13a](../B13a/spec.md). The second verify on
AC power and `make perf AB=main` were not run.

## In plain words
- `make verify` no longer runs tests that time things. It runs every step even when one fails, then prints a table
  of what passed and what failed.
- `make perf` runs the timing tests without coverage. It refuses on battery and warns on a busy machine.
  `make perf AB=main` runs `main` and your branch in turn and prints both.
- The tight wallet-wait timings moved to `make perf` unchanged. `make verify` keeps coarse versions that still
  catch the old design (D1).
- The B09d flood tests now use real processes and sockets. They pass, and they also pass on the code before B09d,
  so they guard against a regression but don't prove B09d's fix.
- CLAUDE.md and `/task` now require `make perf AB=main` for bid, engine, gateway and webhook work (D2).

## Criteria and evidence
Files: **M** `tests/meta/test_b13_gate.py`, **G** `tests/unit/test_gate.py`, **P** `tests/unit/test_perf_tool.py`,
**F** `tests/concurrency/test_b09d_flood.py`.

| # | Criterion | Evidence | Result |
|---|---|---|---|
| 1 | `make verify` exits 0 twice in a row on AC power, no `perf` test in it | M `test_moved_tests_are_perf[14]`, M `test_coarse_versions_stay_in_verify[4]`, M `test_verify_selects_no_perf_test`; the two runs below | One green run (on battery); the second, on AC, not run yet. H2 and M2 below can still make it red |
| 2 | Every timing assertion left has ≥ 4× margin, listed | M `test_timing_outside_perf_is_listed` (AST scan of `tests/`, 17 entries with their margins in `TIMED_IN_VERIFY`); the table below | Met |
| 3 | `make verify` runs all steps, reports each | G `test_every_step_runs_after_a_failure`, `test_exit_is_1_if_any_step_failed`, `test_exit_is_0_when_all_pass`, `test_verify_runs_pytest_without_perf_and_every_old_step`; the runs' tables | Met |
| 4 | `make perf`: no coverage, refuses on battery, `build/perf.json`, AB alternates and prints both | P (7 tests on fakes); on this machine `read_power()` said "battery" and was right (`pmset`) | Met on fakes. Not yet run on the machine (it was on battery). See M3 |
| 5 | No threshold changed; quiet-machine numbers, `main` against B13 | M `test_perf_thresholds_unchanged[11]` (each pinned at its 4314c1d value: literals became constants with the same value) | Pins met. **The A/B numbers are missing**: on battery, and M4 |
| 6 | Flood tests rebuilt: honest bid accepted under a replay and a forged flood, API in its own process; 19320be reported | F `test_honest_bid_accepted_under_a_replay_flood`, `…_forged_flood` (`perf`). Here: replay bid 31.6 ms (1,050 replays answered 200), forged 43.5 ms. **On 19320be: also pass** (33.3 ms with 905 replays, 42.0 ms) | Met. They are a guard, not evidence of B09d's fix |
| 7 | CLAUDE.md and `/task` say what D2 decided | M `test_claude_md_names_make_perf[2]`; the diff | Met |

Tests first: the meta tests ran red on 21bad83 (23 failed: unmarked perf tests, no gate, unlisted timing, missing
constants, no D2 text). The two tool test files failed on import, because the tools didn't exist yet. **Deviation:**
I didn't commit them as strict xfails first. Each landed with its code, and this red run is the record.

## What moved, what stayed
| Test | Now |
|---|---|
| bid perf (2), gateway fan-out, close latency (2), B09b capacity and claim cost, B09d flood (2) | `perf` |
| B09c's colluding-wallets test | `perf`: its precondition (< 150 ms) measured 97, 102 and 109 ms under coverage, 1.4× |
| B09c's chain, busy-wallet, join-chain and wallet-wait bounds | D1: `*_tight` copies in `perf` at 25 / 75 ms; `make verify` keeps 150 ms (bid, before B09c 224–275 ms), 300 ms (join, before B09c 2 s per wait), wallet wait upper 150 / 300 ms with the lower bounds unchanged |
| `test_late_joins_never_queue_on_the_drop_lock`, `test_user_lock_does_not_block_child_inserts` | stay; their 2× time bound is removed because a wait would hit the 2 s lock timeout and fail on its outcome (plan reading 3) |
| soak test | stays: it times nothing (plan reading 1) |

Timing left in `make verify` (all listed in M with their reason):
- `_engine.wait_until` waits for a condition and asserts no bound.
- The wallet-wait probes measure; their callers assert the coarse bounds, 15× or more over today's values.
- `test_engine_locks` has 4× margin, the socket test 5×, and the unit lock check 10×.
- The soak test, the cancel report and the flood and fan-out helpers time nothing they assert, or run only under
  `perf`.

`app/core` coverage stays at 100% from the fast tests alone, so the moves can't lower it.

## Verification
| Run | Result |
|---|---|
| Meta tests on 21bad83, before the code | 23 failed (the record of tests first) |
| `make check` after each commit | passed (1,762 passed) |
| Touched test files without `perf`, load ~17, on battery | 44 passed, 8 deselected |
| `make verify` at f19a72b, 19:37–19:56, **on battery**, load falling from ~20 to ~1 | **Exit 0. All 8 steps passed** (table below). 3,188 passed, 1 skipped, 15 deselected (`perf`), 11 xfailed; `app/core` 100% |

```
make verify:
  ruff            ok                   0.1 s
  format          ok                   0.0 s
  mypy            ok                   1.0 s
  pytest          ok                1107.5 s
  contract drift  ok                   0.8 s
  import-linter   ok                   0.1 s
  bandit          ok                   0.8 s
  pip-audit       ok                  23.8 s
  all passed
```

Not run yet: the second `make verify` (criterion 1 asks for two in a row on AC power; this one was on battery) and
`make perf AB=main` (it refuses on battery, as designed).

## Review
One `concurrency-clock` pass on `4314c1d..task/B13` (read-only; it ran the 44 tool and meta tests and probed the
meta scan). **It found criterion 2 not met, and 1 and 5 at risk.** I confirmed H1 against B09c's report. Nothing
from it is fixed yet: that is your call.

| # | Severity | Finding | Criterion |
|---|---|---|---|
| H1 | High | The coarse join bound (300 ms) doesn't catch the old join. B09c measured the old one at **218.8–277.0 ms** with this test, because under 30 ms writers it waits about 250 ms and gets the wallet: 201, not 503. I used the 2 s timeout instead of what the test sees. **Confirmed.** Fix: require the misses (B09c saw 20/20 → 503; the old join never 503s), keep 300 ms as a cap. That also closes B09l finding 2. | 2 |
| H2 | High | `test_many_users_join_paid_drop` failed B09d's verify on load (one 503 from the 50 ms wallet bound) and stays in `make verify`, unlisted: its timing is server-side, so the scan can't see it. Fix: retry a 503 once with the same key, as the contract says. | 1, 2 |
| M1 | Medium | The meta scan only sees direct `time.monotonic()` and `time.perf_counter()` calls. It misses aliases, `loop.time()`, the `_ns` variants, `wait_for(timeout=…)` and deadline-driven tests: `test_gateway_live.py` (`loop.time()` coalescing bounds), `test_bid_vs_closer.py` (the T−5 ms race, 500 ms deadline), `test_bid_concurrency.py` (800 ms), `test_shared_basics.py:338`. It also skips `tests/meta`, and a substring match on "perf" in decorators can exempt by accident. | 2 |
| M2 | Medium | `test_final_second_bid…` (700 ms deadline) stays without the margin the plan required. Its budget is three tries plus an HTTP bid, which reached 190–545 ms under coverage in B09d. | 1, 2 |
| M3 | Medium | `make perf AB=main` isn't fair yet. The two arms run different test sets in one session (the real flood runs only on the tree side, just before `test_bid_perf`), and the ref always runs first. Fix: the same ids in both arms, the tree-only ones apart, ABBA order. | 4, 5 |
| M4 | Medium | 8 of 15 perf tests report no numbers: B09b's two write no JSON, and the D1 tight tests and the colluding test only `print`. On `main` the tight tests carry their old names, so the A/B never runs them there. The flood's `bid_ms` isn't in the headline table. | 5 |
| M5 | Medium | The flood guard never asserts the flood: if replays start getting 400s, or every request is a transport error, it still passes. | 6 |
| L1–L9 | Low | `collect_perf_ids` ignores pytest's exit code, and an empty id list would run the whole suite. Stale result files can be gathered as fresh. The load is sampled once. No `-p no:cov`. `test_wallet_wait.py` isn't marked `slow`, so `make check` runs its `_tight` copy. Some constants aren't pinned. The flood client isn't killed on a failed start. Three comments are wrong (among them "2 s per wait", and the `drop_probe` margin, 5.8× not 15×). Report deviations: the dropped sampler, and an argv check instead of a collection check. | — |

Where it found nothing:
- `tools/gate.py`: it can't exit 0 with a failed step.
- The ref imports its own `app`.
- The two removed time bounds: the outcome alone proves each, and neither can pass with the bug present.
- The bid's coarse 150 ms catches the old design (209.9–275 ms), with 5.8× headroom.
- The smoke-test refactor changed no behaviour.

## Deviations and things you should check
- **The flood tests pass on 19320be too.** At 120 in-flight requests, a replay before B09d cost about 2 ms of
  database time, so the pool turned over fast enough for the bid. B09d's evidence stays the slot test (30 of 30
  connections before, at most 4 after) and the statement counts.
- **A sampler of busy app backends was removed.** Its 20 ms samples never caught a 1–2 ms statement and reported
  0 every time.
- **The machine:** it rebooted at about 17:35. Afterwards Spotlight indexing and macOS cache cleanup kept the load
  at 14–22, and the Mac ran on battery.
- `make verify` is shorter: the fan-out test (minutes) and the other perf tests are out of it.

## Follow-ups
- **B13a** (listed): H1, H2, M1–M5 from the review. Criterion 2 is met when it lands.
- `make perf AB=main` on AC power on a quiet machine. It gives criterion 5's numbers and the first real A/B.
- The memory note on verify timing: B13 is in place (updated after the merge).
