# modules/topups

telebirr money **in**: top-up orders, the payment webhook, reconciliation, settlement, payments waiting for room
(TDD §2.2–2.3, **ADR-015**, **ADR-016**). **Tasks:** B09, B09g · **Status: partial, not launch-ready.**
Finance can't close a case (B09f). Webhook replays cost no work since B09d. Reconciliation keeps
5 minutes under a backlog, one failed query and a deploy (B09b; capacity in ADR-015). telebirr's real semantics are open (`docs/telebirr.md` Q2–Q5). Keep `TOPUP_ENABLED` OFF.

**DROP never sends money to telebirr.** Don't add a payout, return or refund call here or to the port.

Other modules import only `app.modules.topups.interface`.

| File | What |
|---|---|
| `router.py`, `schemas.py` | `/wallet/topups*`, `/webhooks/telebirr/payment` |
| `service.py` | Create (tx → telebirr with no tx open → tx, every check both times) and poll |
| `webhooks.py` | Bounded read, verify first; unverified budgets; signed dedupe; finished messages from memory; slots; store, then apply |
| `growth.py` | Hourly: alert on the unverified bodies stored in the last hour (B09d) |
| `payments.py` | `settle`: the one path that makes an order PAID, credited or WAITING; the room for a new top-up |
| `waiting.py` | Every 10 s: credit waiting payments that fit now |
| `reconcile.py` | Every minute: ask telebirr about orders with no notify (one queue per run, payable first, fair, leases, rolling pool, alerts) |
| `settlement.py` | Daily report against our records. Never credits. Every refund row is a case and a hold |
| `evidence.py` | `payment_events` (the bytes, and what they reported) |
| `retry.py` | The worker runs a transaction again when it met a busy row |
| `cases.py` | `finance_cases` and their alert |
| `repo.py` | All SQL for this module's tables |

Rules:
- **Lock order: wallet → topup_orders → the trade number's advisory lock** (`repo.lock_trade_no`, last, B09d).
  Take `wallet.lock_for_update` before any order lock. A claim takes
  only its own rows and commits before the call.
- **No telebirr call inside a transaction.**
- **An exception from the port is an unknown outcome**, never a failure. Never expire on one.
- **At payment only the balance fills the cap.** A new top-up also counts what waits and what is open
  (`payments.occupied`): read that sum before the balance, under the user's create lock.
- **WAITING → CREDITED only with its credit**, whole, in one transaction (0008). Never take the wallet's lock
  for a waiting payment that doesn't fit. Never credit one that telebirr
  reported refunded.
- **A reported refund takes the wallet before it writes** (`payments.hold_refunded`): its case is the hold, and
  a credit checks for it under the same lock.
- Only `reconcile.py` schedules checks, by compare-and-set on its claim (`check_lease_until` and `check_count`).
  `next_check_at` is the order's place in the queue; a claim never moves it. Others may make an order due now
  (`check_now`) or stop it where asking can't help; both end any lease.
- Reconciliation's times are the DB clock's minutes (`core.payments.check_tick`), never the worker's.
- `TOPUP_ENABLED` gates a new order and any payment sheet, nothing else (ADR-009).
- **A replay never hands out a sheet unchecked** (R9, B09e): `service._replayed` is the only way to replay a
  top-up. It nulls `telebirrPayload` and nothing else, and changes nothing stored.
- **A webhook's database work runs in a slot** (`QueuedCap`, B09d). A finished message's copy needs none.
  `webhook_messages` only moves forward (0010): never write it outside `repo`'s statements.
- Never log a body, trade number, amount with a user, or anything else from a telebirr message. Cases and
  alerts carry kinds and counts.
- No ids in audit data: this module writes none (ledger, `payment_events` and `finance_cases` are its
  append-only record), which also keeps the global audit lock off the webhook path.

Ledger key: `topup:<order id>`.

Worker jobs (`app/entrypoints/worker.py`): `reconcile_topups` (each minute), `credit_waiting_topups` (each 10 s),
`reconcile_settlement` (03:30 Addis). All are safe to overlap and to rerun.

Finance cases: the kinds are in `cases.CaseKind`. To list them (as a role that may read them):

```sql
SELECT created_at, kind, subject_id, user_id, amount_santim, code FROM finance_cases ORDER BY created_at DESC;
```
