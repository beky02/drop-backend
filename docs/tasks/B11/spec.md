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

## Acceptance criteria
1. Verifier passes on a real closed drop and fails if any row is edited.
2. Daily root reproducible from the per-drop final hashes.
3. Report totals equal ledger sums for the period.
