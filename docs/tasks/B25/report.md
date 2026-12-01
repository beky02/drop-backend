# B25 report — the two-admin postpone (part 1 of B25)

Branch `task/B25` from main `0ff8aea` (contract 0.13.31, migration head 0022), in worktree `b25-f78f9a`, started by
/pm in chain mode. Contract **0.13.32** (patch, not breaking); migration **0023** (`admin_approvals`, `drops`,
`notice_fanouts`); no golden file, `ErrorCode` or flag. Plan auto-approved under **the owner's standing approval
(27 Nov 2026)**; the owner answered the policy, money and copy questions at the gate in this session (plan §3.1,
word for word). Not pushed, not merged.

## 1. What changed

- **`POST /admin/drops/{dropId}/postpone {startAt, reason, approvalId?}`** + Idempotency-Key, roles ADMIN and OPS,
  two admins (ADR-013's amendment), registered before `/{action}` (`admin/router.py`).
  - **Request:** `lock_key_nowait` → replay → an unlocked peek on the DB clock (SCHEDULED, start not come, the new
    start later than the current one and meeting admin create's schedule rules) → a PENDING `DROP_POSTPONE` with
    its `start_at` → 202 `AdminApproval` (`action postpone`, `startAt`) → stored → audit `approval.requested`
    (`command`, `startAt`, `previousStartAt`) last.
  - **Approval:** `lock_key_nowait` → replay → drop `FOR UPDATE` → approval `FOR UPDATE` → the raw DB clock →
    `check_approval` → the body's `startAt` equals the request's (422 `approval.start_at` else) → no creator rule
    (the owner) → PENDING → APPROVED, the other postpone requests SUPERSEDED → `lifecycle.postpone` (409 / 422 again
    on the clock: SCHEDULED, start not come, the new start's rules; a refusal leaves the request PENDING) → the
    registrants' notices → 200 `AdminDropRow` → stored → audit `drop.rescheduled` last (both admins, both reasons,
    `previousStartAt`, `startAt`, `postponedFromStartAt`, the counts, `fundingGateSettled`).
- **The drop** (`drops/repo.py` `_MOVE_START`): stays SCHEDULED at the later `start_at`;
  `postponed_from_start_at = coalesce(…, start_at)` keeps the first start; `funding_checked_at = coalesce(…, now)`
  settles the funding gate (the owner: a drop moved by hand is never gated). **No money moves.** Joins stay open
  (`core.schedule.join_open` unchanged). The engine is unchanged: a timer for the old start finds it not due and
  re-arms at the new one; the genesis is computed at the start from the stored start.
- **Pure rule:** `core.schedule.validate_postpone` (`START_NOT_LATER`, then `validate_schedule`); no cap.
- **Notices** (`notifications.postpone_notices`, in the approval's transaction): the SMS `POSTPONED` with
  `{product, refundSantim: 0, startAt}` (the new start selects the approved "moved, the entry carries over" copy
  in `core.notices`), by the user's switches, not a nudge; DROP_POSTPONED `{startAt, previousStartAt}` in the inbox
  (`inbox.postponed_rows`). Both referenced by the approval id: one set per postpone. No event on the `drops` topic.
- **The reminder per start:** `notice_fanouts.start_at` (0023), marks per (drop, kind, start); a postponed drop's
  reminder rows take `reminder_ref` = `uuid5(drop, start ms)` (the drop while never moved, as before).
- **WS `postponed`** `{startAt, postponedFromStartAt}` on the drop's topic; the gateway's allowlist passes them.
- **Views:** `postponedFromStartAt` on `DropSummary` (and `DropDetail`), `AdminDropRow` and `MyDropRow`;
  `pendingApprovals` lists postpone requests with their `startAt`.
- **Migration 0023:** `admin_approvals` kind CHECK takes `DROP_POSTPONE`, `start_at` (ms, set exactly for it) joins
  `guard_admin_approval_write()`'s unchanged columns (otherwise 0005's, verified word for word);
  `drops.postponed_from_start_at` (ms, `< start_at`, set once by `guard_postponed_from()` on its own `BEFORE UPDATE
  OF` trigger, off the bid path); `notice_fanouts.start_at` (reminders only, backfilled) with `UNIQUE NULLS NOT
  DISTINCT (drop_id, kind, start_at)` replacing the PK. Between drops (`lock_timeout` 2 s, `drops` ACCESS
  EXCLUSIVE, refused while a drop runs or starts within 5 min); the downgrade refuses once a postpone exists.
- **Contract 0.13.32:** the B25 marks removed (the operation, `AdminApproval.action postpone` / `startAt`, the three
  `postponedFromStartAt`, `Notification.type DROP_POSTPONED`, WS `postponed`'s two fields); `postponedFromStartAt`
  required on `DropSummary` and `AdminDropRow`; re-tags to **B25a** (the gate) and **B25c** (`minRegistrations`);
  descriptions (the owner's answers, the 422 types, DROP_STARTING once per start, `smsReminders`); CHANGELOG with
  the frontend notes, sync, deploy order and per-task mark lines.
- **Docs:** ADR-013 and ADR-020 "As built (B25)"; the approvals, admin, audit, drops, lifecycle and notifications
  READMEs; `core/lifecycle.py`'s docstring; specs **B25a** (the gate and its refunds removed) and **B25c** (admin
  create refuses `minRegistrations`, with V14).
- **Two stale tests on main fixed (test only, `2fce433`, at /pm's ask):** `test_db_roles.py` (B23c's 0022 made
  `drop_readonly`'s read of `awards` column-level, plan D6: `awards` joins `BY_COLUMN`, its exact columns asserted)
  and `test_admin_drops_api.py::test_create_reset_minimum_is_10_s` (B26b `284d6f1`, 0.13.28, serves each phase
  with its `kind`, by `core.schedule.default_kinds` for phases stored without one: compared with them). Both
  failed on main `f460fdc` too (/pm confirmed); neither was a product bug.
- **After the reviews** (§4): stale reminder and postpone SMS skipped at send (`_stale`), a new-drop alert renders
  the drop's current start, the `moved_drop_gated` invariant, `fill_reminder_start()` on `notice_fanouts` (an old
  worker's mark takes the drop's start), no first start on INSERT, 0023 refuses a drop starting within 20 min and
  checks unlocked first, the approval re-checks before APPROVED and applies the stored start, the deploy order
  (worker and gateways before the API), `approval.start_at` in the contract.
- **Tests:** `test_admin_postpone_api.py` (19), `test_b25_migration.py` (7), `test_reminders.py` (+3),
  `test_invariants.py` (+1),
  `test_key_in_progress.py` (+2 cases), `test_schedule.py` (+4 groups), `test_notices.py` (+3), `test_messages.py`
  (+1), `test_b17_v2_contract.py` (C-rows, `test_no_b25_mark_left`), `test_migrations.py` (columns),
  `timed_in_verify.py` (+4), `fakes.py` (the WS sample), `test_contract_drift_cli.py` (declares its own unserved
  operation: the contract has no `x-implemented: false` operation left).

## 2. Criteria ↔ evidence (plan §5)

| Criterion | Evidence |
|---|---|
| Pure rules (later, schedule rules, 30-min boundary, no cap) | `test_schedule.py::test_validate_postpone*` (4 groups) |
| Request → 202, nothing changes, listed with `startAt` | `test_admin_postpone_api.py::test_request_then_approve_moves_the_start` |
| Approve → 200, SCHEDULED, new start, first start; a second postpone keeps the first | `::test_request_then_approve_moves_the_start`, `::test_second_postpone_keeps_the_first_start` |
| Own approval 409, another start 422 (stays PENDING), one pending per admin, superseded/used/expired 409, wrong command or malformed id 422 | `::test_approval_rules` |
| The creator may approve (no D29) | `::test_the_creator_may_approve` |
| Only SCHEDULED (DRAFT, LIVE, CANCELLED, POSTPONED → 409) | `::test_only_a_scheduled_drop` (4) |
| Earlier/same → 422 `start_not_later`; a year on → 202; too soon → 422 `start_too_soon`; passed → 409; reason PII/short 422; FINANCE 403; unknown 404 | `::test_refusals` |
| Checked again at the approval on the DB clock, request stays PENDING | `::test_checked_again_at_the_approval` |
| Replays of the 202 and the 200, applied once | `::test_replay_returns_the_stored_answer` |
| No money moves | `::test_no_money_moves` (ledger, wallets, counters, registrations unchanged; no `ENTRY_FEE_REFUND`) |
| Every ACTIVE registrant told: inbox params, SMS by switches with the new copy, `/me/notifications` | `::test_registrants_are_told` |
| WS `postponed` payload (schema), no `drop.postponed` event, audit rows | `::test_outbox_and_audit`, `::test_second_postpone_keeps_the_first_start` |
| The 30-minute rule at the approval (422 `start_too_soon`, stays PENDING) | `::test_a_start_that_came_too_close_is_refused_at_the_approval` |
| A moved drop under `minRegistrations` starts at its new start: no gate, no refund, invariants clean | `::test_a_moved_drop_starts_without_the_funding_gate` |
| A moved drop that was gated is reported | `test_invariants.py::test_detects_a_moved_drop_that_was_gated` |
| A stale reminder or postpone SMS isn't sent | `test_reminders.py::test_the_old_starts_reminder_is_not_sent_after_a_postpone`, `::test_a_postpone_sms_for_a_start_moved_again_or_a_cancelled_drop_is_not_sent` |
| Joins stay open; the gate's POSTPONED answers JOIN_CLOSED | `::test_joins_stay_open` |
| Engine re-arms at the new start; gate settled; genesis from the stored start | `::test_engine_after_postpone` |
| `postponedFromStartAt` on the views | `::test_views_carry_the_first_start` |
| The new start's reminder, own rows, no duplicate on re-runs | `test_reminders.py::test_postponed_drop_gets_a_reminder_for_its_new_start` |
| 0023: kinds/start CHECKs, the bound start, the first start set once (none on INSERT), fan-out per start (an old worker's mark filled), the functions hardened, refused while a drop runs, backfill, downgrade (and refused after a postpone) | `test_b25_migration.py` (7), `test_migrations.py` (3) |
| `lock_key_nowait` first (KeyBusy 503) | `test_key_in_progress.py[admin-postpone-request]`, `[admin-postpone-approve]` |
| Copy and channels | `test_notices.py::test_postpone_copy_*`, `::test_postpone_channels_follow_the_switches` |
| WS fields through the gateway and the schema | `test_messages.py::test_trim_keeps_the_postpones_start`, `test_ws_times.py` (sample) |
| Contract marks, bodies | `test_b17_v2_contract.py`, the B05 checker in the API tests, `make openapi` |

## 3. Runs (at the owner's word, 30 Nov 2026: no `make gate`, `make perf` or `make verify`)

On AC power (load 9–11 while other work ran on the machine). `python -m tools.timing_scan` flags nothing unlisted.
- **`make check`** on `72d6a18` (the final code; `51ab523` changes only the CHANGELOG): **4,488 passed**, 1
  skipped; ruff, mypy, import-linter clean (6 kept, 0 broken). Earlier on `c8e81d7`: the same.
- **New and changed slow files, after every review fix** (all pass): `test_admin_postpone_api.py` 19,
  `test_b25_migration.py` 7, `test_reminders.py` 10, `test_migrations.py` 3 (45 in one run on `72d6a18`'s code);
  `test_invariants.py` 51; `test_key_in_progress.py -k postpone` 2; `test_b17_v2_contract.py`.
- **After the first review fixes** (`97820ad`): the B25 files above plus `test_notifications.py`,
  `test_inbox_notices.py`, `test_admin_lifecycle_api.py`, `test_invariants.py`: **274 passed**, 0 failed.
- **The existing slow files B25 reaches** (admin lifecycle/drops, drops, notifications, inbox ×3, engine lifecycle,
  my drops, join, cancel refunds, results, winners, contract checks B05/B07/B08 WS/B10/B19a/B23a, routes): **445
  passed, 1 failed**: `test_admin_drops_api.py::test_create_reset_minimum_is_10_s`, **pre-existing** (B26b
  `284d6f1` serves `kind` on phases; the B26a test still expected phases without it). **Fixed in `2fce433`.**
- **`test_db_roles.py::test_every_table_has_explicit_grants` failed, pre-existing:** B23c's 0022 made
  `drop_readonly`'s SELECT on `awards` column-level, and the test (unchanged since B22a) expected the table grant.
  **Fixed in `2fce433`.** After the fix: `test_db_roles.py` + `test_admin_drops_api.py` **171 passed**, 0 failed;
  `ruff check .` and `ruff format --check .` clean.
- **Contract:** `make openapi` drift OK ("marks per task: B21h 1, B23f 1, B25a 5, B25c 2, B26c 4");
  `test_b17_v2_contract.py` passes.
- **`make gate DRY=1`** (the selection only): 47 changed paths; slow tests **174 of 182 files, 2,865 of 2,903
  tests** (0023 touches `drops`: nearly every slow test); perf paths `app/modules/lifecycle/{interface,service}.py`,
  `app/modules/live/messages.py`, `0023`; **19 perf tests**.
- **Owed:** **`make gate`** (the selection above) and **`make perf AB=main`** (the 19 perf tests). Expected
  neutral: no bid statement names the new column (`_LOCK_BID` unchanged; `_COLS` and `_LOCK_LIFECYCLE` read one
  more column), the new trigger is `BEFORE UPDATE OF postponed_from_start_at` (no bid sets it), the bid path pays
  two more row CHECKs on `drops` (NULL-passing), and the gateway's allowlist gained two keys.

## 4. Reviews

Panel (the lead's scope): concurrency-clock, ledger-money, security-privacy, contract-keeper, all read-only (no
test run alongside a slow run). **No BLOCKER open; the one MAJOR is fixed.**

- **ledger-money** (on `d65ef26`): 0 BLOCKER, 0 MAJOR, 3 MINOR, 5 NIT. No money moves in a postpone; `_MOVE_START`
  keeps the first start and settles the gate; the gate and the approval serialise on the drop row; a cancel after a
  postpone refunds once; the readers of POSTPONED are unaffected; integer santim.
  - **Fixed:** MINOR 1 (invariant `moved_drop_gated`, with its detection test), MINOR 2 (a moved drop's real start
    under `minRegistrations`: no gate, no refund, invariants clean), NIT 1 (approve before T−30 while the gate
    exists: contract and CHANGELOG), NIT 5 (`apply_command`'s explicit cancel branch).
  - **Left:** MINOR 3 (a race test, approval vs gate): correct by construction (both `FOR UPDATE` on the drop row,
    each re-checks under it) and moot once B25a removes the gate; a row for B25a. NIT 2 (the moved SMS follows
    `smsReminders`; plan D13, the owner's phase-2 row 1929–1934 already asks), NIT 3 (a free entry's "it isn't
    refunded": the owner-approved copy), NIT 4 (`postponedFromStartAt` in the finance report): rows.
- **security-privacy** (on `d65ef26`): 0, 0, 3 MINOR, 4 NIT. The two-admin rule and "the requested start only"
  hold; reasons never reach users; the guards keep 0005's hardening; no PII in rows or logs.
  - **Fixed:** MINOR 1 (an old start's reminder skipped at send), MINOR 2 (a postpone SMS moved again or of a
    cancelled drop skipped at send; a new-drop alert renders the current start), MINOR 3 (0023's functions
    hardened, tested), NIT 1 (the stored start applied), NIT 2 (no first start on INSERT), NIT 3 (ADR-013 says
    what the database binds).
  - **Left:** NIT 4 (a DB link from `drops.start_at` to the approval): plan D10, as the reviewer said.
  - **Noted:** no cap means two admin tokens can repeat the SMS fan-out (the owner's answer).
- **contract-keeper** (on `d65ef26`): 0, **1 MAJOR**, 5 MINOR, 7 NIT. Drift OK; the implementation matches; not
  breaking; no contract request asked for this (F11c, F25b, F27, F29, F43b are unblocked on drop-frontend's side).
  - **Fixed:** MAJOR 1 (the deploy order: migrate, then the worker and the gateways, then the API; no postpone
    until every process runs 0.13.32), MINOR 2 (the sync note: no marked operation or WS property left; the
    drop-frontend tests that pin B25 marks), MINOR 3 (0023 refuses a drop starting within 20 minutes), MINOR 4
    (`approval.start_at` in the contract, asserted), MINOR 5 (`smsReminders` once per start), MINOR 6 (the
    uncommitted fixes committed; the send-time skip in the contract), NITs 7–12.
  - **Left:** NIT 13 (more wording pins in `test_no_b25_mark_left`).
- **concurrency-clock** (on `97820ad`): 0, 0, 4 MINOR, 5 NIT. Lock order, the raw clock (no floor on a SCHEDULED
  drop), the engine's re-arm, joins' `FOR SHARE`, idempotency, the reminder per start and the migration's locking
  checked correct; three of its findings were already fixed by `97820ad`.
  - **Fixed:** MINOR 1 (an old worker's reminder mark takes the drop's start; a rollback after the first postpone
    is forward-fix only, documented), MINOR 3 (the 30-minute rule at the approval, tested), NIT 1 (re-checked before
    APPROVED), NIT 2 (the postpone's own too-soon message), NIT 3 (0023 checks unlocked first), NIT 5 (an
    unapprovable request holds the slot: documented).
  - **Left:** MINOR 2 (how long the approval holds the drop row while it writes N notices: unmeasured; a perf test
    at 5k/20k registrants, and the worker-side fan-out if it is long) and MINOR 4 (race tests: approval vs the
    engine's start, vs a join): hardening, after the features (the owner, 30 Nov 2026); rows in §7. NIT 4
    (`seen_ms` from unloaded runs): owed with `make gate`.
- No reviewer re-read the fixes.

## 5. Decisions
Plan §2 D1–D14 (the owner's standing approval) and §3.1 (the owner's answers, word for word): no cap; no creator
rule; postponed drops skip the funding gate; the SMS copy approved.

## 6. Deviations from the plan
- `postpone(conn, drop, now, start_at)` takes no `CommandContext` (it used none); the router builds the audit, and
  passes the approval's stored start.
- The 422 for another `startAt` than the request's has `errors[].type` `approval.start_at` (the plan named only
  the 422).
- From the reviews: the send-time skip of stale rows, the new-drop alert's current start, the `moved_drop_gated`
  invariant, `fill_reminder_start()`, the INSERT guard, 0023's 20-minute window and unlocked pre-check, the deploy
  order.

## 7. Board changes for the merge

The project-lead's close (mode `close B25`, text only: it edited no file; /pm applies it after the merge). `<merge>`
is the merge commit's sha. Main moved to `f460fdc` (B28's spec only) after B25 branched; the branch merges cleanly.

### 7.1 The merge commit

```
git merge --no-ff task/B25 -m "Merge task/B25: the two-admin postpone (B25 part 1; O6, ADR-013's amendment, ADR-020): POST /admin/drops/{dropId}/postpone {startAt, reason, approvalId?} + Idempotency-Key, ADMIN and OPS, lock_key_nowait first; the request → 202 AdminApproval (action postpone, startAt; nothing changes), another admin's same startAt and own reason → 200 AdminDropRow under the drop row FOR UPDATE then the approval, on the raw DB clock, re-checked before APPROVED (SCHEDULED, start not come, later than the current start, admin create's schedule rules with the 30 minutes; a refusal leaves the request PENDING; 422 approval.start_at for another start); the drop stays SCHEDULED at the stored start, postponed_from_start_at keeps the first start, funding_checked_at settles the T−30 gate (a moved drop is never gated; invariant moved_drop_gated); no money moves, joins stay open, the engine re-arms at the new start; DROP_POSTPONED inbox rows {startAt, previousStartAt} and the approved POSTPONED SMS (by smsReminders, not a nudge, skipped at send if moved again or cancelled) written in the approval's transaction, one set per postpone; WS postponed {startAt, postponedFromStartAt}; postponedFromStartAt on DropSummary/DropDetail, AdminDropRow and MyDropRow; the T−15 reminder once per start (notice_fanouts.start_at, fill_reminder_start()); migration 0023 (admin_approvals DROP_POSTPONE with start_at bound by 0005's guard, drops.postponed_from_start_at set once, notice_fanouts per start; between drops: refused while a drop is live, paused or starts within 20 min; no downgrade after the first postpone); contract 0.13.32 (patch, not breaking; no ErrorCode, flag or golden change; the B25 marks gone, re-tagged to B25a (5) and B25c (2); deploy order: migrate, the worker and the gateways, then the API); the owner's answers (1 Dec 2026): no cap, any second admin approves, postponed drops skip the gate, the SMS draft approved; specs B25a (the gate and its refunds removed) and B25c (admin create refuses minRegistrations, with V14); two stale tests that failed on main fixed, test only (test_db_roles: B23c's 0022 awards column grant; test_create_reset_minimum_is_10_s: B26b's phase kinds); review fixes (contract-keeper MAJOR 1, MINOR 2-6, NITs 7-12; security-privacy MINOR 1-3, NITs 1-3; ledger-money MINOR 1-2, NITs 1 and 5; concurrency-clock MINOR 1 and 3, NITs 1-3 and 5), none re-read (make gate: 174 of 182 slow files, 2,865 of 2,903 tests, and make perf AB=main, 19 perf tests, owed at the owner's word, 30 Nov 2026)"
```

### 7.2 BACKLOG

**§1:** one new row, at the end of §1 after B23b's row:

```
- [ ] **B25** — reviews on `d65ef26` (ledger-money, security-privacy, contract-keeper) and `97820ad`
  (concurrency-clock): ledger-money 0 BLOCKER, 0 MAJOR, 3 MINOR, 5 NIT; security-privacy 0, 0, 3 MINOR, 4 NIT;
  contract-keeper 0, 1 MAJOR, 5 MINOR, 7 NIT; concurrency-clock 0, 0, 4 MINOR, 5 NIT (three of its findings already
  fixed by `97820ad`).
  - **Fix:** `97820ad` (ledger MINOR 1: invariant `moved_drop_gated`; MINOR 2: a moved drop's start under
    `minRegistrations` (no gate, no refund); NITs 1, 5. security MINOR 1–3: a stale reminder or postpone SMS
    skipped at send, a new-drop alert shows the current start, 0023's functions hardened; NITs 1–3. contract MAJOR 1:
    the deploy order; MINOR 2–6; NITs 7–12), `72d6a18` (concurrency MINOR 1: `fill_reminder_start()`; MINOR 3: the
    30-minute rule at the approval; NITs 1–3, 5), `51ab523` (CHANGELOG: the rollback after the first postpone,
    MINOR 1's note). No reviewer re-read the fixes.
  - **Runs:** `make check` on `72d6a18` 4,488 passed, 1 skipped (ruff, mypy, import-linter clean); the new and
    changed slow files after every fix: 45 in one run on `72d6a18`, `test_invariants.py` 51,
    `test_key_in_progress.py -k postpone` 2; after the first fixes (`97820ad`) 274 passed; the existing slow files
    B25 reaches 445 passed, 1 failed (pre-existing, B26b's); `make openapi` drift OK. The two pre-existing reds
    (B23c's 0022 in `test_db_roles.py`, B26b's `kind` in `test_create_reset_minimum_is_10_s`) are fixed on the
    branch, test only (`2fce433`): the two files 171 passed. `make gate DRY=1`:
    47 changed paths, 174 of 182 slow files, 2,865 of 2,903 slow tests, 19 perf tests. AC power, load 9–11 (other
    work running): no timing judged.
  - Merged `<merge>`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
  - **Left:** ledger MINOR 3 (race test, approval vs the gate: §4 B25a), NIT 2 (§4 No task yet, the
    `smsReminders` row), NIT 3 (§4 No task yet), NIT 4 (§4 B25c); security NIT 4 (a DB link from
    `drops.start_at` to the approval: plan D10, as the reviewer said; no row); contract NIT 13 (§4 B25a);
    concurrency MINOR 2 and 4 (§4 B12c), NIT 4 (§3)
```

**§2:** one new row, after the 0.13.31 sync row:

```
- [ ] drop-frontend syncs contract 0.13.32 (B25 part 1, merged `<merge>`, after B23b's 0.13.31). Not breaking: one
  operation, one enum value and the fields that carry the first start are built as declared (the drop staying
  SCHEDULED was 0.13.0's breaking part); no `ErrorCode`, golden or flag change; migration 0023. **The owner's
  answers** (1 Dec 2026, at B25's gate, word for word): the cap → "No cap"; cancel's creator rule → "No, any 2nd
  admin (Recommended)"; the funding gate → "Postponed drops skip it (Recommended)"; the SMS → "Approve the draft
  (Recommended)". **Admin (V14):** `POST /admin/drops/{dropId}/postpone {startAt, reason, approvalId?}` +
  Idempotency-Key, ADMIN and OPS, two different admins: 202 `AdminApproval` (`action: postpone`, `startAt`); then
  another admin sends the same `startAt`, a reason of their own and the `approvalId` → 200 `AdminDropRow`. 409
  `NEEDS_APPROVAL` / `INVALID_STATE`; 422 `approval.start_at`, `guardrail.start_not_later`,
  `guardrail.start_too_soon` (checked again at the approval; the request stays PENDING); 503 `KeyBusy`. Until
  B25a, approve before T−30 for a drop that may not fund. `AdminDropRow.postponedFromStartAt` is required (null
  unless moved), and `pendingApprovals` lists postpones with their `startAt`. **Mini-app:**
  `DropSummary`/`DropDetail.postponedFromStartAt` required; `MyDropRow.postponedFromStartAt` set (V3/V8 "Moved to
  …"; the drop stays SCHEDULED, in upcoming, open to joins). WS `postponed` with `startAt` and
  `postponedFromStartAt` means an admin moved the drop and it doesn't end (V5: show the new countdown); without
  them it is the funding gate's stop and refund (until B25a). `Notification.type DROP_POSTPONED`
  `{startAt, previousStartAt}`, one per postpone (V9). DROP_STARTING goes once per start. **SMS:** the approved en
  line; the am draft goes to M6. **Sync:** `postponedFromStartAt: string | null` required on `DropSummary` and
  `AdminDropRow`. The B25 rows leave the marks table; the re-tagged rows read B25a (5) and B25c (2). **No marked
  operation and no marked WS property is left** (only `AdminPhase.kind`, B26c, is `x-implemented: false`), so
  `packages/api/src/implemented.test.ts` and `scripts/sync-contracts.test.mjs`, which pin B25 marks or need a
  marked operation, need synthetic marks (as 0.13.9, 0.13.10 and 0.13.12 asked). Every `DropSummary`/`AdminDropRow`
  mock and fixture needs `postponedFromStartAt` (`null` is fine); the admin mock can serve the 202/200.
  **Requests:** none asked for this; F11c, F25b, F27, F29 and F43b are unblocked on drop-frontend's side
  (contract-keeper). **Retires** (once the server answers 0.13.32): the "postpone path isn't served" note; V14's
  postpone stub. **Deploy:** migrate 0023 between drops (refused while a drop is LIVE or PAUSED or starts within
  20 min), then the worker and the gateways together, then the API; no postpone until every process runs 0.13.32.
  Until every API does, `DropSummary`/`AdminDropRow` can come without `postponedFromStartAt`, and the postpone path
  answers 401/403/422 from the old `/{action}` route: keep the fallback until then. Told: <who, date> — B25 report
  §1, §4, CHANGELOG 0.13.32 — before V14's postpone or V3/V5/V8/V9 read a moved drop
```

**§3:** five new rows, after B23b's two rows:

```
- [ ] **B25** (merged `<merge>`): `make gate` owed at the owner's word (30 Nov 2026).
  - **Selection:** `make gate DRY=1` on the branch (47 changed paths): 174 of 182 slow files, 2,865 of 2,903 slow
    tests. 0023 is a new migration on `drops` (and `admin_approvals`, `notice_fanouts`), which reaches nearly every
    slow test. Perf paths: `app/modules/lifecycle/{interface,service}.py`, `app/modules/live/messages.py`,
    `migrations/versions/0023_admin_postpone.py`: the row below.
  - **Known reds:** none left. B23c's (`test_db_roles.py`) and B26b's (`test_create_reset_minimum_is_10_s`)
    pre-existing reds are fixed by B25 (`2fce433`, test only).
  - **Gate command:** `make gate DIFF=<merge>^1..<merge>`, or the combined `make gate DIFF=c6e974d..<merge>`
    (which also covers the rows from B21d's to B23b's and B27c's).
  - **Ran instead:** see B25's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B25 report §3 — before the demo
- [ ] **B25** (merged `<merge>`): `make perf AB=main` **required, owed** (the owner, 30 Nov 2026): 0023 alters
  `drops`, a bid-transaction table (B13d: every perf test, 19), and `app/modules/lifecycle` and
  `app/modules/live/messages.py` are perf paths (B13). Expected neutral: no bid statement names the new column
  (`_LOCK_BID` unchanged; `_COLS` and `_LOCK_LIFECYCLE` read one more); the new trigger is `BEFORE UPDATE OF
  postponed_from_start_at`, which no bid sets; the bid's UPDATE pays two more NULL-passing row CHECKs on `drops`;
  the gateway's allowlist gained two keys. It must show `test_bid_tx_p95_under_5ms_at_200_per_s`,
  `test_bid_http_p95_reported` and the join's drop hold in line with main. **Reusing the A/B:** the quiet slot's
  `make perf AB=788b43c` on main after `<merge>` measures B25 too, and a neutral result closes this row; otherwise
  `make perf AB=<merge>^1` (B25 alone). AC power, `make dev` stopped, alone, after the gate — B25 report §3 —
  before the demo
- [ ] **B25's timed entries:** the four `tests/meta/timed_in_verify.py` entries B25 added carry worst-seen times
  from unloaded runs ("1 Dec 2026, unloaded: B25 ran no loaded make verify"). Re-measure with the owed full
  verify: `DROP_MEASURE_DEADLINES=1 make verify`, then `python -m tools.timing_scan --measured`; widen any bound
  less than 4× the loaded worst — B25 concurrency-clock NIT 4 (left), report §4 — with the owed full `make verify`
  (B18's row), before the demo
- [ ] **B25 on the dev stack** (/pm, at the merge; drop-frontend uses the stack): first check that no drop is LIVE
  or PAUSED or SCHEDULED within 20 minutes, because 0023 refuses then (`make seed-drop` leaves a LIVE drop: let it
  end). A running `make dev` reloads the worker, the gateways and the API together, and migrates only when it
  starts (B27b). So: merge, then `make migrate` at once (the reloaded code fails on `postponed_from_start_at`
  until 0023 is in, for seconds); or stop `make dev`, merge, and run `DEV_TLS=1 make dev`, which migrates first —
  CHANGELOG 0.13.32's deploy order — at the merge
- [ ] **B25, at its first staging deploy:** migrate 0023 between drops (`lock_timeout` 2 s, ACCESS EXCLUSIVE on
  `drops` and `notice_fanouts`; refused while a drop is LIVE or PAUSED or starts within 20 minutes; on 55P03,
  retry), then the worker and the gateways together, then the API; no postpone until every process runs 0.13.32.
  To undo: roll the code back first, then downgrade. This works only before the first postpone: after it the
  downgrade refuses, so the only way out is a forward fix; let pending requests expire first. Into
  `docs/runbooks/` with the owner's runbook review (B12 criterion 3) — CHANGELOG 0.13.32's deploy order,
  contract-keeper MAJOR 1, concurrency-clock MINOR 1 — before B25 reaches staging (B28's first deploy)
```

**§4:**
- **Remove `### B25` and its ten rows.** Nine are done by B25 (plan §7): the two-admin flow (1543), the migration
  (1545), the approver's reason, re-check and requested start (1548), the `pendingApprovals` description (1551), the
  owner's call (1556, answered: plan §3.1), stays SCHEDULED with joins open (1560), the DROP_POSTPONED inbox row
  (1562), the new start's reminder (1571), `lock_key_nowait` (1575). The lockstep row (1554) moves to `### B25c`.
- **New `### B25a`**, where `### B25` was:

```
### B25a

- [ ] The refund trigger: with the gate gone a postponed drop refunds nothing (O6), so an `ENTRY_FEE_REFUND`
  belongs to a cancelled drop only. A trigger on `ledger_entries` needs a new migration on a bid-transaction table
  (B13d: every perf test) — plan O6, B25 spec; moved from ### B12c at B25's close (B25a spec Scope) — B25a (its
  part 2 if split), or back to B12c
- [ ] `tests/integration/test_gateway_live.py::test_snapshot_by_status[POSTPONED]` races the engine's funding gate.
  The drop is created 29 min before its start, inside T−30, and `tests/_bidders.make_bidders` inserts the
  registration in SQL, so it can land after the gate postponed and refunded nobody: `registeredCount` 1, wanted 0.
  Seen once under load on `a1544d2`, 28 Nov 2026. With the gate gone POSTPONED is no longer produced: keep the case
  for an old row or drop it — B21g report §3, §7; B25 plan D14 (left for B25a); moved from ### No task yet at B25's
  close — B25a (it edits that test), or before the owed `make gate` (§3) if it fails there
- [ ] A race test for the postpone's approval against the funding gate. Both take the drop `FOR UPDATE` and each
  re-checks under it, so it is correct by construction, and the test is moot once the gate goes; write it only if
  B25a's plan keeps the gate for some drops — B25 ledger-money MINOR 3 (left), report §4 — B25a's plan
- [ ] B25 plan §4's doc conflicts for B25a's plan.md: TDD §0 row 1, §3.2 and `:510` vs `:184` (v1.4 rows); PRD §9;
  the 30-minute rules for publish, admin create's `registrationOpensAt` and the postpone's new start; and the
  gate's SMS copy "Join again for the new time" (`app/core/notices.py`, the gate's lines, kept by B25 beside the
  new "moved" line), which goes with the gate's notice — B25 plan §4 conflicts 1, 2, 4, 6 — B25a (its Scope names
  the TDD, PRD, ADR-003 and the minimum-lead question)
- [ ] More wording pins in `test_no_b25_mark_left` (`tests/contract/test_b17_v2_contract.py`), added when B25a
  removes its own marks from the same file — B25 contract-keeper NIT 13 (left), report §4 — B25a
```

- **New `### B25c`:**

```
### B25c

- [ ] Admin create's request changes (B26c refuses `maxDurationS`, B25c refuses `minRegistrations`) land in
  patches together with drop-frontend's V14 admin console — B17 contract-keeper (lockstep); moved from ### B25 at
  B25's close — B26c first, then B25c. B26c's plan may fold B25c only once B25a is merged: while the gate exists,
  admin create needs `minRegistrations`
- [ ] `postponedFromStartAt` in the finance report: `app/modules/reports` doesn't carry a moved drop's first start
  — B25 ledger-money NIT 4 (left), report §4 — B25c (it changes `reports` as a reader of `min_registrations`), or
  the next task that changes the finance report
```

- **`### B26c`:** no row (B26b's stale `kind` test is fixed by B25, `2fce433`).

- **`### B12c`:** remove the `ENTRY_FEE_REFUND` trigger row (moved to B25a) and add two rows:

```
- [ ] How long the postpone's approval holds the drop row while it writes its notices (DROP_POSTPONED and SMS rows
  in 500-row chunks in the approval's transaction, plan D2) is unmeasured. Add a `perf` test at 5,000 and 20,000
  ACTIVE registrants (the hold, and a join's wait behind it). If the hold is long, move the notices to the worker
  with a fan-out mark, as the reminder does — B25 concurrency-clock MINOR 2 (left: hardening after the features,
  the owner, 30 Nov 2026), report §4, plan §8 — B12c, before launch
- [ ] Race tests for the postpone's approval against the engine's start (the old start falls due while the
  approval holds the drop row) and against a join (`FOR SHARE` before the start): correct by construction,
  untested — B25 concurrency-clock MINOR 4 (left), report §4 — B12c (`tests/concurrency/`), before the pilot
```

- **`### No task yet`:** remove the `test_gateway_live.py::test_snapshot_by_status[POSTPONED]` row (moved to
  B25a) and the row "Two specs' Gates still say `make verify` (B22, B25; …)" (B25's plan settled it: `make gate`,
  owed; B22 is parked; B25a's and B25c's specs say `make gate`). Edit the `smsReminders` row: after "written into the
  contract in 0.13.29", insert "; since 0.13.32 the admin postpone's moved SMS too (plan D13; B25 ledger-money
  NIT 2)". Add:

```
- [ ] A free entry's postpone SMS says "it isn't refunded" (the owner-approved en line in `core.notices`), which
  reads oddly when nothing was paid. Add a variant without the refund clause, or keep it — B25 ledger-money NIT 3
  (left: the owner's approved copy), report §4 — the owner, at M6's copy review (with the am draft)
```

### 7.3 README "Next up" and B25's Done line

```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 1 Dec 2026, main `<merge>` (contract 0.13.32, migration head 0023; next 0024). M1 built: the owner's
AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c (V14). M3: B25a (the gate), B25c (V14),
B23f (the photo). Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** [B28](B28/spec.md) — the Render deploy kit, implementing (own session, worktree `b28-3013ca`)
- **Next:** [B25a](B25a/spec.md) part 1 — the engine's T−30 gate and its refunds removed, POSTPONED no longer
  produced (M, ~2 h + gates; split at its scope). The owner's order (B25's part 2); a money-path change, perf.
- **Then:** [B21j](B21j/spec.md) — the in-progress rule on the leave and the top-up (020 in full), with perf;
  B25a part 2 (publish's and admin create's T−30 rules, the refund trigger, 0024), if split. One contract bump at
  a time.
- **Not to pick yet:** [B26c](B26c/spec.md), then [B25c](B25c/spec.md) — with V14 (on hold; B25c after B25a);
  [B23f](B23f/spec.md) — after the media answer; [B16f](B16f/spec.md) — when something reads delivery state.
- **Alongside, own session:** B28 (in flight) beside B25a: deploy files and the runbook vs the engine, `lifecycle`
  and the contract; no migration or contract bump in B28 (assumed); risk: `app/shared/config.py` if both touch it.
- **Your asks:** B25's merge; B25a's gate (the gate's refunds go; the minimum lead for publish and the postpone);
  0.13.32 to drop-frontend (two of its tests need synthetic marks); where DROP's media lives → B23f, staging;
  `make sms-test STATUS_AFTER=20 LOCALE=am|om`; the SMS budgets, staging token; one quiet slot: `make gate
  DIFF=c6e974d..<merge>`, then `make perf AB=788b43c` (B22g…B25); B16b's M1; B21j's D1; wrong-try recount; rule 2,
  PRD; `endedAt`; join burst; KYC; `.env`. FYI: `smsReminders`, the free-entry SMS line (M6).
- **Owed before launch:** §3 — demo: gates B21d…B25 and B27c, perf B20b…B20d, B26b, B22e, B16b, B22g, B23c, B23b,
  B25, B25's timed entries, full verify, rule 2/11, PRD, B27b's `make dev`; hosted phone demo: B16b's am/om sends;
  staging: deploys, 0017, 0020–0023 (`MEDIA_HOST`), break count; paid production: B20e, KYC; pilot: B18 A/B, B21a
  knee; launch: B12, B16b's M1 share.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.32 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.31 told, 0.13.32 at the merge); V5 → B21's deploy; V14 → B26c, B25c; AfroMessage's sender-name
  approval → production SMS; the media host (owner, ops) → B23f and staging.
```

B25's Done line, under the `**Status:**` line of `docs/tasks/B25/spec.md`:

```
Done: merged into main `<merge>` (1 Dec 2026): part 1, the two-admin postpone (contract 0.13.32, migration 0023).
Its goal's "the automatic funding gate goes" is [B25a](../B25a/spec.md)'s; admin create's `minRegistrations` is
[B25c](../B25c/spec.md)'s. Its Gates' `make verify` reads `make gate` (plan header), owed with `make perf AB=main`
(BACKLOG §3).
```

### 7.4 Other points

- **B26c depends on B25a and B25c:** B25c waits for B25a (while the gate exists, admin create needs
  `min_registrations`) and for B26c (lockstep: B26c first). B26c's plan can fold B25c only if B25a has merged.
  B26c's spec Status line says "B25's lockstep row: B26c first, then B25": it should read "### B25c's lockstep row
  … then B25c".
- **Tell B28's session:** 0023 joins §3's staging rows: migrate between drops (refused while a drop is live, paused
  or starts within 20 minutes), then the worker and the gateways, then the API; after the first postpone a rollback
  is a forward fix only.
- **The two known reds are fixed here** (test only, `2fce433`): `test_db_roles.py` (B23c's 0022) and
  `test_admin_drops_api.py::test_create_reset_minimum_is_10_s` (B26b `284d6f1`); the quiet slot's `make gate` won't
  show them.
- **The B25a split** (the lead's proposal): part 1 (B25a, M, ~2 h + gates, perf, no migration): the engine's gate
  and its refunds, POSTPONED no longer produced (`GET /drops`, `DropStatus`, WS `postponed` marks), the worker's
  `drop.postponed` notice only for old events, the `test_gateway_live` row, the docs. Part 2 (proposed B25d, S–M):
  publish's and admin create's T−30 rules with the minimum-lead question (2 marks), plus the `ENTRY_FEE_REFUND`
  trigger (0024 on `ledger_entries`, every perf test). B25c then depends on part 1 only.
- **No cap means repeated SMS sends** (security-privacy): the owner's answer, no row; an alert on repeated postpones
  would fit B12a if wanted.
- **The dev stack:** 0023 refuses while the seed LIVE drop runs; check before the merge, and tell drop-frontend's PM
  if they are mid-test on the stack.

### 7.5 Close summary

```
BACKLOG: +14 rows (§1 B25; §2 the 0.13.32 sync; §3 B25 gate, B25 perf, B25's timed entries, B25 on the dev stack,
  B25 at its first staging deploy; §4 B25a +3 new, B25c +1, B12c +2, No task yet +1), 3 moved (B25 lockstep
  → B25c; B12c ENTRY_FEE_REFUND → B25a; No task yet test_gateway_live → B25a), 1 edited (No task yet smsReminders),
  10 removed (### B25's 9 done rows, the No task yet Gates row)
NEW TASKS: none from the close (B25a and B25c specs written by B25); proposed split B25d (B25a's part 2), no spec
NEXT: B25a part 1 — the engine's T−30 gate and its refunds removed, POSTPONED no longer produced · M (~2 h + gates)
  · why: the owner's order (features first; B25's part 2) · start: /task B25a
THEN: 1. B21j — ready, request 020 in full (perf owed at the owner's word)  2. B25d (proposed), or B26c then B25c
  when V14 resumes
ALONGSIDE: B28 — in flight in worktree b28-3013ca; risk: app/shared/config.py
ASKS FOR THE OWNER: merge task/B25; B25a's plan gate (the gate's refunds go; the minimum lead); one quiet slot
  (make gate DIFF=c6e974d..<merge>, then make perf AB=788b43c); the free-entry postpone SMS line at M6
  (/pm: 0023 on the dev DB, then tell drop-frontend 0.13.32)
DRIFT: README Next up names B25 → the replacement above; B26c's spec Status line → "### B25c's lockstep row";
  BACKLOG's Gates row and B12c's refund-trigger row → removed/moved above; worktree magical-yalow-bd54ca (merged
  branch claude/b21a-2944b9) → git worktree remove at /pm's word
```
