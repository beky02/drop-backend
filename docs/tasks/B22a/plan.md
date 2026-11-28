# B22a plan — the notifications inbox

**auto-approved** (`/task B22 auto`, chain mode from /pm). The split and the D-answers below are the recommended
ones, taken under **the owner's standing approval (27 Nov 2026)** ("Yeah lets accept there recommendations"); none
is a money rule, a golden file, a breaking contract change, a removed protection or a long run.

Branch `task/B22a` from main `2edc9bb` (contract 0.13.18, migration head 0018). In parallel with B21g (its files:
`app/modules/live/`, `app/entrypoints/gateway.py`, `tests/unit/live/`): no shared file; slow runs one session at
a time (the handshake).

## 1. What it builds
The bell, from the server (joint plan A8, V9). A new IN_APP table, `inbox_notifications` (migration 0019),
written only by the worker; two routes in `app/modules/users/router.py` (`GET /me/notifications`,
`POST /me/notifications/read`) and `Me.unreadNotifications`. The worker writes four types: OUTBID (one row per
user and drop, updated in place), PRIZE_WAITING and WINNER_ANNOUNCED when a drop is awarded, and DROP_CANCELLED
with the player's refund (request 023). Rows are kept 90 days. Contract 0.13.19.

## 2. The split (the project-lead's, standing approval)
- **B22a** (this task): the inbox. Spec `docs/tasks/B22a/spec.md`.
- **B22b**: Me's other fields, `GET /me/drops` with request 021, preferences, CLAIM_UPDATE and DEMO_CREDIT rows,
  BACKLOG's `isAdult`/`AckTrue` row (a perf task: `registrations/schemas.py`). Spec `docs/tasks/B22b/spec.md`.
- **B22c**: the T−15 reminders, their suppression during a break or exclusion, the DROP_STARTING row. Spec
  `docs/tasks/B22c/spec.md`.
- DROP_POSTPONED is B25's (its postpone keeps the entry; today's funding-gate POSTPONED refunds and ends the drop,
  which the contract's DROP_POSTPONED doesn't describe).

## 3. Decisions (recommended, standing approval)
- **D1 — storage: a new table (A).** `inbox_notifications`, not IN_APP rows in B10's `notifications`. B10's
  table is the SMS/push send queue: one row per channel, forward only from PENDING (0011's
  `guard_notification`), never deleted, with a foreign key to `drops`. The inbox needs the opposite (read
  marks, OUTBID updated in place, a 90-day purge), so B (rows in `notifications`) would weaken 0011's guard, a
  protection. The inbox is written directly (not through B10's `queue()`): it goes to every player whatever
  their SMS and push switches, and `queue()` drops users who switched those off.
- **D2 — OUTBID's source: the committed `bids`, by seq (A).** No outbox event names the outbid user: the `bid`
  event on `drop.<id>` is public (no user ids), and the outbid user's `you` on `user.<id>` is after-commit and
  best effort ("losing it is harmless"). Reading the `drop.<id>` topic would also need a new outbox index (the
  outbox is a bid-transaction table: every perf test) or B10's 300 s cursor lag. Instead the worker reads, for
  each LIVE or PAUSED drop with `last_seq` past its progress row (`inbox_outbid_progress`), the bids after that
  seq. A seq is given under the drop's `FOR UPDATE`, so a drop's bids commit in seq order: reading `seq >
  done` misses nothing and needs no lag. The bidder of seq N outbids the bidder of seq N−1. The read is the
  notifications module's own read-only SQL on `bids`, `registrations` and `drops` (as `public_log/repo.py` reads
  `bids` and `registrations`): `app/modules/bids` and `registrations` don't change, and it has no cap (the
  project-lead's `bids.interface.recent_bids` returns 20 at most, which would lose outbids in a hot drop).
- **D3 — the types B22a writes:** OUTBID, PRIZE_WAITING, WINNER_ANNOUNCED, DROP_CANCELLED. NO_WINNER gets no
  row (the contract has no type for it). DROP_STARTING → B22c, DROP_POSTPONED → B25, CLAIM_UPDATE and DEMO_CREDIT
  → B22b: each keeps `x-unimplemented-values` with its task.
- **D4 — no foreign keys to `drops` or `users`.** A foreign-key check takes `FOR KEY SHARE` on the referenced
  row; an OUTBID insert for a LIVE drop would then wait on a bid's `FOR UPDATE` of that drop, and the bid would
  wait on the worker's transaction. The bid's lock never waits on the inbox. Every user and drop id the inbox
  holds comes from the server's own rows (registrations, bids, awards), never from a client; neither table is
  ever deleted from. It also keeps 0019 off `tools/selection.py`'s bid-transaction tables (B13d D2: `REFERENCES
  drops` would select every perf test).
- **D5 — `{all: true, upTo}`.** Marks every unread row of the caller whose `createdAt` is at or before
  `upTo`'s current `createdAt` (the contract's words). An `upTo` that is unknown, someone else's, or past 90
  days marks nothing and still answers 204 (no oracle for other users' ids). The edge the contract leaves open
  (an `upTo` that is itself an OUTBID updated since the client saw it marks what arrived up to its new time) is
  accepted and said in the description.
- **D6 — retention.** Reads hide rows whose `createdAt` (an OUTBID's last update) is 90 days old (2160 h, as
  0011's claim purge) at once; an hourly worker job deletes them in batches of 1000. A database guard allows a
  DELETE only of such a row. Progress rows of drops that ended go after 90 days too.
- **D7 — OUTBID's rules.**
  - Per pass and drop, each user's newest outbid only (one row per drop); an outbid the user already answered
    with a bid of their own later in the same pass isn't written (they lead again or were outbid again later).
  - Written only while the drop is LIVE or PAUSED: a drop that closed before the pass gets no new OUTBID (the
    result notice follows), and its progress row stops there.
  - `params {handle, nextFeeSantim}`: the handle hashed with the outbidding bid (what the bid log shows), and
    the outbid user's next fee at write time (`core.fees.next_fee` over the drop's ladder and their
    `bids_used`), null with no bids left.
  - `createdAt` is the database clock at the write (not the bid's time), so `upTo` never marks an update the
    client couldn't have seen; `readAt` goes back to null (unread again).
  - An update applies only with a higher seq than the stored one (a replayed or overlapping pass changes
    nothing); one transaction per drop holds its progress row `FOR UPDATE SKIP LOCKED` (an overlapping pass
    skips that drop).
- **D8 — the result notices**, in B10's `drop.closed` event transaction after its `RESULT` fan-out mark (so once
  per drop, retried with the event): AWARDED → PRIZE_WAITING (`params {}`) for the winner and WINNER_ANNOUNCED
  `{handle}` for every other ACTIVE registrant (the drop's players only, never other users). The handle is the
  winning bid's, as `DropResult.winnerHandle` (B10's SMS uses the current handle; a rename can't happen in the
  drop, so they differ only if it lands in the seconds before the worker reads).
- **D9 — DROP_CANCELLED** in B10's `drop.cancelled` event transaction after its `CANCELLED` mark: every REFUNDED
  registrant, `params {amountSantim}` = B10's refund for that user (`wallet.interface.drop_refunds` over the
  drop's bids: Σ `ENTRY_FEE_REFUND` + `DROP_CANCEL_REFUND`, the same sum `DropResult.refundedSantim` reads),
  0 included (a free entry with no bids: the app can leave the amount out).
- **D10 — the routes.** In `app/modules/users/router.py` (where `/me/*` lives; a new router would change
  `api.py`, the HTTP stack). GET: a session (`CurrentUserDep`, the contract's 403 Forbidden, like `/me`), one
  REPEATABLE READ snapshot. POST: consent (`ConsentedUserDep`, the contract's 403 ConsentRequired), the
  `/me/*` write limit (the existing `me_writes` bucket: `ratelimit.py` unchanged), then in one transaction
  `lock_key` → replay → mark → store the 204 (`lock_key` first, as the rename: BACKLOG B21c's `lock_user`
  defect not repeated). No audit row (no money, no consent).
- **D11 — the cursor**: opaque base64url JSON of the last row's `createdAt` (ms) and id and the `unread` filter;
  a malformed one, one from the other filter, or one over 200 characters → 422 `VALIDATION`. Keyset on
  `(created_at, id)` descending. An OUTBID updated between two pages moves to the top (the contract says so):
  it may show twice or not on the second page.
- **D12 — `Me.unreadNotifications` is required** (B20b D9's rule: the task that builds a marked field makes it
  required). Additive for clients.
- **D13 — the read body** (`ReadIn`): `{ids}` (1–100 unique UUIDs) or `{all: true, upTo}`, exactly. `all` is a
  strict boolean that must be true (`1`, `1.0`, `"true"`, `false` → 422), a mix or neither → 422.
- **D14 — `dropCode` and `productName`** are read at answer time (`drops.interface.notice_info` gains `code`),
  not copied into the row: one source of truth, one query per page.
- **D15 — the worker.** A new arq cron `inbox_outbid` every 5 s (B10's tick pace, offset by 2 s) and
  `purge_inbox` hourly. B10's `fan_out` and `tick` are unchanged.

## 4. Doc conflicts (listed, not resolved silently)
1. B10 (notifications README, 0011's guard): "rows are never deleted", forward only from PENDING. The inbox needs
   deletes after 90 days and in-place updates → D1: its own table; B10's rule stays true of `notifications`.
2. The spec (and joint plan §5) says OUTBID is "updated by the worker from the outbox"; no outbox event names
   the outbid user (`bids/service.py:292`, `:346`) → D2: the worker still writes it, after the commit, from the
   committed bids. The README and the report say so.
3. PRD's notice table ("Outbid | Push", "Joined", "Limit near" in-app) vs the contract's types (no JOINED or
   LIMIT_NEAR; B10 plan D9 left the outbid push unbuilt) → the contract wins (TDD v1.2 §0: the contract and the
   joint plan are newer); B22a writes the contract's types only.
4. The contract's `upTo` rule leaves an `upTo` that is an updated OUTBID, and an unknown or foreign `upTo`,
   open → D5.
5. Not a conflict: GET answers 403 Forbidden, POST 403 ConsentRequired → followed (D10).

## 5. Criteria → tests
| # | Criterion | Test(s) |
|---|---|---|
| 1 | 0019: both tables, indexes, grants; up, down, up | `test_b22a_migration.py::test_upgrade_creates_the_inbox_and_downgrade_removes_it` |
| 2 | The guard: only `readAt` moves (null → the DB clock, never back) on a non-OUTBID row; an OUTBID moves forward by seq (unread again, newer `createdAt`); ids, user, drop, type never change; `createdAt`/`readAt` are the DB clock; DELETE only past 90 days; params only the contract's keys; hardened | `test_b22a_migration.py::test_a_read_mark_is_set_once`, `::test_a_row_never_changes_its_owner_or_type`, `::test_an_outbid_moves_forward_only`, `::test_times_are_the_database_clock`, `::test_a_row_is_deleted_only_after_90_days`, `::test_params_hold_only_the_contract_keys`, `::test_the_guards_are_hardened` |
| 3 | OUTBID pairs: N outbids N−1's bidder (not themself), each user's newest only, answered ones dropped | `tests/unit/test_core_inbox.py` (examples + a Hypothesis property) |
| 4 | The worker writes OUTBID from committed bids: `{handle, nextFeeSantim}`, one row per drop, updated in place and unread again, a higher seq only, null fee at the last bid; nothing for a drop no longer running; a second pass writes nothing | `test_inbox_notices.py::test_outbid_rows_follow_the_bids`, `::test_an_outbid_is_unread_again_after_a_read`, `::test_the_next_fee_is_null_with_no_bids_left`, `::test_no_outbid_once_the_drop_ended`, `::test_a_pass_is_idempotent`, `::test_an_answered_outbid_is_not_written` |
| 5 | AWARDED: PRIZE_WAITING to the winner, WINNER_ANNOUNCED `{handle}` (the winning bid's) to the other players only; none to a non-player; NO_WINNER none; once per drop | `test_inbox_notices.py::test_result_notices_go_to_the_players_only`, `::test_no_winner_writes_no_inbox_row` |
| 6 | DROP_CANCELLED to each player with `amountSantim` = their `DropResult.refundedSantim` (023), 0 included | `test_inbox_notices.py::test_cancel_notice_carries_the_players_refund` |
| 7 | The purge deletes rows 90 days old only; reads hide them at once | `test_inbox_notices.py::test_the_purge_keeps_90_days`, `test_inbox_api.py::test_rows_past_90_days_are_hidden` |
| 8 | GET: newest first, pages of 50 with `nextCursor`, `unread=true`, `unreadCount`, `dropCode` and `productName`; only the caller's rows; bad cursors 422; 401; matches the contract | `test_inbox_api.py::test_the_inbox_lists_newest_first_in_pages`, `::test_unread_filter_and_count`, `::test_only_the_callers_rows`, `::test_bad_cursors_are_422`, `::test_the_inbox_needs_a_session`, `::test_inbox_matches_the_contract` |
| 9 | POST `{ids}` marks the caller's rows (others' ignored); `{all, upTo}` keeps later rows unread; unknown/foreign `upTo` marks nothing; a replay changes nothing more; bad bodies 422; consent 403; 401 | `test_inbox_api.py::test_read_by_ids`, `::test_read_all_up_to_keeps_later_rows_unread`, `::test_a_foreign_up_to_marks_nothing`, `::test_a_replay_changes_nothing_more`, `::test_read_bodies_are_exact`, `::test_read_needs_consent` |
| 10 | `Me.unreadNotifications` = the unread count | `test_inbox_api.py::test_me_counts_unread_notifications` |
| 11 | `ReadIn` and the cursor (shapes, strictness, tampering) | `tests/unit/test_inbox_schemas.py` |
| 12 | Contract 0.13.19: the marks gone, `x-unimplemented-values` on the other types, `amountSantim` on DROP_CANCELLED, `unreadNotifications` required; no drift | `tests/contract/test_b17_v2_contract.py` (C39, C40, Me's row → here; the type values), `make check` + `make openapi` |
| 13 | No PII in a notice: params never hold a phone or mask (DB CHECK on keys, tests read the rows) | `::test_params_hold_only_the_contract_keys`, `test_inbox_notices.py` (rows read whole) |

Timing (B13a): no clock read or deadline is asserted as a duration. The purge and 90-day tests write old times
as the superuser with the guard's replica mode, never sleep.

## 6. Files
- `migrations/versions/0019_notifications_inbox.py` (new): `inbox_notifications`, `inbox_outbid_progress`, the
  guard functions and triggers, indexes, grants. Names no bid-transaction table.
- `app/core/inbox.py` (new, pure): `outbids(previous, bids)`.
- `app/modules/notifications/inbox.py` (new: the list, the count, the marks, the OUTBID pass, the result and
  cancel rows, the purge), `inbox_repo.py` (new, SQL), `service.py` (`_result` / `_refunds` call the inbox
  writer), `interface.py`, `README.md`.
- `app/modules/drops/{repo,service}.py`: `NoticeDrop.code`.
- `app/modules/users/{router,schemas}.py`: the two routes, `ReadIn`, `InboxOut`, `MeOut.unread_notifications`;
  `README.md`.
- `app/entrypoints/worker.py`: the two cron jobs.
- `contracts/openapi.yaml` (0.13.19), `contracts/CHANGELOG.md`.
- Tests: `tests/unit/test_core_inbox.py`, `tests/unit/test_inbox_schemas.py`,
  `tests/integration/test_b22a_migration.py`, `tests/integration/test_inbox_api.py`,
  `tests/integration/test_inbox_notices.py` (new); `tests/_db.py` (DATA_TABLES),
  `tests/integration/test_migrations.py`, `tests/integration/test_db_roles.py`,
  `tests/contract/test_b17_v2_contract.py`.
- Docs: TDD §2.4's notifications line (the inbox), this plan, the report.

## 7. Locking and clock
- No drop lock, no registration, wallet or spend-counter lock: the routes lock only their Idempotency-Key
  (`lock_key`) and the rows they mark; the worker's OUTBID pass holds one progress row (`SKIP LOCKED`) and the
  rows it upserts (sorted by user id, so two passes can't deadlock). The bids, registrations and drops it reads
  are read without a lock (a plain SELECT never waits on, nor holds up, a bid's `FOR UPDATE`). No foreign key
  (D4), so no key-share lock on a drop.
- The result and cancel rows join B10's event transaction (no lock of their own beyond their inserts).
- Clock: `createdAt` and `readAt` are `clock_timestamp()` truncated to ms, in SQL; the 90-day cut is
  `clock_timestamp() - 2160 h`. No `datetime.now()`, no `bid_now`, no auction deadline.

## 8. Backlog rows taken / left
- Taken: §4 "### B22" request 023 (the amount on DROP_CANCELLED).
- Left (to B22b): §4 "### B22" `isAdult` → `AckTrue` (a perf path). Left (B21c): `lock_user` vs `lock_key` in
  `users/router.py` (the new route uses `lock_key`).

## 9. Gates and reviews
- Run (the owner, 27 Nov 2026): `make check`; `make openapi`; the new and changed test files, with
  `-o faulthandler_timeout=600` and output to a file; the slow ones after a handshake with B21g.
- Owed: `make gate` (recorded in the report's board changes). `make gate DRY=1` once, to quote its selection.
- No perf path: `make perf AB=main` not required.
- Reviews: security-privacy (must: who sees a notice, what it holds, foreign ids, the cursor, the purge),
  contract-keeper (must), concurrency-clock (the OUTBID pass's progress rows and upserts; no drop lock).

## 10. Risks
- A hot drop: one pass reads at most 1000 bids per drop (the rest the next pass), one transaction per drop.
- An OUTBID moving to the top between pages (D11), accepted by the contract.
- The 5 s pace: OUTBID shows up to ~5 s after the bid; the app refetches every 60 s anyway.
