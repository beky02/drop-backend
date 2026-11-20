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

## Acceptance criteria
1. Close latency (deadline → `closed` in outbox) p95 < 1 s over 100 test drops.
2. Kill the engine mid-drop; restart → overdue drop closed by sweeper with `closed_at = deadline_at`.
3. Two engines running → still exactly one award per drop.
4. Cancel a live drop with 50 bidders → refunds sum equals fees collected; invariants hold.
5. Pause 5 min then resume → phases computed with paused time excluded (`clock_cases.csv: paused_shifts_phase`).
