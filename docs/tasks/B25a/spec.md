# B25a — No funding gate: the engine's T−30 gate and its refunds removed

**Status:** split from B25 at its plan gate (1 Dec 2026, the project-lead's split, the owner's standing approval):
B25's part 2. Plan approved under the owner's standing approval (3 Dec 2026).
Done: merged into main `444bb93` (3 Dec 2026): the engine's T−30 funding gate and its refunds removed (a drop starts
at its time whatever its registrations; only a cancel refunds, the owner's O6), POSTPONED no longer produced, a
15-minute lead for create, publish and the postpone; contract 0.13.34, no migration. make gate and make perf
AB=main owed (BACKLOG §3); part 2 proposed as B25d (0024, the refund trigger).
**Depends on:** B25 (merged: the two-admin postpone, contract 0.13.32, migration 0023; a drop an admin postponed
already skips the gate).
**Read first:** `docs/tasks/B25/spec.md`, `docs/tasks/B25/plan.md` (§3.1 the owner's answers, §4 doc conflicts) and
`report.md`; ADR-020 §4 and its "As built (B25 part 1)"; ADR-003 (amended here); `app/core/lifecycle.py`
(`FUNDING_GATE_LEAD_MS`, `gate_due`, `gate_outcome`), `app/modules/lifecycle` (`_gate`, `check_funding`,
`start_drop`, `due_work`, `_ACTIONS`), `app/entrypoints/engine.py`, `app/modules/notifications/service.py`
(`drop.postponed` → the refund notice), every `x-pending` naming B25a in `contracts/`.

## Goal
The owner's O6 for every drop: no automatic funding gate and no refunds of entry fees on a postpone. Only a
cancel refunds.

## Scope
- The engine's T−30 funding gate and its entry refunds removed (`check_funding`, the "gate" action, the gate run
  first by `start_drop`, `core.lifecycle.gate_due` / `gate_outcome`); `min_registrations` unused. **A money-path
  change:** say so at the gate (the gate's `ENTRY_FEE_REFUND`s go); the cancel's refunds stay.
- POSTPONED no longer produced (`DropStatus`, `GET /drops`, `DropResult.status`); the worker's `drop.postponed`
  refund notice only for old events; WS `postponed` always carries `startAt` and `postponedFromStartAt` (the
  marks re-tagged to B25a in 0.13.32 go).
- Publish's and admin create's T−30 rules: publish no longer needs the start 30 minutes away for a gate, and
  `registrationOpensAt` loses its T−30 rule; **plan question:** whether a minimum lead stays (and how long) for
  publish and for the postpone's new start (`guardrail.start_too_soon`).
- TDD v1.4 rows (§0, §3.2, §5.3), PRD §9's status note, ADR-003's amendment (a NO_WINNER or postponed drop refunds
  nothing; only a cancel does).
- BACKLOG rows: B12c's ENTRY_FEE_REFUND trigger (a cancelled drop only), the No task yet
  `test_gateway_live.py::test_snapshot_by_status[POSTPONED]` race with the gate.

## Gates
`make gate` (the engine and `app/modules/lifecycle` are perf paths: `make perf AB=main` required; at the owner's
word perf may be owed); concurrency-clock and ledger-money reviews.
