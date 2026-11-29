# B22b — Me's other fields and My drops

**Status:** split from B22 at its scope (28 Nov 2026, the project-lead's split, taken under the owner's standing
approval); part 2 of 3 (B22a: the inbox; B22c: the T−15 reminders). **Split again at its plan gate** (29 Nov 2026,
/pm's split, the owner's standing approval): **part 1, built here**, is `GET /me/drops` with request 021 (contract
0.13.24; plan and report in this folder); the rest of the scope below (Me's fields, preferences, the two inbox
types, `AckTrue`) is **B22d** (`docs/tasks/B22d/spec.md`).
Done: part 1 merged into main `6f05447` (29 Nov 2026); the rest is B22d.
**Depends on:** B22a (the inbox writer for CLAIM_UPDATE and DEMO_CREDIT; the contract order)
**Read first:** `docs/tasks/B22/spec.md`, `docs/tasks/B22a/report.md`, `docs/v2-joint-plan.md` Appendix A8,
`contracts/openapi.yaml` (every `x-task: B22b` mark and B22b `x-pending`, retagged from B22 in 0.13.19), drop-frontend's request 021
(`MyDropRow.product.image`), BACKLOG §4 "### B22", `app/modules/users`, `app/modules/claims`

## Goal
The Me tab and My drops work from the server.

## Scope
- `GET /me/drops?tab=active|finished&cursor` (`MyDropRow`; active: live first, then soonest start; finished:
  newest end first), with drop-frontend's request 021 (accepted 28 Nov 2026, option (a), additive:
  `MyDropRow.product` gains `image`, the main photo URL as on `DropSummary.product`, the fallback when `imageSmall`
  is null; in B22b's contract patch; BACKLOG §4 "### B22").
- Me: `phoneMaskedOwn`, `verification`, `stats`, `onboarding {dropJoined, checklistHidden}`, `pendingClaim`,
  `handleChangeableAt`; `homeChecklistHidden` in preferences; `smsReminders` on by default for accounts not made
  by sign-up (O14, the B22b `x-pending` on `Preferences`).
- The preferences patch that only turns notices and the mask off works without the current consent (the B22b
  `x-pending` on `PATCH /me/preferences` and the root's).
- The inbox's CLAIM_UPDATE (a claim's status changes) and DEMO_CREDIT (demo money added) rows, through B22a's
  writer; their `x-unimplemented-values` go.
- BACKLOG §4 "### B22": `isAdult` as `AckTrue` (move it from `app/modules/registrations/schemas.py` to
  `app/shared/schemas.py`, used by `/me/consent`, `/auth/signup` and the join; a test per route for `1`, `1.0`,
  `"true"`).

## Gates
`make gate`; **`make perf AB=main`** (moving `AckTrue` changes `app/modules/registrations`, a perf path);
security-privacy (Me's own mask, pendingClaim), contract-keeper.
