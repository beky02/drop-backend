# B09 — Top-up, notify webhook, reconciliation, return to telebirr — report

**Branch:** `task/B09` (from `main` 68f0bba) · **Status: PARTIAL. Criteria 1, 2 and 4 pass. 3 and 5 fail.**
**Decision (the user, 22 Nov 2026):** merge it as unfinished, flag-OFF code and fix the rest as B09a–f.
**PR:** not opened: the repo has no git remote and `gh` isn't installed (same as B01–B08). It is merged locally.
Title if one is opened later: `B09: Top-up, notify webhook, reconciliation, return to telebirr`.

**Don't deploy it, don't switch the paid flags on, and don't sync contract 0.7.0 to drop-frontend.**

## What changed

- **Contract 0.6.0 → 0.7.0:** the wallet, top-ups, returns, both telebirr webhooks, `TOPUP_CLOSED_FINAL_PHASE`,
  the bid 503 for a busy own wallet, admin cancel 409 `BALANCE_CAP`. Marked not ready for frontend sync (B09e).
  Golden CSVs unchanged.
- **Migrations 0006 and 0007:** payment evidence, returns and refunds, finance cases, settlement items, webhook
  dedupe, idempotency claims, the money guards, narrower grants for `drop_readonly`.
- **`app/core`:** payment, refund, cap, schedule and limit rules, history labels. 100 % covered.
- **`app/modules/topups`:** create and poll, the one settle path, reconciliation, refunds and returns,
  settlement, the webhooks. **`app/modules/wallet`:** `GET /wallet`, `GET /wallet/ledger`, `debit_many`, the bid's
  short wallet wait.
- **Adapter and mock:** answers bound to our request, one reading of a message, order expiry, dev-only switches.
- **Worker:** three payment crons and a JSON job queue. **Dev stack:** every port on loopback.
- **Docs:** ADR-015 (marked where the code doesn't yet match it), `docs/telebirr.md`, infra, the B12 hand-off.

## Acceptance criteria ↔ evidence

| # | Criterion | Result | Evidence |
|---|---|---|---|
| 1 | Duplicate notify → one credit | **pass** | `test_payment_webhook.py::test_same_notify_three_times_one_credit`, `tests/concurrency/test_payments_concurrency.py`. Both re-reviews that attacked it found one credit each time. |
| 2 | Forged → stored, no credit, 400 | **pass** | `test_payment_webhook.py::test_forged_notify_stored_no_credit_400` (12 forgeries). The security re-review's 41 shapes and 150,000 fuzz cases. Over the rate limit a body is 429 and not stored (R6). |
| 3 | Lost notify → credited within 5 min | **FAIL** | `test_reconcile.py::test_lost_notify_credited_by_reconciliation` passes for one order. Under a backlog the claim query is quadratic and unfair, and a deploy plus one failed query takes 300.1 s (`review-2.md` K2-1, K2-2, K2-4) → **B09b**. |
| 4 | 130 from [100, 50] → 100 + 30 | **pass** | `test_returns_api.py::test_return_130_refunds_100_then_30`, `::test_return_matches_golden` (every golden row). |
| 5 | Refund failure → reversal, invariants hold | **FAIL** | `test_returns_worker.py::test_refund_failure_reversal_restores_balance` passes, but a reversal also fires after telebirr's signed success, with clean invariants (`review-2.md` M2-H1, M2-H2) → **B09a**. |

A green gate does not show 3 or 5: the tests don't contain those cases yet. The reproductions are in
`docs/tasks/B09/probes/`.

## The gate

PENDING_GATE

## What is merged but not safe yet

| Risk | Live with every flag OFF? | Task |
|---|---|---|
| A refund paid by telebirr can also be credited back | no: it needs a credited top-up | B09a |
| A lost notify can take longer than 5 minutes | no: it needs an order | B09b |
| A bid can hold a drop for its wallet for more than 50 ms (`main` before B09: up to 2 s per wait) | no: paid bids only | B09c |
| The webhook URLs store junk from anyone, up to about 200 MB a day | **yes** | B09d |
| Replayed signed messages cost database work without a limit | **yes**, if someone holds a genuine signed message | B09d |
| One malformed Redis job can stop the worker | **yes**, for someone who can write to Redis | B09d |
| The worker needs the telebirr key settings to start | **yes** | `infra/README.md` |
| False sentences in contract 0.7.0 | **yes**, for whoever builds from it | B09e |
| Nothing can close a finance case | no | B09f |

What holds meanwhile: the flags default OFF, the app role can't change them, new top-up orders are refused in
the database while OFF, and production requires the real telebirr adapter, whose create-order isn't written.

## The follow-up tasks

| Task | What | Decision | Limit | Must land before |
|---|---|---|---|---|
| [B09a](../B09a/spec.md) | Refund safety (criterion 5) | R11 | 2 h | `TOPUP_ENABLED` |
| [B09b](../B09b/spec.md) | Reconciliation (criterion 3) | R12 | 2 h | `TOPUP_ENABLED` |
| [B09c](../B09c/spec.md) | The bid's wallet wait | R13 | 1 h | `PAID_BIDDING_ENABLED` |
| [B09d](../B09d/spec.md) | Webhook and worker hardening | R10 | 1.5 h | public webhook URLs, `TOPUP_ENABLED` |
| [B09e](../B09e/spec.md) | Contract and payment sheets | R9 | 1 h | frontend sync, `TOPUP_ENABLED` |
| [B09f](../B09f/spec.md) | Finance resolution | R8 (A, decided) | set by its plan | `TOPUP_ENABLED` |

They share files, so they run one at a time, in that order. B09e can go first if the frontend needs the wallet.
B10 and B11 don't depend on them.

## Reviews

| Round | Commit | Findings | Outcome |
|---|---|---|---|
| 1 (four reviewers) | 8c3b4ca | 72 (3 blockers) | `review.md`. The user chose A for R1–R8. Fixed in one pass, C-L9 deferred. |
| 2 (the same four) | f1f63be | 50 (1 blocker, 5 high) | `review-2.md`. None fixed. All mapped to B09a–f. |

## Deviations and mistakes

- **The task's "fix until the reviews are addressed" was not met.** The user chose the partial merge and the split.
- **Tests first was not followed throughout:** the end-to-end money and locking tests of the first pass and the
  settlement (X3) tests of the fix round were written after their code.
- **Some regression tests prove less than their names.** About a dozen failed on 8c3b4ca only because a name didn't
  exist yet, the three drop-jam tests stop at the cap check there, and the fairness, stall and reversal tests were
  too weak to catch what the second review found.
- **Three approved decisions were implemented wrongly:** R1 (success only counted once applied), R3 (50 ms per
  wait, not per bid) and R4 (fair for one batch).
- **D31–D38 were decided while implementing.** D31 narrows R5-A and D36 touches R6. They are open again as R9 and
  R10.
- **Intermediate commits don't all pass on their own** (3c7a053 to 87a0b27). Bisect `main` with `--first-parent`.
- **Not run:** the real-process smoke test of criterion 3 after the fixes (B09b) and the bid latency comparison
  with `main` (B09c).

## Follow-ups outside B09

- **A bug on `main`, found during B09:** `audit.write` can mistake an ordinary UUID for a phone number and refuse,
  which can leave a drop LIVE for good. It is not fixed here and needs its own task soon. B09f depends on it.
- **B12:** the telebirr launch blockers (Q2b, Q3a, Q3b, Q4a, Q4b), an ingress allowlist, separate Redis
  credentials for the worker, retention of stored payment bodies.
- **drop-frontend:** nothing to sync until B09e.
