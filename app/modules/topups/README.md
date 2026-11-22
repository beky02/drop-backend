# modules/topups

telebirr money in and out: top-up orders, both webhooks, reconciliation, settlement, returns as refunds
(TDD §2.2–2.3, ADR-007, **ADR-015**). **Task:** B09 · **Status: partial, not launch-ready.** A reversal can
pay twice (B09a), reconciliation misses 5 minutes under load (B09b), webhook replays cost unbounded work (B09d)
and finance can't close a case (B09f). telebirr's real semantics are open (`docs/telebirr.md` Q2–Q5). Keep
`TOPUP_ENABLED` OFF.

Other modules import only `app.modules.topups.interface`.

| File | What |
|---|---|
| `router.py`, `schemas.py` | `/wallet/topups*`, `/wallet/returns*`, `/webhooks/telebirr/{payment,refund}` |
| `service.py` | Create (tx → telebirr with no tx open → tx, every check both times) and poll |
| `webhooks.py` | Bounded read, verify first; unverified budgets; signed dedupe; store, then apply |
| `payments.py` | `settle`: the one path that makes an order PAID and credits it; the cap |
| `reconcile.py` | Every minute: ask telebirr about orders with no notify (fair claims, leases, rolling pool) |
| `returns.py` | The return request: the newest 20, allocate, queue and debit in batches |
| `refunds.py` | The sender, `apply_answer` (the one path that finishes a refund) and `report_paid` |
| `settlement.py` | Daily report against our records. Never credits |
| `evidence.py` | `payment_events` (the bytes, and what they reported) |
| `retry.py` | The worker runs a transaction again when it met a busy row |
| `cases.py` | `finance_cases` and their alert |
| `repo.py` | All SQL for this module's seven tables |

Rules:
- **Lock order: wallet → topup_orders → return_refunds.** Take `wallet.lock_for_update` before any order lock.
  A claim takes only its own rows and commits before the call.
- **No telebirr call inside a transaction.**
- **An exception from the port is an unknown outcome**, never a failure. Never reverse or expire on one.
- **A reversal only as `core.payments.refund_outcome` says.** Anything that smells of success calls
  `report_paid` (or sets `reported_paid_at` in `apply_answer`) and is never undone.
- Anything that adds money counts the returns on their way out (`payments.occupied`), under the wallet lock.
- A refund's attempts are counted before the call and re-read under its lock when the answer is applied. An
  answer is stored with the row before it is applied.
- Only `reconcile.py` schedules checks, by compare-and-set on its lease. Others may make an order due now
  (`check_now`) or stop it where asking can't help.
- `TOPUP_ENABLED` gates a new order and any payment sheet, nothing else (ADR-009).
- Keep the return's transaction short: no per-order statement while the wallet is locked.
- Never log a body, trade number, amount with a user, or anything else from a telebirr message. Cases and
  alerts carry kinds and counts. Keep only failure codes on `KNOWN_REFUND_CODES`.
- No ids in audit data: this module writes none (ledger, `payment_events` and `finance_cases` are its
  append-only record), which also keeps the global audit lock off the webhook path.

Ledger keys: `topup:<order id>`, `return:<refund id>`, `return-reversal:<refund id>`. `RETURN_*` entries have
`ref_id` = the refund id.

Worker jobs (`app/entrypoints/worker.py`): `reconcile_topups` (each minute), `process_refunds` (each 10 s),
`reconcile_settlement` (03:30 Addis). All are safe to overlap and to rerun.

Finance cases: the kinds are in `cases.CaseKind`. To list them (as a role that may read them):

```sql
SELECT created_at, kind, subject_id, user_id, amount_santim, code FROM finance_cases ORDER BY created_at DESC;
```
