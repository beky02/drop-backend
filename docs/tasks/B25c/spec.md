# B25c — Admin create refuses `minRegistrations` (with V14)

**Status:** split from B25 at its plan gate (1 Dec 2026, the project-lead's split, the owner's standing approval).
Proposed. **Timed with drop-frontend's V14 admin console** (on hold), in the same lockstep as B26c (BACKLOG §4
B25's lockstep row: B26c first, then this). B26c's plan may fold it in (the same `admin/schemas.py`, the same
patch); then this spec closes as folded.
Done: folded into B26c, merged into main `26c1eed` (3 Dec 2026; B26c's plan, approved at its gate): admin create
refuses `minRegistrations` (422) and `AdminDropRow.minRegistrations` is gone, in contract 0.13.36. Its BACKLOG row 2
(`postponedFromStartAt` in the finance report) moved to §4 No task yet. No `task/B25c` branch: the board shows it
closed once README's Parked lists it (the owner's line).
**Depends on:** B25a (while the funding gate exists, admin create needs `min_registrations`), B26c (lockstep order).
**Read first:** `docs/tasks/B25/plan.md` (D1), `docs/tasks/B26c/spec.md`, ADR-020 §4, `contracts/openapi.yaml`
(`AdminDropCreate.minRegistrations`, `AdminDropRow.minRegistrations`: their B25c `x-pending`s), `app/modules/admin`
(`AdminDropCreateIn`, `admin_row`), `app/modules/drops` (`create_draft`, `insert_draft`).

## Goal
Admin create follows ADR-020 §4: no `minRegistrations` in the request, none in `AdminDropRow`.

## Scope
- `AdminDropCreate` refuses `minRegistrations` (422, bodies are exact); `AdminDropRow.minRegistrations` no longer
  sent; the column keeps a default for new rows (or a migration drops it: the plan decides, with its readers:
  `reports`, `my_drops`, the seed tools).
- `GET /config` `defaultDrop` and its prose ("until B25c it needs `minRegistrations`") follow.
- Both B25c marks go, in a 0.13.x patch shipped with V14.

## Gates
`make gate`; contract-keeper review.
