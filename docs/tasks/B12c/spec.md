# B12c — Money and capacity hardening after B12

**Depends on:** B12 (written there, plan D1 = A, 25 Nov 2026)
**Read first:** CLAUDE.md, docs/tdd.md §5.2–§5.5, the B06 and B07 reports, ADR-015, `docs/tasks/B12/report.md`
(S4's numbers), `app/modules/invariants/README.md`

## Goal
Make the money rules the nightly invariants check today hold in the database itself, where the hot path can pay
for it, and make a cancel scale to launch size.

## Scope
- **A `BEFORE INSERT` trigger on `bids`** checking the debit/token link (B06 money review L4): BALANCE → a
  `BID_DEBIT` of the same user with `ref_id = NEW.id` and amount `-fee`; FREE_TOKEN → the bidder's token with
  `used_bid_id = NEW.id`; the fee = `ladder[bid_number]`. On the hot path: `make perf AB=main` decides whether
  the budget allows it (the invariants `bid_debit_link`, `bid_fee_wrong`, `free_token_link` detect it nightly).
- **A `BEFORE INSERT` trigger refusing a `DROP_CANCEL_REFUND` / `ENTRY_FEE_REFUND`** outside a cancelled or
  postponed drop (B07; the invariant `refund_without_cancel` detects it). The older wallet tests' synthetic refs
  need replacing first.
- **Optional: `deadline_at` never decreases** as a 0005-style trigger (B07 review; the code and `core.clock` keep
  it so today; test helpers that backdate times would need the migrator role).
- **A batched cancel, if S4 says so** (B07 plan D14): B12's `make load SCENARIO=s4` measured one cancel of a drop
  with 5,000 registrations and about 10,000 bids in one transaction (the time and what other drops' bids saw are
  in the B12 report). If that is too long for launch size: CANCELLED first, then refunds per user batch,
  idempotent per debit, with the invariants unchanged.
- **The ETB 2,000 refund ceiling** (B07, ADR-015): a cancel answers 409 `BALANCE_CAP` and a postpone fails every
  tick when one refund would pass the hard ceiling. Decide: leave it (very rare: new money is capped at ETB 1,000,
  so only refunds of spends can get there), or book the excess somewhere a human settles.
- **The join `FOR SHARE` capacity line** (B09l review I6): many accounts' joins, each with a busy wallet,
  overlapping their `FOR SHARE` on one SCHEDULED drop can starve a postpone or cancel (a new `FOR SHARE` doesn't
  queue behind a waiting `FOR UPDATE`; about 50 such accounts at once). Measure it, and bound it if it's real.

## Acceptance criteria
1. Each trigger refuses its forged row (tests as the app role) and lets every real path through (the existing
   suites green); the bids trigger's cost is in a `make perf AB=main` table.
2. A cancel at the size S4 used either fits a written bound, or is batched with tests for a crash between
   batches (resumed, nothing refunded twice).
3. The ETB 2,000 ceiling decision is written in an ADR, with a test of whatever it decides.
4. The `FOR SHARE` line is measured, and bounded or documented.
