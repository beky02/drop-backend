# B13 — A `make verify` that tells the truth, and a `make perf` that measures

**Status:** spec approved 23 Nov 2026 with A on D1, D2 and D3. **Closed with known gaps** ([report](report.md)):
criteria 3, 4, 6 and 7 met; 2 not met and 1 and 5 open, all in [B13a](../B13a/spec.md).
**Depends on:** B09d (merged)
**Blocks:** nothing formally. Every later task runs the gate, so this makes each of them cheaper and its result
believable.
**Read first:** CLAUDE.md (Commands), `Makefile` (`check`, `verify`), `pyproject.toml` (pytest markers),
`docs/tasks/B09d/report.md` (Verification), the timing tests listed below

## Why
`make verify` hasn't come back green for a correct tree in the last several tasks. B09b, B09g, B09j and B09d each
recorded a red run caused by timing guards, then reruns and A/Bs to prove nothing was wrong. In B09d the cause was
measured:

- The gate runs pytest with `--cov`. Under coverage, `test_bid_http_p95_reported` gives 216.8 / 250.1 ms on `main`
  and 169.5 / 243.2 ms on the branch (limit 150). Without coverage it passes.
- An in-process flood test failed under coverage even for its forged-body baseline.

So inside the coverage run these guards measure coverage overhead and laptop load, not our code. A gate that is
red for known reasons trains everyone to ignore it, and a real failure can hide behind a known one. The gate also
stops at the first failing step, so contract drift, import-linter, bandit and pip-audit didn't run at all in
B09d's last run.

## Goal
`make verify` is deterministic: on a correct tree it exits 0, and red means a bug. Timing is measured by
`make perf`, without coverage, on a machine fit for it, and compared with `main` in the same run.

## Scope
1. **A `perf` marker.** Each timing test is either moved under it or kept in `make verify` with a wide margin.
   The rule: a test that stays may use time only as a proxy for a property, with at least 4× margin against what
   it proves (for example, < 0.5 s against the 2 s lock timeout).
2. **`make verify`** deselects `perf`. It runs every step and reports each one, then fails at the end if any
   failed, so one red step no longer hides the others.
3. **`make perf`:**
   - runs the `perf` tests without coverage;
   - refuses on battery and warns above a 1-minute load of 4 (D3);
   - writes its numbers to `build/perf.json`;
   - `make perf AB=<ref>` alternates `<ref>` (a worktree in the scratchpad) and the working tree, N rounds, and
     prints both, which is the A/B done by hand in B09b, B09c, B09j and B09d.
4. **The B09d flood tests, redesigned.**
   - The API runs as its own uvicorn process, as `tests/smoke/test_reconcile_smoke.py` does.
   - The flood comes from another process, and the honest bid goes over a real socket.
   - Run on 19320be (before B09d) too, and report the result. If it passes there as well, say so: it is then a
     guard, not evidence of B09d's fix.
5. **The rule for later tasks** (D2): a task that touches the bid path, the engine, the gateway or the webhook
   runs `make perf AB=main`, and its report carries the numbers.

## The timing tests (from a search on 23 Nov 2026; the plan confirms each)

| Test | What it times | Proposed |
|---|---|---|
| `concurrency/test_bid_perf.py` (hold p95, HTTP p95, 5 ms criterion) | latency | `perf` |
| `concurrency/test_bid_soak.py` | throughput over time | `perf` |
| `concurrency/test_gateway_fanout_load.py` (p95 criterion) | fan-out latency | `perf` |
| `concurrency/test_engine_close_latency.py` (p95 < 1 s criterion, < 3 s guard) | close latency | `perf` |
| `integration/test_b09b_reconcile.py` (queue build < 3 s) | capacity | `perf` |
| `concurrency/test_b09d_flood.py` (the two bid tests, skipped today) | bid under a flood | `perf`, redesigned (scope 4) |
| `concurrency/test_bid_wallet_wait.py`, `concurrency/test_join_wallet_wait.py` (25 ms, 75 ms) | how long a busy wallet holds the drop | D1 |
| `integration/test_wallet_wait.py` (`low <= took < high`) | the wallet bound itself | D1 |
| `concurrency/test_join_concurrency.py` (< 1.0 s), `concurrency/test_engine_locks.py` (< 0.5 s), `integration/test_review_fixes.py` (< 1.0 s) | answered before a 2 s lock timeout | stay (2× to 4×: the plan widens any under 4× and says so) |
| `integration/test_b09d_socket.py` (< 1.0 s against a 5 s keep-alive) | the socket closes | stay (5×) |
| `unit/test_shared_basics.py` (clock within 1 s) | the clock helper | stay |

## Decisions for the user (A is recommended in each)

### D1 · The wallet-wait bounds (B09c criteria 1 and 5)
They prove a property ("a busy wallet never holds the drop") by timing it at 25 ms and 75 ms, which is tight.
- **A:** the tight bounds move to `perf`. `make verify` keeps a coarse version that still tells the design apart:
  under 150 ms, against 224–275 ms before B09c.
- **B:** move them to `perf` whole. `make verify` then has no test of the property.

### D2 · Does `make perf` gate hot-path tasks? (a CLAUDE.md and `.claude/commands/task.md` edit)
- **A:** yes. A task touching the bid path, the engine, the gateway or the webhook runs `make perf AB=main` before
  its report, on AC power, and records the numbers. Approving A approves that edit.
- **B:** `make perf` is run by hand when someone thinks of it (today's state, made easier).

### D3 · A loaded machine
- **A:** `make perf` refuses on battery, and above a load of 4 it warns and marks the numbers in `build/perf.json`.
- **B:** it refuses above a load of 4 too (strict, but it can block for a long while next to a browser and the
  frontend).

## Acceptance criteria
1. `make verify` on `main` with B13 exits 0 twice in a row on AC power, with no test marked `perf` in it.
2. Every timing assertion left in `make verify` has at least 4× margin against what it proves, and the report
   lists each with its margin.
3. `make verify` runs all its steps and reports each one, even after one fails.
4. `make perf` runs every `perf` test without coverage, refuses on battery, writes `build/perf.json`, and
   `make perf AB=<ref>` alternates both trees and prints both sets of numbers.
5. No threshold is changed. Each moved test's quiet-machine numbers are in the report, `main` against B13, for
   identical code.
6. The redesigned flood tests: the honest bid is accepted under a replay flood and under a forged flood, with the
   API in its own process. The result on 19320be is reported.
7. CLAUDE.md and the `/task` command say what D2 decides.

## How this task runs
- Spec first: D1–D3 are asked here, then `/task B13` writes the plan.
- **Time limit: 2 h** (the flood redesign is most of it).
- One review: `contract-keeper` isn't needed (no contract change), `concurrency-clock` on the moved tests' bounds.
