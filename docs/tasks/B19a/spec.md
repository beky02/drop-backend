# B19a — Drop codes and the catalogue

**Status:** split from B19 at its plan gate by the owner (27 Nov 2026, "Split"): B19a (this part) and B19b (the
result fields and the bid log's order). Approved at the plan gate (27 Nov 2026); see `plan.md`.
**Depends on:** B17
**Blocks:** B20, B22, B24, B25 (they read the code or the catalogue fields); B19b
**Read first:** `docs/tasks/B19/spec.md`, `docs/v2-joint-plan.md` §5 (B19) and Appendix A3, request 012,
`contracts/openapi.yaml` 0.13.5 (every `x-task: B19` mark on drops and products), `app/modules/drops`

## Goal
Every drop has a short public code that links and the share page use, and products carry a category and two
image sizes, so V2's lists and drop page can show them.

## Scope
- `drops.code` (`DR-` + 5 Crockford base32), unique and never changed, existing drops backfilled;
  `GET /drops/by-code/{code}` (case-insensitive, with or without `DR-`) as one of the anonymous cacheable drop
  reads; the anonymous drop reads' errors `no-store`; every link the server sends uses `/drop?code=`.
- `Product.category`, `imageSmall` / `imageMedium` (admin-given https URLs, request 012's sizes),
  `referencePriceSantim` and `category` on `DropSummary.product`. Products stay seed- and SQL-only (the owner,
  27 Nov 2026): an admin product route, if drop-frontend's V14 needs one, is its own task.
- The DropStatus → V2 mapping text (already in 0.13.0's `DropStatus`: checked).
- Migration 0015 for every new column. Contract 0.13.7 (a patch).
- Folded (BACKLOG §4): the contract version reader out of `app/entrypoints/api.py`.

## Not in scope (B19b)
`DropResult`'s `code`, `endedAt`, `winningBid`, `bidderCount`, `winnerBidsUsed`, `winnerSpentSantim`,
`winnerPhoneMask`; the bid log's `order` / `beforeSeq`.

## Gates
`make gate` (nearly every slow test and every perf test for 0015, the owner's yes, 27 Nov 2026), on AC power;
contract-keeper, security-privacy, concurrency-clock.
