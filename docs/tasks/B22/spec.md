# B22 — Me, My drops and the notifications inbox

**Status:** proposed 25 Nov 2026 by the V2 joint plan (`docs/v2-joint-plan.md`), whose owner decisions (§3) it follows. Approved at its plan gate.
**Split** at its scope (28 Nov 2026, the project-lead's split, the owner's standing approval): B22a (the inbox),
B22b (Me's other fields, My drops), B22c (the T−15 reminders); DROP_POSTPONED goes to B25. See their specs.
**Depends on:** B19a, B20a, B20b
**Read first:** `docs/v2-joint-plan.md` §5 (B22), Appendix A8; `app/modules/notifications` (B10), `app/modules/users`,
`app/modules/preferences`, CLAUDE.md rule 11

## Goal
The Me tab, My drops and the bell work from the server: one inbox, one unread count, one list of the player's
drops.

## Scope
- `GET /me/drops?tab=active|finished`.
- `GET /me/notifications` + `POST /me/notifications/read {ids} | {all, upTo}` + unread count: an IN_APP channel;
  OUTBID one row per (user, drop), updated by the worker from the outbox (never inside the bid transaction);
  winner notices to participants only; kept 90 days.
- Me: `phoneMaskedOwn`, `verification`, `stats`, `onboarding {dropJoined, checklistHidden}`, `pendingClaim`,
  `handleChangeableAt`, `unreadNotifications`; `homeChecklistHidden` in preferences; `smsReminders` on by default
  (O14).
- Drop-start reminders suppressed during a break or exclusion, checked when sent (matters again once safer play
  returns); one SMS at T−15 (O21).

## Gates
`make verify`; security-privacy review.
