# B09b — Reconciliation: a lost notify is credited within 5 minutes — report

Branch `task/B09b` from `main` at 83e4c50. Plan approved 23 Nov 2026 with **R12 = A** (payable orders first).
Time limit 2 h: started about 10:50, stopped at the limit (12:45); `make verify` finished at 12:48 on your instruction.

## What changed

- **One fair queue per run** (`repo._DUE_QUEUE`): one statement through the due index, with no join and no
  lock. Payable orders (created under 20 minutes ago) come first, then the rest, and inside each group it is
  fair per user. Claims go by primary key with a recheck and `SKIP LOCKED` (`repo._CLAIM`), in queue order.
- **The lease in its own column** (migration 0009, `topup_orders.check_lease_until`). A run stands for one minute
  of the DB clock (`core.payments.check_tick`). Its leases end 5 s before the next tick, and it claims until 45 s
  into its minute. A failed query keeps its place (`next_check_at` is never touched by a claim). The next check and
  the end of a claim are compare-and-set on `(check_lease_until, check_count)`. `check_now`, `stop_checking` and
  `mark_paid` end any lease.
- **The slow gap spreads a cohort** over its three ticks by the order id (`next_check_at(created, tick, spread)`).
- **Resilience and alerts** (`reconcile.py`): a failed claim (or queue build) puts its ids back at the front, waits
  1 s and goes on. The run alerts on `reconciliation late` (an order still unanswered more than 60 s after its
  time), `reconciliation queries failing` (at least 3 failed and over half), `reconciliation claim failed`,
  `reconciliation run failed`, and `reconciliation run cancelled` (warning).
- **Unanswerable past 24 h**: one `QUERY_UNANSWERED` finance case and every third tick, with no evidence row.
- **Capacity**: telebirr's HTTP pool (worker: concurrency + 2; API: both in-flight caps) and the worker's DB pool
  (concurrency + 12) follow `RECONCILE_CONCURRENCY`, which is now at most 64. A 5 s statement timeout is set on the
  payments engine.
- **telebirr mock** (dev only, behind the existing `/simulate` guard): `/simulate/query-fault/{id}?count=` and
  `/simulate/query-latency?ms=`.
- **Docs**: ADR-015 (the lost-notify section and the measured capacity), `infra/README.md`, the module README,
  and TDD §2.2 step 6 (now points at ADR-015 instead of "every 5 min").
- No contract change. The contract's "a query that failed … is repeated at any age" still holds. No golden change
  and no new dependency.

## Criteria ↔ evidence

| # | Criterion | Evidence | Status |
|---|---|---|---|
| 1 | 200k history, stats at 50, 3,000 due, all asked in one run at 300 ms | `test_3000_due_asked_in_one_run_with_stale_stats`: **3,000 of 3,000 in 42.5 s** (concurrency 24). On main it xfailed. `test_claim_cost_with_a_large_backlog`: queue **14 / 73 / 109 ms** at 3k / 20k / 100k due, claim of 24 **1.3 / 1.0 / 1.0 ms** (it was 1.9 / 23.5 / 130 ms per one-row claim) | met |
| 2 | 25 × 40 + 1: the one-order user within the first 26 | `test_one_order_user_asked_within_first_26[old]`, `[young]` pass. On main the user was 990th | met |
| 3 | One failed query, also across a restart at any second → ≤ 300 s | `test_one_lost_chance_within_300_s` (worker clock −5 / +1 / +5 s): every creation offset, every failure position, a startup run at every second standing in for a missed tick. `test_a_deploy_that_kills_a_query_costs_no_chance`: a deploy kills the call in flight at every second, plus one failed query. Worst **290.3 s** (with the lease left behind the same model gives 344.3 s, review finding 1). `test_deploy_ends_the_leases_of_killed_queries` (failed on the code before the fix), `test_k2_4_deploy_plus_one_failure` (it was 300.1 s), `test_startup_run_late_in_the_minute` (real alignment, DB second 32–40), `test_failed_query_keeps_its_place`, `test_cancelled_query_is_asked_again_next_tick` | met, as read in plan §2.2: a restart that keeps the worker down past 45 s of a tick is itself the lost chance |
| 4 | Outage, failed claim, cancelled run each alert; a failed claim doesn't end the run | `test_outage_alerts`, `test_failed_claim_alerts_and_run_goes_on` (12 of 12 asked; on main 2 of 12 and raised), `test_cancelled_run_alerts`, `test_failed_run_alerts`, `test_backlog_alerts` | met |
| 5 | Unanswerable for 24 h: one case, no slot every minute | `test_unanswerable_after_24_h_one_case_slow_gap`: 7 ticks, asked 3 times, one case and one alert, no `payment_events` row | met |
| 6 | Real processes: lost notify credited ≤ 300 s with one 503 and a backlog, no head start | `tests/smoke/test_reconcile_smoke.py` (`make smoke-reconcile`, run once at 3297e7d): API (uvicorn), worker (arq with its own cron) and mock (uvicorn) as processes over TCP, 300 ms latency, 1,000 due orders of 25 users in the target's group, the target due no earlier than any of them. Paid right after an answered "pending", next query 503: **credited 120.9 s after payment**, asked twice since (the 503, then the answer), all 1,000 backlog orders asked. That run's spread put the target's next check on the next tick; the slow gap's worst case (3 ticks, then the retry) is the unit simulation's 290.3 s | met |
| 7 | ADR-015 and infra state measured capacity; R12 behaves as decided | ADR-015 Consequences, `infra/README.md` Capacity; `test_r12_young_orders_first` | met |

`make verify` at 3297e7d, finished after the time limit at your instruction (20 min 38 s of tests, part of it on battery): ruff, format, full mypy (364 files), **3,062 passed, 5 failed, 1 skipped (the smoke test), 12 xfailed**, app/core coverage 100 %. The 5 failures were all `ORDER_EXPIRED` from the mock's `/simulate/pay`: the Mac slept and woke at 12:34 during the run, and the Docker VM's clock was still about 20 s off the host's afterwards (the mock refuses payment after an expiry set from the DB clock; the memory notes the same after a wake). Rerun alone they pass, 5 of 5. They are `test_bid_bodies_match_contract`, `test_b09_bodies_match_contract`, `test_b09_failed_busy_and_limited_match_contract`, `test_signed_copies_do_work_three_times` and `test_webhook_503_may_have_applied`. The steps after pytest, run by hand: contract drift OK, import-linter 6 kept, bandit clean, pip-audit no known vulnerabilities. So it exited 2 and is **not one green run**; the timing guards passed in it.

**Second `make verify`, at 28ba524 (after the fix of review findings 1 and 5)**, on AC power under `caffeinate -i -s`,
nothing else of this task running, the machine's load average 4–6 from other work: ruff, format, full mypy, **3,070
passed, 2 failed, 1 skipped (the smoke test), 12 xfailed**, coverage 100 %. Both failures are timing guards on paths
this diff doesn't touch: `test_bid_http_p95_reported` (p95 220 ms, limit 150) and
`test_5000_sockets_50_bids_per_s_p95_under_1s` (4,993 of 5,000 sockets). A/B against `main` (a worktree, each test
alone, kept awake, each side importing its own code), bid HTTP p95 in ms:

| Round | main | branch |
|---|---|---|
| 1 (branch first) | 74.4 | 161.8 |
| 2 (branch first) | 74.2 | 517.2 |
| 3 (main first) | 75.3 | 80.5 |
| 4 (main first) | 103.8 | 111.8 |
| 5 (main first) | **259.7** | 69.9 |

`main` fails the same guard under this load. The gateway fan-out test passed alone on both sides in all four runs. The
bid route runs no code this diff changed (in the test the API gets the mock adapter directly; the new column is on
`topup_orders`). So: machine load, not a regression, as recorded for B09j. Still **not one green run**.

## Deviations from the plan

- **Unanswerable orders use a fixed 3-tick gap, not the spread.** Tests move time by backdating rows, so the real
  minute's index doesn't advance and the spread landed on the same tick every run: 4 asks in 7 ticks. A fixed gap
  is deterministic and still "the slow gap". Answered orders keep the spread.
- **The criterion 3 simulation is narrowed** so it fits `make check`: three creation offsets for restarts, and
  failures within 4 ticks of the restart (a failure far from it is one of the single-failure cases already covered).
  It takes 1.5 s.
- **The smoke test is skipped unless `DROP_SMOKE=1`**, so `make verify` shows it as skipped rather than running it.

## Review (`concurrency-clock`, one pass)

No blocker. Two medium, five low, one info. Listed as **B09k** (`docs/tasks/B09k/spec.md`). After the report you
asked for the best before merging, so **findings 1 and 5 were fixed here** (a302720, failing test first in ed38e37):
they were criterion 3. The rest stay in B09k.

- **Medium, criterion 3 (finding 1):** a deploy cancels the run, and the calls it kills keep their lease, so the
  startup run of the same tick doesn't ask them again. On the slow gap, with one more failed query: about 344 s.
- **Medium (finding 2):** httpx's timeout isn't a deadline, so a call can outlive its lease (a double ask, harmless,
  and a longer bound).
- **Low:** the claim's clock read before the statement (3), skew over 5 s goes unnoticed (4), the simulation runs at
  one skew only, worst 290.3 s at −5 s (5), two runs of one tick can exceed the HTTP pool (6), `mostly_failed`
  counts past-24 h failures (7). Info: `check_now` ends a live lease (8).
- Sound: the CAS (count only goes up), lock order and transaction scope, liveness and cancellation, the requeue,
  and `aligned=False` used by tests only.

## Follow-ups

- **B09k** (listed): the review's findings 2–4 and 6–8. Findings 1 and 5 are fixed here.
- `make verify` green in one run on a quiet machine: the second run's only failures were the two timing guards above.
- `docs/tasks/B12/spec.md` still names the old alert `topups.reconcile_backlog`: it is now `reconciliation late`.
- The smoke test's run had the target's next check on the next tick; it could also be set to the slow gap's worst
  case (3 ticks) by choosing an order id, at the cost of about 3 more minutes.
- No PR: this repository has no remote and no `gh`. Earlier tasks were merged to local `main` on your instruction.
- Keep `TOPUP_ENABLED` OFF (B09d, B09f, B09k, telebirr Q2–Q5).
