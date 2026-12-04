# modules/notifications

SMS and push notices (PRD §5.4, TDD §2.4). Owns `notifications`, `notice_fanouts`, `notification_cursor`
(0011), and the inbox's `inbox_notifications` and `inbox_outbid_progress` (0019). **Task:** B10, B22a, B22c, B22f, B25 · **Status:** done. Import `app.modules.notifications.interface` only. Rules are pure in
`app/core/notices.py` (windows, channels, quiet hours, copy).

Two worker jobs, every 5 s: `notifications_tick` (steps 1 and 2, `fan_out`) and `send_notifications` (step 3,
`send`, with an arq timeout longer than a lease). A failing step is logged (its error type) and doesn't stop
the others. arq's `unique` keys a cron run by its scheduled time, so a slow run can overlap the next one; each
step copes (below). `tick` runs all three in order, for tests and tools.

1. **Reminders:** SCHEDULED drops whose 15-minute window is open, `[start−15m, start−10m)` (plan D11; a missed
   window is skipped). **One reminder** (B22c D1, O21: one SMS 15 minutes before): the 1-minute push has no
   window any more (its kind and copy stay for phase 2's push). The fan-out is marked in `notice_fanouts`, then
   one row per ACTIVE registrant and allowed channel, in inserts of 500 users, then the inbox's DROP_STARTING
   rows (below). Nobody on a break or excluded gets either. **Per start** (B25, 0023): the mark names the start
   (`notice_fanouts (drop, kind, start_at)`, NULLS NOT DISTINCT for the other kinds), so a drop an admin
   postponed after its fan-out gets one again 15 minutes before its new start; its SMS and DROP_STARTING rows
   take a per-start reference (`reminder_ref`: the drop while it never moved, as before; else
   `uuid5(drop, start ms)`), which the unique keys would otherwise drop.
2. **Drop events:** the `drops` topic read **from the outbox table** after `notification_cursor`, not from the
   Redis channel: `drop.closed` → RESULT_WON / RESULT_LOST / NO_WINNER; `drop.cancelled` (and `drop.postponed`,
   the old funding gate's, for events written before B25a) → refund notices ("ETB X is back in your balance":
   the user's Σ `ENTRY_FEE_REFUND` + `DROP_CANCEL_REFUND` rows); `drop.published` → NEW_DROP alerts. B31a's
   `drop.started`, `drop.paused`, `drop.resumed` and `drop.rescheduled` (for the API's shared-read cache) queue
   nothing: the cursor passes them.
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

- **Channels** (plan D7, `core.notices.channels`): a win, a refund and G7 always go out (push + SMS); the
  reminder, results for the others and free-drop notices follow `reminders_enabled` (push) and `sms_reminders`
  (SMS; B22c D2: the T−15 SMS keeps following it); a NEW_DROP alert is one message (push, else SMS) for
  `new_drop_alerts`.
  Joined and limit near are in-app only (plan D8). Outbid push is not built (plan D9).
- **No nudge on a break or an exclusion** (B22c, `core.notices.is_nudge`: the reminders and NEW_DROP):
  `limits.interface.restricted_user_ids` is read when a nudge is queued and again when it is sent (a break taken
  after queueing stops it: SKIPPED `OPTED_OUT`), whatever `SAFER_PLAY_ENABLED` says (an exclusion set by
  operations applies while it is off, ADR-021 §3). The inbox's DROP_STARTING and OUTBID skip them too, and a
  suspended or closed account (as the SMS path's USER_INACTIVE). A drop whose reminder fan-out fails is logged
  and tried again by the next tick; the other drops go on.
- **Marketing** (NEW_DROP): ACTIVE users with the current consent, not on a break or excluded; not between
  23:00 and 07:00 Addis (`not_before` = 07:00); at most 3 in a rolling 7 days (the 4th row is SKIPPED `CAP`);
  never once the drop started or stopped being SCHEDULED.
- **No PII in rows** (rule 11): `params` hold the product, amounts and a public handle. The MSISDN and open id
  are read at send time (`users.interface.notification_contacts`) and go straight to the port; the text is
  rendered then, in the user's current locale, and the switches are checked again (an opt-out after queueing
  is respected: SKIPPED `OPTED_OUT`). Logs carry counts and error types only.
- **At least once:** a crash after a send and before its wave was recorded sends that wave again once the
  lease runs out.
- `queue_claim_notice` is the one producer outside the worker: `modules/claims` queues `CLAIM_UNREACHABLE` in
  the claim's transaction (commit first, send second).
- Ports: `SmsPort` (`adapters/sms`: the dev sink, or AfroMessage within the hourly notices budget, B16b; a spent budget is a failure the worker retries; an SMS that may have gone out, `SmsUnavailable.maybe_sent`, is FAILED `MAYBE_SENT` at once, never re-sent and billed again) and `PushPort`
  (`adapters/push`: `none`, or the mock). `PUSH_MODE=none` (production) queues no push rows.
- Rows are never deleted (the purge of old rows is a B12 follow-up, with the outbox purge). That is
  `notifications`, the SMS/push queue; the inbox below is deleted after 90 days.

## The inbox (B22a, migration 0019; contract `Notification`)

The IN_APP channel: `inbox_notifications`, one row per (user, type, reference) (`inbox.py`, `inbox_repo.py`;
plan `docs/tasks/B22a/plan.md`). The drop notices are written by the worker from committed rows; CLAIM_UPDATE and
DEMO_CREDIT (B22f) in the transaction of the change or credit that causes them, before its audit row.

- **OUTBID** (`outbid_pass`, the `inbox_outbid` job every 5 s). Not from the outbox: no outbox event names the
  outbid user (the `bid` event is public, the previous leader's `you` is best effort). For each LIVE or PAUSED
  drop with bids past its `inbox_outbid_progress` row, one transaction: the progress row `FOR UPDATE SKIP
  LOCKED`, the bids after it by seq (a seq is given under the drop's lock, so a drop's bids commit in seq order:
  nothing is missed, no lag), `core.inbox.outbids` (a bid outbids the bidder before it; each user's newest only;
  none when they bid again later in the run), one upsert per user and drop: `{handle, nextFeeSantim}`, unread
  again, `createdAt` now, only with a higher seq, and only while the drop still runs (read in the upsert's own
  statement: a pass racing the close writes nothing after it). The first pass of a drop commits its progress row
  on its own first, so an overlapping pass skips the drop instead of waiting. Reads `drops`, `bids` and
  `registrations` without a lock (as `public_log` does): the bid path is untouched. B22c: none for a player on a
  break or excluded, nor a suspended or closed account (`nudge_recipients`, at the database clock in the pass's
  transaction); the progress moves on.
- **PRIZE_WAITING** (the winner) and **WINNER_ANNOUNCED** `{handle}` (the winning bid's; every other ACTIVE
  registrant), in the `drop.closed` event's transaction after its `RESULT` mark; nothing for NO_WINNER.
  **DROP_CANCELLED** `{amountSantim}` (each REFUNDED registrant's refund, `DropResult.refundedSantim`'s sum, 0
  included; request 023) in the `drop.cancelled` event's. Once per drop, retried with the event.
- **DROP_POSTPONED** `{startAt, previousStartAt}` (B25, `postponed_rows`; the contract's date-time strings: the
  new start and the one it replaced) to each ACTIVE registrant, with the postpone SMS (`POSTPONED` with
  `{product, refundSantim: 0, startAt}`: the new start selects the "moved, the entry carries over" copy; by the
  user's switches, not a nudge, expiring at the new start or after 2 days), both from `postpone_notices` in the
  admin's approval transaction (B22f's precedent; the drop row is held, so the registrants can't change; inserts
  of 500). Reference: the approval, so one set per postpone. Not from an outbox event: the `drops` topic's
  `drop.postponed` was the old funding gate's refund notice: nothing writes it since B25a, and the worker still
  handles one written before the deploy.
- **CLAIM_UPDATE** `{status}` (B22f, `claim_update_row`): the new `Claim.status` (never UNCLAIMED), to the
  winner, one per change of the status, from `claims.service._follow` in the change's transaction, under the
  claim's locks (an awarded drop: no bid waits). The status is checked against the claim row's statuses, and
  `params` is that literal only. Reference: a fresh UUIDv7 per change (a claim can go back to a status it had);
  idempotent through the change itself (its Idempotency-Key, the forfeit job's re-check under the locks).
- **DEMO_CREDIT** `{amountSantim}` (B22f, `demo_credit_row`): the booked `TEST_CREDIT`'s amount, `drop_id` NULL,
  written by the credit's caller in its transaction (sign-up's `_create`, the admin's test credit), before the
  audit row; reference: the credit's ledger `ref_id` (the user at sign-up, the fresh id of an admin credit), so
  once per such credit. Not from `wallet.demo_credit` (notifications imports wallet: no cycle). The dev seed
  tools book `TEST_CREDIT` through `wallet.credit` and write none (no backfill either: plan D7).
- CLAIM_UPDATE and DEMO_CREDIT aren't nudges: a break, an exclusion or a switch doesn't stop them.
- **No foreign keys:** an FK check would take a key-share lock on a running drop's row, which a bid's `FOR UPDATE`
  waits on. **No PII:** `params` hold only the contract's keys (a CHECK), never a phone number or a mask.
- **Reads** (`page`, `unread_count`, `mark_read`) serve `GET /me/notifications`, `POST /me/notifications/read` and
  `Me.unreadNotifications` (`modules/users/router.py`). Marks lock rows in id order; `{all, upTo}` marks up to
  `upTo`'s current `createdAt` (an unknown, foreign or expired `upTo` marks nothing).
- **DROP_STARTING** `{startAt}` (B22c; the drop's start, the contract's date-time string): in the 15-minute
  reminder's fan-out transaction, after its mark and last, to each ACTIVE registrant whose account is ACTIVE and
  who is not on a break or excluded (`inbox.nudge_recipients`), whatever their switches (the in-app channel).
  One per player and drop; none for a missed window or a later join. Written once: a break taken after it leaves
  the row (an inbox row has no send step).
- **Marks mark a row as it is now:** `{ids}` and `{all, upTo}` mark an OUTBID's current state, so one the pass
  moved forward after the client fetched it is marked too (the contract allows it; `{all, upTo}` keeps rows
  dated after `upTo`). The result and cancel rows are written last in their event's transaction, so their
  `createdAt` is milliseconds before they commit and `{all, upTo}` can't mark one the client couldn't see.
  CLAIM_UPDATE and DEMO_CREDIT come before their transaction's audit row (the audit lock is the last lock a
  transaction takes); a claim's row also comes before its G7 notice, reload and key store. So the window is those
  steps and the audit lock's wait (plan §3.1: accepted, and said in the contract's read description).
- **The clock:** times are the database's. If it steps back, an OUTBID of a row dated after it fails its pass
  (the guard: `createdAt` never goes back) until the clock passes that time, and marks skip such a row; both
  heal themselves. Since B22f the insert guard (`createdAt` between the transaction's start and the clock) also
  runs in a claim change, a sign-up and an admin credit: a step back of 1 ms or more inside one of those
  transactions fails it (500, all rolled back), and a retry passes.
- **90 days:** reads hide older rows at once; `purge_inbox` (hourly) deletes them in batches of 1000, and the
  progress rows of drops that ended 90 days ago. 0019's guard allows nothing younger to be deleted, a row to
  change only by a read mark or an OUTBID moving forward, and its times only from the database clock.
