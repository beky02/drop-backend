# modules/notifications

SMS and push notices (PRD §5.4, TDD §2.4). Owns `notifications`, `notice_fanouts`, `notification_cursor`
(0011). **Task:** B10 · **Status:** done. Import `app.modules.notifications.interface` only. Rules are pure in
`app/core/notices.py` (windows, channels, quiet hours, copy).

Two worker jobs, every 5 s: `notifications_tick` (steps 1 and 2, `fan_out`) and `send_notifications` (step 3,
`send`, with an arq timeout longer than a lease). A failing step is logged (its error type) and doesn't stop
the others. arq's `unique` keys a cron run by its scheduled time, so a slow run can overlap the next one; each
step copes (below). `tick` runs all three in order, for tests and tools.

1. **Reminders:** SCHEDULED drops whose window is open: 15 min `[start−15m, start−10m)`, 1 min
   `[start−60s, start)` (plan D11; a missed window is skipped). The fan-out is marked in `notice_fanouts`, then
   one row per ACTIVE registrant and allowed channel, in inserts of 500 users.
2. **Drop events:** the `drops` topic read **from the outbox table** after `notification_cursor`, not from the
   Redis channel: `drop.closed` → RESULT_WON / RESULT_LOST / NO_WINNER; `drop.postponed` / `drop.cancelled` →
   refund notices ("ETB X is back in your balance": the user's Σ `ENTRY_FEE_REFUND` + `DROP_CANCEL_REFUND`
   rows); `drop.published` → NEW_DROP alerts.
   - One reader at a time: the cursor row `FOR UPDATE SKIP LOCKED`, held on its own connection for the step; a
     second tick skips the step instead of waiting.
   - One transaction per event; a NEW_DROP audience in one per 500 users, the marker in the last (a run that
     stops halfway is resumed; rows are unique).
   - The cursor moves past an unbroken run of handled events older than `NOTIFY_CURSOR_LAG_S` (300 s) only,
     in id order: a bigserial id that commits after a higher one is still read, and a failed event is tried
     again by the next tick (the later ones are handled meanwhile). Re-reading an event is a no-op.
3. **Send:** due PENDING rows are leased (`FOR UPDATE SKIP LOCKED`, `lease_until`, a `lease_token`) and the
   lease committed; the SMS / push goes out with no transaction open, `NOTIFY_SEND_CONCURRENCY` at a time,
   each within `NOTIFY_SEND_TIMEOUT_S` (a hard timeout). Each wave's outcomes are recorded at once, only with
   the lease's token: SENT, a retry with backoff (5 s doubling to 5 min), EXPIRED at `expires_at`, or FAILED
   after 20 tries (also a row whose tries ran out unrecorded). Settings refuse a `NOTIFY_SEND_BATCH` that
   can't finish inside the lease (`concurrency × (lease − 10 s) / timeout`), so two passes never send one
   row. A row that can't be rendered fails alone.

- **Channels** (plan D7, `core.notices.channels`): a win, a refund and G7 always go out (push + SMS); reminders,
  results for the others and free-drop notices follow `reminders_enabled` (push) and `sms_reminders` (SMS); the
  1-minute reminder is push only; a NEW_DROP alert is one message (push, else SMS) for `new_drop_alerts`.
  Joined and limit near are in-app only (plan D8). Outbid push is not built (plan D9).
- **Marketing** (NEW_DROP): ACTIVE users with the current consent, not on a break or excluded (checked again
  when sending: a break taken after the alert was queued stops it); not between 23:00 and 07:00 Addis
  (`not_before` = 07:00); at most 3 in a rolling 7 days (the 4th row is SKIPPED `CAP`); never once the drop
  started or stopped being SCHEDULED.
- **No PII in rows** (rule 11): `params` hold the product, amounts and a public handle. The MSISDN and open id
  are read at send time (`users.interface.notification_contacts`) and go straight to the port; the text is
  rendered then, in the user's current locale, and the switches are checked again (an opt-out after queueing
  is respected: SKIPPED `OPTED_OUT`). Logs carry counts and error types only.
- **At least once:** a crash after a send and before its wave was recorded sends that wave again once the
  lease runs out.
- `queue_claim_notice` is the one producer outside the worker: `modules/claims` queues `CLAIM_UNREACHABLE` in
  the claim's transaction (commit first, send second).
- Ports: `SmsPort` (`adapters/sms`: the dev sink, or the gateway placeholder that fails closed) and `PushPort`
  (`adapters/push`: `none`, or the mock). `PUSH_MODE=none` (production) queues no push rows.
- Rows are never deleted (the purge of old rows is a B12 follow-up, with the outbox purge).
