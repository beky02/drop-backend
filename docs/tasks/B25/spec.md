# B25 — Admin postpone, no funding gate

**Status:** proposed 25 Nov 2026 by the V2 joint plan (`docs/v2-joint-plan.md`), whose owner decisions (§3) it follows. Approved at its plan gate.
**Depends on:** B19, B22
**Read first:** `docs/v2-joint-plan.md` §3.1 O6, §5 (B25), Appendix A3, A5, A8; `app/modules/lifecycle`, the engine's funding
gate, `app/modules/notifications`, ADR-003, ADR-012, ADR-013

## Goal
The owner's O6: an admin moves a drop to a later date by hand; everyone who joined is told; their entries carry
over and nothing is refunded. The automatic funding gate goes.

## Scope
- The engine's T−30 funding gate and its entry refunds removed; `min_registrations` unused.
- `POST /admin/drops/{dropId}/postpone {startAt}` + Idempotency-Key: SCHEDULED only, any later date, the drop's
  row locked like the other admin commands; one or two admins is decided in the plan (ADR-013).
- The drop stays SCHEDULED with `postponedFromStartAt`; joins stay open until the new start; the genesis hash uses
  the start the drop actually starts at.
- WS `postponed` with the new start (no longer ends the drop); DROP_POSTPONED to every registrant (SMS by their
  settings + inbox), saying the entry carries over and isn't refunded (O28 copy).

## Gates
`make verify`; concurrency-clock and ledger-money reviews (no money moves; the old refund path goes).
