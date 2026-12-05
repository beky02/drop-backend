# B12e — The money triggers (its migration: the next free revision when it starts)

**Status:** split from B12c at its plan gate (3 Dec 2026, the project-lead's split, the owner's standing approval
of 27 Nov 2026; B12c's plan §0). Not started.
**Depends on:** none in code. Needs the owner's go for `make perf AB=main` with **every** perf test (a migration
on a table the bid transaction uses, B13d) while the no-gate rule of 27 Nov 2026 stands.
**Read first:** CLAUDE.md, docs/tdd.md §5.2–§5.5, ADR-002, ADR-009, ADR-015, the B06 and B07 reports,
`migrations/versions/0005_engine_approvals.py` and `0024_refund_needs_cancel.py` (the trigger style),
`app/modules/invariants/README.md` (`bid_debit_link`, `bid_fee_wrong`, `free_token_link`)

## Goal
Make the money rules the nightly invariants detect on `bids` hold in the database itself, where the hot path can
pay for it, measured.

## Scope
- **A `BEFORE INSERT` trigger on `bids`** checking the debit link (B06 money review L4): BALANCE → a `BID_DEBIT`
  of the same user with `ref_id = NEW.id` and amount `-fee`; the fee = `ladder[bid_number]`. FREE_TOKEN: since O36
  (ADR-009, B18a) no token bid is ever written, so the trigger may simply refuse one (check what 0013 already
  refuses first). On the hot path: `make perf AB=main` decides whether the budget allows it (the invariants
  `bid_debit_link`, `bid_fee_wrong`, `free_token_link` detect it nightly either way).
- **Optional: `deadline_at` never decreases** as a 0005-style trigger (B07 review; the code and `core.clock` keep
  it so today; test helpers that backdate times would need the migrator role, as B25d's `as_migrator_without`).
- **The `/winners` index** (B23a security-privacy MINOR 2's rest): `drops (closed_at DESC, id DESC) WHERE status
  IN ('AWARDED','FULFILLED','FORFEITED')`, and a trigram index on `products.name` if search grows; a B12 load
  scenario for the Winners tab rush. `drops` is a bid-transaction table, so B13d's every-perf-test run is paid once
  here with the trigger.
- **Optional:** a concurrency test that applies its upgrade while a bid loop runs, and checks that the worst bid
  wait stays under `lock_timeout` (2 s) plus a margin (B25d concurrency-clock's optional test, for 0024 under a
  join loop, done for its migration).
- **Only on the owner's yes** (BACKLOG §3, B18a ledger-money MINOR 3): revoke `drop_app`'s INSERT/UPDATE on
  `free_tokens` in the same migration (token test helpers then write as the migrator).

## Acceptance criteria
1. Each trigger refuses its forged row (tests as the app role, SQLSTATE and message) and lets every real path
   through (the existing suites green); the bids trigger's cost is in a `make perf AB=main` table (every perf test,
   B13d), within the bid budget or decided by the owner.
2. The migration follows 0024's deploy rules (between drops, `lock_timeout`, the pre-deploy check if it can
   refuse old rows) with its upgrade/downgrade tests; `render-staging.md` carries its deploy note.
3. `/winners` reads by the index (`EXPLAIN` in a test or the report), if taken.

**Size:** M (~2 h), M+ with the index. **Panel:** ledger-money, concurrency-clock; security-privacy if the revoke
is in. **Owner decisions:** whether the trigger's cost fits the bid budget (the numbers decide); the optional
deadline trigger; B18a's revoke. Before the pilot (assumed).
