# B09e — Contract made true, and payment sheets — report

**Date:** 22 Nov 2026, from 21:18 · **Branch:** `task/B09e` from `main` 6137c5b · **Contract:** 0.8.0 → 0.9.0
(breaking) · **Decision:** R9 = A · **Migration:** none · **Dependencies:** none · **Merged to local `main` by
the user's instruction as it stood (partly met, verify not green), not pushed** (no remote, so no PR)

**Status: partly met. Criteria 1 and 2 are met. 3, 4 and 5 are not. Don't sync the contract to drop-frontend.**
The one review found five false sentences and seven holes in the schema test. Under the spec's one-pass rule they
are listed as [B09h](../B09h/spec.md), not fixed here, and the "don't sync" notes stay.

**`make verify` is not green:** exit 2 at 54e435b, with 2,832 passed and 2 failed (both bid timing guards). Both
pass alone here, as they do on `main` (numbers below). A second full run didn't fit in the hour, and none was run
before the merge. One is still owed, on a quiet machine on mains power: B09h's criterion 4.

## In plain words
- A retried top-up no longer hands out its payment sheet when top-ups are off, the user is on a break, excluded or
  in a final phase, the cap is reached, or the order is paid, closed or expired. The rest of the stored answer is
  as before.
- A payment made after the sheet's expiry is still credited, and finance gets one case.
- Most of the false wallet, webhook, bid-503 and cancel text is corrected. **I wrote five new false or misleading
  sentences while doing it.** The review caught them.
- A test now catches many kinds of schema drift on the wallet and webhook routes, with seven known holes.
- Top-ups stay switched OFF.

## Criteria and evidence
Files: **R** `tests/integration/test_b09e_replayed_sheet.py`, **L** `tests/integration/test_b09e_late_payment.py`,
**S** `tests/contract/test_b09e_schema.py`, **P** `tests/contract/test_b09e_statements.py`.

| # | Criterion | Evidence | Red first | Result |
|---|---|---|---|---|
| 1 | R9-A for flag, break, exclusion, final phase, cap, expiry, and the contract says so | R (16 tests), the review | 13 failed | **Met** |
| 2 | A payment after `payableUntil`: one case, still credited | L (8), `test_paid_late` (4), the review | 6 failed (the core one against a stub) | **Met, within the plan's limit:** no time from telebirr, no case |
| 3 | C2 items corrected, no false sentence | P (6 pins), the review | pins pass by design | **Not met:** K1–K5 false, K6 unmarked |
| 4 | The schema test catches each kind of drift | S: 15 mutations and the undeclared header are caught | 8 failed | **Not met:** K7, seven other edits of those kinds pass |
| 5 | Golden unchanged, sync notes gone | `git diff main -- contracts/golden` is empty | — | **Not met:** golden unchanged, notes kept because of 3 |

`test_no_sync_note` from the plan wasn't written: the notes stay, so it moved to B09h.

## The review
One `contract-keeper` pass at d6da346, 6 minutes. It found no money bug and no way around R9-A.

| Id | Finding | Checked by me afterwards |
|---|---|---|
| K1 | When the server asks telebirr again is wrong | reproduced. The proposed wording is also incomplete: asking stops early after an amount mismatch |
| K2 | "Flagged" is promised also when telebirr gives no time | reproduced |
| K3 | "An old notify's amount isn't judged": it is for a PAID order | reproduced |
| K4 | "5 minutes longer than it can be paid": it may still be paid | reproduced |
| K5 | "Stays until finance settles it": a later valid notify settles it | reproduced |
| K6 | Three 0.7.0 items have no **Frontend** mark | read |
| K7 | Seven wrong contract edits pass the schema test | reproduced, all seven |
| — | Five imprecise sentences, not counted | read |

The pins in P didn't catch K1–K5: they pin behaviour and don't read the text. The docstring of S ("proves that
each kind of wrong edit is seen") claims more than is true until K7 is fixed.

## Verification
| Run | Result |
|---|---|
| Payment, wallet and invariant integration tests at d6da346 | 440 passed, 1 warning |
| Payment concurrency, schema and pins at d6da346 | 55 passed |
| The five commits up to d6da346, each alone | ruff and the fast tests pass (mypy and slow tests weren't run per commit) |
| Contract drift, golden, migrations, WS schema, dependencies | drift OK, the other four identical to `main` |
| `make verify` at 54e435b, 21:42–21:59 | **Exit 2.** ruff, format and mypy clean. 2,832 passed, **2 failed**, 11 xfailed, 1 warning (arq's deprecated `close`). `app/core` coverage 100% |
| The four steps it didn't reach, run one by one at 22:00 | contract drift OK, import-linter 6 of 6, bandit clean, pip-audit exit 0 |
| Both failed guards alone, 22:00–22:03, 54e435b then `main` | both exit 0 (1 passed, 1 xfailed: the known 5 ms criterion) |

### The two failures
| Measure | Limit | In the full run | Alone, 54e435b | Alone, `main` |
|---|---|---|---|---|
| `test_bid_tx_p95_under_5ms_at_200_per_s`: drop hold p95 | 15 ms | **34.9 ms** | 7.9 ms | 7.8 ms |
| the same test: bids per second reached | — | 90 | 175 | 174 |
| `test_bid_http_p95_reported`: HTTP p95 | 150 ms | **no number: a bid got 409 `FEE_CHANGED`** | 75.1 ms | 55.7 ms |

- `app/modules/{bids,drops,registrations,limits}`, `app/shared`, the wallet's service and SQL, the migrations and
  these tests are identical to `main`.
- **The cause is not proven.** The failed run shows a machine that couldn't keep up: transactions with a p50 of
  3.1 s, and Redis calls timing out at 100 ms in the HTTP test. `FEE_CHANGED` fits that too, because the test
  reuses a bidder every 4 seconds whether or not their last bid has answered (inferred from the test).
- The HTTP p95 differs between the two lone runs (75 and 56 ms). That is one run each on a path with no code
  change, both well inside the limit.
- The Mac was on battery, at a load of 4.6 when the run began, with other processes (drop-frontend's) running.
- No threshold was changed.
## Deviations and mistakes
- **Criteria 3–5 missed**, as above. `/task` says to address findings. The spec's one-pass rule, which is newer
  and was agreed for this task, says to list them (plan, conflict 8).
- **The 0.7.0 changelog entry was condensed, not only marked:** the detailed sentences about returns and the old
  webhook text were replaced by one-line "gone in 0.8.0" or "as 0.9.0 says" notes. Git has the old text.
- **One commit was amended** (the late-payment one, 2c7f5c1 now): I committed with a type error because a pipe hid
  the exit code, then fixed and amended it a minute later. It was never pushed.
- **One test beyond the plan:** `test_a_check_that_fails_is_not_a_null`.
- **Three existing tests changed, as planned:** two assert R9-A instead of the word-for-word replay, one ages its
  order 14 minutes instead of 60 so it isn't also late. `strictly()` also refuses an undeclared `Retry-After`.
- **Blocker lists updated for B09h:** KICKOFF, the flags README, B12 and the sync notes' pointers.

## What the frontend will have to change (after B09h, not before)
Contract 0.9.0, marked **Frontend** in `contracts/CHANGELOG.md`:
1. To reopen a sheet, POST again with the same key, open only what it returns, and handle a null.
2. Compare `payableUntil` on server time, or don't compare.
3. After 409, 502 or 503 on a top-up, retry with the same key.
4. A4b: at least max(100, shortfall), at most `topupRoomSantim`.
5. Promise no time for a credit, and offer "contact support".
6. Admin: keep Approve after a cancel's `BALANCE_CAP`, offer pause, send to finance.
7. Golden files and the WebSocket schema are unchanged. drop-frontend last synced 0.5.0.

## Left open
- **B09h**, which now blocks frontend sync and `TOPUP_ENABLED`.
- **No money, concurrency or security review ran** (the spec names one reviewer). The settle path gained one case
  insert, and every replay of a sheet now reads the rules again.
- **PAYMENT_LATE can be wrong by seconds** for a notify, which has no payment time (`docs/telebirr.md` Q3).
- **A sheet the client kept** still depends on telebirr honouring the expiry (Q2b).
- **Finance can't close a case** until B09f, and B12's runbook needs an entry for PAYMENT_LATE.
- **Other routes' schemas aren't compared.** The bid response differs from the contract in three bounds.
- **Stale documents, not touched:** CLAUDE.md names TDD v1.2 and `return_refunds`, the flags README still waits
  for the superseded B09a, TDD §2.2 says a query every 5 minutes.
- `TOPUP_ENABLED` also stays blocked by B09b, B09d, B09f and telebirr's answers (B12).
