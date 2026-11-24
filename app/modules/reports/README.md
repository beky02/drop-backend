# modules/reports

Admin reports (PRD §8 "Reports", TDD §7.3). **Task:** B11 · **Status:** done. Owns no tables: reads only, with fixed
SQL, inside one REPEATABLE READ, READ ONLY snapshot per report (plan D5, like `modules/invariants`). Import
`app.modules.reports.interface` only.

| Route | Roles | What |
|---|---|---|
| `GET /admin/reports/drops/{dropId}` | ADMIN, OPS, FINANCE, COMPLIANCE | `AdminDropReport` |
| `GET /admin/reports/drops?month=YYYY-MM` | same | CSV, one row per drop that ended in the Addis month |
| `GET /admin/reports/compliance?month=YYYY-MM` | ADMIN, FINANCE, COMPLIANCE | CSV `section,metric,value` (the list is in the contract) |

- **Money from the ledger** (B05 money M2): a drop's fee debits are found through the ledger's own references (an
  `ENTRY_FEE_DEBIT` refs the drop, a `BID_DEBIT` its bid), and every reversal pointing at one of them
  (`ENTRY_FEE_REFUND`, `DROP_CANCEL_REFUND`, `DISPUTE_REFUND`) is subtracted, whatever the dates.
- The product cost counts only for AWARDED and FULFILLED (D7); net = fees collected − cost counted; the funding
  ratio is fees collected ÷ product cost, half up to 4 places from integers (`core.reports`). Delivery cost isn't
  recorded anywhere yet.
- The compliance pack's ledger totals go by each entry's own `created_at` in the month (criterion 3). The month's
  drop rows go by the drop. The two bases differ on purpose; both say so.
- "Ended" (drop rows, `drops.ended.*`): closed by `closed_at`, cancelled by the `drop.cancelled` audit time,
  postponed by `funding_checked_at`.
- No personal data is read: handles only, never a phone number or a support message.
- Month scans have no `created_at` index on `ledger_entries` (an index would slow every bid): fine at pilot scale.
