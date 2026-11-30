# B22f plan — the inbox's CLAIM_UPDATE and DEMO_CREDIT rows

**auto-approved** (`/task B22f auto`, chain mode from /pm). The D-answers below are the recommended ones (the
project-lead's scope brief, 30 Nov 2026), taken under **the owner's standing approval (27 Nov 2026)** ("Yeah lets
accept there recommendations"). None is a money rule, a golden file, a breaking contract change, a weakened
protection or a long run. The one change-to-players item (backfill, D7) is answered "no backfill", which changes
nothing for existing players.

Branch `task/B22f` from main `5115c8e` (contract 0.13.26, migration head 0020). A peer task may run alongside: B27c
(`tools/` and its unit tests only; no shared file except perhaps one line of CLAUDE.md "Commands", which this task
doesn't touch).

## 1. What it builds
- **CLAIM_UPDATE** `{status}`: one inbox row per change of a claim's `Claim.status` after the award, to the
  winner, `dropId` the drop, written in the transaction that commits the change.
- **DEMO_CREDIT** `{amountSantim}`: one inbox row per demo credit (sign-up's and an admin's), `dropId` null, in the
  credit's transaction.
- Contract **0.13.27** (patch): `Notification.type`'s `x-unimplemented-values` keeps only `DROP_POSTPONED: B25`;
  the type's description gains a CLAIM_UPDATE sentence and a fuller DEMO_CREDIT one.
- No migration (0019 already allows both types, the `status` / `amountSantim` keys with their JSON types, and
  `drop_id` NULL only for DEMO_CREDIT), no golden file, no `ErrorCode`, no WS change, no flag, no perf path.

## 2. Decisions (recommended, standing approval)
- **D1 — Which changes write a CLAIM_UPDATE row.** Every change of `Claim.status` (old ≠ new), whoever makes it.
  The award itself is PRIZE_WAITING's, so the first row is the first change after UNCLAIMED.

  | From | Event | Change | Row |
  |---|---|---|---|
  | lifecycle | the drop is awarded | → UNCLAIMED | no: PRIZE_WAITING covers it |
  | winner | `POST …/claim` (E1) | UNCLAIMED → DETAILS_CONFIRMED | **yes** |
  | winner | `POST …/claim`, a new number | UNREACHABLE → CALLBACK_REQUESTED | **yes** |
  | winner | `POST …/claim`, a new number or name only | status unchanged | no: no status change |
  | winner | `POST …/callback` (G7) | UNREACHABLE / CALLING → CALLBACK_REQUESTED | **yes** |
  | winner | `POST …/callback` while a call is due | DETAILS_CONFIRMED / CALLBACK_REQUESTED, unchanged | no |
  | call desk | an attempt | DETAILS_CONFIRMED / CALLBACK_REQUESTED / UNREACHABLE → CALLING | **yes** |
  | call desk | WRONG_NUMBER, or the 2 h rule's second NO_ANSWER | → UNREACHABLE (with the G7 SMS) | **yes** |
  | call desk | an attempt that keeps the status (CALLING → CALLING, another NO_ANSWER while UNREACHABLE, any call during a delivery) | unchanged | no |
  | admin | `PATCH` DELIVERY_AGREED | CALLING / OUT_FOR_DELIVERY → DELIVERY_AGREED | **yes** |
  | admin | `PATCH` DELIVERY_AGREED, a new slot | DELIVERY_AGREED, unchanged | no: no status change (the slot's place is personal and never in a row) |
  | admin | `PATCH` OUT_FOR_DELIVERY / DELIVERED | DELIVERY_AGREED → OUT_FOR_DELIVERY → DELIVERED | **yes** |
  | admin | `PATCH` FORFEITED | any open status (UNCLAIMED too, no claim row) → FORFEITED | **yes** |
  | 14-day job | `forfeit_expired` | UNCLAIMED / UNREACHABLE → FORFEITED | **yes** |
  | 90-day purge | `purge_contacts` | unchanged | no |
  | any | a refusal (403, 404, 409, 422) | nothing commits | no |

  The winner's own changes write rows as the spec says (the inbox is the claim's history). The "unreachable job"
  the spec names doesn't exist: UNREACHABLE is entered only by the call desk's attempt (`after_attempt` in
  `log_attempt`, the 2 h rule included), and an UNREACHABLE claim past its deadline is the 14-day job's.
- **D2 — `ref_id` per change: a fresh `uuid7()`.** Not the audit row: its id is a `bigint` and the column is
  `uuid`, and keying on it would force the inbox insert after the audit lock (D3). Not a deterministic key: a claim
  can return to a status it had (CALLING ↔ CALLBACK_REQUESTED, UNREACHABLE → CALLING → UNREACHABLE,
  DELIVERY_AGREED ↔ OUT_FOR_DELIVERY), so (drop, status) would drop a real second change, and adding the time in ms
  can still collide (`_claim_now` repeats a value) while buying nothing. Idempotency comes from what runs before
  the change: the four routes take `lock_key_nowait` then `replay` before the service (a replay returns the stored
  body and never re-runs the change); `_forfeit_one` re-checks the status and the deadline under the drop → award →
  claim locks; a failure rolls the row back with the change. The `(user_id, type, ref_id)` key stays the general
  guard.
- **D3 — Where: one site, `claims.service._follow`.** `_follow(conn, locked, claim_status)` runs on every status
  change (`_write`, the first confirm, the forfeit of an unclaimed award) and writes the row when `locked.status`
  (the status read under the locks, before the change) differs from the new one. With one site no path can forget
  it. The row is written under the claim's locks (the drop `FOR UPDATE` on an AWARDED drop, which takes no bids →
  the award → the claim), before the attempt's G7 notice, the key store and the audit row (see §3 conflict 1).
  `params` is the fixed literal `{"status": <new status>}`, never built from the claim row; `seq` NULL.
- **D4 — DEMO_CREDIT is written by the credit's two callers, not by `wallet.demo_credit`.**
  `notifications/service.py` imports `wallet.interface` (`drop_refunds`), so wallet → notifications would be an
  import cycle, and only `modules/wallet` books money while notices are notifications'. A new
  `notifications.interface.demo_credit_row(conn, user_id, amount_santim=, ref_id=)`:
  - **Sign-up** (`auth/signup.py` `_create`): right after `demo_credit`, before the two audit rows. `ref_id` = the
    user (the credit's ref), so once per account, as the ledger key `signup:demo-credit`.
  - **Admin** (`admin/users_router.py` `credit_demo_money`): after the key store, before the audit row. `ref_id` =
    the fresh uuid7 the credit is booked under (its ledger `ref_id`).
  - `amountSantim` = the booked `LedgerEntry.amount_santim` (no ledger read), written only when the entry wasn't a
    replay (`not entry.replayed`; the admin path already refuses a replayed fresh key, a sign-up replay never gets
    here). A refused credit (409 `BALANCE_CAP`, 409 `FLAG_OFF`) aborts before the row.
- **D5 — Both are transactional notices, not nudges.** They are written whatever the player's break, exclusion
  or switches say (as PRIZE_WAITING and DROP_CANCELLED), unlike OUTBID and DROP_STARTING (B22c).
- **D6 — No new lock, no clock read in Python.** `createdAt` is the insert's `date_trunc('milliseconds',
  clock_timestamp())` (`inbox_repo._INSERT`). A fresh key never waits on another insert; the OUTBID pass writes
  only `type = 'OUTBID'` keys. The inbox tables still have no foreign key.
- **D7 — No backfill** of past claim changes or past demo credits (the owner's call; recommended, standing
  approval): rows start with this merge. Claims and demo money are pre-launch or dev/test/staging only, and a
  claim waiting today already shows in `Me.pendingClaim` and My drops.
- **D8 — Imports.** `claims.service` already imports `notifications.interface`; `auth.signup` and
  `admin.users_router` gain it. notifications imports users, limits, drops (and service imports wallet, bids,
  awards, outbox, registrations), none of which imports auth or admin. Checked by importing
  `app.entrypoints.api` and `app.entrypoints.worker`, and by import-linter in `make check`.

## 3. Doc conflicts (listed, not resolved silently)
1. **"The inbox row last in the transaction"** (the spec; B22a's hand-over: its `createdAt` is the insert's clock)
   vs **"the audit write is the last lock a transaction takes"** (`audit/service.py` docstring; every router writes
   the audit row last). **Recommendation (taken):** last before the audit. The audit's advisory lock is global and
   serialises every audited write, so nothing may follow it. The few ms between the row and the commit (the G7
   notice, the key store, the audit lock) are the same window B10's result rows already have; the cost is that a
   `{all, upTo}` mark sent in that window could mark the row, only if the client saw a newer row that committed
   first.
2. **TDD §2.4's B22a note** ("`inbox_notifications` … written only by the worker from committed rows"; the same
   in `notifications/inbox.py`'s docstring and README) vs **the spec** ("written … in the transaction that commits
   the change"). **Recommendation (taken):** the spec. "Worker only" was B22a's reading of rule 6 (commit first,
   broadcast second) and of the bid path; neither is touched: a row committed with its change is never seen before
   the change commits, nothing is published, and a claim's or a credit's transaction holds no bid-path lock. The
   TDD gets a *B22f* note; the docstring and README say which types are written where.
3. **"The unreachable job"** (the spec's Read first) doesn't exist (D1).

## 4. Criteria → tests
New `tests/integration/test_inbox_claim_credit.py` (slow), additions to `tests/concurrency/test_inbox_races.py`
(slow) and `tests/contract/test_b17_v2_contract.py`.

| Criterion | Test(s) |
|---|---|
| A status change writes one row, in its transaction (the full delivery path) | `test_claim_updates_follow_the_delivery_path` |
| The winner's own changes; a change that keeps the status writes none | `test_the_winners_own_changes_write_rows`, `test_no_row_without_a_status_change` |
| UNREACHABLE (WRONG_NUMBER, the 2 h rule) and a new number | `test_unreachable_and_a_new_number` |
| The admin's forfeit, an unclaimed prize included | `test_an_admin_forfeit_writes_a_row` |
| The 14-day job writes one row; a second run none | `test_the_forfeit_job_writes_one_row` |
| A replayed request writes no second row (claim, callback, attempt, patch) | `test_a_replay_writes_no_second_claim_row` |
| A refused change writes none | `test_a_refused_change_writes_no_row` |
| No personal field in a claim row | `test_claim_rows_hold_no_personal_field` (every row read whole) |
| A demo credit writes one row: admin; replay, cap and refusal write none | `test_an_admin_credit_writes_one_row`, `test_an_admin_credit_replay_or_refusal_writes_no_row` |
| Sign-up's credit writes one row; replay, `0` and the telebirr login none | `test_signup_credit_writes_one_row`, `test_no_signup_credit_no_row` |
| The rows match `Notification` | `test_the_inbox_serves_both_types_as_the_contract_says` (`check` against the contract) |
| No inbox write waits on the bid path | `test_claim_and_credit_rows_never_wait_on_the_bid_path` (`test_inbox_races.py`) |
| One contract patch; the two values' marks go | `test_b17_v2_contract.py` C39 (both values built), `make check`'s contract drift |

Every new test is `slow` (Testcontainers). No clock bound or deadline in them (B13a): order is checked on the
rows' `createdAt`, so no `perf` marker and no `timed_in_verify` entry.

## 5. Files
- `contracts/openapi.yaml` (version, `Notification.type`'s marks and description, `dropId`'s note),
  `contracts/CHANGELOG.md` (0.13.27).
- `app/modules/notifications/inbox.py` (`claim_update_row`, `demo_credit_row`; the docstring),
  `interface.py`, `README.md`.
- `app/modules/claims/service.py` (`_follow`), `README.md`.
- `app/modules/auth/signup.py` (`_create`; the docstring's steps and lock order).
- `app/modules/admin/users_router.py` (`credit_demo_money`; the docstring's lock order).
- `docs/tdd.md` §2.4 (a *B22f* note).
- Tests as §4.

## 6. Backlog, gates, panel
- **Backlog rows taken:** none (the lead: the open claims / demo money / inbox rows belong to B22e, B23c, B12a,
  B12b).
- **Gates (the owner's word, 27 Nov 2026):** `make check` plus the new and changed test files, with
  `-o faulthandler_timeout=600`, output to a file. `make gate` is owed (the report's board changes). No perf: no
  file on the B13 perf list, no migration.
- **Review panel:** contract-keeper (marks, the new text, the bump, the CHANGELOG), security-privacy (no personal
  field in a row: `params` a fixed literal), ledger-money (the row in the credit's transaction, its amount from the
  booked entry, none for a replay or a refusal).

## 7. Risks
- Privacy: a claim row's `params` must stay the fixed `{status}` literal (tests read every row whole).
- Lock order: no inbox insert after `audit_write` (§3.1).
- Import cycle: auth/admin → notifications (D8).
- A CLAIM_UPDATE row unread for a winner's own action raises the bell by one (the spec's choice; the app may show
  it differently).
