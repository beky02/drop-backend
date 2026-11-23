# B13a — The gate: what B13's review found

**Status:** listed from B13's `concurrency-clock` review (one pass, 23 Nov 2026, on `4314c1d..task/B13`). Not
approved yet. The user chose to list the high and medium findings here and move on: none is a launch blocker. B13's
criterion 2 is not met until H1, H2, M1 and M2 are done.
**Depends on:** B13
**Blocks:** nothing by itself. Until it lands, `make verify` can go red on H2 under load, and `make perf AB=main` is
not a fair A/B (M3).
**Read first:** CLAUDE.md (Commands), `docs/tasks/B13/report.md` (Review), `tests/meta/test_b13_gate.py`,
`tools/perf.py`, the tests named below

## Findings (the reviewer's)

| # | Severity | What | Fix proposed |
|---|---|---|---|
| H1 | High | `tests/concurrency/test_join_wallet_wait.py`: the coarse join bound (300 ms) doesn't catch the old join. B09c measured the old one at 218.8–277.0 ms with this test: under 30 ms writers it waits about 250 ms and gets the wallet, so it answers 201. B13 took the 2 s timeout for what the test sees. Revert the join to a plain lock wait and `make verify` stays green (the `_tight` copy in `perf` still catches it). | Require the misses: B09c saw 20 of 20 → 503, the old join never answers 503. Keep 300 ms as a cap. Also closes B09l finding 2. |
| H2 | High | `tests/concurrency/test_join_concurrency.py::test_many_users_join_paid_drop` failed B09d's verify under load (one 503 from the 50 ms wallet bound). Its timing is server-side (`statement_timeout`), so B13's scan can't see it. | Retry a 503 once with the same key (the contract: `Retry-After`, nothing stored) before asserting 100 × 201, or move it to `perf`. |
| M1 | Medium | `tests/meta/test_b13_gate.py`'s scan sees only direct `time.monotonic()` and `time.perf_counter()` calls. It misses aliases (`from time import …`, `import time as t`), `loop.time()`, the `_ns` variants and `wait_for(timeout=…)`. It skips `tests/meta`, and its substring match on "perf" in decorators exempts things like `usefixtures("perf_db")`. Timing in `make verify` it doesn't list: `test_gateway_live.py` (coalescing bounds on `loop.time()`), `test_bid_vs_closer.py` (the T−5 ms race, a 500 ms deadline), `test_bid_concurrency.py` (800 ms), `test_shared_basics.py:338` (clock within 1 s). Helpers listed as "the caller asserts" let any caller assert any bound unlisted. | Match any clock read. Treat callers of a measuring helper as timed. Keep a hand-made list of the deadline tests with their margins. Each newly found one gets ≥ 4× or moves to `perf`. |
| M2 | Medium | `tests/concurrency/test_bid_wallet_wait.py::test_final_second_bid_is_not_decided_by_anothers_wallet` (700 ms deadline) stays without the margin the plan required. Its budget is three tries plus an HTTP bid, which reached 190–545 ms under coverage. Its sibling moved to `perf` at 1.4×. | A longer deadline if the outcome still tells the designs apart, else `perf`. |
| M3 | Medium | `tools/perf.py`: the A/B's two arms run different test sets in one session (the real flood runs only on the tree side, just before `test_bid_perf`), and the ref always runs first. | The same ids in both arms; the tree-only ids in a run of their own; ABBA order. |
| M4 | Medium | 8 of 15 perf tests report no numbers: B09b's two write no JSON, and the D1 `_tight` tests and the colluding test only `print`. On a ref older than B13 the `_tight` ids don't exist, so the A/B never runs them there. The flood's `bid_ms` isn't in the headline table. | Each perf test writes `build/*.json`. Map `_tight` ids to their old names on older refs. Add `bid_ms` to the headline. |
| M5 | Medium | `tests/concurrency/test_b09d_flood.py` never asserts the flood. If replays start getting 400s, or every request is a transport error, the guard still passes. | Assert replay → 200s, forged → 4xx only, no transport errors, and that the flood was still running when the bid was answered. |

Also from the review, low and optional here (in B13's report):
- `collect_perf_ids` ignores pytest's exit code, and an empty id list runs the whole suite.
- Stale result files can be gathered as fresh.
- The load is sampled once.
- No `-p no:cov`.
- `tests/integration/test_wallet_wait.py` isn't marked `slow`, so `make check` runs its `_tight` copy.
- Some deadlines aren't pinned.
- The flood client isn't killed on a failed start.
- Three comments are wrong.

## Acceptance criteria (draft, for the plan to confirm)
1. Reverting B09c's join to a plain lock wait fails `make verify` (H1).
2. `test_many_users_join_paid_drop` passes under the load of a full `make verify` five times in a row, or is in
   `perf` (H2).
3. Every clock read and deadline in a test `make verify` runs is either `perf` or listed with ≥ 4× margin, by a scan
   that also catches aliases, `loop.time()` and the `_ns` variants (M1, M2). B13's criterion 2 is then met.
4. `make perf AB=main` runs the same tests in both arms in ABBA order and prints a number for every perf test (M3,
   M4).
5. The flood guard fails when the flood isn't the flood it claims to be (M5).
6. Then B13's criterion 1: `make verify` exits 0 twice in a row on AC power.
