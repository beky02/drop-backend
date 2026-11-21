# B11 — Public log, daily hash, verifier, support, reports

**Depends on:** B07  
**Read first:** CLAUDE.md, docs/tdd.md (sections named below), contracts/

## Goal
Anyone can verify there was no tampering; ops and regulators get their reports.

## Scope
- `GET /drops/{id}/bids` (paged), `GET /public/drops/{id}/log.csv`, `GET /public/hash/daily/{date}` (root = sha256 of sorted final hashes joined by `|`, document it in contracts/README).
- Worker publishes the daily root at 00:05 Addis.
- `tools/verify_hash_chain.py log.csv --drop … --start … --ladder … --phases …` recomputes the chain (uses `app/core/hashchain.py` logic copied standalone so it runs without the app).
- `POST /support/cases`.
- Admin reports: per-drop (registrations, active bidders, bids, fees, tokens used, cost, net, funding ratio, winner, delivery), monthly compliance pack (CSV).

- From B05 (money review M2): `AdminDropRow.feesCollectedSantim` is entry + bid fees of ACTIVE registrations,
  from the projections. It is gross of dispute refunds: a `DISPUTE_REFUND` leaves the registration ACTIVE and
  can't lower `spent_santim`. When disputes can book refunds, compute fees collected net from the ledger (debits
  minus the reversals that point at them), for the admin row and for the reports here.

- From B07 (21 Nov 2026):
  - `GET /drops/{id}/result` (D1–D4) is still not implemented: `cancelReason` = `drops.cancel_reason` (public,
    the cancel request's reason), `refundedSantim` (for the caller) = their `ENTRY_FEE_REFUND` +
    `DROP_CANCEL_REFUND` rows for the drop, `finalHash` = `last_bid_hash`, or `genesis_hash` for NO_WINNER
    (the daily root includes NO_WINNER drops' genesis hashes).
  - The ledger adjustment API (TDD §7.3 `/admin/v1/ledger`, PRD §8) builds on `modules/approvals`
    (`request_adjustment`, `approve_adjustment`, then book `ADMIN_ADJUSTMENT` with `ref_id` = the approval id in the
    approving transaction). Migration 0005 refuses anything else. (A1 if the console work lands there.)
  - Dispute refunds stay `DISPUTE_REFUND`: the `refund_without_cancel` invariant flags a `DROP_CANCEL_REFUND` or
    `ENTRY_FEE_REFUND` outside a cancelled / postponed drop.

## Acceptance criteria
1. Verifier passes on a real closed drop and fails if any row is edited.
2. Daily root reproducible from the per-drop final hashes.
3. Report totals equal ledger sums for the period.

- From the B07 reviews (21 Nov 2026):
  - A `DISPUTE_REFUND` that reverses a debit of a drop that isn't final yet would make that drop's cancel or
    postpone fail (the debit's refund already exists: unique `reverses_entry_id`), and a postpone is retried
    every tick. Either refund disputes only on final drops, or teach `lifecycle._refund_drop` to skip debits
    that already have a reversal (and let `cancel_refund_missing` accept any reversal).
  - The ledger adjustment API: `approvals.request_adjustment` → another admin's `approve_adjustment` → book the
    `ADMIN_ADJUSTMENT` with `ref_id` = the approval id **before the approval expires** (0005 trigger). Consider a
    per-Addis-day cap on Σ|ADMIN_ADJUSTMENT| (security review; not in the PRD).
  - A DB trigger tying a spend refund's ref to its debit's (today the nightly `reversal_mismatch` checks it;
    B03–B06 tests write refunds with arbitrary refs).
