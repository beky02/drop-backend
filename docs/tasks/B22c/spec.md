# B22c — The T−15 reminders

**Status:** split from B22 at its scope (28 Nov 2026, the project-lead's split, taken under the owner's standing
approval); part 3 of 3 (B22a: the inbox; B22b: Me and My drops). Not approved yet.
**Depends on:** B22a (the inbox writer)
**Read first:** `docs/tasks/B22/spec.md`, `docs/v2-joint-plan.md` §3 (O21), `app/modules/notifications` (B10's
reminders), `core.notices`, `app/modules/limits` (breaks and exclusions)

## Goal
One reminder before a drop starts, never to a player on a break or excluded.

## Scope
- One SMS at T−15 (O21), and the DROP_STARTING inbox row (its `x-unimplemented-values` mark goes).
- Drop-start reminders suppressed during a break or an exclusion, checked when sent (B10 checks it for marketing
  only); this matters again once safer play returns (`SAFER_PLAY_ENABLED`).
- What becomes of B10's 1-minute push reminder, decided at the plan gate.

## Gates
`make gate`; security-privacy (who gets a reminder).
