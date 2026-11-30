# B22g: `AckTrue` on every route that takes a `true`, and `gross_spend` in `my_state` / `member_state`

**Status:** split from B22e at its plan gate (30 Nov 2026, the project-lead's split, the owner's standing approval;
B22e plan P1). These are B22e's scope 6, the two BACKLOG §4 rows it took over from "### B22d". Proposed; its plan
gate is to come.

**Size:** S (~45 min + gates, assumed).

**Depends on:** B22e (merged first: both change `app/modules/users/schemas.py`, B22e `PreferencesPatch`, this task
`ConsentIn`), so it runs after B22e, never alongside.

**Read first:**
- `docs/tasks/B22e/spec.md` (scope 6) and `plan.md` (P1);
- BACKLOG §4 "### B22g" (the two rows, retagged from "### B22e" at B22e's close);
- `docs/tasks/B20b/report.md` §7 (the `AckTrue` row);
- `docs/tasks/B22b/report.md` §4 (ledger-money NIT 4);
- the code: `app/modules/registrations/schemas.py` (`AckTrue`), `app/modules/notifications/schemas.py`
  (`_StrictTrue`), `app/modules/users/schemas.py` (`ConsentIn`), `app/modules/auth/schemas.py` (`SignupIn`),
  `app/modules/registrations/service.py` (`my_state`, `member_state`), `app/core/fees.py` (`gross_spend`).

## Goal

A JSON value that only equals `true` in Python (`1`, `1.0`) is refused wherever the contract asks for `true`, as it
already is for the join. A registration's gross spend has one formula.

## Scope

1. **`AckTrue` moves to `app/shared/schemas.py`.**
   - It is a `StrictBool` that must be true (schema `{type: boolean, const: true}`), from
     `app/modules/registrations/schemas.py`.
   - Use it for `ConsentIn.is_adult` (`POST /me/consent`), `SignupIn.is_adult` (`POST /auth/signup`),
     `JoinIn.acknowledge_non_refundable` (the join) and, in place of B22a's `_StrictTrue`, `ReadIn.mark_all` (the
     read body's `all`).
   - `Literal[True]` takes `1` and `1.0`: they equal `True` in Python, so pydantic's literal check matches them even
     in strict mode.
2. **`registrations/service.py` `my_state` and `member_state` use `core.fees.gross_spend`** instead of writing the
   formula (`entry + spent_santim`) inline. This is B22b ledger-money NIT 4, in part: My drops, `DropResult` and
   `Winner` use it already.

## Criteria

- `1`, `1.0` and `"true"` are 422 `VALIDATION` for `isAdult` on `/me/consent` and `/auth/signup`, for
  `acknowledgeNonRefundable` on the join, and for the read body's `all`. Each has a test per route, and nothing is
  written.
- The generated OpenAPI schema is unchanged: the contract already says `{type: boolean, const: true}` for all four
  (`make openapi`, no drift). There is no contract bump unless a description changes.
- `GET /drops/{id}/me` and the `you` event give the same figures as before (the existing tests).

## Gates

- `make gate`.
- **`make perf AB=main`** on the join (`app/modules/registrations` is a perf path: B13). The bid's `member_state`
  only renames a formula.

## Review panel

- **contract-keeper:** no drift; the 422s are as documented.
- **security-privacy:** the 18+ tick on consent and sign-up.
- **ledger-money:** `gross_spend` in the bid path's `MyState`.
