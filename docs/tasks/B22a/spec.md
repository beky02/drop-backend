# B22a — The notifications inbox

**Status:** split from B22 at its scope (28 Nov 2026, the project-lead's split, taken under the owner's standing
approval); part 1 of 3 (B22b: the other Me fields and My drops; B22c: the T−15 reminders). Auto-approved at its
plan gate (`/task B22 auto`, chain mode).
**Depends on:** B19a, B20a, B20b (done)
**Read first:** `docs/tasks/B22/spec.md`, `docs/v2-joint-plan.md` Appendix A8, ADR-006 (the outbox),
`contracts/openapi.yaml` (`/me/notifications`, `/me/notifications/read`, `Notification`, `Me.unreadNotifications`),
`app/modules/notifications` (B10), `app/modules/users`, BACKLOG §4 "### B22" (request 023)

## Goal
The bell works from the server: one inbox per player, one unread count, rows kept 90 days.

## Scope
- `GET /me/notifications?cursor&unread=true` → `{items, nextCursor, unreadCount}`, pages of 50, newest first.
- `POST /me/notifications/read {ids} | {all: true, upTo}` + Idempotency-Key → 204.
- `Me.unreadNotifications`.
- An IN_APP channel: its own table (migration 0019), written by the worker only:
  - OUTBID: one row per (user, drop), updated in place (unread again) from the committed bids, never inside the
    bid transaction;
  - PRIZE_WAITING to the winner and WINNER_ANNOUNCED to the drop's other players (participants only), when the
    drop closes;
  - DROP_CANCELLED to the drop's players with `params.amountSantim` = that player's `DropResult.refundedSantim`
    (drop-frontend's request 023).
- Rows kept 90 days (a purge job; reads hide older rows at once).
- Contract 0.13.19: the B22a marks go; the types not written yet keep `x-unimplemented-values` (DROP_STARTING:
  B22c, DROP_POSTPONED: B25, CLAIM_UPDATE and DEMO_CREDIT: B22b).

## Out of scope
The other Me fields, `GET /me/drops`, preferences (B22b); reminders and DROP_STARTING (B22c); DROP_POSTPONED
(B25); live updates of the count over the socket (phase 2); push or SMS for OUTBID (B10 plan D9).

## Gates
`make gate` (owed at the owner's word, 27 Nov 2026: `make check`, the migration test and the new test files run
now). No perf path is touched: the diff stays out of `app/modules/{bids,registrations,lifecycle,live}`,
`app/entrypoints/{api,engine,gateway}.py` and the HTTP stack, and 0019 names no table of the bid transaction.
Reviews: security-privacy (must), contract-keeper (must), concurrency-clock (the OUTBID pass's progress rows).
