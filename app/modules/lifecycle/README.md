# modules/lifecycle

The drop lifecycle of TDD §3.2 / §5.3: start, close, `phase.soon`, the approved pause / resume / cancel, and
B25's approved postpone. **Task:** B07, B25 (postpone), B25a (no funding gate) · **Status:** done. No tables of its own: it orchestrates the owners
(drops, registrations, bids, wallet, awards, audit) through their interfaces. Import
`app.modules.lifecycle.interface` only. Used by the engine process (`app/entrypoints/engine.py`, ADR-012) and the
admin commands (`modules/admin`, ADR-013).

**No funding gate** (B25a; O6, the owner, 1 Dec 2026; ADR-020 §4): the engine's T−30 gate (`check_funding`, the
"gate" action) and its entry-fee refunds are gone. A drop starts at its time whatever its registrations, and only a
cancel refunds (`_refund_drop`, entry and BALANCE bid fees). Nothing produces POSTPONED: the drops the old gate
stopped keep it (final, every entry refunded), and every reader keeps them. **B25d (0024):** the database holds
both: it refuses an `ENTRY_FEE_REFUND` or a `DROP_CANCEL_REFUND` unless the drop is CANCELLED (the cancel marks it
before `_refund_drop`, in the same transaction), and SCHEDULED → POSTPONED is no transition. (`DISPUTE_REFUND`, B11,
is outside it: no code books one yet.)

Every transition is one transaction: `drops … FOR UPDATE` → the DB clock **after** the lock → re-check with
`core.lifecycle` → writes in the lock order drop → registration → wallet → spend_counters (users in id order) →
outbox → audit (last). No network calls. Two engines at once are safe: whoever gets the row
first decides; the other finds nothing to do.

| Function | When | What |
|---|---|---|
| `start_drop` | SCHEDULED, `now ≥ start_at` | Whatever its registrations (B25a: no funding gate). LIVE, `started_at = now`, `deadline_at = core.clock.start_deadline`, `genesis_hash` = `h0` (kept if a bid filled it), `phase_soon_index = 0`; `drop.started` on `drops` (B31a) then `started`; audit with `lateByMs`. |
| `close_in` / `close_due` | LIVE, `now ≥ deadline_at` | TDD §5.3: `closed_at = deadline_at`; no bids → NO_WINNER (final hash = genesis); else the `seq = last_seq` bid wins: `awards` row (`claim_deadline` + 14 d), AWARDED (final hash = `last_bid_hash`). CLOSED is never stored (plan D7). `drop.closed` then `closed {closedAt, winnerHandle, totalBids, finalHash}` (B31a: the `drops` row first, so the API's shared copies end before the socket hears it); audit with `driftMs`. Not due → returns the deadline it saw (the timer re-arms). |
| `announce_phase` | LIVE | `core.lifecycle.phase_soon`: the next boundary (past 3 h too: no safety stop since B26a), ≤ 60 s away, not announced (`phase_soon_index`) → `phase.soon {nextPhaseIndex, at, newResetS}`. No audit. |
| `due_work` | the engine's tick | Unlocked: what is due before `now + horizon` (starts, closes, announcements) with DB due times. |
| `run_action` | the engine | One action in its own transaction, 5 s `lock_timeout`; a 55P03 → `BUSY` (retried next tick). |
| `lock`, `command_problem`, `apply_command`, `write_command_audit` | admin (approved) | Pause: LIVE before the deadline → PAUSED at the drop's time (B21b, B21f: `core.clock.bid_now(clock, the drop's time floor)`, the floor read with the drop lock: never before the last bid, pause or resume after a clock step back), `drop.paused` on `drops` (B31a) then `paused {reason, pausedAt, remainingMs}` (the time left then); the floor moves to the pause; audit `{pausedAt, leftMs, lastSeq}`. Resume: PAUSED → LIVE, never before the pause (B21b: a clock behind `paused_at` after a step back → 503 `INTERNAL` with `Retry-After`, nothing changed, `lifecycle.clock_behind` logged; the pause logs it too) with `core.clock.resume_deadline` (the pause excluded; uncapped since B26a, ADR-020), `phase_soon_index` = the current phase, `drop.resumed` on `drops` (B31a) then `resumed {deadlineAt, pausedTotalMs}`; the floor moves to the resume (B21f: a step back after it stamps no bid or pause before it); audit `{deadlineAt, pausedMs, pausedTotalMs, resumedAt, lastSeq}` (`lastSeq` for B21i). Cancel: SCHEDULED, PAUSED, or LIVE before the deadline → CANCELLED (`cancel_reason`), every entry fee and BALANCE bid fee refunded (`ENTRY_FEE_REFUND`, `DROP_CANCEL_REFUND` naming their debits), no token back for a FREE_TOKEN bid of data from before B18a (it moved no money; paid bids only, O36), registrations REFUNDED (`bids_used` / `spent_santim` kept), `drop.cancelled` then `cancelled {reason}`; decided at the drop's time (B21f: `bid_now` on the floor, the raw clock before the start; `lifecycle.clock_behind` when behind), written as the audit's `cancelledAt` (`endedAt` keeps the audit row's own time). Past the deadline → 409 `INVALID_STATE` (the closer awards it: plan D10). The audit row (both admins, the approval) is written by the caller, last. |

| `postpone_problem`, `postpone` | admin (approved, B25) | ADR-020 §5, ADR-013's amendment: a SCHEDULED drop whose start hasn't come (409 else, on the **raw** DB clock: a SCHEDULED drop has no time floor, and `bid_now` would hide a start that has passed) moves to a later start (422 else: `drops.check_postpone_start`), stays SCHEDULED, keeps its first start (`postponed_from_start_at`) and has `postponed {startAt, postponedFromStartAt}` on the drop's topic. **No money moves** (no ledger row, no registration or wallet). On the `drops` topic it is `drop.rescheduled` (B31a: the API's shared copies end; the worker passes it), **never `drop.postponed`** (the worker reads that as the old funding gate's refund notice, for events written before B25a): the caller writes the registrants' notices in the same transaction (`notifications.postpone_notices`). Audit action `drop.rescheduled` (the old gate's was `drop.postponed`), written by the caller, last. (B25 also settled the funding gate here, `funding_checked_at` and the audit's `fundingGateSettled`; B25a removed both with the gate.) The engine needs nothing: a timer for the old start finds it not due under the row lock and re-arms at the new one; the genesis is computed at the start from the stored start. |

Events never hold PII; handles only in `closed.winnerHandle` (the hashed snapshot). No per-user `you` on cancel or
postpone: clients refetch `/drops/{id}/me` on `cancelled` / `postponed`.

**B22b (a reader of the refund):** My drops (`users/my_drops.py`) reports `entry_fee_santim + spent_santim` of a
REFUNDED registration as what came back to it. That holds because `_refund_drop` is the only path to REFUNDED and,
in one transaction, refunds the entry and every BALANCE bid fee of that registration before marking it. A new or
partial refund path (a batched cancel, a dispute refund before a cancel) must keep each registration's refunds and
its REFUNDED mark together and complete, or move My drops to the ledger (`wallet.interface.drop_refunds`, as
`DropResult.refundedSantim` reads it) — B22b ledger-money MINOR 3.
