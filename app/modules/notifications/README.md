# modules/notifications

SMS and push notices (PRD §5.4, TDD §2.4). Owns `notifications`, `notice_fanouts`, `notification_cursor`
(0011). **Task:** B10 · **Status:** done. Import `app.modules.notifications.interface` only. Rules are pure in
`app/core/notices.py` (windows, channels, quiet hours, copy).

One worker job, `notifications_tick` (every 5 s, `unique`), runs `tick`:

1. **Reminders:** SCHEDULED drops whose window is open: 15 min `[start−15m, start−10m)`, 1 min
   `[start−60s, start)` (plan D11; a missed window is skipped). The fan-out is marked in `notice_fanouts`, then
   one row per ACTIVE registrant and allowed channel.
2. **Drop events:** the `drops` topic read **from the outbox table** after `notification_cursor`, not from the
   Redis channel: `drop.closed` → RESULT_WON / RESULT_LOST / NO_WINNER; `drop.postponed` / `drop.cancelled` →
   refund notices ("ETB X is back in your balance": the user's Σ `ENTRY_FEE_REFUND` + `DROP_CANCEL_REFUND`
   rows); `drop.published` → NEW_DROP alerts. One transaction under the cursor's row lock. The cursor moves past
   rows older than `NOTIFY_CURSOR_LAG_S` (300 s) only, in id order: a bigserial id that commits after a higher
   one is still read. Re-reading a row is a no-op (the fan-out marker).
3. **Send:** due PENDING rows are leased (`FOR UPDATE SKIP LOCKED`, `lease_until`, `NOTIFY_LEASE_S`) and the
   lease committed; the SMS / push goes out with no transaction open (`NOTIFY_SEND_CONCURRENCY` at once); then
   SENT, a retry with backoff (5 s doubling to 5 min, at most 20 tries), or EXPIRED at `expires_at`.

- **Channels** (plan D7, `core.notices.channels`): a win, a refund and G7 always go out (push + SMS); reminders,
  results for the others and free-drop notices follow `reminders_enabled` (push) and `sms_reminders` (SMS); the
  1-minute reminder is push only; a NEW_DROP alert is one message (push, else SMS) for `new_drop_alerts`.
  Joined and limit near are in-app only (plan D8). Outbid push is not built (plan D9).
- **Marketing** (NEW_DROP): ACTIVE users with the current consent, not on a break or excluded; not between
  23:00 and 07:00 Addis (`not_before` = 07:00); at most 3 in a rolling 7 days (the 4th row is SKIPPED `CAP`).
- **No PII in rows** (rule 11): `params` hold the product, amounts and a public handle. The MSISDN and open id
  are read at send time (`users.interface.notification_contacts`) and go straight to the port; the text is
  rendered then, in the user's current locale, and the switches are checked again (an opt-out after queueing
  is respected: SKIPPED `OPTED_OUT`). Logs carry counts and error types only.
- **At least once:** a crash after a send and before SENT sends again once the lease runs out.
- `queue_claim_notice` is the one producer outside the worker: `modules/claims` queues `CLAIM_UNREACHABLE` in
  the claim's transaction (commit first, send second).
- Ports: `SmsPort` (`adapters/sms`: the dev sink, or the gateway placeholder that fails closed) and `PushPort`
  (`adapters/push`: `none`, or the mock). `PUSH_MODE=none` (production) queues no push rows.
- Rows are never deleted (the purge of old rows is a B12 follow-up, with the outbox purge).
