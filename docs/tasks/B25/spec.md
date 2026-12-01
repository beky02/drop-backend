# B25 — Admin postpone, no funding gate

**Status:** proposed 25 Nov 2026 by the V2 joint plan (`docs/v2-joint-plan.md`), whose owner decisions (§3) it follows. Approved at its plan gate.
Done: merged into main `c9de52b` (1 Dec 2026): part 1, the two-admin postpone (contract 0.13.32, migration 0023).
Its goal's "the automatic funding gate goes" is [B25a](../B25a/spec.md)'s; admin create's `minRegistrations` is
[B25c](../B25c/spec.md)'s. Its Gates' `make verify` reads `make gate` (plan header), owed with `make perf AB=main`
(BACKLOG §3).
**Depends on:** B19a, B22a (the inbox writer, for DROP_POSTPONED; B22 was split, 28 Nov 2026)
**Read first:** `docs/v2-joint-plan.md` §3.1 O6, §5 (B25), Appendix A3, A5, A8; `app/modules/lifecycle`, the engine's funding
gate, `app/modules/notifications`, ADR-003, ADR-012, ADR-013 (B17a adds postpone), ADR-020 (B17a)

## Goal
The owner's O6: an admin moves a drop to a later date by hand; everyone who joined is told; their entries carry
over and nothing is refunded. The automatic funding gate goes.

## Scope
- The engine's T−30 funding gate and its entry refunds removed; `min_registrations` unused.
- `POST /admin/drops/{dropId}/postpone {startAt}` + Idempotency-Key: SCHEDULED only, any later date, the drop's
  row locked like the other admin commands. **Two admins** (the owner, 25 Nov 2026), as pause, resume and cancel:
  the first sends `{startAt, reason}` → 202 with a PENDING `AdminApproval` (`action` `postpone`, `startAt`);
  another sends the same `startAt` with its `approvalId` → applied. The approvals guard takes the new kind (the
  plan says whether that needs a migration).
- The drop stays SCHEDULED with `postponedFromStartAt`; joins stay open until the new start; the genesis hash uses
  the start the drop actually starts at.
- WS `postponed` with the new start (no longer ends the drop); DROP_POSTPONED to every registrant (SMS by their
  settings + inbox), saying the entry carries over and isn't refunded (O28 copy).
- Admin create refuses `minRegistrations` (0.13.0's `x-pending`), shipped in a patch together with drop-frontend's
  V14 admin console.

## Gates
`make verify`; concurrency-clock and ledger-money reviews (no money moves; the old refund path goes).
