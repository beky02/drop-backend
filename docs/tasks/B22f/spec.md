# B22f — The inbox's CLAIM_UPDATE and DEMO_CREDIT rows

**Status:** split from B22d at its plan gate (29 Nov 2026, the project-lead's split, the owner's standing approval):
B22d's scope 5, after B22d part 1 (contract 0.13.26). Proposed.
**Depends on:** B22a (the inbox writer, `inbox_repo.insert`), B22d part 1 (merged). Not on Me's stats task: both
bump the contract and touch the `users` / `claims` docs, so they run one after the other, in either order.
**Read first:** `docs/tasks/B22d/spec.md` (scope 5 as first written), `docs/tasks/B22a/report.md` and its hand-over
(how to write a new inbox type: `inbox_repo.insert`, the `params` keys the DB CHECK allows, `drop_id` NULL only for
DEMO_CREDIT, rows written **last** in the transaction), `contracts/openapi.yaml` `Notification` (`type`'s
`x-unimplemented-values`, `params.status`, `params.amountSantim`), `app/modules/claims/service.py` (every status
change: the winner's confirm and callback, the call desk's attempts, the admin's update, the 14-day job and the
unreachable job), `app/modules/wallet/service.py` `demo_credit` and `app/modules/admin/users_router.py`
`credit_demo_money` (B16a), `app/modules/notifications/inbox.py`.

## Goal
A winner sees each change of their claim's status in the inbox, and a player sees the demo money they were given.

## Scope
1. **CLAIM_UPDATE**: one row per change of a claim's `Claim.status` (`params.status` = the new status, `drop_id` =
   the drop), written through B22a's writer in the transaction that commits the change, last in it (its `createdAt`
   is the insert's clock). The plan lists every transition that writes a row and every one that doesn't, with a
   reason. They come from the winner (confirm, callback), the call desk (an attempt's outcome), the admin
   (DELIVERY_AGREED, OUT_FOR_DELIVERY, DELIVERED, FORFEITED) and the jobs (the 14-day forfeit, the unreachable
   rule). PRIZE_WAITING already covers the award itself, so the first row is the first change after UNCLAIMED.
   Idempotent on retry: the inbox's `(user_id, type, ref_id)` key needs a `ref_id` per change (for example the
   claim's audit row or a new id per transition), so the plan says which, and a replayed request writes no second
   row.
2. **DEMO_CREDIT**: one row per demo credit (`params.amountSantim`, `drop_id` NULL), in `demo_credit`'s
   transaction, last in it; `ref_id` = the credit's ref id (idempotent with the credit). Ledger-money reviews it if
   the row reads the credit's ledger entry.
3. `Notification.type`'s `x-unimplemented-values` keep only DROP_POSTPONED (B25).

## Criteria
- A claim's status change and a demo credit each write one inbox row, in the same transaction, idempotent on retry
  (a replayed request, a retried job).
- The rows match `Notification` (the contract's validator) and carry no personal field (the claim's name, contact
  phone or slot never reach `params`).
- One contract patch bump: the two values' marks go.
- `tests/concurrency/test_inbox_races.py`-style check: no inbox write waits on the bid path.

## Gates
`make gate`; no perf unless the plan touches a perf path (`make gate DRY=1`); security-privacy (no personal field in
a row), contract-keeper, ledger-money if DEMO_CREDIT reads the ledger.
