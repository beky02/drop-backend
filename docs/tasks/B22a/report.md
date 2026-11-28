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
Plan §5's criteria; every test named passed on the commits in §3.
| # | Criterion | Evidence |
|---|---|---|
| 1 | 0019 up, down, up | `tests/integration/test_b22a_migration.py::test_upgrade_creates_the_inbox_and_downgrade_removes_it`; `test_migrations.py` (the columns, nothing left after `downgrade base`); `test_db_roles.py` (the grants: `drop_app` DELETE,INSERT,SELECT,UPDATE on both, `drop_readonly` SELECT) |
| 2 | The guard; the row checks; hardened | `test_b22a_migration.py::test_a_new_row_is_unread_at_the_database_clock`, `::test_a_read_mark_is_set_once`, `::test_a_row_never_changes_its_owner_or_type[4]`, `::test_only_a_read_mark_changes_a_row_that_is_not_an_outbid`, `::test_an_outbid_moves_forward_only`, `::test_times_are_the_database_clock`, `::test_a_row_is_deleted_only_after_90_days`, `::test_the_row_checks[5]`, `::test_progress_moves_forward_and_is_deleted_after_90_days`, `::test_the_guards_are_hardened[2]` |
| 3 | OUTBID pairs (core) | `tests/unit/core/test_inbox.py` (10 examples + `test_outbids_property`, Hypothesis); `app/core` at 100 % in `make check` |
| 4 | The OUTBID pass | `tests/integration/test_inbox_notices.py::test_outbid_rows_follow_the_bids` (the handle, the next fee, one row per drop moved in place), `::test_an_outbid_is_unread_again_after_a_read`, `::test_the_next_fee_is_null_with_no_bids_left`, `::test_an_answered_outbid_is_not_written`, `::test_no_outbid_once_the_drop_ended`, `::test_a_pass_is_idempotent`, `::test_a_pass_reads_a_drop_in_batches` |
| 5 | AWARDED: PRIZE_WAITING to the winner, WINNER_ANNOUNCED (the winning bid's handle, a rename after doesn't show) to the other players only; NO_WINNER none; once | `test_inbox_notices.py::test_result_notices_go_to_the_players_only`, `::test_no_winner_writes_no_inbox_row` |
| 6 | DROP_CANCELLED with each player's `DropResult.refundedSantim` (023), 0 included | `test_inbox_notices.py::test_cancel_notice_carries_the_players_refund` (compared with `GET /drops/{id}/result` per player; a free entry's 0) |
| 7 | 90 days: the purge, reads hide older rows | `test_inbox_notices.py::test_the_purge_keeps_90_days` (a running drop's progress kept), `tests/integration/test_inbox_api.py::test_rows_past_90_days_are_hidden` (not listed, counted or marked, not an `upTo`) |
| 8 | GET: newest first, pages, filter, count, own rows, bad cursors, 401 | `test_inbox_api.py::test_the_inbox_lists_newest_first_in_pages`, `::test_unread_filter_and_count`, `::test_only_the_callers_rows`, `::test_bad_cursors_are_422[3]`, `::test_the_inbox_needs_a_session` |
| 9 | POST: ids, all/upTo, foreign/unknown upTo, replay, exact bodies, consent | `test_inbox_api.py::test_read_by_ids`, `::test_read_all_up_to_keeps_later_rows_unread`, `::test_a_foreign_up_to_marks_nothing`, `::test_only_the_callers_rows`, `::test_a_replay_changes_nothing_more`, `::test_read_bodies_are_exact[8]`, `::test_read_needs_consent` |
| 10 | `Me.unreadNotifications` | `test_inbox_api.py::test_me_counts_unread_notifications`; `tests/contract/test_b04_responses_match_contract.py` (`GET /me`, now with the required field) |
| 11 | `ReadIn`, the cursor, the params | `tests/unit/test_inbox_schemas.py` (41 cases) |
| 12 | Contract 0.13.19 | `test_inbox_api.py::test_inbox_matches_the_contract` (GET 200/401/422, POST 204/422, `/me` against the contract; a null `nextFeeSantim` sent); `tests/contract/test_b17_v2_contract.py` (C37–C41, `::test_no_b22_mark_left`, the CHANGELOG lists every mark); `make openapi`: "contract drift: OK" |
| 13 | No PII in a notice | `test_b22a_migration.py::test_params_hold_only_the_contract_keys[3]` (a phone, a mask refused by the CHECK); `test_inbox_notices.py` reads every row whole (columns and params keys asserted); `tests/unit/test_inbox_schemas.py::test_params_refuse_an_unknown_key` |
| — | The worker's schedule | `tests/unit/test_worker_schedule.py::test_b22a_jobs_registered` |

## 3. Runs
<!-- filled after the runs -->

## 4. Reviews
<!-- filled after the reviews -->

## 5. Gates not run, owed
- **`make gate`**: owed at the owner's word (27 Nov 2026: `make check`, the migration test and the new test files
  only). `make gate DRY=1` on `8b0d060` (§3) selects **144 of 163 slow files, 2,348 of 2,622 slow tests**: most rigs
  call `/v1/me` (its `MeOut` gained a field) and the notifications module now names two more tables. It would take
  ~30 min; run it alone, on AC power, `make dev` stopped: `make gate DIFF=<main before the merge>..<the merge>`.
- **`make perf AB=main`**: **not required**. `make gate DRY=1`: "perf: no perf path changed". The diff touches no
  file of `app/modules/{bids,registrations,lifecycle,live}`, `app/entrypoints/{api,engine,gateway}.py` or the HTTP
  stack, and 0019 names no bid-transaction table. The OUTBID pass reads `drops`, `bids` and `registrations` from the
  worker without a lock, every 5 s, at most 1000 bids per running drop: a plain read never waits on or holds a bid's
  `FOR UPDATE`. That claim is reasoned, not measured.
- **`make verify`**: not run (the owner's word).

## 6. Board changes for the merge
<!-- from the project-lead's close -->

## 7. Follow-ups
1. **B22b** (spec written): Me's other fields, `GET /me/drops` with request 021, preferences, the CLAIM_UPDATE and
   DEMO_CREDIT rows (through `inbox.insert`-style writers), BACKLOG's `isAdult` → `AckTrue` row (moves B20b's
   `AckTrue` and B22a's `_StrictTrue` into `app/shared/schemas.py`). A perf task (registrations).
2. **B22c** (spec written): the T−15 reminders, their suppression during a break or an exclusion, the DROP_STARTING
   row.
3. **B25**: the DROP_POSTPONED row with its postpone (`params.startAt`, `previousStartAt`).
4. **drop-frontend** syncs 0.13.19 (V9: the bell from the server; request 023 in contract).
