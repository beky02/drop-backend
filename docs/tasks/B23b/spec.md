# B23b — My bid receipts (`MyDropState.bids`)

**Status:** split from B23 by the project-lead (27 Nov 2026, the owner's standing approval); proposed, not started.
Done: merged into main `daffd9f` (30 Nov 2026). Its 'Depends on: … B26a's gates' is history: B26a's perf ran 28 Nov
2026 (neutral), its `make gate` is owed (BACKLOG §3).
**Depends on:** B23a's merge (the retagged marks), B26a's gates (it touches the bid transaction's tables)
**Read first:** `docs/tasks/B23/spec.md`, `docs/v2-joint-plan.md` Appendix A6, request 017 (receipts),
`contracts/openapi.yaml` (`MyDropState.bids`, `MyBidReceipt`: `x-task: B23b`), `app/modules/registrations`,
`app/modules/bids`

## Goal
A player who reports a problem after a reload, on another phone or from the result can attach their bid receipts.

## Scope
- `GET /drops/{dropId}/me`'s `bids`: the caller's accepted bids, oldest first (≤ 10), `bidId`, `seq`,
  `bidNumber`, `feeSantim`, `paidWith`, `acceptedAt`; empty without a registration or before the first bid.
- A read on the bid path's tables (`bids_drop_user_idx`): perf path (`app/modules/registrations`, `app/modules/bids`).

## Gates
`make gate` (B13b) with `make perf AB=main` on the perf tests it reaches. Reviewers: ledger-money (`feeSantim`),
security-privacy (receipts are the caller's own only), contract-keeper.
