# B19 — Drop catalogue and results

**Status:** proposed 25 Nov 2026 by the V2 joint plan (`docs/v2-joint-plan.md`), whose owner decisions (§3) it follows. Approved at its plan gate. **Split at its plan gate by the owner (27 Nov 2026):** B19a (the code, by-code, the catalogue fields, links; `docs/tasks/B19a`) and B19b (the result fields and the bid log's order). This spec is the whole; each part has its own.
**Depends on:** B17
**Read first:** `docs/v2-joint-plan.md` §5 (B19), Appendix A3, A6, A7; requests 012, 017 (endedAt); `app/modules/drops`,
`app/modules/admin`, `app/modules/public_log`

## Goal
Drops have a short public code, a category and two image sizes, and results carry what V2's result and winners
screens show.

## Scope
- `code` (DR- + 5 Crockford base32), unique and immutable; `GET /drops/by-code/{code}` (case-insensitive, with or
  without "DR-"); every link the server sends uses `/drop?code=`.
- `Product.category`, `imageSmall` / `imageMedium` (admin-given https URLs), `referencePriceSantim` and `category`
  on DropSummary; admin create takes them.
- The DropStatus → V2 mapping text.
- DropResult: `code`, `endedAt`, `winningBid {seq, handle, acceptedAt}`, `bidderCount`, `winnerBidsUsed`,
  `winnerSpentSantim`, `winnerPhoneMask` (opt-in only).
- Bid log: `order=asc|desc`, `beforeSeq` (mixing → 422).
- A migration for `drops.code` and the product fields.

## Gates
`make verify`; contract-keeper.
