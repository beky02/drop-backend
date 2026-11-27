# B26 — The clock without a hard stop, and "Last call"

**Status:** proposed 25 Nov 2026 by the V2 joint plan (`docs/v2-joint-plan.md`), whose owner decisions (§3) it follows. Approved at its plan gate.
**Split** at its plan gate (27 Nov 2026, the owner's standing approval): **B26a** (`docs/tasks/B26a/spec.md`: the clock,
the 10 s minimum, Last call in the defaults, migration 0016, the golden CSVs) and **B26b** (`docs/tasks/B26b/spec.md`:
admin create and the views, after B19b, with drop-frontend's V14). This spec is their common scope.
**Depends on:** B17, B17a (ADR-020)
**Read first:** CLAUDE.md (rules 2, 8), `docs/v2-joint-plan.md` §3.1 O4, §3.2 O18, §5 (B26), Appendix A3; `app/core/clock.py`,
`app/core/schedule.py`, `app/core/lifecycle.py`, the engine, `tools/gen_golden.py`, ADR-002, ADR-008, ADR-012

## Goal
The owner's O4: no maximum drop length and no safety stop. Drops are forced to end by a last phase, "Last call",
that resets the clock to 0:10. Every drop still ends, because each player has at most 10 bids.

## Scope
- `Phase.kind` WARMUP / HEATING / HOT / FINAL / LAST: in order, each at most once, the last phase FINAL or LAST
  (1–5 phases). **Never hashed:** `hash_0` keeps `[[fromS,resetS],…]`.
- `maxDurationS` removed (null, deprecated): the `min(…, hard_stop)` clamp leaves `core.clock`, the engine and the
  sweeper; ADR-008's paused time without a hard stop.
- The minimum reset 30 s → 10 s (`MIN_RESET_S`, the PRD line).
- Default phases: Warm-up 5:00 from 0, Heating 3:00 from 20 min, Hot 1:00 from 35, Final 0:30 from 45,
  **Last call 0:10 from 60** (O18).
- `tools/gen_golden.py` changed; `clock_cases.csv` and `phase_cases.csv` regenerated, never hand-edited, shipped as
  a 0.13.x patch named in the report. **Tell drop-frontend before the merge**: its V5a syncs this patch in the same
  PR.
- Property tests: every drop ends (bounded by 10 bids per player), and a bid never shortens the clock.

## Gates
`make gate` (B13b; the full `make verify` at the owner's word), **`make perf AB=main`** (engine), concurrency-clock
review, golden.
