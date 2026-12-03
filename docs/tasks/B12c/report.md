# B12c report — part A: two invariants, a rename and the old gate's refund window (the rest split into B12d–B12h)

Branch `task/B12c`, cut from main `a1fb76b` (contract 0.13.36, migration head 0024), in worktree
`priceless-lamport-5d86e4`, started by /pm (`/task B12c auto`; the owner: "Start B12c"). **No contract change**,
**no migration** (0025 stays free for B12e), no golden file, `ErrorCode`, flag or WS event. Detection only: no app
path writes anything new. Not pushed, not merged; the shared dev database untouched (Testcontainers only).

## 1. What changed

- **`spend_counter_mismatch`** (new, error; B12 money review F6): each user's `spend_counters` row equals the
  spends nothing gave back, on the Addis day (`D:`) and month (`M:`) they were charged to — a `BID_DEBIT` at its
  bid's `accepted_at`, an `ENTRY_FEE_DEBIT` at its registration's `registered_at` (both the `now` `wallet.spend`
  charged with). Only `ENTRY_FEE_REFUND` and `DROP_CANCEL_REFUND` release a spend (**D1**: what `refund_spend`
  gives limit room back for; a `DISPUTE_REFUND` leaves its spend counted). One id per `user:period`.
  `app/modules/invariants/service.py` (`SQL_CHECKS`).
- **`deadline_not_last_bid`** (new, error; B12 concurrency review L6): a drop with bids has `deadline_at` = the
  deadline in force after bid `last_seq` — the last resume placed after that bid (B21i's placement), else that
  bid's `deadline_after` (**D2**, the spec's wording amended: §5). `_deadline_now` (pure: `_deadline_in_force` for
  bid `last_seq + 1` at the end of time) and `_deadlines(conn)`, separate from `_bid_chain` so B12d can rewrite it.
  Drops without bids are skipped; a missing last bid is flagged.
- **`moved_drop_gated` → `moved_drop_postponed`** (§4 B12c row, B25a ledger-money NIT 4): the name says what it
  checks since B25a; the README records the old name (ADR-020 keeps it, a record of its time).
- **`refund_without_cancel` tightened** (§4 B12c row, B25d ledger-money NIT 6): a POSTPONED drop's
  `ENTRY_FEE_REFUND` counts only if booked in the old gate's own transaction — `created_at` in
  `[funding_checked_at, funding_checked_at + 1 min)` (**D4**). The gate ran only while `funding_checked_at` was
  NULL, set it to its `now` and then booked its refunds (`git show bb95458^`, `legacy_gate_postpone`).
- **S4** (`tests/load/test_load.py`) counts the counters with the invariant's own SQL (**D5**); not run (B12f).
- **`tools/seed.py`**: a seeded registration is recorded at its charge's `now` (as a join records it), not the
  column's later default — `make seed` / `make seed-drop` data can't straddle an Addis midnight.
- **README** (`app/modules/invariants/README.md`): the three rows and the tightening.
- **Specs** `docs/tasks/B12d…B12h/spec.md`: the rest of B12c, split at the plan (plan §0).

## 2. Criteria ↔ evidence

RUNS_PLACEHOLDER

## 3. Runs (the owner's rule for this run: no `make gate` / `make perf` / `make verify`)

RUNS3_PLACEHOLDER

## 4. Reviews (the lead's panel: ledger-money; concurrency-clock light)

REVIEWS_PLACEHOLDER

## 5. Deviations from the plan, and decisions

- **D1 (dispute refund's limit room, criterion 6's piece):** decided in writing here: a `DISPUTE_REFUND` leaves
  its spend counted, as `refund_spend` does today; the SQL's list is pinned to `wallet.SPEND_REFUNDS` by
  `test_the_refunds_that_free_a_spend_are_refund_spends`, so the task that books disputes (§4 No task yet's two
  `DISPUTE_REFUND` rows) changes code and invariant together. Whether a dispute should give limit room back is a
  safer-play rule for that task (FYI for the owner).
- **The spec's deadline rule (plan §7 conflict 1)** would flag every drop resumed after its last bid
  (`_MARK_RESUMED` writes the resume's deadline): D2's wording is used, the README says so.
- **ADR-020:142** still says `moved_drop_gated` (plan §7 conflict 3): left as written; the README records the old
  name.
- **Not taken:** §3's B18a row (ledger-money MINORs 3/4, "with B12c if yes") needs the owner's yes; left (§6).
- DEVIATIONS_PLACEHOLDER

## 6. Follow-ups

FOLLOWUPS_PLACEHOLDER

## 7. Board changes for the merge (for /pm's board commit)

CLOSE_PLACEHOLDER
