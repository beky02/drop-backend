# B09b — Reconciliation: a lost notify is credited within 5 minutes

> **B09g (22 Nov 2026):** a migration 0008 exists now: never edit it. An open top-up reserves room for 20 minutes
> (`RESERVE_FOR_MS`): keep it at least 15 minutes plus this task's worst credit delay.

**Depends on:** B09
**Blocks:** `TOPUP_ENABLED`
**Read first:** CLAUDE.md, TDD §2.2 and §10.2, ADR-015, `docs/tasks/B09/review-2.md`, `app/modules/topups/README.md`

## Goal
B09 criterion 3 made true under a backlog, one failed query and a deploy, with a stated capacity and an alert
before it is missed.

## The bugs (reproduced at f1f63be)
- The claim query (`repo.py` `_DUE_ORDERS`) joins the orders to a window over themselves at every claim. With
  ordinary statistics it is quadratic: about 700 ms per one-row claim at 2,000 due. A run then asks almost nothing.
- Fairness holds for the first batch only: a one-order user was asked 990th of 1,001.
- A deploy plus one failed query: 300.1 s. Twelve minutes of telebirr outage: no alert. One failed claim ends the
  run.

## Decision for the user: R12
With the bugs fixed, one worker at 300 ms latency keeps 5 minutes through one failed query up to about 7,000
abandoned orders a day (about 350 accounts at R4's limit).
- **A (recommended):** orders young enough to still be payable (under 20 minutes) are claimed first, fair per
  user within each group. Older orders are best effort under overload, with the alert.
- **B:** one queue. State the limit and alert.

## Scope
- **The queue (K2-1, K2-2, S2-4):** build the fair queue once per run with no self-join, then claim its ids by
  primary key with a recheck and `SKIP LOCKED`. A statement timeout on the worker's payments engine.
- **The lease (K2-4, K2-5):** its own column, anchored to the DB clock's minute. A failed query keeps its place
  in the queue. Spread a cohort over the slow gap's ticks.
- **Resilience (K2-6, K2-7):** a failed claim doesn't end a run. Alert on the oldest order without an answered
  query at about 60 s late and on runs where most queries fail, also when the run itself fails or is cancelled.
- **Unanswerable orders (K2-10, M2-L8):** past 24 h a case and the slow gap, with no new evidence row each minute.
- **Capacity (K2-8):** telebirr's HTTP pool and the DB pool match `RECONCILE_CONCURRENCY`'s bounds. ADR-015 and
  `infra/README.md` state measured numbers (a second worker adds none: the cron is unique).
- R12 as decided.

## Acceptance criteria
1. With 200k paid rows of history and statistics taken at 50 open orders, 3,000 due orders are all asked in one
   run at 300 ms latency.
2. With more users than the concurrency (25 × 40 plus one), the one-order user is asked within the first 26.
3. One failed query, also across a worker restart at any second of the minute → at most 300 s from payment to
   credit.
4. A total telebirr outage, a failed claim and a cancelled run each alert. A failed claim doesn't end the run.
5. An order that can't be answered for 24 h opens one case and stops taking a slot every minute.
6. A real-process smoke test (API, worker, mock, sockets) credits a lost notify within 300 s with one 503 and a
   backlog. The target order gets **no head start** in the queue (B09's unused script had one).
7. ADR-015 and infra state the measured capacity. R12 behaves as decided.

## How this task runs (agreed 22 Nov 2026, after B09's two review rounds)
- **Decision first:** R12 is asked in this task's plan, alone, before any code that depends on it.
- **Failing test first**, starting from `docs/tasks/B09/probes/concurrency.py.txt`. It must fail on the behaviour, not on a missing name.
- **One reviewer, one pass:** `concurrency-clock`, on this task's diff. Anything new it finds becomes a listed task, not
  another round. If it shows that a criterion below isn't met, that is reported to the user.
- **Time limit: 2 h.** At the limit, stop and report, done or not.
- Small commits that each pass. Migrations 0006 and 0007 are never edited: new schema takes the next free number.
  B09's six fixes share files, so they run one at a time.
