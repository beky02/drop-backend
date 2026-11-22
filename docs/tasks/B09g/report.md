# B09g — No returns to telebirr — report

**Date:** 22 Nov 2026 · **Branch:** `task/B09g` from `main` 3345470 · **Contract:** 0.8.0 (breaking) ·
**Migration:** `0008_no_returns` · **Merged to local `main` by the user's instruction, not pushed** (no remote,
so no PR).

**Status: done, with one caveat. `make verify` never exited 0 on this branch.** The user stopped the last run at
its final step, and asked for the merge. Every test in that run had passed (2,761 passed, 0 failed). The step
that was cut off, the dependency audit, passed at 20:21 on the same `pyproject.toml` and `uv.lock`.
Not launch-ready: see "Before top-ups are switched on".

## In plain words
- DROP no longer has a way to send money to telebirr. The API, the worker, the adapter and its mock lost it, and
  the database refuses a return.
- A refund of a cancelled or postponed drop still goes into the DROP balance.
- A payment that would take the balance over ETB 1,000 is kept as "paid, waiting" and is added when there is room.
- If telebirr tells us it refunded a payment from its own side, DROP doesn't credit that payment afterwards.
- An exceptional payout is finance's work outside DROP. It is specified in B09f and not built.
- Paid top-ups stay switched OFF.

## Criteria and evidence
Files: **N** `tests/integration/test_b09g_no_returns.py`, **M** `tests/integration/test_b09g_migration.py`,
**C** `tests/concurrency/test_b09g_waiting.py`.

| # | Criterion | Evidence | Result |
|---|---|---|---|
| 1 | No return route, field or type | N `test_money_out_routes_are_gone`, N `test_wallet_has_no_return_fields`, contract drift | Met |
| 2 | No code can ask telebirr to pay out | N `test_over_limit_payment_asks_telebirr_for_nothing` (from sign-in to every job), N `test_port_has_no_payout` (allow-list) | Met |
| 3 | The database refuses money out | N `test_db_refuses_money_out`, N `test_db_refuses_return_entries`, N `test_db_refuses_the_payout_outcome` | Met |
| 4 | Over the limit: paid, waiting, one case | N `test_over_limit_payment_waits`, N `test_waiting_is_shown` | Met |
| 5 | Credited once, never over the limit | N `test_credited_once_there_is_room`, N `test_waiting_credit_is_never_gated`, C `test_credited_once_under_races`, C `test_waiting_takes_no_wallet_lock` | Met |
| 6 | Open top-ups reserve room | N `test_open_topup_reserves_room`, N `test_retry_excludes_its_own_order`, N `test_room_comes_back`, C `test_concurrent_creates_share_no_room` | Met |
| 7 | A reported refund is a case and blocks the credit | N `test_waiting_payment_refunded_at_telebirr_is_never_credited`, N `test_refund_row_with_a_bad_field_still_holds`, N `test_refund_reported_before_it_settled_is_never_credited`, N `test_signed_refund_notify_holds_the_credit`, N `test_repeated_key_keeps_the_rest`, C `test_refund_report_waits_for_a_credit_in_flight` | Met |
| 8 | The migration can't lose data | M `test_upgrade_refuses_return_data`, M `test_downgrade_refuses_payment_data`, M `test_empty_downgrade_restores_0007` | Met |
| 9 | All documents say the same | golden freshness, contract drift, a search for the removed names (CLAUDE.md rule 3 is left: proposed below) | Met |

## Verification
| Run | Result |
|---|---|
| Before the code | 54 failed, 2 passed, 2 teardown errors. Not all were behaviour failures (missing revision, missing field). |
| `make verify` at c090dea, 19:55–20:11 | **Exit 2:** 2,747 passed, 2 failed, 11 xfailed, `app/core` coverage 100%. It stopped before the last four steps. |
| Those four steps at c090dea, 20:21 | Contract drift OK, import-linter 6 of 6, bandit clean, pip-audit clean. |
| `make verify` at c090dea, 20:21–20:35 | **Interrupted by me** once the review showed the code had to change. Until then 1,121 passed, 1 failed. |
| Review's regression tests, before the fix | 17 failed. 16 on the reported defects, 1 on a mistake in the test (sign-in is a real telebirr call), corrected. |
| All payment-related tests at 80e27be | 937 passed, 11 xfailed. |
| `make verify` at 80e27be, 20:45–21:02 | **Stopped by the user during pip-audit (exit 130).** Before that: ruff, format, mypy, **2,761 passed, 0 failed, 12 xfailed**, `app/core` 100%, contract drift OK, import-linter 6 of 6, bandit clean. |

### The failures before the fix: the laptop's clock steps back
macOS set the clock back 120.7 ms at 19:56:24, 294.3 ms at 20:11:40, 331.9 ms at 20:26:47 and 179.6 ms at
20:41:51. Docker's VM follows within 30 seconds (seen in its time-sync log for the first two).

1. **`test_bid_tx_p95_under_5ms_at_200_per_s`: `bid_hash_chain`.** All 5,938 bids returned 201. The first step fell
   while this test was running. A probe on a copy of `main` gives exactly `bid_hash_chain` for a −121 ms step
   and nothing without one. The failed run didn't record which rule of the chain broke, so the link to that step
   is a strong inference. The weakness itself is proven on `main`: **bids can get out of time order when the
   database clock steps back.** It is proposed as its own task.
2. **`test_bid_http_p95_reported`: 150.277 ms against 150 ms**, at a load of 8.5. Run again at about 5: `main`
   56.8 ms, this branch 47.7 ms.
3. **`test_5000_sockets_50_bids_per_s_p95_under_1s` (second run): 8 messages a second against 6.** The test
   recorded 331.7 ms of clock drift, the size of the step at 20:26:47, which squeezes its one-second window.
   Latency passed (p95 547 ms).

The bid path, the gateway and these tests are identical to `main`. No threshold or invariant was weakened.
The last run started 4 minutes after a step. The Mac logged no step during it, and all three tests passed.

## Money review
One `ledger-money` pass on c090dea: no blocker, 3 high, 7 medium, 5 low. It read and didn't run. Its verdict was
"don't merge yet". The fixes are in 80e27be.

| Finding | Outcome |
|---|---|
| H1 A refund recorded while the worker runs was still credited | **Fixed.** The report takes the wallet before it writes. Failed first. |
| H2 A refund row with one bad field lost the hold | **Fixed.** Failed first (six shapes). |
| H3 An order reported refunded before it settled was credited (older than this branch) | **Fixed.** Failed first. |
| M1 One row with a repeated key discarded the day | **Fixed.** Failed first. |
| M2 A signed refund notify was stored as forged | **Fixed.** My removal of the refund webhook caused it. Failed first. |
| M4 A refunded waiting payment blocked all top-ups for good | **Fixed.** It no longer takes up room. Failed first. |
| M3 telebirr's later "not paid" doesn't stop a waiting credit | **Open.** It opens a case. Holding on it could strand a real payment after an out-of-order message: needs telebirr's answer (Q4). |
| M5 The port's refund id contradicted the hold | **Text fixed.** The real id is unknown until Q4. Unknown ids still make that day's report incomplete. |
| M6 The database doesn't itself enforce the limit or the hold | **Open.** The app does, under the wallet lock, and an invariant now detects a credit after a reported refund. Needs its own migration (the limit gap is on `main` too). |
| M7 Money can wait for good, and a hand payout could pay twice | **Open until B09f.** ADR-016 and the runbook now say never to pay a waiting payment by hand. |
| L1 Upgrade runbook | **Fixed** in `infra/README.md`. The migration's own message still says "finance settles them first". |
| L2 The invariants missed the double payment | **Fixed:** `topup_credited_after_refund`. The overdue-credit check still isn't a live alert (B12). |
| L3 A third refund of one order raises no new alert | **Open.** The first two do. |
| L4 Documents the code didn't keep | **Fixed.** |
| L5 Weak tests | **Two fixed** (payout allow-list, payout outcome). Open: the blocked-only and reversal upgrade cases, the create in the deadlock test, the deadlock test with nothing waiting. |

The fixes were not reviewed a second time. The concurrency, security and contract reviewers were not run on this
task (the plan named one review).

## Deviations and things you should check
- **Approval.** You approved the change and G1–G3. The details in `plan.md` were not shown to you first. I added:
  the balance doesn't expire; open top-ups hold room for 20 minutes; a notice before paying and a new consent
  version; no refund webhook route (a signed refund notice on the payment route is kept and flagged).
- **The double-pay guard starts when telebirr tells us.** A refund we haven't heard of yet, or one reported
  without our order id (Q4), can still be followed by an automatic credit.
- **Money can wait for good:** an excluded or closed user, a leftover too small to spend (also for an active
  user), or a refunded waiting payment. Until B09f there is no way out. Small payments can pass a big waiting one.
- An abandoned or failed payment sheet holds room for up to 20 minutes. The crediting sweep has no time budget.
- **Tests first was not fully kept** for c090dea: some core and invariant tests came after the code, and two new
  tests were rewritten after the red run. The settlement privacy test uses a patched report. For 80e27be every
  fixed behaviour failed first.
- **Deleted tests** (their rule is gone): returns API (19 test functions), returns worker (17), refund webhook
  (15), refund unit (12) and property (3) tests, the allocation golden test, and the return parts of several
  others. `test_b09_review_money.py` keeps the four that still apply. The review found two rules that had gone
  with them and still applied (H2, M2): both are back.
- **One commit** holds the removal (code, contract, golden file, tests): they can't pass apart.
- Outside the test containers: the dev database was only read (row counts, its schema, and its clock for 260 s,
  as the read-only role). It is not migrated. Migration 0008 has only run in test containers. To find the clock
  steps I read the Mac's time log and Docker's VM log. I changed no clock setting.

## Before top-ups are switched on
- Legal advice on a balance that can't be withdrawn. I can't judge that.
- telebirr's written answer to Q4: is such a balance allowed, and how does it report its own refunds?
- New terms, so a new consent version.
- B09f, so stuck money has a way out.
- The other open B09 follow-ups (B09b–e).

## What the frontend must change (contract 0.8.0)
1. Remove the return sheet, its status screen and every "returns still work" text.
2. Drop `POST /wallet/returns`, `GET /wallet/returns/{id}`, `WalletReturn` and `INSUFFICIENT_REFUNDABLE`.
3. Replace `refundableSantim` with the required `waitingTopupSantim`, shown as "paid, waiting". Promise no time.
4. Treat `notCreditedReason: BALANCE_CAP` as waiting. It is not a refund. It clears when credited, or stays until
   finance settles it.
5. Take the room from `topupRoomSantim` and never compute it. An open top-up uses up room: reopen it with the same
   key instead of creating a second one.
6. Drop the two RETURN ledger types.
7. Before the payment sheet, say "A top-up can't be returned to telebirr" (am, en, om).
8. Delete its copy and test of `golden/refund_alloc_cases.csv`. The other seven files are unchanged.
9. Don't sync until B09e, as the contract changelog says.

## Follow-ups
- Bid order when the database clock steps back (found here, exists on `main`).
- A migration so the database enforces the top-up limit and the refund hold (M6).
- B09f: finance closes cases and records an exceptional payout. Blocked by the `audit.write` UUID/phone bug on
  `main`.
- telebirr Q4 decides M3 and M5. L3 and the rest of L5 are small.
- The bid/top-up deadlock test was flaky on `main` under load earlier (11 of 120).

## Proposed CLAUDE.md edit (not made)
- Rule 3: "Payments (ADR-015): **wallet → topup_orders → return_refunds**" becomes
  "Payments (ADR-015): **wallet → topup_orders**".
- The two "v1.2" references to the TDD become "v1.3".
