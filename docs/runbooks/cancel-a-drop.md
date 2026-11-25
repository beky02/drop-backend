# Cancel a drop (and pause, resume)

When a drop must stop for good (the supplier can't deliver, a fault made it unfair) it is **cancelled**: every
entry fee and every bid fee paid in it goes back to its owner's DROP balance, used free tokens come back (valid
30 days), and the result is CANCELLED (TDD §5.3). When it must stop for a while, it is **paused**, then
**resumed**: nobody loses time (the clock resumes with at least the phase's reset). Each takes **two admins**
(ADR-013): one asks, another approves. Never change a drop's status, a balance or a ledger row by hand.

Measured by `make load` → `test_s4_cancel_at_launch_size` (B12): the cancel of a drop with 5,000 registrations
(ETB 10 each) and about 10,000 bids, while 1,000 of its users bid in another drop. The numbers are in
`docs/tasks/B12/report.md`; B12c decides whether large cancels need batching.

## Who and how
- Roles **ADMIN** or **OPS**, through the admin console (admin ingress only). The admin who created or
  published the drop can't approve its cancellation; the requester can never approve their own request.
- A request lasts `ADMIN_APPROVAL_TTL_S` (15 min by default). Expired: ask again.
- The same two calls for each of `cancel`, `pause`, `resume`:
  1. Admin A: `POST /v1/admin/drops/{dropId}/cancel` with `{"reason": "…"}` → **202** and an `approvalId`.
     The reason is public for a cancel (users see it): plain words, no names, no phone numbers.
  2. Admin B: the same path with `{"reason": "…", "approvalId": "<id>"}` → **200**: done.

## What a cancel does
- In **one transaction**: the drop becomes CANCELLED; a `DROP_CANCEL_REFUND` for every `BID_DEBIT` of the drop
  and an `ENTRY_FEE_REFUND` for every paid registration, each user's wallet locked in id order; free tokens
  restored; the `drop.cancelled` audit row (the daily root dates the cancel by it); the outbox events.
- Viewers get a `cancelled` message with the reason; the mini-app refetches the user's state and wallet.
  Notifications (B10) tell the registered users their money is back.
- While it runs, every refunded user's wallet is locked: their bids in **other** drops try the wallet three
  times over about 70 ms (B09c) and then answer 503, and their joins wait 50 ms, then 503; the mini-app
  retries. A long cancel makes that window longer: S4 measures it.

## When it doesn't go through
- **409 `BALANCE_CAP`** to the approving admin: one refund would take a balance past the ETB 2,000 hard
  ceiling. Nothing was changed: the drop is as it was (a LIVE drop keeps running, a SCHEDULED one stays
  SCHEDULED with its fees held). Very rare (new money is capped at ETB 1,000). Finance decides with the user.
  The same refund in a **postpone** (the engine's funding gate) fails every tick instead
  (`engine_action_failed`, then `engine_work_overdue`) until someone acts. B12c records the decision.
- **409 `INVALID_STATE`**: the request expired or was used, or the drop already ended. Look at the drop's state
  first.
- **503**: busy (a lock timeout or the database unreachable): nothing changed, repeat the same call.
- **500**: the approval may have committed (its database connection was lost while it saved:
  `db_commit_outcome_unknown` in the API's log). Look at the drop first (`GET /v1/admin/drops`): CANCELLED
  means it went through, every refund with it (the cancel is one transaction). Otherwise nothing was saved:
  repeat the approval with the same Idempotency-Key (if the request expired meanwhile, ask again). A repeat on
  a drop that is already CANCELLED is refused (409 `INVALID_STATE`): no money moves twice either way.

## Confirm
- `GET /v1/admin/drops` shows CANCELLED; the audit log has `drop.cancelled` with both admins.
- `make invariants` exits 0: no `cancel_refund_missing`, `refund_without_cancel`, `restored_token_link`.
- Support can answer from the user's wallet history: the refunds show as "Refund for bid" and "Entry fee
  back" (`app/core/ledger_labels.py`).
