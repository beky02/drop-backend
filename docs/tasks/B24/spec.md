# B24 — Ledger presentation

**Status:** proposed 25 Nov 2026 by the V2 joint plan (`docs/v2-joint-plan.md`), whose owner decisions (§3) it follows. Approved at its plan gate.
**Depends on:** B19a
**Read first:** `docs/v2-joint-plan.md` §5 (B24), Appendix A9; `app/modules/wallet`, `app/core/ledger_labels.py`

## Goal
The Transactions screen groups, filters and searches rows by reference without the app parsing labels.

## Scope
- LedgerEntry: `group` (TOPUP | ENTRY | BID | REFUND | OTHER; TEST_CREDIT under TOPUP), `reference`
  (`DRP-7K2Q9-B04`, `DRP-7K2Q9-E`, a refund carries the reference it refunds, `DEMO-…`, `ADJ-…`), `dropCode`,
  `productName`, `bidNumber`; `label` stays.
- `GET /wallet/ledger?group=&q=` (reference prefix) on the existing cursor.

## Gates
`make gate` (B13b; the full `make verify` at the owner's word); ledger-money review.
