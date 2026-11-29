# B20c — Safer play off, and the production guard

**Status:** split from B20 at its plan gate (28 Nov 2026, the owner's standing approval); after B20a (either order
with B20b). **Part 1 built on `task/B20c` (29 Nov 2026): safer play off (scope 1 and 3; `plan.md`, `report.md`).
The guard (scope 2) is B20d** (`docs/tasks/B20d/spec.md`), split at this task's plan gate.
Done: part 1 merged into main `36af30a` (29 Nov 2026).
**Depends on:** B20a
**Read first:** `docs/tasks/B20/spec.md`, ADR-021 (all of it, Decision 4 above all), ADR-009, B17 plan D4,
`contracts/openapi.yaml` (every `x-task: B20c` mark and B20c `x-pending`), `app/modules/limits`, `app/modules/flags`,
`app/shared/config.py`, migration 0001's `TEST_CREDIT` guard

## Goal
`SAFER_PLAY_ENABLED` (off in phase 1, O20) does what ADR-021 says, and production can't move paid money while it
is off.

## Scope
- **While off:** join and bid check no daily or monthly limit and no break (never `LIMIT_REACHED_*` or `ON_BREAK`),
  but spend is still counted in `spend_counters`; `PUT /me/limits` and `POST /me/break` answer 409 `FLAG_OFF`;
  `EXCLUDED` still applies. `app/core/limits.py` and its golden cases don't change.
- **The guard, production only** (ADR-021 Decision 4): in production (fail closed: a deployment not known to be
  dev, test or staging), a process whose setting is off takes no entry fee, bid or top-up, whatever the flag rows
  say and whichever changed first. A check at startup alone or at the flag switch alone doesn't hold it; the plan
  picks the mechanism (BACKLOG §4 B20's row). Tests for both orders, in production and in staging.
- The contract's B20c marks (the limits and break routes' 409, the join's and the bid's "no limit checks while
  safer play is off"); TDD §11.2 gains the setting; PRD §7.2 and S7's wording (the owner's).

## Gates
`make gate` and **`make perf AB=main`** (the bid path's limit read changes); ledger-money, security-privacy and
contract-keeper reviews; tests for both settings of the switch and the guard in production and in staging.
