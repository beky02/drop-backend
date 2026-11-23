# B09c — A bid never stalls a drop for its bidder's wallet — report

**Date:** 23 Nov 2026 · **Branch:** `task/B09c` from `main` a071179 · **Decision:** R13 = A (approved 23 Nov 2026)
· **Contract:** 0.10.0 → 0.10.1 (patch, wording only) · **Time:** 14:13 → 15:00 (limit 1 h)

## What changed

- **Bid** (`modules/bids/service.py`): the wallet is locked with `FOR UPDATE NOWAIT`, the same single statement as
  before. A busy wallet rolls the transaction back, which frees the drop. The bid then tries again after 20 ms and
  after 50 ms (`BID_WALLET_RETRY_PAUSES_MS`), holding nothing in between. After the third miss it answers 503 +
  `Retry-After: 1` and records nothing. Each try reads `now` under the drop lock (ADR-002). `received_at` stays the
  first try's. Each miss emits `BidTimings(outcome="BUSY")`.
- **Join** (`modules/registrations/service.py`): a true 50 ms for the wallet while the join holds the drop
  `FOR SHARE` (`JOIN_WALLET_WAIT_MS`). Then 503 + `Retry-After: 1`, with nothing charged or stored.
- **Wallet** (`modules/wallet`): `spend(wallet_wait_ms=…)` replaces `lock_wait_ms`.
  - `0` means `NOWAIT`.
  - `n > 0` means `statement_timeout` on the lock statement. One statement before it sets the value and returns
    the old one, and the lock statement puts the old one back.
  - A miss raises `WalletBusyError`, a `ProblemError` 503.
  - The per-wait `lock_timeout` CTE is gone.
- **Docs:** ADR-015 records R13 = A and its trade-offs: a big cancel holds its registrants' wallets, and a busy
  bidder's own late try is `TOO_LATE`. TDD §5.2 and §5.5 got one line each, the bids, wallet and registrations
  READMEs are updated, and so is the `LIFECYCLE_LOCK_TIMEOUT_MS` comment.
- **Contract 0.10.1:** the bid 503's wording, and a changelog entry with nothing for the frontend to change. The
  B09j changelog test now reads the 0.10.0 entry by name.

No migration, no dependency, no golden change.

## Criteria ↔ evidence

Measured with six writers chained on the wallet, 30 ms each (B09 probe N3). A probe keeps taking the drop row
`FOR UPDATE` and records its longest wait, so the hold is seen from outside, as a rival bid or the engine sees it.

| # | Criterion | Evidence | Main a071179 | B09c |
|---|---|---|---|---|
| 1 | Hold within R13's bound in every trial | `test_wallet_chain_never_holds_the_drop`, 20 trials, guard < 25 ms | 209.9–251.9 ms (fails) | **0.6–3.9 ms** |
| 2 | Honest bid never TOO_LATE through others' wallets | `test_colluding_busy_wallets_never_make_an_honest_bid_too_late`: 10 colluders, 400 ms before the deadline; `test_final_second_bid_is_not_decided_by_anothers_wallet` | `TOO_LATE`, `lateByMs` 80 (fails) | **201**, honest bidder wins, colluders 503, none recorded |
| 3 | 503 + `Retry-After`, nothing recorded, key works after | `test_busy_wallet_is_503_records_nothing_and_the_key_works_after`, `test_wallet_freed_during_a_pause_is_accepted`, `tests/integration/test_wallet_wait.py` (7) | rival's drop wait 73 ms; no retry (fails) | 3 `BUSY` tries → 503 `INTERNAL`, `Retry-After: 1`; no attempt, ledger or bid row; same key 201; freed during a pause → 201 |
| 4 | No round trip on the hot path; perf vs `main` | `test_accepted_bid_statement_count`; perf A/B below | 14 statements | **14 statements** |
| 5 | Joins as R13 decides (A: true 50 ms) | `test_join_wallet_wait_is_a_true_50_ms_under_a_chain` (guard 50 + 25 ms), `test_join_waits_for_a_brief_holder` | 218.8–277.0 ms (fails) | **52.3–62.6 ms**, all 20 → 503, then the same key 201 |

The "main" column is the failing-tests commit 08d1578 run on main's code: each test failed on the behaviour
(the time measured), not on a missing name. All five then landed as strict xfail.

### Criterion 4: the perf A/B

Two A/B rounds, each run back to back on AC power: `main` from a worktree at a071179, then this branch. Both used
the same Testcontainers setup, `DROP_PERF_RATE` 200 and `DROP_PERF_S` 30.

**Round 2 (the comparison), 14:54:** load average 1.1 at the start and 3.8 at the end, dev stack up, a Chrome
renderer still at about 75 % CPU. Quieter than round 1, but not fully quiet. Both sides passed every guard. The 5 ms
criterion is an xfail on both, as it has been since B06.

| | main a071179 | B09c |
|---|---|---|
| achieved bids/s (target 200) | 174.5 | 172.8 |
| drop hold p50 / p95 / p99 ms (guard p95 < 15) | 5.47 / 7.86 / 11.2 | 5.49 / 7.86 / 13.1 |
| drop lock wait p50 / p95 ms | 109.7 / 151.7 | 110.1 / 151.4 |
| tx p50 / p95 ms (queueing near saturation) | 1,162 / 2,103 | 1,364 / 2,069 |
| `SELECT 1` round trip p50 ms | 0.32 | 0.57 |
| HTTP p50 / p95 / p99 ms at 50/s (`test_bid_http_p95_reported`, guard p95 < 150) | 25.8 / 63.6 / 193.6 | 25.7 / 57.0 / 200.7 |

**Round 1, 14:28 (load average about 11:** a Chrome renderer at 55 % CPU and the `drop-frontend` turbo process
running). Both sides saturated at 91 and 98 bids/s and **both failed** the 15 ms hold guard (hold p95 33.1 ms on
main, 36.3 ms on B09c). Main also failed the HTTP guard (p95 318 ms, against 76 ms on B09c). Those are noise from the
load, not a difference between the two.

With the equal statement count (14 = 14), the hot path is unchanged within noise: same hold, same lock wait, same
rate. **A fully quiet run** (Chrome and the frontend closed) is still listed below, if you want the launch numbers.

## make verify

One run, 14:31 → 14:51 (20 min 49 s), on the branch at 1f8f6a6 while the reviewer ran and Chrome was busy:
**3,080 passed, 3 failed, 1 skipped, 12 xfailed**, core coverage 100 %, contract drift OK, lint, types, imports,
invariants and audit steps passed. Exit 2 because of the three failures:

| Test | Why | Now |
|---|---|---|
| `test_bid_concurrency.py::test_bids_take_locks_in_order` | it held the wallet and waited for the bid to queue on it: under R13-A the bid never queues | **changed:** a held wallet gives 503 while still held, with drop and registration let go; the counter rounds still show wallet after registration. Passes |
| `test_engine_locks.py::test_start_outwaits_a_join_stuck_on_a_wallet` | it expected the start to wait > 0.3 s behind a join stuck on its wallet; the join now gives up after 50 ms (start waited 65 ms) | **replaced** by `test_start_is_not_held_by_a_join_on_a_busy_wallet` (join 503 + `Retry-After` within 0.5 s, the start DONE, nothing registered). Passes |
| `test_b09b_reconcile.py::test_3000_due_asked_in_one_run_with_stale_stats` | B09b's capacity timing guard: 2,972 of 3,000 asked in the run, under load. B09c touches nothing in top-ups | **passes alone** at load average 1.3, unchanged |

All three, plus the rest of both files (13 tests), pass in one run at 14:54. **`make verify` was not run a
second time** (it takes about 21 minutes, past the 1 h limit). Before merging, the gate wants one more full run
on a quiet machine.

## Review (concurrency-clock, one pass)

One pass on `a071179..task/B09c` (read-only; it ran mypy, not the Testcontainers tests). **Nothing breaks a
criterion as written.** The reviewer checked and confirmed:
- **Lock order:** after the wallet nothing can be held up by a third party. Spend counters are written only under
  the wallet, tokens use `SKIP LOCKED`, the ledger keys are fresh, and no foreign key or `KEY SHARE` lock touches
  `wallets`, so `NOWAIT` never misses falsely.
- **The retry loop:** per-try state is reset, `received_at` is kept from the first try, replays are looked up again
  on each try, the exceptions are in the right order, `now` is read under the drop lock in each try, and nothing is
  held during the pause.
- **The `statement_timeout` arming and restore:** both are right on the extended protocol, also with no wallet row
  and after a savepoint rollback.

Eight findings. All are listed in [B09l](../B09l/spec.md), with none fixed here, as the spec asks:

| # | Severity | In short | Criterion |
|---|---|---|---|
| 1 | Medium | One user's concurrent joins with different keys queue on the registration insert, each spending its 50 ms in turn while holding the drop `FOR SHARE` (start and admin wait about N × 55 ms, at most about 1.1 s) | 5 met as written; plan §1's "at most 50 ms" is per join, not per user |
| 2 | Low | The two chain tests don't require a wallet miss, so a broken fixture could pass them | 1, 5 met (20/20 joins were 503) |
| 3 | Low | A free, unrecorded 503 plus the same-request rate-limit pass lets one account take the drop about 30 times/s; ADR-015's "never" holds up to that queue capacity | 2 met as tested (10 colluders) |
| 4 | Low | Join guard 75 ms vs a 62.6 ms maximum: can flake under load | — |
| 5 | Low | `test_b09j_bodies` compares versions as text | — |
| 6 | Info | Criterion 4's perf A/B wasn't on a quiet machine | 4 half evidenced (above) |
| 7 | Info | `tx_ms` / `hold_ms` describe the deciding try only | — |
| 8 | Info | The restore is tested with the bid's options, not the join's | — |

## Deviations

- The exception is `WalletBusyError`, not `WalletBusy` as in the plan: it follows the repo's `…Error` naming
  (ruff N818).
- `test_short_wait_ends_with_the_wallet_lock` is replaced by `test_true_wait_ends_with_the_wallet_statement`. The
  per-wait `lock_timeout` it tested is what B09c removes.
- Criterion 4's A/B ran twice: round 1 under heavy load, round 2 quieter but with Chrome busy (above).
- Two existing tests were written for the old waiting behaviour and are changed or replaced (`make verify`, above).

## Follow-ups

- **A second `make verify`** on a quiet machine. It's the gate before merging (above).
- **A fully quiet perf A/B** (Chrome and the frontend dev server closed), only if you want launch numbers. Round 2
  already shows no difference.
- **[B09l](../B09l/spec.md):** the review's findings 1–5, 7 and 8. Finding 3 also blocks `PAID_BIDDING_ENABLED`.
- **No PR:** this repository has no remote and no `gh`. Merge `task/B09c` into local `main` on your instruction,
  as with earlier tasks.
