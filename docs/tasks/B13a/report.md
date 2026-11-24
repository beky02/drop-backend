# B13a — The gate: what B13's review found — report

**Date:** 24 Nov 2026 · **Branch:** `task/B13a` from `main` 066d181 · **No contract, migration or dependency
change.** · **Plan approved 15:58** with the readings in §1 and A on D1 and D2.

**Status: done.** All six criteria are met. Both final `make verify` runs exited 0 on AC power, and
`make perf AB=main` ran fair, in ABBA order, with numbers from every perf test. Its exit was 1 because `main` itself
failed the known B15 flake. One `concurrency-clock` review: no High finding, and all its Mediums are fixed. **No PR:**
the repository has no remote. Not merged.

## In plain words
- `make verify`'s join test now fails the join before B09c. It used to pass it: it now also needs the 503s the
  old join never gives. The bid's chain test got the same check.
- The 100-join test retries a busy wallet's 503 as the contract says, so a loaded machine can't fail it.
- A new scanner finds every clock read and every deadline in the tests, however it's spelled. Each one outside
  `perf` is in a list with what it proves, its bound and the worst seen under a loaded `make verify`, at least
  4× apart. `make verify` fails on a new unlisted one.
- The numbers in that list are measured, not guessed. An opt-in plugin (`DROP_MEASURE_DEADLINES=1`) times
  every guarded wait against its bound and every bid against the deadline it raced.
- Tests the scan found racing a deadline were fixed where the race was real, or have a measured margin.
- `make perf AB=main` is fair now. Both arms run the same tests, in ABBA order, and every perf test reports
  numbers and an outcome.
- The flood guard checks that the flood is real.

## Criteria and evidence

| # | Criterion | Evidence | Result |
|---|---|---|---|
| 1 | Reverting B09c's join fails `make verify` | `test_join_wallet_wait_is_a_true_50_ms_under_a_chain` with the join reverted to `wallet_wait_ms=None` (a scratch edit, not committed): drop waits 214.3–268.5 ms, **0 of 20 misses** → `AssertionError: (0, [...])` on the new check, under the 300 ms cap. With the code back: 20 of 20 misses, 54–66 ms. The bid reverted the same way fails its chain test at 213.6–260.4 ms against 150 ms | Met |
| 2 | `test_many_users_join_paid_drop` survives load | On the final code (57596cb), 5 runs in a row while verify run 1 ran (load 6.2–7.8, AC, under coverage): all passed, each with its one forced busy-wallet 503 sent again (the review's M-c: before that the retry never ran, 0 of 5). Before the review fixes: 5 of 5 too, at load 5.2–7.5. It also passed in both final verify runs | Met |
| 3 | Every clock read and deadline in `make verify` is `perf` or listed at ≥ 4×, by a scan that sees aliases, `loop.time()` and `_ns` | `tests/unit/test_timing_scan.py` (87 tests: every spelling, exemptions, nesting, callers including method calls, scripts, `--measured`); `tests/meta/test_b13_gate.py` (`test_timing_outside_perf_is_listed`, `test_nothing_listed_is_stale`, `test_listed_margins_are_at_least_4x`, `test_measuring_helpers_callers_are_listed`, `test_perf_only_helpers_have_only_perf_callers`, `test_smoke_is_skipped_without_drop_smoke`); 205 entries, the tightest 4.5×. `python -m tools.timing_scan --measured` on the latest measurements exits 0 (the two entries that bid near their deadline on purpose are shown and opt out) | Met |
| 4 | `make perf AB=main`: same tests both arms, ABBA, a number for every perf test | `tests/unit/test_perf_tool.py` (23 tests) and `tests/unit/test_perf_report.py` (4). The real run (below): main r1, working r1, working r2, main r2, then `working-only`; the same 15 ids in both arms; `test_final_second_bid…` (not `perf` on `main`) ran on its own; no "no numbers" line, so every perf test on the branch wrote numbers | Met |
| 5 | The flood guard fails for a wrong flood | `tests/unit/test_flood_check.py` (13 cases: replays answered 400, forged answered 200 or 503, transport errors, too few answers, the flood over before the bid, no mark). A real run: replay 1,005 × 200 with 832 after the mark; forged 925 × 429 + 30 × 400 with 787 after it | Met |
| 6 | `make verify` exits 0 twice in a row on AC power | Final runs 1 and 2 at 57596cb (20:05–20:34 and 20:35–21:03, AC, load ~3): exit 0, all 8 steps, 4,053 passed each (table below). The first try of run 1 lost one test's teardown to a full disk | Met |

Tests first: the scanner, perf-tool, report and flood-check tests and the meta checks went in as strict xfails
on stubs (5920a5c). Each mark came off when its code landed and the test turned green.

## What changed

| Finding | Change |
|---|---|
| H1 | The coarse join test needs at least `MIN_MISSES` = 10 of its 20 joins to answer 503 (B09c's: 20 of 20; the old join: 0). The bid chain test needs at least `MIN_BUSY_TRIES` = 20 `BUSY` tries (B09l finding 2, now done; B09l's spec says so). The caps stay at 300 / 150 ms |
| H2 | `test_many_users_join_paid_drop` sends a busy wallet's 503 again after its `Retry-After`, with the same key, up to 3 tries (`JOIN_TRIES`), and checks each 503's code and header. The money checks are unchanged, so a 503 that stored anything would still fail it |
| M1 | `tools/timing_scan.py`: an `ast` scan of `tests/` (`tests/meta` included, smoke out because `make verify` never runs it). The list moved to `tests/meta/timed_in_verify.py` (196 entries) and CLAUDE.md says so |
| M1 (measuring) | `tests/_deadlines.py` (`DROP_MEASURE_DEADLINES=1`, off by default) and `python -m tools.timing_scan --measured`. Not in the plan: see Deviations |
| M2 | `test_final_second_bid_is_not_decided_by_anothers_wallet` is `perf`, unchanged, and reports `rival_decided_ms` |
| M3 | `tools/perf.py`: ABBA order; both arms run the working tree's ids that the ref has (a `_tight` id runs under its old name on a ref older than B13); the ids the ref lacks run once, apart ("working-only") |
| M4 | `tests/_perf.py::report` writes `build/<name>.json`, tagged with the test that wrote it and the pytest run. All 15 perf tests use it (the 7 old writers keep their files and keys). The table adds `max`, `bid_ms` and the new `*_ms` keys, shows each test's outcome per arm (junit), and names a perf test with no numbers |
| M5 | `_flood_client.flood_problems`: replays answered only 200, forged bodies only 4xx, no transport errors, at least 100 answers, and answers after the stdin `mark` the test writes once the bid is answered |
| L1 | `collect_perf_ids` fails on pytest's exit code; an empty selection is refused (it would run every test) |
| L2 | A results file left by another pytest run is replaced, never merged into (`_run`) |
| L3 | The load is sampled at the start and before and after each run; each run is marked `loaded` on its own maximum |
| L4 | `-p no:cov` |
| L5 | `make check` runs `-m "not slow and not perf"` |
| L6 | B13's coarse bounds and B13a's new constants are pinned |
| L7 | A flood client that never says `ready` is killed |
| L8 | The wrong comments: the join's "2 s per wait", the probe's margin (now measured, in the list) |
| B11 follow-up 12 | `_closed_after_answer` counts a reset while reading as a closed socket |

### Tests the scan found, and what was done
The scan found 187 timed functions outside `perf` at first (B13 listed 16). Most had room to spare once
measured. Where a margin was under 4×, or the race was by construction:

| Test | Before | Now | Measured |
|---|---|---|---|
| `test_reminders_on_the_db_clock` | setup had 2 s; the tick ran every 0.5 s against a 1 s window (under 2× by construction) | the drop becomes due only after its people exist; the tick runs once it is due | 39 ms after due, against 1 s (25×) |
| `test_bids_at_t_minus_5ms_race_the_closer` | 600 ms per round | `RACE_MS` = 1 s per round (+8 s in all) | setup + lead up to 164 ms (6.1×; it was 3.7×) |
| `test_start_is_not_held_by_a_join_on_a_busy_wallet` | the join within 0.5 s | within 1 s, still under the 2 s lock wait the old join can't beat | the join 104–222 ms (4.5×; it was 2.3×) |
| `test_bids_take_locks_in_order` | the wallet round's design proven by a 1 s bound | proven by its three `BUSY` tries; 5 s only stops a hang | (a bid that waited would also 503, at 2 s) |
| `test_bid_waiting_on_drop_lock_past_deadline_is_too_late`, `test_closer_holds_lock_bids_wait_then_not_live` | the deadline set before the setup (800 / 300 ms) | the deadline is set under the holder's lock, uncommitted, so the bids' pre-check sees 5 minutes; no race left | — |
| `test_every_server_message_type_is_produced_and_valid` | the drops whose events come 4 s later were made before nine bidders and a socket | made after them | 4.9× on its waits |
| `test_body_has_a_read_deadline` | the body paused 1.5 s against a 0.3 s read deadline | 3 s (it costs nothing: the cut comes at 0.3 s) | 5.7× |
| four engine tests (`test_kill_engine_mid_drop…`, `…_busy_wallet` start wait, `test_close_at_safety_stop`, `test_every_transition_audited`) | 2.6–3.3× | the bounds raised (15→30, 3→10, 10→20, 10→20 s): each wait is mostly a deadline the test sets seconds ahead, so a passing run costs nothing more | 5.5–8.8× |
| `EngineProcess.terminate` | listed by the scan | removed: nothing called it | — |

`test_joins_racing_start_never_register_after_it` was changed (start 1 s ahead, 40 ms spacing) and then put
back as it was: measured, it already had 15× (the start 27–33 ms after `start_at` against 500 ms, the first
join 11–13 ms into its 250 ms). A join takes about 15 ms under coverage, not the ~250 ms I had guessed in the
plan.

### The list
205 entries: 83 guards, 22 bounds, 13 races, 4 scaled, 56 data, 8 server, 11 measuring helpers, 8 perf-only.

The tightest margins:

| Margin | Entry | Bound / worst seen |
|---|---|---|
| 4.5× | `test_start_is_not_held_by_a_join_on_a_busy_wallet` | 1,000 / 222.0 ms |
| 4.7× | `test_bid_extends_the_deadline_closer_rearms` | 10,000 / 2,117.8 ms |
| 4.8× | `_busy_within` | 300 / 63.0 ms |
| 4.8× | `test_lifecycle_messages_forwarded` | 15,000 / 3,092.8 ms |
| 4.9× | `test_gate_start_bids_close_award` | 10,000 / 2,025.7 ms |
| 4.9× | `test_every_server_message_type_is_produced_and_valid` | 15,000 / 3,034.1 ms |
| 5.0× | `test_closer_holds_lock_bids_wait_then_not_live` | 2,000 / 402.0 ms |

Where the numbers come from (24 Nov, load 3–9, under coverage): the plugin during a full `make verify`
(8242c0b, battery), a 486-test run of the bid-race files (8f74379) and a run of the tests the review changed
(952b07d, AC), the latest winning per entry; prints over 2–5 runs for what the plugin can't see; junit call times
as an upper bound for the rest. The coarse join chain is at 7× since its cap went to 500 ms (see Deviations).

## Review
One `concurrency-clock` pass on `main..task/B13a`. It was read-only and ran only the unit and meta tests while
a verify ran. **No High finding.** H1, M2 and M5 held up. Every Medium is fixed below, along with the Lows that
were cheap; the rest are follow-ups.

| # | Finding | Done |
|---|---|---|
| M-a | `test_bid_extends_the_deadline_closer_rearms`: its 2 s deadline was set before the setup and the engine's boot, and the list's 1,150/97 hid the plugin's 2,000/897 | 5 s. Measured since: setup and boot 40–90 ms of their 3.8 s, the bid ≤ 146 ms of its 1.15 s. The entry carries the tightest, the close's 10 s wait (2.1 s, 4.7×), and opts out of the plugin's bid-race measure (`plugin=False`) because it bids near its deadline on purpose |
| M-b | Three restructured lock-holder tests still waited 1–1.1 s on the row against the 2 s `lock_timeout` (about 2×), and two were listed as "data" | The near deadline (or `start_at`) is set only once the waiters queue: 50 ms, then a 0.2–0.3 s sleep. Each held request now answers in 308–402 ms (5.0–5.6×), and a clock read before the lock always comes before the deadline exists |
| M-c | The H2 retry couldn't tell a busy wallet from a 2 s lock wait, couldn't see a 503 sent after a commit, and never ran (0 retries in the 5 runs) | Before a retry, the client asserts the 503'd join left nothing (key, registration, fee). The test holds one wallet until a join has answered 503, so the retry runs every time, and it fails on a `db_busy` log (the lock-timeout 503's) |
| M-d | The same 50 ms failure mode in `test_many_keys_one_user_one_registration` and `test_joins_racing_start_never_register_after_it` | Both join as clients now |
| M-e | The scan couldn't see a method call on an object, so three measuring helpers checked nothing and three gateway waits were unlisted | Any `x.method(…)` counts as a call of a listed `Class.method`; a measuring helper with no caller is a problem; the three are listed |
| L-a | "The bid's unlocked pre-check sees 5 minutes": the bid has no unlocked deadline check | Comments corrected (M-b) |
| L-b | `--measured` was always red, and its line numbers went stale | Sites carry their function's qualified name and the commit; an entry can opt out (the T−5 ms race, the rearm test); `--measured` on the latest measurements exits 0 |
| L-c | Missed `make_interval(…)` (the 0–40 ms claim race), `'…'::interval`, aliases, `.wait(NAME)`, `settimeout`, `fail_after`; a perf mark inside `pytest.param` or an `if` exempted the whole function | All caught or fixed, with unit tests |
| L-d | One number per function hides other races; the relay test's engine boot sat inside its 1 s | The relay's drops are made once the engine ticks (59–100 ms after their deadlines). Several numbers per function: follow-up |
| L-e | The coalescing bound uses the send loop's time, not receipt | Follow-up (B08's test) |
| L-f | Entries whose numbers didn't match their text | `_closed_after_answer` is `measures`; the socket test carries its measured 400 and close; the rigs' Redis timeouts are `server`; one text corrected |
| L-g | The plugin missed fired helper waits and lost bid races | Both recorded |
| L-h | `make perf`'s ref ids, a concurrent verify's JSON, an odd number of rounds | The ref's own ids are collected; only files the run's tests tagged are gathered; an odd count is named |
| L-i | Verify's coarse join can't tell "50 ms per lock wait" from a true 50 ms; `waited < 1.0` in the busy-wallet start test tests nothing about the design | Named here: the first is D1's trade-off (the tight copy in `perf` can); the second predates B13a |

## Verification

| Run | Result |
|---|---|
| Tests first (5920a5c) | the new tests as strict xfails on stubs; each mark off as its code landed |
| `make check` after the review fixes | exit 0 (59 s) |
| Measuring `make verify` with the plugin (8242c0b, 16:28–16:59, battery, load 3–9, my own runs beside it) | 4,027 passed; 1 failed: `test_claude_md_names_the_list`, a strict XPASS because I edited CLAUDE.md mid-run. Its numbers fed the list |
| Bid-race run, 486 tests (8f74379) and changed tests (952b07d), plugin on, under coverage | all passed |
| Final verify run 1, first try (57596cb, 19:07–19:35, AC) | 4,052 passed, 1 error: `OSError: No space left on device` in a test's teardown. The data volume had 861 MiB free of 460 GB, not from this work. With your approval I cleared npm's cache, uv's unused cache, an untagged Docker image and four orphaned Docker volumes (14 GiB free after) |
| **Final verify run 1** (57596cb, 20:05–20:34, AC, load ~3) | **exit 0, all 8 steps passed**: 4,053 passed, 1 skipped, 16 deselected (`perf`), pytest 1,658.7 s |
| **Final verify run 2** (57596cb, 20:35–21:03, AC, load ~3) | **exit 0, all 8 steps passed**: 4,053 passed, 1 skipped, 16 deselected, pytest 1,666.5 s |
| `make perf AB=main` (57596cb against `main` 066d181, ROUNDS=2, 21:04–21:20, AC, start load 3.1) | branch: 15 of 15 passed (1 the usual xfail) in both rounds, and the tree-only test passed; `main`: round 1 passed, round 2 failed `test_wallet_chain_never_holds_the_drop_tight` (the B15 flake, on `main`). Exit 1 for that. Numbers below |

```
make verify (final run 1):
  ruff            ok                   0.1 s
  format          ok                   0.0 s
  mypy            ok                   1.0 s
  pytest          ok                1658.7 s
  contract drift  ok                   0.9 s
  import-linter   ok                   0.1 s
  bandit          ok                   1.1 s
  pip-audit       ok                  33.2 s
  all passed
```

## Deviations
- **The measuring plugin and `--measured` weren't in the plan.** The plan said `seen_ms` would come from junit call
  times. Those were too coarse: a 10 s wait inside a 15 s engine test can't be judged by the test's call time. So
  `tests/_deadlines.py` (opt-in, it does nothing unless `DROP_MEASURE_DEADLINES=1`) times each guarded wait and
  each bid race at its call site, and `tools/timing_scan.py --measured` re-checks every listed margin from that.
- **The list grew to 205 entries**, against the plan's estimate of about 120. The plan said I would stop and ask if
  more than about 10 tests needed fixing. About 10 needed a change, so I went on.
- **A `server` kind** (8 entries), for timeouts the app itself applies (a lock timeout, an adapter's or a Redis
  client's timeout). These are the server-side bounds D2 = A leaves to B13b, listed so a new one is seen.
- **Prints for measuring.** Ten tests print what they race (`pytest -s`), where the plugin can't see it (DB-clock
  bounds and the held requests).
- **One threshold changed:** the coarse join cap went 300 → 500 ms, and its pin moved with it. The old join fails on
  `MIN_MISSES` either way, and the worst seen had crept to 71.8 ms (4.2× at 300). B13's perf thresholds are all
  unchanged.
- **A test was changed and put back** (`test_joins_racing_start…`): measured, it had 15× as it was. My plan's guess
  that a join takes ~250 ms under coverage was wrong: it takes about 15 ms.
- **The first H2 evidence** (5 runs, 0 retries) didn't exercise the retry; the review caught it. The final runs do.
- **Disk:** one verify run lost to a full disk (above).

## Follow-ups
1. **B13b** (D2 = A): `asyncio.sleep` used to let something happen (88 calls), sleep-paced polls, and server-side
   bounds (the join's 50 ms `statement_timeout`, the 2 s `lock_timeout`, rate-limit windows, in-flight caps, the
   rigs' Redis timeouts) are not scanned. The `server` entries are where to start.
2. **Several numbers per function** (review L-d): an entry carries one bound and one seen, the tightest; the others
   are in its text.
3. **`test_burst_is_coalesced`** (review L-e): its bound uses the send loop's time, not the messages' receipt.
4. **`test_wallet_chain_never_holds_the_drop_tight`** (from B15): it fails at a load of 3–7 on the BUSY hold
   (37–82 ms against 25 ms). `make perf` now shows which test went red and marks each run's load, but why the
   app-side `hold_ms` is that high (read on the same event loop as six chain writers) is not looked into.
5. **`make verify`'s coarse join** can't tell "50 ms per lock wait" from a true 50 ms; only the tight copy in
   `perf` can (D1's trade-off).
6. `test_many_users_join_paid_drop` still proves its retry with one forced 503. A 503 under real load was not seen
   in 7 runs.

## `make perf AB=main`
The table's columns are in run order. Every run is marked `L`: the load sampled before and after it was 4.8–6.3,
mostly the suite's own (the 5,000-socket fan-out test uses most of the machine). It was 3.1 at the start. B13a
changes no app code, so the two trees should match, and they do within noise. A selection (ms; the full table is
`build/perf-b13a.log`, the record `build/perf-b13a.json`):

| | main r1 | working r1 | working r2 | main r2 |
|---|---|---|---|---|
| bid HTTP p95 | 52.1 | 52.6 | 44.5 | 45.3 |
| bid hold p95 | 7.2 | 7.6 | 7.2 | 7.2 |
| bid lock wait p95 (200/s saturation) | 139.6 | 140.5 | 138.8 | 139.6 |
| close latency, spread p95 | 81 | 76 | 77 | 76 |
| close latency, burst p95 | 111 | 95 | 117 | 119 |
| gateway fan-out latency p95 | 354 | 348 | 352 | 384 |
| flood: replay bid_ms | 33.1 | 30.8 | 33.6 | 36.9 |
| flood: forged bid_ms | 48.3 | 46.6 | 44.8 | 40.6 |
| wallet wait, join chain max | – | 67.8 | 66.6 | – |
| wallet wait, bid chain max | – | 3.6 | 3.8 | – |
| B09b claim p50 at 100,000 due | – | 14.9 | 0.9 | – |
| `test_wallet_chain_never_holds_the_drop_tight` | ok | ok | ok | **FAILED** |

`–`: `main`'s tests don't write those numbers (B13a's `report()` is new). `test_bid_tx_p95_under_5ms_at_200_per_s` is
its usual xfail in all four runs. `test_final_second_bid…` (`working-only`): `rival_decided_ms` 164.6.
