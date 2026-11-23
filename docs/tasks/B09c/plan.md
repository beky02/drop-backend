# B09c — A bid never stalls a drop for its bidder's wallet — plan

Branch `task/B09c` from `main` at a071179. Time limit 1 h (spec), clock started at 14:13. **Approved 23 Nov 2026 with R13 = A.**

## In short

Today a bid holds the drop while it waits for its bidder's wallet. The wait is bounded by `lock_timeout` 50 ms,
but `lock_timeout` counts each lock wait separately. A chain of writers on that wallet gives every wait a fresh
50 ms, so the bid held the drop for 224–275 ms in 20 of 20 trials (K2-3). A join waits for its wallet with the
plain 2 s timeout per wait while it holds the drop `FOR SHARE` (K2-9). This plan:

- makes the bid's wallet bound real, in the form R13 picks;
- gives the join the bound R13 picks;
- updates ADR-015 (R13, plus the trade-off that a big cancel holds its registrants' wallets), the READMEs, and
  the bid 503 wording in the contract (0.10.1, wording only).

## 1. The decision: R13 (asked alone, before any code that depends on it)

A true 50 ms bound still lets ten colluding accounts hold a drop for about half a second, which is enough to decide
an auction.

- **A (recommended): never wait for the wallet while holding the drop.** The bid locks the wallet with
  `FOR UPDATE NOWAIT`, which is the same single statement as today, so no extra round trip. If the wallet is
  busy, the transaction rolls back and lets the drop go. The bid pauses 20 ms and tries again, then pauses 50 ms
  and tries a third time, then answers 503 + `Retry-After: 1` with nothing recorded. Only that bidder is delayed.
  Everyone else waits for one of its attempts at most (about 5 ms each), as for any other bid. **The join** gets a
  true 50 ms wall-clock bound on its wallet statement (`statement_timeout` 50 ms on that one statement). That is
  one extra round trip on the join, not on the bid. Then it answers 503 + `Retry-After: 1`, with nothing
  charged or stored. A join holds the drop only `FOR SHARE`, so other joins never wait for it. Only the engine's
  start or postpone and the admin commands do, and now for at most 50 ms. No migration.
  - The cost: a bidder whose own wallet is busy in the last tenth of a second can have a retry land after the
    deadline. That retry is an honest `TOO_LATE`, recorded as the key's final answer. Criterion 2 protects
    against *another* bidder's busy wallet, not your own. ADR-015 will say so.
- **B: a true 50 ms bound in one round trip.** This means a database function, migration 0010, that polls
  `FOR UPDATE NOWAIT` with short `pg_sleep`s until 50 ms of `clock_timestamp()` have passed. Joins stay as they
  are, so K2-9 stays open. Ten colluding accounts can still hold a drop for about 10 × 50 ms. Under a chain of
  writers, polling loses to the waiters that are queued, so a busy bidder gets 503 after 50 ms either way.

Only §3.1–3.3 and tests 1, 2 and 5 below depend on R13. Under B the bound in tests 1 and 2 becomes "≤ 50 ms per
colluder", and test 5 checks that joins are unchanged.

## 2. Conflicts and readings (not resolved silently)

1. **How A bounds the join.** The spec and review-2 both say "A join gets a true 50 ms bound" without saying how.
   My reading is a true 50 ms of waiting (`statement_timeout`), not `NOWAIT` plus retries. A join doesn't block
   other joins, and the TDD §5.5 flow retries with the same key anyway. The alternative is to use the bid's
   mechanism for the join too, which means retrying the router's transaction. Say if you'd rather have that.
2. **The bound in criterion 1 under A.** "No wait" can't be timed as zero. The test measures it from outside: a
   probe keeps taking the drop row `FOR UPDATE`, as a rival bid or the engine would, and records its longest
   wait while the busy bid runs. The guard is **< 25 ms in every trial**: about 5× one bid transaction here, and
   well under both today's 224–275 ms and B's 50 ms. The full distribution goes in the report.
3. **`received_at` on a retry** stays the first attempt's, because that is when the request arrived. `now` (and
   so `accepted_at`, the deadline check and `lateByMs`) is read again in each attempt under the drop lock, as
   ADR-002 requires.
4. **"The bid HTTP guard"** (criterion 4). I read this as `test_bid_http_p95_reported` (HTTP p95 at 50 bids/s,
   asserted < 150 ms).
5. **TDD §5.2 / §5.5** show a plain `FOR UPDATE` on the wallet. I'll add `NOWAIT` (bid) and "true 50 ms" (join)
   to those two lines with a pointer to ADR-015. No other TDD change. Say if you'd rather leave the TDD as is.
6. **"Small commits that each pass" vs "failing test first".** As in B09b, the failing tests land first as
   `xfail(strict=True)`. The fix commit removes the marks.

## 3. Design (A)

### 3.1 Wallet (`modules/wallet`)
- `spend(..., wallet_wait_ms: int | None = None)` replaces `lock_wait_ms`. The new name forces every caller to
  be revisited. `0` means `FOR UPDATE NOWAIT`. `n > 0` means a true bound: one statement sets
  `statement_timeout` to `n` ms and returns the old value, and the lock statement itself puts the old value
  back, also when there is no wallet. The timer is armed when the lock statement starts, so the restore inside
  it doesn't shorten anything. `None` keeps the transaction's own `lock_timeout`, which the engine, cancels,
  top-ups and admin use.
- A miss (55P03 from `NOWAIT`, 57014 from the timeout, both on that one statement only) raises **`WalletBusy`**,
  a `ProblemError` with code `INTERNAL`, status 503 and `retry_after=1`, exported by `wallet.interface`. The
  transaction is already aborted, so nothing can be committed.
- `_LOCK_BRIEFLY_SQL`, the per-wait `lock_timeout` trick, is deleted. It has no other caller.

### 3.2 Bid (`modules/bids/service.py`)
- The locked transaction moves into `_attempt()`. `place_bid` runs it up to 3 times:
  `BID_WALLET_RETRY_PAUSES_MS = (20, 50)`, with an `asyncio.sleep` between attempts. No transaction is open and
  no connection is held while it sleeps.
- After the last miss, `WalletBusy` propagates, giving 503 + `Retry-After: 1`. Nothing is recorded: no attempt
  row, no ledger row, no counters. The same key is judged again.
- Each miss emits `BidTimings(outcome="BUSY")` after the rollback, with that attempt's hold time. This is for
  observability (B12) and for test 1's direct check. `tx_ms` and `hold_ms` of the deciding attempt are reported
  as before.
- The hot path's statements are unchanged: `NOWAIT` replaces the CTE in the same single statement.

### 3.3 Join (`modules/registrations/service.py`)
- `spend(..., wallet_wait_ms=JOIN_WALLET_WAIT_MS)` with the value 50. The join already runs in the router's
  `tx()` and rolls back on any error, so `WalletBusy` becomes a 503 with no registration, no ledger entry and no
  stored key.

## 4. Criteria → tests

New failing tests start from `test_n3_*` in `docs/tasks/B09/probes/concurrency.py.txt`: six writers, each
holding the wallet 30 ms then crediting 1 santim, through `wallet.interface`. They fail today on the behaviour
(the time measured), not on a missing name.

| # | Criterion | Test(s) | Fails today because |
|---|---|---|---|
| 1 | Chain of ≥ 6 writers: the drop is held for the wallet within R13's bound, every trial | `tests/concurrency/test_bid_wallet_wait.py::test_wallet_chain_never_holds_the_drop` (6 chained writers, 20 trials, drop-row probe: longest wait < 25 ms in each trial; every `BUSY` attempt's `hold_ms` < 25 ms) | the probe waits about 224–275 ms |
| 2 | An honest bid before the deadline is never TOO_LATE through others' busy wallets, several colluders | `…::test_colluding_busy_wallets_never_make_an_honest_bid_too_late` (10 colluders with held wallets, deadline now + 600 ms, honest bid sent once they're queued, ≥ 250 ms before the deadline → 201, then the close makes the honest bidder the winner, colluders all 503, none recorded); the existing `test_final_second_bid_is_not_decided_by_anothers_wallet` is kept | 10 × 50 ms queued ahead → `TOO_LATE` |
| 3 | Busy wallet → 503 + `Retry-After`, nothing recorded, same key works after | `…::test_busy_wallet_is_503_records_nothing_and_the_key_works_after` (replaces `test_busy_wallet_never_stalls_the_drop`: wallet held the whole time → 503 `INTERNAL`, `Retry-After: 1`, 3 `BUSY` attempts, no attempt, ledger or bid row, drop unchanged, rival 201 with a probe wait < 25 ms; release → the same key gives 201); `…::test_wallet_freed_during_a_pause_is_accepted` (released after the first miss → 201 in the same request); `tests/integration/test_wallet_wait.py::test_nowait_raises_wallet_busy_at_once` and `::test_true_wait_restores_statement_timeout[has_wallet]` (replaces `test_short_wait_ends_with_the_wallet_lock`) | rival guard was < 1 s; no retries |
| 4 | No extra round trip on the hot path; perf vs `main` on a quiet machine | `tests/integration/test_bid_round_trips.py::test_accepted_bid_statement_count` (counts the statements of an accepted bid's locked transaction with a `before_cursor_execute` listener; the number is taken on `main` first and must be equal); A/B runs of `test_bid_tx_p95_under_5ms_at_200_per_s` and `test_bid_http_p95_reported` on `main` and on the branch, back to back, on AC power, numbers in `report.md` | (guard, passes on both) |
| 5 | Joins behave as R13 decides (A: true 50 ms) | `tests/concurrency/test_join_wallet_wait.py::test_join_wallet_wait_is_a_true_50_ms_under_a_chain` (6 chained writers, 20 trials, paid drop: a probe taking the drop `FOR UPDATE`, as the start does, waits < 75 ms, i.e. 50 + 25, in each trial; each join is 201 or 503 + `Retry-After: 1`; after a 503 there is no registration, ledger row or stored key, and the same key gives 201 once the chain stops); `::test_join_waits_for_a_brief_holder` (wallet held 20 ms → 201) | the join waits 2 s per wait, chained |

Review: `concurrency-clock`, one pass, on this task's diff. New findings become listed tasks.

## 5. Files

| File | Change |
|---|---|
| `app/modules/wallet/repo.py` | `lock_wallet(..., wait_ms)`: `0` → `NOWAIT`, `n` → statement timeout; misses → `WalletBusy`; `_LOCK_BRIEFLY_SQL` removed |
| `app/modules/wallet/service.py`, `interface.py` | `wallet_wait_ms`; `WalletBusy` |
| `app/modules/bids/service.py`, `metrics.py` | the attempt loop, `BID_WALLET_RETRY_PAUSES_MS`, `BUSY` timings |
| `app/modules/registrations/service.py` | `JOIN_WALLET_WAIT_MS = 50` |
| `app/shared/db.py` | the `LIFECYCLE_LOCK_TIMEOUT_MS` comment (a join's wallet wait is now 50 ms) |
| `contracts/openapi.yaml`, `contracts/CHANGELOG.md` | the bid 503's wording (no longer "the drop's other bids wait too"); 0.10.1, patch, **Frontend:** nothing to change |
| `docs/decisions/ADR-015-payments.md` | R13 = A; replaces the "A bid never waits for money (R3)" paragraph; Consequences: a big cancel or postpone holds every registrant's wallet until it commits, so their bids elsewhere get 503, and a busy bidder's own late retry is `TOO_LATE` |
| `docs/tdd.md` §5.2, §5.5 | one line each (conflict 5) |
| bids, wallet, registrations READMEs | the new bound |
| tests (above) | new and replaced tests |

No migration. No dependency. No golden change.

## 6. Risks

- **Timing guards under load.** Tests 1, 2 and 5 time things. The margins are wide (25 ms against 224 ms, and
  250 ms against 10 × 50 ms), but `make verify` on battery or a busy laptop has failed timing guards before. I'll
  run on AC power, and if a guard flakes I'll report it instead of widening it silently.
- **More statements for a busy bidder** (up to three attempts). That is only the busy bidder's own cost.
  The rate limiter is untouched: the attempts are inside one request.
- **A cancel or postpone of a big drop** holds every registrant's wallet until it commits, so those users' bids
  elsewhere get 503 for that time (stated in ADR-015, scope item 3). That is unchanged by A; B would have had
  them hold other drops instead.
- **`statement_timeout` on the join** also covers that statement's parse and plan, which is a few ms at most.
- **The 1 h limit.** `make verify` takes about 18 minutes and the perf A/B about 5. If I hit the limit, I stop
  and report.

## 7. Commits

1. `B09c plan` (this file).
2. Failing tests first (strict xfail): tests 1, 2, 5, plus the round-trip guard (passing).
3. Wallet: `wallet_wait_ms`, `WalletBusy`, its tests.
4. Bid: the attempt loop; tests 1–3 lose their xfail.
5. Join: 50 ms; test 5 loses its xfail.
6. Contract 0.10.1, ADR-015, TDD lines, READMEs.
7. Review fixes (if any), report.
