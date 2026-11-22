# modules/invariants

Read-only checks that the ledger, its projections and the hash chains agree (TDD §4 "Invariants checked
nightly"). **Task:** B03.

- `check_all(conn) -> list[Violation]`: run it inside `app.shared.db.snapshot(engine)` as `drop_readonly`.
- `report(violations)`: one structured log line per violation, plus one Sentry alert if any is an error.
- Run nightly by the worker (`nightly_invariants`, 02:00 Addis) and on demand with `make invariants`
  (exit 1 on any error).

| Kind | Severity | Rule |
|---|---|---|
| `wallet_ledger_mismatch` | error | sum of a user's ledger = `wallets.balance_santim` (TDD) |
| `ledger_chain_gap` | error | each entry's `balance_before` = the previous entry's `balance_after` (first = 0) |
| `bids_used_mismatch` | error | `registrations.bids_used` = count of their bids (TDD) |
| `bid_without_registration` | error | every bid has a registration |
| `award_winner_wrong` | error | `awards.winning_bid_id` / `winner_user_id` = the max(seq) bid (TDD) |
| `bid_debit_link` | error | every `BID_DEBIT` has exactly one bid with matching user, fee and ref (TDD) |
| `entry_fee_link` | error | a paid registration points at its own `ENTRY_FEE_DEBIT` of the same amount |
| `drop_head_mismatch` | error | `drops.last_seq`, `last_bid_hash`, `leader_user_id` = the last bid |
| `bid_hash_chain` | error | seqs 1..n, each `prev_hash` = previous `hash` (seq 1 = `genesis_hash` when set), each `hash` recomputes with `core.hashchain.hn` (TDD) ; `deadline_after` never decreases; B06: `accepted_at` never decreases and is before the previous bid's `deadline_after` |
| `free_token_link` | error | B06: a used token belongs to a FREE_TOKEN bid of its owner that names it, and a token bid's token is the bidder's |
| `reversal_mismatch` | error | a refund gives back exactly its debit, to the same user, from a matching debit type; B07: a spend refund carries its debit's ref |
| `audit_hash_chain` | error | `audit_log` chain verifies (`audit.verify_chain`) |
| `award_missing` | error | B07: AWARDED / FULFILLED / FORFEITED drops have their award, nothing else has one; NO_WINNER had no bids |
| `close_time_wrong` | error | B07: a finished drop has `closed_at = deadline_at` (and its award agrees) |
| `cancel_refund_missing` | error | B07: a CANCELLED drop refunded every BID_DEBIT, REFUNDED every registration, gave back every token bid's token |
| `postpone_refund_missing` | error | B07: a POSTPONED drop REFUNDED every registration and has no bids |
| `refund_without_cancel` | error | B07: a DROP_CANCEL_REFUND only for a CANCELLED drop, an ENTRY_FEE_REFUND only for a CANCELLED or POSTPONED one (the drop found through the refunded debit) |
| `restored_token_link` | error | B07: a restored token replaces its owner's FREE_TOKEN bid in a CANCELLED drop |
| `admin_adjustment_unapproved` | error | B07: every ADMIN_ADJUSTMENT has its APPROVED two-admin approval for the same user and signed amount (rows from before 0005 or written with its trigger off) |
| `topup_credit_missing` | error | B09: a PAID top-up was credited exactly, or (over the cap) is refunded whole and never credited; no other credit |
| `paid_without_evidence` | error | B09: PAID rests on a verified `payment_events` row of that order (notify or query) that reported PAID for that amount |
| `refund_projection_mismatch` | error | B09: `topup_orders.refunded_santim` = its SUCCEEDED refunds |
| `refund_over_order` | error | B09: refunds not FAILED, or reported paid, never pass the order's amount, and are the same user's |
| `return_total_mismatch` | error | B09: a return = the sum of its refunds |
| `return_debit_link` | error | B09: one debit per return refund, no other return entry, and a refund names its reversal |
| `return_reversal_missing` | error | B09: a FAILED refund was reversed, unless telebirr reported it paid or it waits for room (REVERSAL_BLOCKED). One that fits and still waits 5 minutes after it failed is an error |
| `refunded_and_reversed` | error | B09: no refund was both reversed and paid, whoever said paid (a status, `reported_paid_at`, a settlement row, a REFUND_AFTER_FAILURE case) |
| `balance_above_cap` | warning | balance > ETB 1,000 (refunds may do this, plan K1) |

B09: the role reads `payment_events`, `topup_orders`, `return_refunds`, `settlement_items` and `idempotency_keys`
by column (no bodies, references or stored responses), so never `SELECT *` from them, and no check may need a
hidden column.

Violations hold internal ids and counts only, never PII. Imports: `app.core`, `audit.interface`.
