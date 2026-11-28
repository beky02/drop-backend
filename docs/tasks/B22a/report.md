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
Plan §5's criteria; every test named passed on the commits in §3 (batch 3 on `ac053ad`: all of them after the
review fixes).
| # | Criterion | Evidence |
|---|---|---|
| 1 | 0019 up, down, up | `tests/integration/test_b22a_migration.py::test_upgrade_creates_the_inbox_and_downgrade_removes_it`; `test_migrations.py` (the columns, nothing left after `downgrade base`); `test_db_roles.py` (the grants: `drop_app` DELETE,INSERT,SELECT,UPDATE on both; `drop_readonly` reads neither since `313706b`) |
| 2 | The guard; the row checks; hardened | `test_b22a_migration.py::test_a_new_row_is_unread_at_the_database_clock`, `::test_a_read_mark_is_set_once`, `::test_a_row_never_changes_its_owner_or_type[4]`, `::test_only_a_read_mark_changes_a_row_that_is_not_an_outbid`, `::test_an_outbid_moves_forward_only`, `::test_times_are_the_database_clock`, `::test_a_row_is_deleted_only_after_90_days`, `::test_the_row_checks[5]`, `::test_progress_moves_forward_and_is_deleted_after_90_days`, `::test_the_guards_are_hardened[2]` |
| 3 | OUTBID pairs (core) | `tests/unit/core/test_inbox.py` (10 examples + `test_outbids_property`, Hypothesis); `app/core` at 100 % in `make check` |
| 4 | The OUTBID pass | `tests/concurrency/test_inbox_races.py` (it ignores the bid path's locks; a bid commits while a pass holds its rows; an overlapping pass skips; no foreign key); `tests/integration/test_inbox_notices.py::test_outbid_rows_follow_the_bids` (the handle, the next fee, one row per drop moved in place), `::test_an_outbid_is_unread_again_after_a_read`, `::test_the_next_fee_is_null_with_no_bids_left`, `::test_an_answered_outbid_is_not_written`, `::test_no_outbid_once_the_drop_ended`, `::test_a_pass_is_idempotent`, `::test_a_pass_reads_a_drop_in_batches` |
| 5 | AWARDED: PRIZE_WAITING to the winner, WINNER_ANNOUNCED (the winning bid's handle, a rename after doesn't show) to the other players only; NO_WINNER none; once | `test_inbox_notices.py::test_result_notices_go_to_the_players_only`, `::test_no_winner_writes_no_inbox_row` |
| 6 | DROP_CANCELLED with each player's `DropResult.refundedSantim` (023), 0 included | `test_inbox_notices.py::test_cancel_notice_carries_the_players_refund` (compared with `GET /drops/{id}/result` per player; a free entry's 0) |
| 7 | 90 days: the purge, reads hide older rows | `test_inbox_notices.py::test_the_purge_keeps_90_days` (a running drop's progress kept), `tests/integration/test_inbox_api.py::test_rows_past_90_days_are_hidden` (not listed, counted or marked, not an `upTo`) |
| 8 | GET: newest first, pages, filter, count, own rows, bad cursors, 401 | `test_inbox_api.py::test_the_inbox_lists_newest_first_in_pages`, `::test_unread_filter_and_count`, `::test_only_the_callers_rows`, `::test_bad_cursors_are_422[3]`, `::test_the_inbox_needs_a_session` |
| 9 | POST: ids, all/upTo, foreign/unknown upTo, replay, exact bodies, consent, a suspended account, the limit | `test_inbox_api.py::test_a_suspended_account_is_403` (GET too), `::test_read_marks_are_rate_limited`, `::test_read_by_ids`, `::test_read_all_up_to_keeps_later_rows_unread`, `::test_a_foreign_up_to_marks_nothing`, `::test_only_the_callers_rows`, `::test_a_replay_changes_nothing_more`, `::test_read_bodies_are_exact[8]`, `::test_read_needs_consent` |
| 10 | `Me.unreadNotifications` | `test_inbox_api.py::test_me_counts_unread_notifications`; `tests/contract/test_b04_responses_match_contract.py` (`GET /me`, now with the required field) |
| 11 | `ReadIn`, the cursor, the params | `tests/unit/test_inbox_schemas.py` (41 cases) |
| 12 | Contract 0.13.19 | `test_inbox_api.py::test_inbox_matches_the_contract` (GET 200/401/422, POST 204/422, `/me` against the contract; a null `nextFeeSantim` sent); `tests/contract/test_b17_v2_contract.py` (C37–C41, `::test_no_b22_mark_left`, the CHANGELOG lists every mark); `make openapi`: "contract drift: OK" |
| 13 | No PII in a notice | `test_b22a_migration.py::test_params_hold_only_the_contract_keys[3]` (a phone, a mask refused by the CHECK), `::test_params_have_the_contract_types[7]`; `test_inbox_notices.py` reads every row whole (columns and params keys asserted); `tests/unit/test_inbox_schemas.py::test_params_refuse_an_unknown_key` |
| — | The worker's schedule | `tests/unit/test_worker_schedule.py::test_b22a_jobs_registered` |

## 3. Runs
At the owner's word (27 Nov 2026): `make check`, the migration's up/down test and the new and changed test files;
`make gate` owed (§5), no perf path. Slow runs one at a time with B21g (the handshake; one early `tests/contract`
run at 20:15 hit one slow test before the handshake and overlapped none of B21g's), each with
`-o faulthandler_timeout=600`, output to a file. The machine was **on battery** (23 %, load ~6): no timing was
judged from these runs (none of the new tests is timed: `tools.timing_scan` lists nothing new but
`test_b22a_jobs_registered`, as `data`).
- **`make check`**: green on `a081c51` (3,884 passed), on `c88ec75` (main `9fd3bc7`, B21g, merged in: 3,943
  passed) and on `ac053ad` after the review fixes (**3,947 passed**, 1 skipped, 3 xfailed; ruff, mypy,
  import-linter 6 kept). On the way it caught `app.core` importing `uuid` (now generic over the user id), the new
  schedule test's `timed_in_verify` row, and `test_contract_drift_cli.py`'s B22 tag.
- **Slow, batch 1** on `8b0d060` (`test_b22a_migration.py`, `test_inbox_api.py`, `test_inbox_notices.py`,
  `test_db_roles.py`, `test_migrations.py`): 172 tests, **171 passed, 1 failed**: `test_inbox_matches_the_contract`
  used test_b04's `check`, which can't resolve `$ref`s inside an inline response schema → test_b05's `check` in
  `4d59503`; again: passed.
- **Slow, batch 2** on `4d59503` (the existing files the change reaches: `test_notifications.py`,
  `test_reminders.py`, `test_claim_jobs.py`, `test_no_pii_in_logs.py`, `test_b04/b05_responses_match_contract.py`,
  `test_users.py`, `test_preferences_api.py`, `test_consent_gate.py`, `test_b09_review_worker_queue.py`,
  `test_b09d_worker.py`, `test_cancel_refunds.py`, `test_b19b_results_api.py`): **138 passed**.
- **Slow, batch 3** on `ac053ad` (after the review fixes: the five inbox files with the new
  `tests/concurrency/test_inbox_races.py`, `test_db_roles.py`, `test_migrations.py`, `test_notifications.py`,
  `test_cancel_refunds.py`, `test_b04_responses_match_contract.py`, `test_no_pii_in_logs.py`): **241 passed**, none failed.
- **`make openapi`**: "contract drift: OK" (marks per task: B22b 15, B22c 1, B25 15; no B22 or B22a).
  **`tools.contract_marks`**: no problem. **bandit** on the new code: clean. **`app/core/inbox.py`**: 100 %.
- **`make gate DRY=1`** on `8b0d060`: 34 changed paths; slow tests **144 of 163 files, 2,348 of 2,622 tests** (most
  rigs call `/v1/me`; 0019's tables are named by `app/modules/notifications`); **"perf: no perf path changed"**.

## 4. Reviews
The plan's panel, read only, no test runs, on `8b0d060` (contract-keeper read `c88ec75`). **No BLOCKER or MAJOR.**
- **security-privacy** — 0 BLOCKER, 0 MAJOR, 1 MINOR, 10 NIT. Who sees a notice (only the owner: every statement
  filters on the session's user; foreign ids and `upTo` mark nothing, no oracle), what it holds (a public handle
  and amounts; no phone, mask or name read anywhere; logs carry counts), participants only, the cursor, the body,
  consent, the limit, the 90 days and the grants checked clean. Fixed in `313706b`:
  - M1 no test pinned the 403 for a suspended account and the 429 → **fixed**
    (`test_a_suspended_account_is_403`, `test_read_marks_are_rate_limited`).
  - NIT 1 `drop_readonly` read the inbox → **fixed** (no grant; `test_db_roles.py`'s `NOT_READ`). NIT 3 the marks
    share the `/me/*` limit → **said** in the CHANGELOG (one `{all, upTo}` per view). NIT 4 the cursor took extra
    keys and other id forms → **fixed** (exactly what `encode_cursor` writes). NIT 8 params' types → **fixed** (a
    CHECK per key, `test_params_have_the_contract_types`).
  - Left: NIT 2 (expired rows wait up to the hourly purge; nothing returns them), NIT 5 (`ids` unique ignoring
    case: stricter than the contract, fine), NIT 6 (= concurrency NIT-2, fixed), NIT 7 (the API role can write the
    inbox: shared `drop_app`, fixed statements, the guards), NIT 9 (OUTBID reaches a player on a break: moot while
    safer play is off, §7), NIT 10 (B10's RESULT_LOST SMS uses the winner's current handle: pre-existing, §7).
- **concurrency-clock** — 0 BLOCKER, 0 MAJOR, 3 MINOR, 6 NIT. Nothing B22a adds can make a bid, join or close
  wait; seq order within a drop holds (the seq is given under the drop's `FOR UPDATE`, a rollback reuses it); no
  deadlock between passes, marks and the purge; clock reads and the 90-day cut right. Fixed in `ac053ad`:
  - MINOR-1 the result/cancel rows in one statement however many players (the jobs' 5 s statement timeout would
    roll back B10's fan-out and pin its cursor) → **fixed** (`INSERT_CHUNK` 500, as B10's `FANOUT_CHUNK`).
  - MINOR-2 the inbox rows got their `createdAt` before B10's SMS/push queueing, seconds before the commit, so
    `{all, upTo}` could mark one unseen → **fixed** (written last in the event's transaction; README).
  - MINOR-3 no concurrency test → **fixed** (`tests/concurrency/test_inbox_races.py`: the pass under the bid path's
    locks, a bid while a pass holds its rows, an overlapping pass skips, no foreign key).
  - NIT-1 a drop's first pass made an overlapping one wait → **fixed** (the progress row committed on its own
    first). NIT-2 a pass racing the close → **fixed** (the upsert's own statement checks the drop still runs;
    contract wording softened). NIT-3 the jobs pool's spare → **fixed** (6). NIT-4 marks mark an OUTBID's current
    state, NIT-5 a clock stepping back → **said** in the README (and marks skip a row dated after the clock:
    contract NIT 7). NIT-6 the progress guard → **fixed** (starts at 0, moves at the database clock).
- **contract-keeper** — 0 BLOCKER, 0 MAJOR, 2 MINOR, 8 NIT. Every route, status, code and shape matches (it ran
  `InboxOut` through FastAPI against the contract's schema); additive, versioned; the retags right and complete;
  no golden file. Fixed in `ac053ad`:
  - MINOR 1 the deploy order didn't say when the mini-app may ship → **fixed** (with or after the API). MINOR 2 a
    funding-gate POSTPONED drop gets no inbox notice, unsaid → **fixed** (CHANGELOG; B25's).
  - NIT 1 "not written once ended" → **fixed** (= concurrency NIT-2). NIT 2 the sync bullet's value rows →
    **fixed**. NIT 3 → security NIT 3, **said**. NIT 4 the backfill at deploy → **said**. NIT 5 GET 422's text →
    **fixed**. NIT 6 the hash depended on `ids`' order → **fixed** (sorted before hashing). NIT 7 a mark after the
    clock stepped back → 500 → **fixed** (marks skip a row dated after the clock). NIT 8 stale docs (B22b's spec,
    the plan's test name) → **fixed**.
- No reviewer re-read the fixes.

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
For /pm, from the project-lead's read-only close (29 Nov 2026). This branch changes neither `docs/tasks/README.md`
nor `BACKLOG.md` beyond main's own commits (main `a1ac244`, B21g's close, is merged in at `4f8ef09`). Apply these
edits on top of main `a1ac244`. `<B22a merge>` is the merge commit. B21c part 1 is in flight in its own worktree
(`task/B22a` merges first). One spec outside the board changed here: B25's **Depends on** now reads B22a (the drift
note below).

**Merge message:** `Merge task/B22a: the notifications inbox (migration 0019, inbox_notifications and
inbox_outbid_progress; contract 0.13.19: GET /me/notifications, POST /me/notifications/read, Me.unreadNotifications
required; OUTBID from the committed bids every 5 s, PRIZE_WAITING / WINNER_ANNOUNCED on award, DROP_CANCELLED with
the player's refund (request 023); kept 90 days) (make gate owed at the owner's word; no perf path)`

**BACKLOG §1, append after the B21g row:**
- [ ] **B22a** — reviews on `8b0d060` (contract-keeper read `c88ec75`, with main `9fd3bc7` merged in):
  security-privacy 0 BLOCKER, 0 MAJOR, 1 MINOR, 10 NIT; concurrency-clock 0, 0, 3 MINOR, 6 NIT; contract-keeper
  0, 0, 2 MINOR, 8 NIT; ledger-money not on the panel (plan §9: no money moves; the cancel notice reads B10's
  refund sum). Fixes: `313706b` (security M1, NITs 1, 4, 8 fixed, NIT 3 written up) and `ac053ad` (concurrency
  MINOR 1–3 and NITs 1, 2, 3, 6 fixed, NITs 4, 5 written up; contract MINOR 1–2 and NITs 1, 2, 5–8 fixed, NITs 3, 4
  written up). What the fixes changed in behaviour: the result and cancel rows go in in chunks of 500 and last in
  B10's event transaction (MINOR-1, -2); a pass that races the close writes no OUTBID (NIT-2); the same `ids` in
  another order count as one request on replay (contract NIT 6); a mark made after a clock step back skips rows
  dated after the clock instead of answering 500 (contract NIT 7); `drop_readonly` has no grant on the inbox
  (security NIT 1). No reviewer re-read the fixes. On `ac053ad`: `make check` 3,947 passed; 241 slow tests passed
  (the inbox's files, the new `tests/concurrency/test_inbox_races.py` and six reached files), run on battery, so no
  timing was judged; `make openapi` drift OK; merged `<B22a merge>`; `make gate` owed (§3), no perf path. No
  BLOCKER or MAJOR open. Left: security NIT 2 (§4 B12a), NIT 5 (accepted: one UUID in two letter cases is one id),
  NIT 7 (§4 B12b), NITs 9 and 10 (§4 B22c; NIT 10 is pre-existing)

**BACKLOG §2, append after the 0.13.18 row:**
- [ ] drop-frontend syncs contract 0.13.19 (B22a, merged `<B22a merge>`, after B20b's 0.13.18). The bell can use
  the server (V9):
  - `GET /me/notifications` is served: newest first, pages of 50, `unread=true`, `unreadCount`. The cursor
    carries the filter, so pass it back with the same `unread`, or the answer is 422 `VALIDATION`.
  - `POST /me/notifications/read` is served: exactly `{ids}` (1–100 unique) or `{all: true, upTo}`, with an
    Idempotency-Key, answering 204. `all` must be a strict `true`. An `upTo` that is unknown, someone else's or
    older than 90 days marks nothing and still answers 204.
  - `Me.unreadNotifications` is required, so every `Me` fixture carries it.
  - The server writes four types: OUTBID (one per drop, updated in place and unread again, only while the drop
    runs; `{handle, nextFeeSantim}`, the fee null when no bids are left), PRIZE_WAITING, WINNER_ANNOUNCED (to the
    other players only; `{handle}`) and DROP_CANCELLED (`{amountSantim}`; 0 for a free entry, so leave the amount
    out). Nothing is written for NO_WINNER or for a funding-gate POSTPONED drop (that is B25).
  - Notices land about 5 s after the event: keep the refetch on focus and every 60 s.
  - Marks share the `/me/*` limit (30 a minute): send one `{all, upTo}` per view.
  - Rows are kept 90 days.
  - Marks table: the four inbox rows go; four `Notification.type` value rows come (DROP_STARTING B22c,
    DROP_POSTPONED B25, CLAIM_UPDATE and DEMO_CREDIT B22b); the rest of B22's rows now read B22b.
  - Request 023 is in the contract (0.13.19; their front matter still says `accepted`), then `synced` on their
    side. Request 021 stays `accepted` (B22b).
  - Deploy: 0019, then the API and the worker. The synced mini-app ships with the API or after it: a 0.13.18 API
    answers 404 on the routes and has no `unreadNotifications`.

  Told by /pm, <date> — B22a report §7, CHANGELOG 0.13.19 — before drop-frontend's bell (F32a) uses the server
  (assumed)

**BACKLOG §3, append after the B21g gate row:**
- [ ] B22a (merged `<B22a merge>`): `make gate` owed at the owner's word (27 Nov 2026: only `make check`, the
  migration test and the new test files ran). `make gate DRY=1` on `8b0d060`, before the review fixes and before
  B21g was merged in: 34 changed paths, 144 of 163 slow files, 2,348 of 2,622 slow tests. The reach is wide
  because most rigs call `/v1/me`, whose `MeOut` gained a field, and `app/modules/notifications` names 0019's
  tables. The dry run printed "perf: no perf path changed". Ran instead: `make check` 3,947 passed on `ac053ad`;
  slow batches of 172 (1 failure, fixed in `4d59503`), 138 and 241, all on battery. One run covers B21d's, B20b's
  and B21g's gate rows too: `make gate DIFF=c6e974d..<B22a merge>`. B22a alone: `make gate DIFF=<B22a
  merge>^1..<B22a merge>`. Either takes about 30 min or more, on AC power, with `make dev` stopped and nothing
  else running, before the B20b + B21g A/B and never beside B21c's runs. No perf row: the OUTBID pass reads
  `drops`, `bids` and `registrations` without locks every 5 s beside a running drop. That this is harmless is
  reasoned, not measured — B22a report §3, §5 — before the demo, as B20b's and B21g's rows

**BACKLOG §3, edits:**
- The B21g gate row: "One run covers B21d's and B20b's gate rows too: `make gate DIFF=c6e974d..9fd3bc7`" →
  "One run covers B21d's, B20b's and B22a's gate rows too: `make gate DIFF=c6e974d..<B22a merge>`".
- The B20b gate row: "One run covers B21d's row too: `make gate DIFF=c6e974d..a0a77ab` (main before B21d's merge
  to B20b's)" → "One run covers B21d's row too, and B21g's and B22a's: `make gate DIFF=c6e974d..<B22a merge>`".
- The CLAUDE.md wording row: after "plan §8 conflict 2 — before the demo (assumed)" add ". B22a's, the owner's
  (optional): the PRD's notice table (Outbid as a push; Joined and Limit near in-app) against the contract's eight
  `Notification.type` values. B22a followed the contract (plan §4 conflict 3, TDD v1.2 §0) — before the demo
  (assumed)".
- The B20b + B21g perf row is unchanged: B22a adds no perf path, so `AB=788b43c` on main after the merge still
  measures B20b and B21g only.

No load or chaos row.

**BACKLOG §4:**
- `### B22` → rename it `### B22b` and keep it where it is. In it:
  - delete the request 023 row (done by **B22a**, merged `<B22a merge>`: CHANGELOG 0.13.19 "Contract requests
    answered: 023");
  - keep the request 021 row as it is (it already says "in B22b's contract patch");
  - the `isAdult` row: change "and use it in all three" to "and use it in all three and in place of B22a's
    `_StrictTrue` (`app/modules/notifications/schemas.py:33`, the read body's `all`)". Change its tail "— B22
    (it changes `users/schemas.py` for Me), or the next task that changes either schema" to "— B22b (its scope;
    it changes `users/schemas.py` for Me; a perf task: `registrations/schemas.py`), or the next task that
    changes either schema first".
- Add `### B22c` after `### B22b`:
  - [ ] The inbox's OUTBID, written every 5 s while a drop runs, reaches a player on a break or excluded, as the
    T−15 reminder would. Apply the reminders' break and exclusion check to OUTBID, and to DROP_STARTING, when the
    row is written. This doesn't matter while `SAFER_PLAY_ENABLED` is off (O20) — B22a security-privacy NIT 9
    (left), report §4 — B22c's plan gate (the same check, read from `app/modules/limits`), or with safer play's
    return (P5) if B22c leaves it
  - [ ] B10's RESULT_LOST SMS names the winner by their current handle (`app/modules/notifications/service.py`,
    `_result`, near `:342`). `DropResult.winnerHandle` and B22a's WINNER_ANNOUNCED use the winning bid's handle.
    The two differ only if the winner renames in the seconds before the worker reads. Use the winning bid's
    handle, as `inbox.result_rows` does — B22a security-privacy NIT 10 (pre-existing, left), plan D8 — optional:
    B22c (it changes the reminders in the same file), or the next task that changes `_result`
- `### B25`, append:
  - [ ] The DROP_POSTPONED inbox row, written on `drop.postponed` by B25's postpone (the entry is kept). It goes
    to each ACTIVE registrant with `params {startAt, previousStartAt}`, through B22a's writer
    (`app/modules/notifications/inbox.py`): in the event's transaction and in `INSERT_CHUNK` chunks, as
    `result_rows` / `cancel_rows` do. 0019's CHECKs already take the type and both keys, so the row needs no
    migration. `Notification.type DROP_POSTPONED`'s `x-unimplemented-values` mark goes. Until then a funding-gate
    POSTPONED drop (refunded and ended) gets no inbox row; its SMS still goes (CHANGELOG 0.13.19) — B22a plan §2,
    D3; B22a contract-keeper MINOR 2, report §7.3 — B25's contract patch
- `### B12a`, append:
  - [ ] Expired inbox rows (past 90 days) wait up to an hour for `purge_old_notices` (hourly, in batches of
    1000). Reads already hide them and nothing returns them. Add the inbox purge to B12a's purge metrics (rows
    deleted, the oldest row's age), with an alert if a backlog builds — B22a security-privacy NIT 2 (left),
    report §4 — B12a's purges, before the pilot (assumed)
- `### B12b`, append:
  - [ ] The API's database role can write the inbox. The API and the worker share `drop_app`, so the API is also
    granted the inbox's INSERT, the OUTBID upsert and the purge's DELETE. Only the fixed statements and 0019's
    guards hold it back (a DELETE only past 90 days, read marks forward only). The fix is a worker role (INSERT,
    UPDATE, DELETE) apart from the API's role (SELECT and the read-mark UPDATE). That is role separation for
    every table the worker writes, not the inbox alone — B22a security-privacy NIT 7 (left), report §4 — B12b's
    hardening, the owner's call, before the pilot (assumed)

**README "## Next up", replace the whole section with:**

    ## Next up

    Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
    order, add a line under "Owner's notes" and the agent follows it.

    Updated 29 Nov 2026, main `<B22a merge>` (contract 0.13.19, migration head 0019; the next contract 0.13.20, the
    next migration 0020). M1 left: B16b (the sender ID). M2: B21c, B20c (B26b with V14). M3: B22b, B22c, B25 (V14);
    B23b, B23c.

    - **In flight:** B21c part 1 (its own worktree). [B22a](B22a/report.md) merged `<B22a merge>` (the inbox; 0019, 0.13.19; gate owed, no perf path).
    - **Next:** [B21c](B21c/spec.md) part 1 — the bid decision ceiling (503 + `Retry-After`, nothing stored), its two
      `x-pending` gone, `bid_labels` removed (M, ~1.5–2 h + gates, perf). M2's critical path (V5); contract 0.13.20.
    - **Then:** [B21f](B21f/spec.md) — the time floor (0020 on `drops`, perf); [B20c](B20c/spec.md) — the production
      guard (perf); [B22b](B22b/spec.md) — Me, My drops, request 021 (perf); [B23b](B23b/spec.md) — bid receipts.
    - **Alongside, own session:** [B22c](B22c/spec.md) — the T−15 reminders: no perf path, no migration (0019 takes
      DROP_STARTING; assumed); shares only `info.version` and CHANGELOG with B21c (the second to merge renumbers).
    - **Your asks:** restart `make dev` (0019; the worker's inbox jobs); one quiet slot: `make gate DIFF=c6e974d..<B22a
      merge>`, then `make perf AB=788b43c`, then B21c's `AB=main`; B22's Parked line; PRD wording; join burst; KYC; `.env`.
    - **Owed before launch:** §3 — demo: B21d/B20b/B21g/B22a's gate, B20b + B21g's perf, rule 11's and the PRD's wording,
      B21a/B20a's margins, B27/B27b's `make dev`; staging: deploys, 0017; pilot: B18's A/B, B21a's knee, KYC; launch: B12.
    - **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.19 (0.13.18 first: un-ticked accounts can't join; 0.13.15,
      0.13.17 with V5; 0.13.19: the bell, 023); V5 → B21's deploy; V14 → B26b, B25; sender ID → B16b; 022 → B23c.

**Drift, for /pm (not BACKLOG or Next up rows):**
- `make board` lists **B22** as `ready`, but the split superseded it. The fix is a Parked line in the owner's
  section, like the ones for B19, B20, B21, B23 and B26: `- [B22](B22/spec.md) — superseded: split into B22a (merged
  <B22a merge>), B22b and B22c, the owner, 28 Nov 2026.` B25's spec now says `**Depends on:** B19a, B22a` (this
  branch); with the Parked line B25 turns `ready` on the board, though it still waits for V14's lockstep and for the
  owner's postpone-cap call at its gate.

**The lead's NEXT:** B21c part 1, the bid decision ceiling · M (~1.5–2 h + gates; `make perf AB=main`: the bid path)
· M2's critical path (it blocks V5's "Still checking"), first in the order on main; B22a's merge doesn't change it.
**THEN:** B21f (0020, perf), B20c (perf), B22b (perf), B23b. **Alongside:** B22c (no perf path, no migration,
assumed); its only overlap with B21c is the contract version and the CHANGELOG (the second to merge renumbers); its
slow tests must not run beside B21c's perf.


## 7. Follow-ups
1. **B22b** (spec written): Me's other fields, `GET /me/drops` with request 021, preferences, the CLAIM_UPDATE and
   DEMO_CREDIT rows (through `inbox.insert`-style writers), BACKLOG's `isAdult` → `AckTrue` row (moves B20b's
   `AckTrue` and B22a's `_StrictTrue` into `app/shared/schemas.py`). A perf task (registrations).
2. **B22c** (spec written): the T−15 reminders, their suppression during a break or an exclusion, the DROP_STARTING
   row.
3. **B25**: the DROP_POSTPONED row with its postpone (`params.startAt`, `previousStartAt`).
4. **drop-frontend** syncs 0.13.19 (V9: the bell from the server; request 023 in contract).
