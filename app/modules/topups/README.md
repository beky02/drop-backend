# modules/topups

telebirr money in and out: top-up orders, both webhooks, reconciliation, settlement, returns as refunds
(TDD §2.2–2.3, ADR-007, **ADR-015**). **Task:** B09 · **Status:** done against the mock; telebirr's real
semantics are open (`docs/telebirr.md` Q2–Q5).

Other modules import only `app.modules.topups.interface`.

| File | What |
|---|---|
| `router.py`, `schemas.py` | `/wallet/topups*`, `/wallet/returns*`, `/webhooks/telebirr/{payment,refund}` |
| `service.py` | Create (tx → telebirr with no tx open → tx) and poll |
| `webhooks.py` | Bounded read, verify first, store, then apply |
| `payments.py` | `settle`: the one path that makes an order PAID and credits it |
| `reconcile.py` | Every minute: ask telebirr about orders with no notify |
| `returns.py` | The return request: allocate newest first, queue, debit |
| `refunds.py` | The sender, and `apply_answer`: the one path that finishes a refund |
| `settlement.py` | Daily report against our records. Never credits |
| `evidence.py` | `payment_events` (exact bytes) |
| `cases.py` | `finance_cases` and their alert |
| `repo.py` | All SQL for this module's six tables |

Rules:
- **Lock order: wallet → topup_orders → return_refunds.** Take `wallet.lock_for_update` before any order lock.
  A claim takes only its own rows and commits before the call.
- **No telebirr call inside a transaction.**
- **An exception from the port is an unknown outcome**, never a failure. Never reverse or expire on one.
- A refund's attempts are counted before the call and re-read under its lock when the answer is applied.
- `TOPUP_ENABLED` gates creating an order (and handing out its payload), nothing else (ADR-009).
- Never log a body, trade number, amount with a user, or anything else from a telebirr message. Cases and
  alerts carry kinds and counts.
- No ids in audit data: this module writes none (ledger, `payment_events` and `finance_cases` are its
  append-only record), which also keeps the global audit lock off the webhook path.

Ledger keys: `topup:<order id>`, `return:<refund id>`, `return-reversal:<refund id>`. `RETURN_*` entries have
`ref_id` = the refund id.

Worker jobs (`app/entrypoints/worker.py`): `reconcile_topups` (each minute), `process_refunds` (each 10 s),
`reconcile_settlement` (03:30 Addis). All are safe to overlap and to rerun.

Finance cases: the kinds are in `cases.CaseKind`. There is no console yet. To list them:

```sql
SELECT created_at, kind, subject_id, user_id, amount_santim, code FROM finance_cases ORDER BY created_at DESC;
```
