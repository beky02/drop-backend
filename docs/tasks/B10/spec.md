# B10 — Awards, claims call desk, notifications, share

**Depends on:** B07  
**Read first:** CLAUDE.md, docs/tdd.md (sections named below), contracts/

## Goal
Winners get their prize via the phone-call flow; everyone gets the right reminders.

## Scope (TDD §4.1 claims, v1.1 §7)
- Winner API: `GET /awards/{dropId}`, `POST /awards/{dropId}/claim` (name from KYC, read-only; contact phone editable), `POST /awards/{dropId}/callback`.
- Admin: `GET /admin/claims`, `POST /admin/claims/{dropId}/attempts`, `PATCH /admin/claims/{dropId}`. Rule: 2 NO_ANSWER ≥ 2 h apart → `UNREACHABLE` + SMS; 14-day deadline → `FORFEITED` job.
- Notifications worker: joined, 15-min and 1-min reminders (respect `reminders_enabled`/`sms_reminders`/locale), outbid push when app in background (if telebirr supports), result, limit near, new-drop alerts (`new_drop_alerts`). Quiet hours 23:00–07:00 for marketing.
- Share link: `GET /drops/{id}/share` shipped in B05 with `SHARE_URL_TEMPLATE`. Here: only switch the template once docs/telebirr.md Q8 (deep link format) is answered. New-drop alerts read `drop.published` from the `drops` outbox topic (B05).

- From B07 (21 Nov 2026):
  - The engine writes the award (`modules/awards.create_award`): `winner_user_id`, `winning_bid_id`, `closed_at`,
    `claim_deadline = closed_at + 14 d`, `fulfilment_status` UNCLAIMED. The drop status guard (migration 0005)
    allows AWARDED → FULFILLED / FORFEITED only.
  - Worker events on the `drops` topic: `drop.closed {status, closedAt}` (result notices), `drop.postponed` and
    `drop.cancelled` (refund notices: "ETB X is back in your balance"), next to B05's `drop.published`. Redis
    pub/sub loses messages while nobody listens: for notices that must not be missed, read those rows from the
    `outbox` table (topic `drops`, by id), not only the channel.
  - Postponed and cancelled registrations are REFUNDED; the refunded amounts are the `ENTRY_FEE_REFUND` /
    `DROP_CANCEL_REFUND` ledger rows (ref = the drop / the bid).

## Acceptance criteria
1. Non-winner calling award endpoints → 403.
2. Claim state machine transitions covered by tests (illegal transitions rejected).
3. Reminder jobs fire at the right times for 3 drops in different locales (snapshot the SMS sink).
4. Contact phones visible only to OPS/SUPPORT roles; purged 90 days after delivery (job test).
