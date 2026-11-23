# B09k — Reconciliation: what B09b's review found

**Status:** listed from B09b's `concurrency-clock` review (one pass, 23 Nov 2026). Not approved yet. **Findings 1 and 5
were fixed in B09b** (a302720) on the user's go-ahead: the rest is this task.
**Depends on:** B09b
**Blocks:** nothing by itself (finding 2 matters once the real adapter exists)
**Read first:** CLAUDE.md, `docs/tasks/B09b/report.md` (Review), ADR-015 (A lost notify),
`app/modules/topups/reconcile.py`, `tests/unit/core/test_payments.py` (`_asked`)

## Findings (the reviewer's, at 3297e7d)

| # | Severity | What | Fix proposed |
|---|---|---|---|
| 1 | medium, **fixed in B09b** | arq cancels running jobs at SIGTERM (`job_completion_wait` 0). A deploy kills the calls in flight, and their lease (tick + 55 s) keeps the startup run of the same tick from asking again. On the slow gap, killed at T+3:30 and the T+4 query failing: about **344 s**. `_asked` models only a restart that replaces a whole run, never a killed query. Orders under 15 minutes (payable) are not affected (about 225 s). | On cancel, a shielded transaction ends the leases of unfinished claims (compare-and-set on lease and count). A "killed" case in `_asked`. |
| 2 | medium | httpx's timeout is per phase, not a deadline, so a call can outlive its lease and an order can be asked twice at once (harmless: the count makes the CAS safe, settle is idempotent), and the credit bound grows by the overrun. | `asyncio.timeout(timeout_ms)` around the call; a timeout is a failed query. |
| 3 | low | The claim reads `clock_timestamp()` before `_CLAIM` runs, so a slow claim statement eats the 5 s slack. | `clock_timestamp() < :stop` inside `_CLAIM`, and its `clock_timestamp()` as `asked_at`. |
| 4 | low | A worker clock more than 5 s ahead makes every run claim nothing, and only the late alert shows it. | Log `skew_ms` per run, alert above 2 s. |
| 5 | low, tests, **fixed in B09b** | The failure loop runs only with the worker 1 s late. At −5 s the worst is **290.3 s** (still under 300 s; B09b's docs said 285.3 s). The model assumes a due order is reached before the cut-off, and charges 300 ms only. | Run it at ±5 s, state the capacity condition. |
| 6 | low | A startup run at :55–:59 and the :00 run share a tick, each up to `concurrency` calls, with a pool of `concurrency + 2`: a PoolTimeout is a lost chance of our own. No test has two aligned runs of one tick. | Pool 2 × concurrency + 2, or one semaphore per process. A test. |
| 7 | low | `mostly_failed` counts failures past 24 h (they have a case) and misses unexpected errors: a few unanswerable orders can alert every 3 minutes at a quiet hour. | Count unexpected errors; leave past-24 h ones out. |
| 8 | info | `check_now` ends a live lease, so a run of the same tick may ask while the first call is out. Harmless. | Say so in the module README. |

The reviewer found the CAS, lock order, transaction scope, liveness, cancellation and the test-only `aligned` flag
sound (B09b report, Review).

## Acceptance criteria
1. Findings 2–4 and 6–8 fixed or explicitly declined, each with a test where it changes behaviour. Finding 2 holds
   for the real adapter only: the mock already puts `asyncio.timeout` around the whole call.
2. `make verify` green on AC power.
