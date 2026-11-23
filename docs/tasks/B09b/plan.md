# B09b — Reconciliation: a lost notify is credited within 5 minutes — plan

Branch `task/B09b` from `main` at 83e4c50. Time limit 2 h (spec), clock started at about 10:50. **Approved 23 Nov 2026 with R12 = A.**

## In short

Today one run of `reconcile` re-sorts every due order at every claim (quadratic), is fair only for its first batch,
writes its lease into `next_check_at` (so a failed query loses its place and a startup run's lease can outlive the
next tick), ends on one failed claim and says nothing during an outage. This plan:

- builds the fair queue **once per run** (one window query, no self-join), then claims ids **by primary key**
  with a recheck and `SKIP LOCKED`;
- moves the lease to **its own column** (migration 0009), anchored to the **DB clock's minute**;
- spreads orders on the 3-minute gap over the three ticks by their id;
- keeps a run going through failed claims, and alerts on late orders, mostly failed runs, failed and cancelled runs;
- opens one case for an order that can't be answered past 24 h and moves it to the 3-minute gap;
- sizes telebirr's HTTP pool and the DB pool from `RECONCILE_CONCURRENCY`, with a statement timeout;
- does R12 as you decide.

## 1. The decision: R12 (asked alone, before any code that depends on it)

With the bugs fixed, one worker at 300 ms latency keeps 5 minutes through one failed query up to about 7,000
abandoned orders a day (about 350 accounts at R4's limit of 20).

- **A (recommended):** orders young enough to still be payable (created under 20 minutes ago, `RESERVE_FOR_MS`)
  are claimed first, fair per user within that group; then the older ones, fair per user. Criterion 3 then holds
  where a payment can happen, whatever the backlog. Older orders are best effort under overload, with the alert.
  ADR-015 states the limit.
- **B:** one queue, fair per user. State the limit and alert. A flood of old orders can then delay every lost
  notify, including the payable ones.

Only the queue's sort key depends on this (`repo._DUE_QUEUE`): with B it drops the group column. Everything else in
this plan is the same either way.

## 2. Conflicts and readings (not resolved silently)

1. **TDD §2.2 step 6 says "every 5 min".** ADR-015 (B09 plan D1) runs every minute. Not new, but the TDD text is
   stale. I'll change the TDD line to point at ADR-015 (no behaviour change). Say if you'd rather leave the TDD.
2. **Criterion 3, "a restart at any second of the minute".** On the 3-minute gap, 300 s allows exactly **one lost
   chance** between two answers: a failed query, a query killed by the restart, or a tick whose whole claim window
   the restart takes. A restart that keeps the worker down past 45 s of a tick *and* one failed query is two lost
   chances, which is over 300 s (about 5 min). My reading, which the tests check: one failed query **plus** a
   restart at any second, where the startup run stands in for any tick it missed. The startup run's own query may be
   the failed one. A restart down longer than a tick's window is itself the lost chance. arq's restart is seconds.
   Payable orders (under 15 min) are on the 1-minute gap, so they have room for three lost chances.
3. **"Alert … at about 60 s late."** A single failed query is normal (criterion 3 allows one), so I alert when an
   order is still unanswered at the end of a run more than 60 s after its time, which is to say it lost its second
   chance. One failed query alone doesn't alert. That is "before it is missed" (a third loss would miss 300 s).
4. **"A cancelled run alerts."** A deploy cancels the run in progress, so each deploy alerts once (at `warning`,
   message `reconciliation run cancelled`). Failed claims and failed runs are `error`.
5. **"Can't be answered for 24 h."** There is no "last answered" column. I read it as: the order is past 24 h old
   and its query fails. (Past 24 h, an answer expires it or ends checking, so it is still due only if it can't be
   answered.)

## 3. Design

### 3.1 The tick (pure, `app/core/payments.py`)

All times on the DB clock. `SKEW = 5 s` is how far the worker's clock may be from the DB's.

- `check_tick(due)`: the minute a run stands for, `floor((due + SKEW) / 1 min)`. A run that starts at :56 of a
  minute is the next minute's run.
- `check_lease_until(tick) = tick + 1 min − SKEW`: before any next run's `due`.
- `claims_until(tick, timeout_ms) = min(tick + 45 s, lease − timeout − 5 s)`: every call ends before its lease.
  A startup run 40 s into the minute claims for 5 s, and its failed queries are asked at the next tick
  (K2-4: 300.1 s becomes at most 285 s + latency).
- `next_check_at(created_at, tick, spread)`: an exact `tick + k min − SKEW`. Under 15 min old `k = 1`. Older
  `k ∈ {1, 2, 3}` is chosen so that the order is asked on ticks whose index ≡ `spread` (mod 3), where
  `spread = order_id.int % 3`: a cohort answered in one tick is spread over the slow gap's three ticks. The gap
  is never more than 3 ticks.
- `unanswered_next_at`: the same slow gap, for an order past 24 h whose query failed.
- `late(due, next_check_at)`: more than 60 s late. `mostly_failed(asked, failed)`: at least 3 failed and over half.
- The old `check_claim_budget_ms` goes. `CHECK_BACKLOG_MS` (2 min) becomes `CHECK_LATE_MS` (60 s).

### 3.2 The queue and the claim (`repo.py`, `reconcile.py`)

- `due_queue(due, young_since, limit)`: one statement per run. It reads due orders through the partial index
  (`next_check_at <= :due AND status <> 'PAID' AND (check_lease_until IS NULL OR check_lease_until <= :due)`), with
  `row_number() OVER (PARTITION BY user_id, created_at <= :young_since ORDER BY next_check_at, id)`, ordered by
  `(old, turn, next_check_at, id)`. No join and no lock. It returns ids only, up to 20,000 (more than any run can ask).
  If a full queue runs out with time left, it is built again.
- `claim(ids, due, lease)`: by primary key, rechecking the same conditions, `FOR UPDATE SKIP LOCKED`, then
  `check_lease_until = lease, check_count = check_count + 1 RETURNING check_count`. It doesn't touch `next_check_at`,
  so a failed query keeps its place (K2-5).
- A compare-and-set on `(check_lease_until, check_count)` schedules the next check, gives up, or (past 24 h,
  failed) moves to the slow gap and opens the case. `check_now` sets `next_check_at = now` and clears the lease, so
  a notify still wins (X1).
- `payments_engine` gets `statement_timeout = 5 s`.

### 3.3 The run

- The run reads `due` once, builds the queue, and claims while `db now < claims_until`. When it is not aligned
  (tests only, `aligned=False`), the run's own start counts as its tick, so that any second of the minute acts
  like the first. The worker always runs aligned.
- A failed claim (or queue build) is logged and counted, its ids go back to the front of the queue, and the run
  pauses 1 s and goes on. The run alerts once with the count (`reconciliation claim failed`).
- At the end it alerts on `late` (`reconciliation late`, with the oldest lateness in seconds) and on `mostly_failed`
  (`reconciliation queries failing`). On an exception it alerts `reconciliation run failed` and re-raises. On
  `CancelledError` it alerts `reconciliation run cancelled` and re-raises.
- Past 24 h, a failed query opens one `QUERY_UNANSWERED` finance case (the kind is free text under 0006's regex) and
  schedules the slow gap. It stores no `payment_events` row.

### 3.4 Capacity (K2-8)

- `build_telebirr(..., max_connections=…)`: the worker gets `httpx.Limits(max_connections=RECONCILE_CONCURRENCY + 4)`.
  The API gets `telebirr_max_in_flight + topup_max_in_flight` (128 by default; httpx's default of 100 is less), so
  no call waits in the pool and spends its timeout there.
- Worker DB pool: `RECONCILE_CONCURRENCY + 1` (claims) `+ 8` (waiting credits) `+ 3` (settlement, alerts), no
  overflow surprises. `RECONCILE_CONCURRENCY` goes from `le=200` to `le=64`, so the pool stays under Postgres's 100
  with the API's pool beside it. infra states the total.
- I'll measure: queue build ms and per-claim ms at 3k, 20k and 100k due with stale statistics, and orders asked per
  run at 300 ms. Those numbers go into ADR-015 and `infra/README.md`. A second worker adds nothing, because the cron
  is unique.

## 4. Migration 0009 (`0009_reconcile_lease.py`)

`ALTER TABLE topup_orders ADD COLUMN check_lease_until timestamptz`, `drop_readonly` gets a column grant on it, and
the downgrade drops it. 0006, 0007 and 0008 stay unedited. The due index (0006) stays: the queue reads it.

## 5. Criteria → tests

Tests first. The probe's checks become assertions, and they fail on the behaviour at 83e4c50 (they call only
`reconcile(...)` and read the DB).

| # | Criterion | Test(s) |
|---|---|---|
| 1 | 200k history, stats at 50, 3,000 due: all asked in one run at 300 ms | `tests/integration/test_b09b_reconcile.py::test_3000_due_asked_in_one_run_with_stale_stats` (slow, about 40 s; it also prints queue and claim ms for the docs) |
| 2 | 25 × 40 + 1: the one-order user within the first 26 | `::test_one_order_user_asked_within_first_26[old]`, `[young]` |
| 3 | One failed query, also across a restart at any second → ≤ 300 s | unit `tests/unit/core/test_payments.py::test_one_lost_chance_within_300_s` (every payment second over 24 h × one failure at any query × a startup at every second standing in for a missed tick), `::test_k2_4_deploy_plus_failure` (the probe's 300.1 s), `::test_lease_ends_before_the_next_tick`, `::test_spread_keeps_three_ticks`; integration `::test_failed_query_keeps_its_place`, `::test_startup_run_late_in_the_minute` (waits for DB second 30–44, at most 60 s), `::test_cancelled_run_asked_next_tick` |
| 4 | Outage, failed claim, cancelled run each alert; a failed claim doesn't end the run | `::test_outage_alerts`, `::test_failed_claim_alerts_and_run_goes_on` (12 of 12 asked), `::test_cancelled_run_alerts`, `::test_failed_run_alerts`; existing `test_backlog_alerts` / `test_no_backlog_no_alert` updated to 60 s |
| 5 | Unanswerable 24 h: one case, no slot every minute | `::test_unanswerable_after_24_h_one_case_slow_gap` (two failed runs: one case, next check about 3 ticks out, no new `payment_events`) |
| 6 | Real processes: lost notify credited ≤ 300 s with one 503 and a backlog, no head start | `tests/smoke/test_reconcile_smoke.py` (marker `smoke`; API + worker + mock as subprocesses over TCP, Testcontainers DB/Redis; mock gains a dev-only `/simulate/query-fault` and `MOCK_QUERY_LATENCY_MS`). Target: one order of a one-order user, 30 min old, paid right after an answered PENDING, among 1,000 due orders of 25 users in the same group. `make smoke-reconcile`, not in `make verify` (up to about 6 min) |
| 7 | ADR-015 and infra state the measured capacity; R12 behaves as decided | `::test_r12_young_orders_first` (or `::test_r12_one_queue` with B); docs read in review |

Existing reconcile tests keep passing. Those that call `reconcile` go through `PayRig.worker_ctx`, which runs
unaligned. The probe's N3 is B09c's.

## 6. Files

- `app/core/payments.py`: the tick functions (§3.1). 100 % covered.
- `app/modules/topups/repo.py`: `due_queue`, `claim`, the CAS updates, `check_now`, `oldest_late`.
- `app/modules/topups/reconcile.py`: the run (§3.3). `cases.py`: `QUERY_UNANSWERED`.
- `app/entrypoints/worker.py`: the pool, the statement timeout, the telebirr limits. `app/adapters/telebirr/*`:
  `max_connections`. `app/shared/config.py`: `le=64`.
- `migrations/versions/0009_reconcile_lease.py`.
- `tools/telebirr_mock_server.py`: the query fault and latency (dev only, behind the existing `/simulate` guard).
- Tests above; `tests/_payments.py` (a `shift_time` helper that moves every order timestamp, the lease included).
- `docs/decisions/ADR-015-payments.md`, `infra/README.md`, `app/modules/topups/README.md`, TDD §2.2 line (§2.1).
- `Makefile`: `smoke-reconcile`. `pyproject.toml`: the `smoke` marker, excluded by default.
- No contract change: nothing in `openapi.yaml` or the WS schema moves. No golden change. No new dependency.

## 7. Risks

- **Time.** 2 h is tight for all of this. The order of work: tests → core → migration and repo → run →
  alerts and cases → capacity → docs → smoke. If the limit comes first, the smoke test (criterion 6) is the
  likeliest to be left, and the report says so.
- **The dead zone.** An aligned run that starts between :45 and :55 claims nothing; the next tick does. Tests run
  unaligned, except the one that checks the alignment, so they don't fail by the second they start at.
- **Skew.** A worker clock more than 5 s ahead of the DB's would make leases outlive the next run's `due`. NTP keeps
  it well under; infra says so.
- **Double asks.** None in normal runs: a call ends before its lease. A query is a read and settle is idempotent, so
  one would be harmless.
- **`make verify` timing guards** fail on battery or under load (memory). I'll run it on AC, once.

## 8. How it is verified

`make check` after each commit. `make verify` once at the end. One `concurrency-clock` review pass on the diff;
what's new from it becomes a listed task, not another round. Then `report.md` and the PR `B09b: Reconciliation: a
lost notify is credited within 5 minutes`.
