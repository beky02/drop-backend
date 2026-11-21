# B07 — Drop engine

**Depends on:** B06  
**Read first:** CLAUDE.md, docs/tdd.md (sections named below), contracts/

## Goal
Drops start, close and recover on time without humans; pauses and cancellations are safe and fully refunded.

## Scope (TDD §5.3)
- `entrypoints/engine.py`: leader election with `pg_try_advisory_lock`; standby loops until it gets the lock.
- Funding gate at T−30 min: below `min_registrations` → `POSTPONED`, refund every entry fee (`ENTRY_FEE_REFUND`), registrations `REFUNDED`, notify.
- Start at `start_at`: `FOR UPDATE`, `LIVE`, `started_at`, `deadline_at = started_at + phases[0].reset_s`, outbox `started`.
- Closer: in-memory timers per LIVE drop (refresh from outbox/DB), close tx per TDD; awards row; `closed` event with `finalHash`.
- Sweeper every 1 s; on boot sweep first.
- `phase.soon` events 60 s before each phase boundary.
- Admin pause/resume/cancel with second approver (`NEEDS_APPROVAL` → approval record → apply). Cancel refunds every entry fee and bid fee (`DROP_CANCEL_REFUND`), restores tokens.
- `modules/outbox` relay loop (FOR UPDATE SKIP LOCKED → Redis publish → published_at).
- `ADMIN_ADJUSTMENT` guard (B04 decision 1, ADR-009 amendment): the migration that adds approval records also adds a `BEFORE INSERT` trigger on `ledger_entries`. An `ADMIN_ADJUSTMENT` needs an approved record from two different admins naming the same user and amount; each approval backs at most one entry.
- Audit stays synchronous (B04 decision 3): no outbox-based audit writer here.

- From B05 (decided 21 Nov 2026, B05 plan D14 and D10):
  - **Rescheduling a POSTPONED drop creates a new drop** (new id, its own registrations and genesis hash).
    The postponed drop stays POSTPONED, so joins answer `JOIN_CLOSED`. The `registrations` PK
    `(drop_id, user_id)` and the entry-fee ledger key `entry:<drop_id>` allow one round per drop, and a
    REFUNDED registration is final (migration 0003 guard). Don't move a drop back to SCHEDULED.
  - Lifecycle commands on a drop in the wrong state answer 409 `INVALID_STATE` (contract 0.3.0), like publish.
    `/admin/drops/{dropId}/{pause|resume|cancel}` answer 422 until this task implements them.
  - The start takes `FOR UPDATE` on the drop. Joins take `FOR SHARE` only while the window is open: late joins
    are turned away by an unlocked pre-check, so they never queue on the row at `start_at`.
  - A publish less than 30 min before `start_at` meets the funding gate at once. Decide whether the gate
    applies then, or whether publish should require a lead time.
  - Lock waits (B05 concurrency review L3). While registration is open, a stream of joins holding `FOR SHARE`
    can keep a waiting `FOR UPDATE` (cancel, postpone) waiting. A join can also hold its share lock for up to
    `lock_timeout` (2 s) while it waits on the user's wallet. Give start, cancel and postpone a longer
    `lock_timeout` than the join's, and retry on SQLSTATE 55P03.
  - DB guards from migration 0003 that bind this task:
    - A paid registration may become `REFUNDED` only after its `ENTRY_FEE_REFUND` is booked: refund first, then
      mark the row. `REFUNDED` is final.
    - `bids_used` and `spent_santim` never go down. A cancel refunds bid fees through the ledger and leaves those
      counters as they are.
    - A published drop's product, entry fee, ladder, phases and safety stop are frozen, and it never goes back
      to DRAFT. Status, times and deadlines stay writable.

- From B06 (21 Nov 2026):
  - **Set `drops.genesis_hash` at the start** (`core.hashchain.h0` of the drop id, `start_at`, ladder and
    phases). Until a start does, the first bid computes the same value and stores it (B06 plan D6).
  - **The closer replaces `tests/_closer.py`** (the stub B06's race test uses). Rerun
    `tests/concurrency/test_bid_vs_closer.py` against the engine's closer; keep `closed_at = deadline_at` and
    the re-check of `clock_timestamp() >= deadline_at` under `FOR UPDATE`.
  - **The relay** publishes topic `user.<id>` to channel `user:<id>` (private `you` events), next to
    `drop.<id>` → `drop:<id>` and `drops`.
  - The bid path caches drops it has seen in a final status (CLOSED, AWARDED, NO_WINNER, FULFILLED, FORFEITED,
    CANCELLED) and answers `NOT_LIVE` for them without the lock. **No transition may leave a final status
    for LIVE** (pause/resume only between LIVE and PAUSED; a reschedule is a new drop).
  - A cancel refunds every `BID_DEBIT` (`DROP_CANCEL_REFUND`, `reverses=`). Token bids have no debit; restore
    their token (`free_tokens.used_bid_id` names the bid).
  - `registrations.spent_santim` counts BALANCE bid fees only; `bids_used` and `spent_santim` never go down.

## Acceptance criteria
1. Close latency (deadline → `closed` in outbox) p95 < 1 s over 100 test drops.
2. Kill the engine mid-drop; restart → overdue drop closed by sweeper with `closed_at = deadline_at`.
3. Two engines running → still exactly one award per drop.
4. Cancel a live drop with 50 bidders → refunds sum equals fees collected; invariants hold.
5. Pause 5 min then resume → phases computed with paused time excluded (`clock_cases.csv: paused_shifts_phase`).
6. As the app role, an `ADMIN_ADJUSTMENT` with no approval, one approver, the same admin twice, or a different user or amount is refused, and so is a second entry for the same approval. An approved one goes through.
