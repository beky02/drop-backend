# B22a report — the notifications inbox

Branch `task/B22a` from main `2edc9bb` (contract 0.13.18 → **0.13.19**; migration head 0018 → **0019**), in its own
worktree alongside B21g. Plan: `docs/tasks/B22a/plan.md` (auto-approved; every plan-gate answer the recommended one,
under **the owner's standing approval (27 Nov 2026)**). Spec: `docs/tasks/B22a/spec.md`. Scope brief: the
project-lead (`scope B22`): ready, M, B22 split into B22a / B22b / B22c (specs written), DROP_POSTPONED to B25.

## 1. What changed
- **Migration 0019** (`migrations/versions/0019_notifications_inbox.py`): `inbox_notifications` (one row per user,
  type and reference; `params` CHECKed to the contract's keys, so never a phone number or mask; `seq` for OUTBID;
  `created_at` / `read_at` ms-aligned) and `inbox_outbid_progress` (how far the OUTBID pass has read each drop).
  Guards: a row changes only by a read mark (NULL → now) or an OUTBID moving forward (a higher seq, unread again,
  at now); ids, owner, drop and type never change; times are the database clock; DELETE only 90 days on (2160 h).
  Progress moves forward only. Both guards hardened. **No foreign keys** (D4: an FK check's key-share lock on a
  running drop would queue behind the bid's `FOR UPDATE`, and the bid behind the worker). Names no table of the bid
  transaction (`make gate DRY=1`: "perf: no perf path changed").
- **`app/core/inbox.py`** (pure, 100 % covered): `outbids(previous, run)`, `RETENTION_MS`, `PAGE_SIZE`.
- **`app/modules/notifications`**: `inbox.py` (the list, the count, the marks, the cursor, the OUTBID pass, the
  result and cancel rows, the purge), `inbox_repo.py` (literal SQL only), `schemas.py` (`ReadIn`, `NotificationOut`,
  `InboxOut`); `service.py`: B10's `drop.closed` and `drop.cancelled` transactions also write the inbox rows after
  their fan-out mark (once per drop, retried with the event); `interface.py`; README.
  - OUTBID from the committed `bids` by seq (D2), not the outbox: the notifications module's own read-only SQL on
    `drops`, `bids`, `registrations` (as `public_log` does). `app/modules/bids` and `registrations` unchanged.
  - PRIZE_WAITING to the winner, WINNER_ANNOUNCED `{handle}` (the winning bid's handle) to the other ACTIVE
    registrants only; nothing for NO_WINNER (D8). DROP_CANCELLED `{amountSantim}` to each REFUNDED registrant,
    B10's refund sum (= `DropResult.refundedSantim`), 0 included (D9, request 023).
- **`app/modules/drops`**: `NoticeDrop.code` (the inbox's `dropCode`).
- **`app/modules/users`**: `GET /me/notifications` (session, one snapshot), `POST /me/notifications/read` (consent,
  the `me_writes` limit, `lock_key` → replay → mark → store), `Me.unreadNotifications`; README.
- **`app/entrypoints/worker.py`**: `inbox_outbid` every 5 s (second 3), `purge_old_notices` hourly (:50:20);
  `NOTIFY_POOL` 4 → 5.
- **Contract 0.13.19** (CHANGELOG with Frontend notes): the four B22a marks removed (`Me.unreadNotifications` now
  required), `x-unimplemented-values` on `Notification.type` (DROP_STARTING: B22c, DROP_POSTPONED: B25,
  CLAIM_UPDATE and DEMO_CREDIT: B22b), request 023's `amountSantim`, the rest of B22's marks retagged B22b. Additive.
- **Docs**: TDD §2.4's B22a line; the notifications and users READMEs; specs B22a, B22b, B22c; B22's split note.
- **Tests**: `tests/unit/core/test_inbox.py`, `tests/unit/test_inbox_schemas.py`,
  `tests/integration/test_b22a_migration.py`, `tests/integration/test_inbox_api.py`,
  `tests/integration/test_inbox_notices.py` (new); `tests/_db.py`, `test_db_roles.py`, `test_migrations.py`,
  `test_b17_v2_contract.py`, `test_contract_drift_cli.py`, `test_worker_schedule.py`, `timed_in_verify.py`.

## 2. Criteria ↔ evidence
<!-- filled after the runs -->

## 3. Runs
<!-- filled after the runs -->

## 4. Reviews
<!-- filled after the reviews -->

## 5. Gates not run, owed
<!-- filled at the end -->

## 6. Board changes for the merge
<!-- from the project-lead's close -->

## 7. Follow-ups
<!-- filled at the end -->
