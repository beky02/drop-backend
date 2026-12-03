# B25a report — no funding gate (part 1): the engine's T−30 gate and its refunds removed

Branch `task/B25a`, cut from main `8e62fa2` and rebased onto main `55d7749` (B29 merged: contract 0.13.33) before
the contract edit, in worktree `b25a-fe5fae`, started by /pm in chain mode. Contract **0.13.34** (patch, not
breaking); **no migration** (head stays 0023); no golden file, `ErrorCode` or flag. Plan auto-approved under **the
owner's standing approval (27 Nov 2026)**; the money rule is the owner's own **O6** (approved 1 Dec 2026, B25 plan
§3.1). Not pushed, not merged.

**Said at the gate (a money-path change):** the funding gate's `ENTRY_FEE_REFUND`s go. A drop with fewer than
`min_registrations` ACTIVE registrations now starts at its time and keeps its entry fees; one with no bids ends
NO_WINNER and refunds nothing. Only a cancel refunds (entry fees and BALANCE bid fees, unchanged).

## 1. What changed

- **The gate goes** (`app/core/lifecycle.py`, `app/modules/lifecycle`): `FUNDING_GATE_LEAD_MS`, `gate_due`,
  `gate_outcome`, `GateOutcome`, `_gate`, `check_funding`, `_gate_at` and the `"gate"` action (`Action`,
  `_ACTIONS`) removed. `start_drop` starts a SCHEDULED drop at or past its start whatever its registrations (it
  touches no registration, wallet or ledger row). `due_work` lists starts, closes and `phase.soon` only; its query
  horizon loses the +30 min (`drops.due_work` no longer reads `funding_checked_at`). The engine itself is
  unchanged but for its docstring.
- **Only a cancel refunds:** `_refund_drop` loses its `with_bids` switch (the cancel always refunded the bid fees
  too); nothing else books an `ENTRY_FEE_REFUND`.
- **POSTPONED is no longer produced.** It stays a status and SCHEDULED → POSTPONED a transition in
  `core.lifecycle` (the mirror of 0005's `guard_drop_status`, plan D3); every reader keeps the old rows.
- **`drops`:** `mark_gate_checked`, `mark_postponed` (repo, service, interface) removed; the lifecycle lock no
  longer reads `funding_checked_at`; the postpone's `_MOVE_START` no longer writes it (B25's bridge), and its audit
  row loses `fundingGateSettled`.
- **The schedule's lead** (plan D2): `core.schedule.MIN_START_LEAD_MS = 15 min` for admin create's `startAt`,
  publish's own 409 and its re-check, and a postpone's new start (request and approval);
  `REGISTRATION_AFTER_FUNDING_GATE` removed (registration only before the start). Messages say 15 minutes.
- **Invariants:** `moved_drop_gated` keeps its status half (a moved drop is never POSTPONED) and drops its
  `funding_checked_at IS NULL` half (plan D4); `postpone_refund_missing` and `refund_without_cancel` keep their
  POSTPONED clauses for old rows (comments say so).
- **Worker:** the `drop.postponed` handler and the gate's SMS lines are kept for events and rows written before the
  deploy (plan D5); docstrings and READMEs say "old events only".
- **Tools:** `tools/staging_drops.py` `MIN_START_IN` 35 → 20 (default `--start-in` 20; `--min-registrations`
  "stored only"); `tools/seed_drop.py`'s docstring.
- **Contract 0.13.34:** the five B25a marks removed (`GET /drops`, publish's T−30 rule, `DropStatus`,
  `AdminDropCreate`'s T−30 registration rule, WS `postponed`); WS `postponed` requires `startAt` and
  `postponedFromStartAt`; POSTPONED described as "not produced since 0.13.34, old drops only" in `DropStatus`,
  `DropResult.status`, `GET /drops`, `/me/drops`, `/drops/{id}/result`, `MyDropRow`; publish, admin create and the
  postpone say 15 minutes; `minRegistrations` "decides nothing". CHANGELOG with the money note, the frontend notes,
  the deploy note and the sync.
- **Docs:** TDD v1.4 (header note, §0 row 1, §3.2's diagram and note, §5.3's gate bullet), PRD status note (3 Dec
  2026), ADR-003's amendment (only a cancel refunds), ADR-020's "As built (B25a part 1)" and status line; the
  lifecycle, drops, invariants and notifications READMEs; runbooks `render-staging.md` (the 20/15 minutes, no
  gate, the B25a deploy note), `cancel-a-drop.md`, `engine-failover.md`.
- **Tests:** see §2. The old gate's POSTPONED rows come from `tests/_drops.py::legacy_gate_postpone` (a frozen copy
  of the removed `_gate`'s writes, plan D7; `events=False` for sockets that validate every frame);
  `tests/_public_log.py::postponed_drop` uses it.

## 2. Criteria ↔ evidence

RESULTS_PLACEHOLDER

## 3. Runs

RUNS_PLACEHOLDER

## 4. Reviews

REVIEWS_PLACEHOLDER

## 5. Deviations from the plan

DEVIATIONS_PLACEHOLDER

## 6. Follow-ups

FOLLOWUPS_PLACEHOLDER

## 7. Board changes for the merge

BOARD_PLACEHOLDER
