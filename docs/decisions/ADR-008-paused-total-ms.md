# Pause time is stored in milliseconds

**Status:** accepted · 20 Nov 2026 · settles conflict C2 in `docs/tasks/B02/plan.md`

## Decision
`drops.paused_total_ms bigint NOT NULL DEFAULT 0 CHECK (paused_total_ms >= 0)` replaces TDD §4's
`paused_total_s int`. Resume adds `now − paused_at` in ms. Wherever TDD §5.1/§5.3 say `paused_total_s`,
read `paused_total_ms`.

## Why
- `app/core/clock.py`, `contracts/golden/clock_cases.csv` and the WS `snapshot`/`resumed.pausedTotalMs`
  all use ms.
- Whole seconds would shift phase boundaries and the hard stop by up to 1 s per pause, and couldn't fill
  `pausedTotalMs` exactly. (The hard stop is gone since B26a, ADR-020; the phase boundaries keep the reason.)

## Consequences
- B03 creates the column as above. B07's pause/resume writes it; B08 sends it as-is.
- No contract change: the contract already says ms.
