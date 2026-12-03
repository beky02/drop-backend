# B12c — Money and capacity hardening after B12

**Status:** done in part: part A here; the rest split at its plan gate (3 Dec 2026, the project-lead's split, the
owner's standing approval of 27 Nov 2026) into B12d–B12h (plan §0).
Done: merged into main `dc489ad` (3 Dec 2026), part A: invariants `spend_counter_mismatch` (D1: a `DISPUTE_REFUND`
leaves its spend counted, pinned to `wallet.SPEND_REFUNDS`) and `deadline_not_last_bid` (D2's wording);
`moved_drop_gated` renamed `moved_drop_postponed`; `refund_without_cancel` accepts a POSTPONED drop's
`ENTRY_FEE_REFUND` only inside the old gate's own transaction (to its `drop.postponed` audit row + 1 ms). No
contract, migration, golden or perf-path change. Moved: the first bid's deadline and the placement (B12d); the
`bids` trigger and the optional `deadline_at` trigger (B12e); the batched cancel, S4 at size and the ETB 2,000
ceiling (B12f); criterion 6's database-stops-answering items (B12g) and its 503s (B12h).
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
- ~~A `BEFORE INSERT` trigger refusing a `DROP_CANCEL_REFUND` / `ENTRY_FEE_REFUND` outside a cancelled or
  postponed drop~~ — moved to B25d (BACKLOG §4, B25a's close, 3 Dec 2026), narrowed to CANCELLED: since B25a only a
  cancel refunds.
- **Optional: `deadline_at` never decreases** as a 0005-style trigger (B07 review; the code and `core.clock` keep
  it so today; test helpers that backdate times would need the migrator role).
- **A batched cancel, if S4 says so** (B07 plan D14): B12's `make load SCENARIO=s4` measured one cancel of a drop
  with 5,000 registrations and about 10,000 bids in one transaction (the time and what other drops' bids saw are
  in the B12 report). If that is too long for launch size: CANCELLED first, then refunds per user batch,
  idempotent per debit, with the invariants unchanged. Keep each registration's refunds and its REFUNDED mark in one transaction: My drops
  (B22b, `users/my_drops.py`) reports a REFUNDED row's entry + `spent_santim` as its refund; a dispute refund
  booked before a cancel would break it too (and the cancel's `UNIQUE (reverses_entry_id)`) — B22b ledger-money MINOR 3.
- **The ETB 2,000 refund ceiling** (B07, ADR-015): a cancel answers 409 `BALANCE_CAP` when one refund would pass
  the hard ceiling (the postpone half is moot since B25a: no postpone refunds). Decide: leave it (very rare: new money is capped at ETB 1,000,
  so only refunds of spends can get there), or book the excess somewhere a human settles.
- **The join `FOR SHARE` capacity line** (B09l review I6): many accounts' joins, each with a busy wallet,
  overlapping their `FOR SHARE` on one SCHEDULED drop can starve a postpone or cancel (a new `FOR SHARE` doesn't
  queue behind a waiting `FOR UPDATE`; about 50 such accounts at once). Measure it, and bound it if it's real.

From the B12 reviews (`docs/tasks/B12/report.md`, review tables), left for this task:
- **Two invariants:** `spend_counter_mismatch` (each user's `spend_counters` equal the spends that weren't
  refunded, on the Addis day and month they were charged to; S4 checks this query once, money review F6) and a
  drop's `deadline_at` equal to the `deadline_after` of its bid with `seq = last_seq` (an early close at a stale
  deadline passes `close_time_wrong` today, which is true by construction; concurrency review L6). The second
  skips drops without bids (`last_seq = 0`): the chaos harness makes LIVE drops whose deadline doesn't follow
  from their start. The first must decide how a `DISPUTE_REFUND` counts: `refund_spend` gives room back only
  for `ENTRY_FEE_REFUND` and `DROP_CANCEL_REFUND`, while S4's query lets any reversal give it back (latent: no
  code books a dispute refund yet).
- **A database that stops answering** (concurrency review M2): the API bounds the connect (2 s) but not a
  statement, so packets dropped without a reset hang a request until TCP gives up, past the ingress's 30 s (a
  504 with no problem body). Decide `command_timeout` (about 10 s, under the ingress's 30 s; a COMMIT that hits
  it is already "outcome unknown"), and add a black-hole mode to the chaos `Switch` (accept, then forward
  nothing) with a C3 variant on it. asyncpg's `command_timeout` raises a bare `TimeoutError` (from a statement
  and from the pre-ping), and nothing maps that any more: mark it where it's raised, or it is a 500.
- **A COMMIT that never left** (concurrency review L3): asyncpg's `InterfaceError('connection is closed')` before
  COMMIT is sent is "outcome unknown" (500) today, though it certainly didn't commit; it could be a 503. And test
  an in-flight COMMIT for real (a deferred trigger that sleeps, its backend terminated meanwhile): today only the
  never-sent case is tested.
- **`tx()` lost SQLAlchemy's guard** (concurrency review): `await conn.begin()` isn't entered as a context, so a
  body that called `conn.commit()` would go on in a new transaction without `lock_timeout`. No body does; a
  guard (or a meta test) would keep it so.
- **A read-only transaction's 25006** (contract review I4): a write inside `snapshot()` fails with the standby's
  SQLSTATE, so it answers 503 and clients retry a programming error forever. Re-raise it as a plain error there.
- **A 503 on every operation's contract entry** (contract review L8): the convention covers it, but 24 of 38
  operations don't declare a 503, so the frontend's generated types lack it. Additive: a patch.
- **One saturated drop drains a process's pool** (concurrency review, Q3): each of its bids holds a public-pool
  connection for its 2 s lock wait, so all of that process's traffic answers 503 after 2 s. Measure it in S1 and
  S4 at launch size; bound the bids that may wait on one drop if it's real.
- **The worker's payment jobs and a stalled synchronous standby** (money review F10): their 5 s
  `statement_timeout` can end the wait for the replica during COMMIT, so a credit can exist on the primary
  alone and a failover drops it (the reconciler applies it again). Turn the timeout off for the COMMIT, or
  accept it and say so in the runbook (it does today).

## Acceptance criteria
1. Each trigger refuses its forged row (tests as the app role) and lets every real path through (the existing
   suites green); the bids trigger's cost is in a `make perf AB=main` table.
2. A cancel at the size S4 used either fits a written bound, or is batched with tests for a crash between
   batches (resumed, nothing refunded twice).
3. The ETB 2,000 ceiling decision is written in an ADR, with a test of whatever it decides.
4. The `FOR SHARE` line is measured, and bounded or documented.
5. The two invariants (`spend_counter_mismatch`, the deadline at the last bid) exist, each with a test of the
   forged state it catches, and `make invariants` is green on the seed and after `make load SCENARIO=s4`.
6. Each item "from the B12 reviews" above is fixed with its test, or decided in writing in this task's report
   (the worker's statement timeout during COMMIT, the dispute refund's limit room, the statement timeout).
