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
| `bid_hash_chain` | error | seqs 1..n, each `prev_hash` = previous `hash` (seq 1 = `genesis_hash` when set), each `hash` recomputes with `core.hashchain.hn` (TDD). B06: `accepted_at` never decreases and is before the deadline in force: the previous bid's deadline, or (B21d) the deadline of a resume between the two bids (its time: its pause's `pausedAt` + its `pausedMs`, from the audit rows). B21i: since B21f a resume is placed by its `lastSeq` (the drop's `last_seq` at the pause and the resume) and its time, both: with `lastSeq = k` it counts for bid k + 1 only, and only if its time lies between bids k and k + 1. A pair with part of B21f's data, a `lastSeq` that isn't a non-negative integer, the two `lastSeq`s differing, or `resumedAt` ≠ `pausedAt` + `pausedMs` extends nothing; rows from before B21f (none of B21f's data) are placed by time alone. B12d: the deadlines come from the drop's terms and history, never from a stored `deadline_after` (not in the hash): (1) a drop with its ENGINE `drop.started` audit row (every drop `lifecycle.start_drop` started, the only way to LIVE since B07) has the start as bid 0: the first bid is at or after its `startedAt` and before `start_deadline(startedAt, phases)` or a resume's deadline before it (`lastSeq` 0, or by time); a start row that can't be read, a second one, or one whose `startedAt` isn't `drops.started_at` flags the drop. A drop without one (a test's stand-in start, `make seed`, `make seed-drop`) is seeded from its first bid's stored `deadline_after`, unchecked (plan D1), only on a dev or test database (`deployment.env`); elsewhere it is flagged (review MINOR 1); (2) each bid's `deadline_after` is recomputed, `new_deadline(start, paused total, deadline in force, accepted_at, phases)`, the paused total being the `pausedTotalMs` of the last resume before the bid (placed as above; a resume without a readable one extends nothing), and the stored value must equal it (plan D3: it replaces "never decreases"); the next bid's bound is the recomputed value, so raising a stored one excuses nothing. A late bid, a bid before the previous one, no start time or phases that don't read flag the drop and stop its recompute |
| `deadline_not_last_bid` | error | B12c (B12 concurrency review L6): a drop with bids (`last_seq > 0`) has `deadline_at` = the deadline in force after bid `last_seq`: the deadline of the last resume placed after that bid (B21i's placement: `lastSeq` = `last_seq` and a time at or after the bid; rows from before B21f by time), else that bid's `deadline_after` as `bid_hash_chain` recomputed it (B12d; a drop whose recompute stopped, or whose chain doesn't end at `last_seq`, is compared with the stored value: another kind flags it). Only the start, a bid and a resume write `deadline_at`. An early close at a stale deadline passes `close_time_wrong` and is caught here. Drops without bids are skipped (the chaos and load harnesses move a quiet drop's deadline); a missing last bid is flagged. (The spec's "the `deadline_after` of the bid with `seq = last_seq`" would flag every drop resumed after its last bid: B12c plan D2) |
| `free_token_link` | error | B06: a used token belongs to a FREE_TOKEN bid of its owner that names it, and a token bid's token is the bidder's |
| `reversal_mismatch` | error | a refund gives back exactly its debit, to the same user, from a matching debit type; B07: a spend refund carries its debit's ref |
| `audit_hash_chain` | error | `audit_log` chain verifies (`audit.verify_chain`) |
| `award_missing` | error | B07: AWARDED / FULFILLED / FORFEITED drops have their award, nothing else has one; NO_WINNER had no bids |
| `close_time_wrong` | error | B07: a finished drop has `closed_at = deadline_at` (and its award agrees) |
| `cancel_refund_missing` | error | B07: a CANCELLED drop refunded every BID_DEBIT and REFUNDED every registration (B18a: a token bid, history only, is owed no token back) |
| `postpone_refund_missing` | error | B07: a POSTPONED drop REFUNDED every registration and has no bids (only the old funding gate made one; none since B25a) |
| `moved_drop_postponed` | error | B25: a drop an admin postponed (`postponed_from_start_at` set) is never POSTPONED (O6: its entries carry over). B25's bridge also wanted its funding gate settled; B25a removed the gate, so only the status is checked. B12c: named `moved_drop_gated` until then (ADR-020 keeps the old name) |
| `postponed_without_gate` | error | B25a (money review MINOR 1): a POSTPONED drop has the old funding gate's ENGINE `drop.postponed` audit row (only the gate made one, none since B25a; without it, its entry refunds would break O6 unseen) |
| `refund_without_cancel` | error | B07: a DROP_CANCEL_REFUND only for a CANCELLED drop, an ENTRY_FEE_REFUND only for a CANCELLED or (the old gate's) POSTPONED one (the drop found through the refunded debit; B25a: only a cancel refunds from now on). Since B25d the database refuses new ones (0024's `ledger_entries_refund_needs_cancel`, CANCELLED only), so this is detection for rows from before 0024 (the old gate's POSTPONED refunds stay valid) or written with the trigger off. B12c (B25d money review NIT 6): a POSTPONED drop's entry refund only from the old gate's own transaction: `created_at` at or after its `funding_checked_at` and before its ENGINE `drop.postponed` audit row's `at` + 1 ms (the gate ran only while `funding_checked_at` was NULL, set it to its `now`, booked its refunds, then wrote that row; no fixed window: the transaction had no time limit) |
| `restored_token_link` | error | B07: a restored token replaces its owner's FREE_TOKEN bid in a CANCELLED drop (history: B18a restores none) |
| `admin_adjustment_unapproved` | error | B07: every ADMIN_ADJUSTMENT has its APPROVED two-admin approval for the same user and signed amount (rows from before 0005 or written with its trigger off) |
| `topup_credit_missing` | error | B09: a PAID top-up was credited exactly, or waits for room (WAITING) and wasn't credited; no other credit |
| `paid_without_evidence` | error | B09: PAID rests on a verified `payment_events` row of that order (notify or query) that reported PAID for that amount |
| `money_out` | error | B09g: nothing was returned or refunded to telebirr (no return entry, retired tables empty, `refunded_santim` 0) |
| `topup_waiting_with_room` | error | B09g: a waiting payment that fits was credited within 5 minutes of the wallet's last move |
| `topup_credited_after_refund` | error | B09g: no top-up was credited after telebirr told us it refunded it |
| `genesis_mismatch` | error | B11: a drop's `genesis_hash` is `h0` of its frozen terms (start, ladder, phases), as the public verifier recomputes it |
| `daily_root_mismatch` | error | B11: a published day's root recomputes from its listed final hashes, `drop_count` matches, each listed hash is still its drop's head, and the drops that ended that day are exactly the ones listed |
| `daily_root_overdue` | error | B11 review: once publishing has started, every Addis day from the first published one that has been due for an hour (00:05 + 1 h) is published |
| `cancel_unaudited` | error | B11 review: a CANCELLED drop that had started has its `drop.cancelled` audit row (the daily root dates it by that row) |
| `spend_counter_mismatch` | error | B12c (B12 money review F6): each user's `spend_counters` row = the spends nothing gave back, on the Addis day (`D:`) and month (`M:`) they were charged to: a `BID_DEBIT` at its bid's `accepted_at`, an `ENTRY_FEE_DEBIT` at its registration's `registered_at` (the `now` `wallet.spend` charged with). Only `ENTRY_FEE_REFUND` and `DROP_CANCEL_REFUND` give a spend back (`wallet.SPEND_REFUNDS`, what `refund_spend` gives limit room back for; tested): a `DISPUTE_REFUND` leaves its spend counted (plan D1; none is booked yet, and the task that books one changes both). Ids are `user:period`; a row at 0 with nothing charged is clean |
| `ledger_time_backwards` | warning | B11 review: along a user's ledger (`wallet_version` order) `created_at` never goes back (the compliance pack buckets by it); a DB clock step back can cause it |
| `balance_above_cap` | warning | balance > ETB 1,000 (refunds may do this, plan K1) |

B09: the role reads `payment_events`, `topup_orders`, `return_refunds` and `settlement_items` by column (no
bodies, references or stored responses), so never `SELECT *` from them, and no check may need a hidden column.
Since 0027 (B34b) it reads nothing of `idempotency_keys` (a vote's key row, timed against the live totals, would
name the voter), as of `idempotency_claims` and `poll_votes`.

B12d (B12c concurrency NIT 1): `check_all` reads the bids, then the drops' clock audit rows (`drop.started`, `drop.paused`, `drop.resumed`) once for both deadline checks, then the drops; `deadline_not_last_bid` needs `snapshot()` (every caller uses one), `bid_hash_chain` would hold without it (a resume committed after the bids were read is after every one of them).

Violations hold internal ids and counts only, never PII. Imports: `app.core`, `audit.interface`, `public_log.interface` (B11: `day_drops`).
