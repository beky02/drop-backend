# B09l — Wallet bounds: what B09c's review found — plan

Branch `task/B09l` from `main` at 5221653 (B13a merged). **Plan approved 24 Nov 2026 at 22:45 with A on D1–D4.**
Contract 0.12.0 → 0.12.1 (patch, wording only). No migration, no dependency, no golden change.

## In short
- **Finding 1 (join queue):** a join takes a non-waiting advisory lock on (drop, user) before it touches the drop.
  If another join of the same user to the same drop holds it, this one answers 503 + `Retry-After: 1` at once,
  without touching the drop. So one user's joins hold the drop for at most one 50 ms wallet wait, not N of them
  (D1).
- **Finding 3 (busy retries):** each retry of a busy bid counts against the per-user bid limit (10 per second). So
  a busy wallet gives an account no more drop-lock takes than any account already has. ADR-015 states the bound
  (D2).
- **Finding 2:** done in B13a (H1). Nothing to do but cite it.
- **Findings 4, 5, 7, 8** are small, if you say A on D3. Finding 4: the tight join test reports the wallet wait
  and the rest of the hold apart. Finding 5: versions compared as numbers. Finding 7: `BidTimings` gets the
  request's total time and its try number. Finding 8: two restore tests using the join's real options.
- **Finding 6** (the quiet A/B of B09c itself) stays out (D4).

## 1. Where each finding stands at 5221653

| # | Finding | Today |
|---|---|---|
| 1 | Concurrent joins of one user to one drop queue on the insert, each spending its 50 ms while the group holds the drop `FOR SHARE` | **Open.** `join()` takes `lock_key` (user, key) only. Different keys don't share it |
| 2 | The chain tests can pass with no wallet miss | **Done in B13a (H1):** `MIN_BUSY_TRIES` = 20 in `test_bid_wallet_wait.py`, `MIN_MISSES` = 10 in `test_join_wallet_wait.py`. B09l's spec already says so |
| 3 | A busy 503 is free and unrecorded, and each request takes the drop up to 3 times: about 30 takes a second per account | **Open.** The router counts the request once (`bid_user`, `bid_drop`). The service's 2 retries count nowhere |
| 4 | The join guard 75 ms vs 62.6 ms max | **Open, but only in `make perf` since B13** (`…_tight`). The last perf run: 67.8 / 66.6 ms max against 75 ms. `make verify` runs the coarse 500 ms cap plus `MIN_MISSES` |
| 5 | `test_b09j_bodies.py` compares versions as text | **Open** (line 71). It passes today only because "0.12.0" ≥ "0.10.0" is also true as text |
| 6 | B09c's perf A/B wasn't on a quiet machine | B09c's follow-up, see D4 |
| 7 | `BidTimings.tx_ms` / `hold_ms` describe the deciding try only | **Open** |
| 8 | The `statement_timeout` restore is tested with the bid's options only | **Open.** `tests/integration/test_wallet_wait.py` uses `savepoint=False, fresh_key=True` throughout |

## 2. Decisions (A is my recommendation in each)

**D1 — Finding 1: what a second join of the same user to the same drop does while one is running.**
- **A. Try, else 503 at once.** `pg_try_advisory_xact_lock(JOIN_LOCK_NS, hashtext('<drop>:<user>'))`, after the
  unlocked pre-check and before `lock_for_registration`. If it is taken, the join answers 503 `INTERNAL` +
  `Retry-After: 1`, charges and stores nothing, never touches the drop, and frees its connection at once.
  - Of N concurrent joins, one holds the drop. The rest hold nothing.
  - The cost: a client that double-submits with two keys gets one 503, then 200 `ALREADY_JOINED` when it
    retries. Today it gets 200 at once.
  - One more statement per join. That's not the bid's hot path.
- **B. Wait, as `lock_key` does (the reviewer's proposal as written).** No new 503, and the queued joins don't
  hold the drop. Two problems remain:
  - Each queued join still holds a pool connection while it waits: up to 20 per user for up to ~1.1 s, as today.
  - When one join ends, the next takes the drop for its own 50 ms. A start or admin command waiting on the row
    gets in between only because its backend wakes before the next join's round trip arrives. That is a
    scheduling race, not a bound.

**D2 — Finding 3: how to bound a busy bid's drop takes.**
- **A. Every try counts.** Before each retry, the bid takes one more hit on `bid_user`, the per-user policy the
  router already enforces (10 per second, all drops). The router passes the check in, as it passes `defer`. If the
  limit is used up, the bid answers its busy 503 at once, without the pause and without taking the drop again.
  - Every drop-lock take by a bid request then costs one hit. One account takes drop locks at most 10 times a
    second across all drops: 20 around a window edge (fixed windows), and that many per API process while Redis
    is down.
  - That's the same bound any account already has without a busy wallet (concurrent same-key requests each take
    the drop once). Today it's 30.
  - An honest busy bidder spends 3 of its 10.
  - The Redis call runs between tries, outside any transaction, on the busy path only.
- **B. A busy 503 loses the same-request pass** (the reviewer's first option): the 700 ms window's token is
  replaced, with its TTL kept. **It doesn't bound the takes.** Same-key requests sent at once all pass before the
  first 503 comes back, and `bid_user` lets 10 a second through, so 10 × 3 = 30 stays possible.
- **C. Both.** B adds a Redis write per busy 503 and nothing to A's bound.

Metrics either way: no per-user labels (the label set would be unbounded). The `BUSY` timing of a try whose retry
the limit refused gets the reason `RETRY_LIMITED`. B12's spec gets a line: alert on the `BUSY` and
`RETRY_LIMITED` rates.

**D3 — Findings 4, 5, 7, 8 (Low/Info; the spec's draft has no criterion for them).**
- **A. In this task**, as criteria 4–7 below. They're small: a report split, a one-line test fix, two fields and
  two tests.
- **B. Out.** Only criteria 1–3. The four go to B12 or a later task.

**D4 — Finding 6, the quiet-machine A/B of B09c itself (a `PAID_BIDDING_ENABLED` blocker, per this spec).**
- **A. Not in this task.** It compares a071179 with B09c, not this branch. It needs Chrome and the frontend dev
  server closed, and about another 16 minutes. It stays in the report's follow-ups as a launch blocker. This
  task's `make perf AB=main` runs the same two bid perf tests (main against B09l), and the report notes the load.
- **B. Run it here**, after you've closed Chrome and the frontend: the two tests on a071179 and on B09c's merge,
  back to back.

## 3. Design (with A on D1–D3)

### 3.1 Join (finding 1)
The order becomes: `lock_key` → replay → unlocked peek → **join gate** → drop `FOR SHARE` → now → checks → insert →
wallet (true 50 ms) → outbox → store.
- `registrations/repo.py`: `JOIN_LOCK_NS = 0x4A4E` ("JN", its own two-int advisory space, as the top-ups use) and
  `try_lock_join(conn, drop_id, user_id) -> bool`.
- `registrations/service.py`: step 1c. If `try_lock_join` is False → `ProblemError(INTERNAL, 503, "another join
  to this drop is in progress, retry shortly", retry_after=1)`. The transaction rolls back, so nothing is stored.
  The gate releases at commit or rollback, like `lock_key`.
- The gate covers free drops too: one rule, and a free drop's queue is short anyway.
- Leave is unchanged. It never waits for a wallet.
- Lock order: an advisory lock before any row lock, as `lock_key` already is. A try-lock never waits, so it can't
  take part in a deadlock.
- Measured bound: one user's concurrent joins hold the drop for one join's hold. With a busy wallet that's
  ≤ 50 ms + its few statements: 52–68 ms in B09c's and the last perf run's numbers.

### 3.2 Bid (finding 3)
- `bids/service.py`: `place_bid(…, may_retry: Callable[[], Awaitable[bool]] | None = None)`. On `WalletBusyError`
  with tries left, it awaits `may_retry()` before the pause. False → it re-raises the same busy error (503,
  `Retry-After: 1`, nothing recorded) and emits that try's `BUSY` timing with reason `RETRY_LIMITED`. None (engine
  code and service-level tests) keeps today's behaviour.
- `bids/router.py`: `may_retry` = `limiter_of(request).hit(limits.bid_user, str(user.user_id))` → `.allowed`.
  `RateLimiter.hit` already returns the `Decision`, so `ratelimit.py` doesn't change.
- The bound, for ADR-015 and ADR-011: "A bid request takes its drop's lock once per try, and every try counts
  against the per-user bid limit, so one account takes drop locks at most `RATE_LIMIT_BID_USER_COUNT` times per
  `RATE_LIMIT_BID_USER_WINDOW_S` (10 a second), busy wallet or not: 20 around a window edge, and that many per API
  process while Redis is down. A busy try holds the drop for one try (3–5 ms on the laptop), so N accounts
  spending their whole allowance on one drop at the same moment can delay a bid by about N × 10 tries. That's
  ADR-011's capacity, the same for every request."
- ADR-015's "bounded only by the bid rate limit" becomes the sentence above. The hot path is unchanged:
  `test_accepted_bid_statement_count` stays at 14.

### 3.3 Small findings (D3 = A)
- **4:** `_true_50_ms_under_a_chain` (perf copy) times the join's `spend` call with a wrapper that the test
  monkeypatches into `registrations.service`. It reports `wallet_wait_ms` and `rest_ms` (the longest drop wait
  minus that) next to `max_ms` in `build/perf.json`. The 75 ms guard stays, so a failure says which part grew.
  Nothing is widened.
- **5:** `_version(v) = tuple(map(int, v.split(".")))` in `test_b09j_bodies.py`.
- **7:** `BidTimings` gains `request_ms` (the request's first try → this outcome, pauses and earlier tries
  included) and `try_number` (1–3), both with defaults. The module docstring says B12's latency panels use
  `request_ms`. No new clock: the request's start is read once, next to `t_start`.
- **8:** two tests in `tests/integration/test_wallet_wait.py` with the join's options (`savepoint=True`,
  `fresh_key=False`, `ENTRY_FEE_DEBIT`, key `entry:<drop>`, `wallet_wait_ms=50`):
  - after a booked spend and after a replayed one, `statement_timeout` is back at the transaction's 1234 ms;
  - a miss inside the savepoint: the savepoint rolls back (SQLAlchemy's `begin_nested` does that on the
    exception), the transaction stays usable (`SELECT 1`), and `statement_timeout` is the transaction's again.
    If that isn't what happens, the `spend` docstring ("leaves the transaction aborted") gets corrected to say
    which case it means.

## 4. Acceptance criteria → tests
Criteria 1–3 are the spec's draft, confirmed. 4–7 apply with D3 = A. 8 is the gate. New timed tests come in pairs,
as B13 does: a coarse one in `make verify`, listed in `tests/meta/timed_in_verify.py` at ≥ 4×, and a tight `perf`
copy.

| # | Criterion | Test(s) | On `main` | Expected |
|---|---|---|---|---|
| 1 | N concurrent joins of one user to one drop, each with a busy wallet, hold the drop for about one 50 ms bound in total, not N | `tests/concurrency/test_join_wallet_wait.py::test_one_users_joins_hold_the_drop_once` (20 joins with 20 keys at once, the wallet held throughout, a `FOR UPDATE` probe on the drop; longest wait < 500 ms coarse) and `…_tight` (`perf`, < 75 ms). `tests/concurrency/test_join_concurrency.py::test_second_join_of_a_user_to_a_drop_is_503_at_once`: deterministic, no clock. The test holds the gate, and the drop row `FOR UPDATE` in another transaction. The join answers 503 + `Retry-After: 1` without waiting for the drop and leaves nothing. Another drop, or another user, is unaffected. After the gate is released: 201 | probe ≈ 20 × 55 ms ≈ 1.1 s (fails both); the deterministic one hangs on the drop until the 2 s lock timeout and 503s through `db_busy` (fails) | one join's hold (≈ 55–70 ms) |
| 2 | A busy wallet's 503 can't be used to take a drop's lock more than a bounded number of times per second per account, and ADR-015 states the bound | `tests/concurrency/test_bid_wallet_wait.py::test_busy_tries_count_against_the_bid_limit[sequential, same_key_burst]`: the HTTP rig with `bid_user` at 10 per 60 s (so the window can't roll over in the test) and a held wallet. The test counts drop takes (`BUSY` timings with a lock wait): ≤ 10, and each answer is 503 + `Retry-After: 1` or 429. `…::test_refused_retry_answers_busy_at_once` (service level, `may_retry` False → one try, then 503, reason `RETRY_LIMITED`). ADR-015 and ADR-011 text: a reviewer reads it | 30 takes (fails) | ≤ 10 |
| 3 | B09c's chain tests fail if no wallet miss happens | Met by B13a H1: `MIN_BUSY_TRIES`, `MIN_MISSES` | — | cited |
| 4 | Finding 4: the tight join guard's two parts are reported apart, the guard unchanged | `test_join_wallet_wait_is_a_true_50_ms_under_a_chain_tight` writes `wallet_wait_ms`, `rest_ms` (from `make perf`) | — | numbers in the report |
| 5 | Finding 5: version order is numeric | `test_b09j_bodies.py` (plus an assert that `_version("0.9.0") < _version("0.10.0")`) | text order | numeric |
| 6 | Finding 7: each `BidTimings` says its try and the request's total | `test_wallet_freed_during_a_pause_is_accepted` also asserts try numbers 1, 2, … in order, and that the accepted try's `request_ms` > the sum of all tries' `tx_ms` (the pauses lie between them). No new clock read in the test | no such fields | met |
| 7 | Finding 8: the restore holds with the join's options, and a miss inside the savepoint leaves the transaction usable | `test_wallet_wait.py::test_join_options_restore_the_timeout[booked, replayed]`, `::test_a_miss_inside_the_savepoint_keeps_the_transaction` | likely pass already (they pin behaviour B09c's reviewer reasoned about) | pass |
| 8 | Gate | `make verify` exit 0, `make perf AB=main` numbers, reviews below | | |

**Tests changed by D1** (the second join's 503 is new behaviour):
`test_join_concurrency.py::test_many_keys_one_user_one_registration`. Today its 10 keys run at once and expect one
201 and nine 200s. Under D1 it expects one 201, and 200 or 503 for each of the others (each 503 leaving nothing,
checked as now). After the `Retry-After`, the 503'd keys are sent again one at a time, and each gets 200. The money
checks stay as they are: one registration, one debit, counters charged once. I found no other test that sends one
user's joins to one drop at once with different keys. If I find one while implementing, I'll list it in the report.

## 5. Files

| File | Change |
|---|---|
| `contracts/openapi.yaml` | `info.version` 0.12.1. Join description: a second join of the same user to the same drop while one is in progress answers 503 `INTERNAL` with `Retry-After` at once. Bid 503: each try counts against the per-user bid limit, and when that's used up the bid answers 503 without trying again |
| `contracts/CHANGELOG.md` | 0.12.1, patch, "**Frontend:** nothing to change" (same statuses, same retry rule) |
| `app/entrypoints/api.py` | `version="0.12.1"` (`test_contract_valid` pins it) |
| `app/modules/registrations/{repo,service}.py`, `README.md` | the join gate (3.1), the docstring's step list |
| `app/modules/bids/{service,router,metrics}.py`, `README.md` | `may_retry`, `RETRY_LIMITED`, `request_ms`, `try_number` |
| `docs/decisions/ADR-015-payments.md`, `ADR-011-rate-limits.md` | the bound (3.2), the join gate line |
| `docs/tdd.md` §5.2, §5.5 | §5.2: one line, retries count. §5.5's sketch: the gate, plus the two steps it already lacks (`lock_key` and the unlocked peek, since B05) |
| `docs/tasks/B12/spec.md` | one line: `request_ms` for bid latency, and alerts on `BUSY` / `RETRY_LIMITED` |
| `docs/tasks/B09l/spec.md` | status line: approved, with the decisions |
| tests | as in §4. `tests/contract/test_b09j_bodies.py`. `tests/meta/timed_in_verify.py`: the new coarse test's entry |

## 6. Order of work
1. This plan, once approved.
2. The contract and its changelog (contract first), plus the app version.
3. Tests first, as strict xfail where `main` fails them (criteria 1, 2, 6). Criterion 7's tests go in as plain
   tests if they already pass, and I'll say so.
4. The join gate. Then the bid retry gate and the metric fields. Each of these is its own commit, and its xfails
   go away in it.
5. Docs: ADR-015, ADR-011, TDD, the READMEs, B12's line.
6. `make verify` (about 25 minutes). During it, I run the new coarse test 3 more times as the load, to measure
   its `seen_ms` (as B13a did), so no extra measuring run is needed. Then `make perf AB=main` on AC (about
   16 minutes: this touches `bids` and `registrations`).
7. Reviews (read-only agents, one pass, in parallel): `concurrency-clock` (the gate, the lock order, the retry
   loop), `security-privacy` (rate-limit accounting, the new 503 as a DoS lever, no ids in logs or metrics) and
   `contract-keeper` (0.12.1). `ledger-money` isn't needed: no money statement changes, and the "nothing charged
   on a 503" checks are unchanged. Say if you want it anyway.
8. The report, then a merge into local `main` on your word. There's no remote and no `gh`, so no PR, as with
   the earlier tasks.

## 7. Risks
- **Hash collisions in the gate:** two unrelated (drop, user) pairs with the same 32-bit `hashtext`, joining in
  the same few ms. One of them gets a false 503 and retries after 1 s. The chance is about (concurrent pairs) ×
  2⁻³², the convention the top-ups' advisory locks already accept.
- **A user's honest second join gets 503** (D1-A). The contract's convention already covers it: any operation may
  answer 503 + `Retry-After`. The changelog says so.
- **`may_retry` shares the user's bid allowance.** A user who just sent 8 bids elsewhere in the same second gets
  fewer retries. Harmless: they get the busy 503 they'd have got after the third miss anyway.
- **Timing tests under load:** the new coarse join test needs ≥ 4× (500 ms against about 70 ms). The tight copy
  runs only in `make perf`.
- **Run length:** one `make verify` (~25 min) and one `make perf AB=main` (~16 min). A red verify means a fix and
  another full run. I'll say before starting one.

## 8. Conflicts between docs (none resolved silently)
1. **Spec finding 1 vs D1-A:** the spec proposes a waiting lock "as `lock_key` does". D1-A uses a try-lock, for
   the reasons in D1. Your call.
2. **Spec finding 3** offers two fixes and asks for both a fix and softer ADR wording. D2-A picks one. ADR-015
   today says the takes are "bounded only by the bid rate limit", which isn't true at 5221653: the retries escape
   that limit. The new text states the actual bound.
3. **TDD §5.5's sketch** omits `lock_key` and the unlocked peek, both in the code since B05. §0 of the TDD doesn't
   cover them. I add both with the gate (docs only, no behaviour).
4. **CLAUDE.md's lock order** (drop → registration → wallet → spend_counters) doesn't name advisory locks. The
   join already takes `lock_key` first. The gate follows that precedent, so CLAUDE.md doesn't change.
5. **Test name vs ADR:** `test_colluding_busy_wallets_never_make_an_honest_bid_too_late` says "never", and the ADR
   will state a capacity. The test proves its own case (10 colluders, one request each), so the name stays.
