# B19b — Results and the bid log's order

**Status:** split from B19 at its plan gate by the owner (27 Nov 2026, "Split"); B19a (codes and the catalogue)
built first. **Built** on `task/B19b` (27 Nov 2026, contract 0.13.9): plan auto-approved under the owner's standing
approval; `plan.md`, `report.md`.
**Depends on:** B19a
**Blocks:** B23 (winners read the winner's bids and spend); drop-frontend's result and winners screens (V2)
**Read first:** `docs/tasks/B19/spec.md`, `docs/tasks/B19a/report.md` (Follow-ups 1), `docs/v2-joint-plan.md`
Appendix A6 and A7, requests 017 (`endedAt`), `contracts/openapi.yaml` 0.13.7 (every `x-task: B19b` mark),
`app/modules/public_log`

## Goal
A drop's result says how it ended and who won with what, and the bid log reads newest first, as V2's result,
winners and live screens show them.

## Scope
- `DropResult`: `code`, `endedAt` (`closed_at`; for a cancelled drop that had started, the time of its
  `drop.cancelled` audit row, as `public_log`'s daily roots read it; null for one that never started),
  `winningBid {seq, handle, acceptedAt}`, `bidderCount` (distinct bidders), `winnerBidsUsed`, `winnerSpentSantim`
  (entry fee + bid fees), `winnerPhoneMask` (only if the winner opted in, their current choice). Which become
  required is the plan's call (request 017 asks `endedAt` required and nullable; 0.13.0's CHANGELOG says optional
  until built).
- `GET /drops/{dropId}/bids`: `order=asc|desc` and `beforeSeq` (exclusive, `desc` only); `afterSeq` with `desc`,
  or `beforeSeq` without it → 422.
- No migration expected.

## Gates
`make gate` (B13b), on AC power. BACKLOG §3's B13b row ("widen the perf paths to the bid transaction's code") is
due first: this task changes `modules/public_log` with no perf path. Reviewers: contract-keeper, ledger-money
(`winnerSpentSantim`), security-privacy (`winnerPhoneMask`).
