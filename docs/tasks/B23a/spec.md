# B23a — Winners (`GET /winners`)

**Status:** split from B23 at its plan by the project-lead, taken under the owner's standing approval (27 Nov 2026);
plan auto-approved (`plan.md`).
**Depends on:** B19b
**Blocks:** drop-frontend's Winners tab and Home strip (V6, F31)
**Read first:** `docs/tasks/B23/spec.md`, `docs/tasks/B19b/report.md` (Follow-ups 3), `docs/v2-joint-plan.md` §3.2 O23,
Appendix A7, request 011, `contracts/openapi.yaml` (`GET /winners`, `Winner`), `app/modules/public_log`

## Goal
The Winners tab: recent winners, newest first, searchable by product or code, never by phone.

## Scope
- `GET /winners?cursor&q=`: drops won (AWARDED, FULFILLED, FORFEITED: O23), newest `closedAt` first, pages of 20;
  the 14-field `Winner`; `q` = the product name or the drop code, never a phone.
- `winnerSpentSantim` and `winnerPhoneMask` read as `DropResult` reads them (0.13.9).
- `deliveryPhotoUrl` stays null until B23c. No delivery status (request 022 is proposed, a product call).
- `app/modules/public_log` only (already mounted: no HTTP-stack change, no perf path). No migration; no setting.

## Gates
`make gate` (B13b), owed at the owner's word (27 Nov 2026: `make check` and the new test files for now).
Reviewers: security-privacy, contract-keeper, ledger-money (`winnerSpentSantim`).
