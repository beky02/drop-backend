# B25a report — no funding gate (part 1): the engine's T−30 gate and its refunds removed

Branch `task/B25a`, cut from main `8e62fa2` and rebased onto main `55d7749` (B29 merged: contract 0.13.33) before
the contract edit, in worktree `b25a-fe5fae`, started by /pm in chain mode. Contract **0.13.34** (patch, not
breaking); **no migration** (head stays 0023); no golden file, `ErrorCode` or flag. Plan auto-approved under **the
owner's standing approval (27 Nov 2026)**; the money rule is the owner's own **O6** (approved 1 Dec 2026, B25 plan
§3.1). Not pushed, not merged.

**Said at the gate (a money-path change):** the funding gate's `ENTRY_FEE_REFUND`s go. A drop with fewer than
`min_registrations` ACTIVE registrations now starts at its time and keeps its entry fees; one with no bids ends
NO_WINNER and refunds nothing. Only a cancel refunds (entry fees and BALANCE bid fees, unchanged).

## 1. What changed

- **The gate goes** (`app/core/lifecycle.py`, `app/modules/lifecycle`): `FUNDING_GATE_LEAD_MS`, `gate_due`,
  `gate_outcome`, `GateOutcome`, `_gate`, `check_funding`, `_gate_at` and the `"gate"` action (`Action`,
  `_ACTIONS`) removed. `start_drop` starts a SCHEDULED drop at or past its start whatever its registrations (it
  touches no registration, wallet or ledger row). `due_work` lists starts, closes and `phase.soon` only; its query
  horizon loses the +30 min (`drops.due_work` no longer reads `funding_checked_at`). The engine itself is
  unchanged but for its docstring.
- **Only a cancel refunds:** `_refund_drop` loses its `with_bids` switch (the cancel always refunded the bid fees
  too); nothing else books an `ENTRY_FEE_REFUND`.
- **POSTPONED is no longer produced.** It stays a status and SCHEDULED → POSTPONED a transition in
  `core.lifecycle` (the mirror of 0005's `guard_drop_status`, plan D3); every reader keeps the old rows.
- **`drops`:** `mark_gate_checked`, `mark_postponed` (repo, service, interface) removed; the lifecycle lock no
  longer reads `funding_checked_at`; the postpone's `_MOVE_START` no longer writes it (B25's bridge), and its audit
  row loses `fundingGateSettled`.
- **The schedule's lead** (plan D2): `core.schedule.MIN_START_LEAD_MS = 15 min` for admin create's `startAt`,
  publish's own 409 and its re-check, and a postpone's new start (request and approval);
  `REGISTRATION_AFTER_FUNDING_GATE` removed (registration only before the start). Messages say 15 minutes.
- **Invariants:** `moved_drop_gated` keeps its status half (a moved drop is never POSTPONED) and drops its
  `funding_checked_at IS NULL` half (plan D4); `postpone_refund_missing` and `refund_without_cancel` keep their
  POSTPONED clauses for old rows (comments say so). **New after review:** `postponed_without_gate` (a POSTPONED
  drop needs the old gate's ENGINE `drop.postponed` audit row; ledger MINOR 1).
- **Worker:** the `drop.postponed` handler and the gate's SMS lines are kept for events and rows written before the
  deploy (plan D5); docstrings and READMEs say "old events only".
- **Tools:** `tools/staging_drops.py` `MIN_START_IN` 35 → 20 (default `--start-in` 20; `--min-registrations`
  "stored only"); `tools/seed_drop.py`'s docstring.
- **Contract 0.13.34:** the five B25a marks removed (`GET /drops`, publish's T−30 rule, `DropStatus`,
  `AdminDropCreate`'s T−30 registration rule, WS `postponed`); WS `postponed` requires `startAt` and
  `postponedFromStartAt`; POSTPONED described as "not produced since 0.13.34, old drops only" in `DropStatus`,
  `DropResult.status`, `GET /drops`, `/me/drops`, `/drops/{id}/result`, `MyDropRow`; publish, admin create and the
  postpone say 15 minutes; `minRegistrations` "decides nothing". CHANGELOG with the money note, the frontend notes,
  the deploy note and the sync.
- **Docs:** TDD v1.4 (header note, §0 row 1, §3.2's diagram and note, §5.3's gate bullet), PRD status note (3 Dec
  2026), ADR-003's amendment (only a cancel refunds; a missed start keeps the entries), ADR-012's amendment (the
  engine has no gate), ADR-020's "As built (B25a part 1)" and status line; the
  lifecycle, drops, invariants, notifications, audit, users and registrations READMEs; runbooks
  `render-staging.md` (the 20/15 minutes, no gate, the B25a deploy and rollback note), `cancel-a-drop.md`,
  `engine-failover.md`.
- **Tests:** see §2. The old gate's POSTPONED rows come from `tests/_drops.py::legacy_gate_postpone` (a frozen copy
  of the removed `_gate`'s writes, plan D7; `events=False` for sockets that validate every frame);
  `tests/_public_log.py::postponed_drop` uses it.

## 2. Criteria ↔ evidence

| Criterion (plan §5) | Evidence |
|---|---|
| `core.lifecycle` has no gate; the transitions keep POSTPONED for old rows | `tests/unit/core/test_lifecycle.py::test_no_funding_gate`, `::test_transitions_are_tdd_3_2_without_reschedule` (kept) |
| A drop below its minimum starts LIVE: no refund, no ledger row, registration ACTIVE, counters unchanged, audit `drop.started` only | `tests/integration/test_engine_lifecycle.py::test_start_ignores_min_registrations` |
| No registrations at all: starts, joins stay open; a missed start starts late, no gate | `::test_start_with_no_registrations`, `::test_late_start_after_downtime` |
| No gate action; `due_work` lists a drop 10 min ahead only at its start | `tests/unit/test_lifecycle_actions.py::test_no_gate_action`, `test_engine_lifecycle.py::test_due_work_has_no_gate` |
| Start → bids → close → award, audited `drop.started`, `drop.closed` | `::test_start_bids_close_award`, `::test_every_transition_audited`, `::test_start_at_start_at` |
| No refund outside a cancel; a waiting payment jams neither a start nor a cancel | `::test_start_ignores_min_registrations`, `test_b09_review_money.py::test_waiting_payment_never_jams_a_drop[start, cancel]` |
| The cancel's refunds unchanged; three cancels racing bids and joins, no deadlock | `tests/concurrency/test_cancel_concurrency.py::test_cancel_vs_bids`, `::test_overlapping_cancels_no_deadlock`, `test_admin_lifecycle_api.py`, `test_cancel_refunds.py` |
| Two engines start one drop once, nothing refunded | `test_cancel_concurrency.py::test_two_engines_starting_one_drop_start_once` (5 drops) |
| Old gate-POSTPONED drops still served (result + `refundedSantim`, My drops, public log, daily root, snapshot, results contract) | `test_result_api.py`, `test_my_drops_api.py`, `test_b19b_results_api.py`, `test_daily_root.py`, `test_gateway_live.py::test_snapshot_by_status[POSTPONED]`, `test_b07_responses_match_contract.py` (`legacy_gate_postpone`) |
| The worker still tells players of an old `drop.postponed` | `test_notifications.py::test_postponed_refund_notice_amount_equals_ledger`, `::test_free_drop_postponed_notice_by_prefs` |
| WS `postponed` always has both times; every server message type produced (postponed by two admins) | `test_b08_ws_messages_match_schema.py`, `test_gateway_live.py::test_lifecycle_messages_forwarded[postponed]`, `test_b17_v2_contract.py::test_no_b25a_mark_left`, `tests/unit/live/test_messages.py::test_trim_keeps_the_postpones_start` |
| The postpone writes no `funding_checked_at`, no `fundingGateSettled`; the engine starts it at the new start | `test_admin_postpone_api.py::test_request_then_approve_moves_the_start`, `::test_outbox_and_audit`, `::test_engine_after_postpone`, `::test_a_moved_drop_starts_without_the_funding_gate` |
| Invariants: `moved_drop_gated` on status only; `postponed_without_gate` (review); an old gate postpone is clean | `test_invariants.py::test_detects_a_moved_drop_that_was_gated`, `::test_detects_postpone_without_refunds`, `::test_an_old_gate_postpone_is_clean`, the kinds list |
| 15-minute lead: create (20 min 201, 14 min 422), publish (20 min 200, 10 min 409), postpone (10 min 422, 20 min 202; approval re-check); registration 1 ms before the start passes | `test_schedule.py` (boundaries), `test_schedule_props.py::test_schedule_rules_are_the_start_lead_and_the_order`, `::test_a_later_start_keeps_a_valid_schedule`, `test_admin_drops_api.py::test_create_start_lead_is_15_minutes`, `::test_create_registration_opens_just_before_start`, `::test_publish_lead_is_15_minutes`, `test_admin_postpone_api.py::test_refusals`, `::test_a_start_that_came_too_close_is_refused_at_the_approval` |
| The staging tool follows the server | `tests/unit/test_staging_drops.py` (20 minutes; the shortest start passes the guardrails), `test_render_predeploy.py::test_a_staging_product_makes_a_valid_drop` |
| Contract 0.13.34: no B25a mark, wording pins, drift | `test_b17_v2_contract.py` (C18, C26, `test_no_b25_mark_left`, `test_no_b25a_mark_left`), `make openapi`: "marks per task: B21h 1, B23f 1, B25c 2, B26c 4 … contract drift: OK" |

## 3. Runs (at the owner's word: no `make gate`, `make perf` or `make verify`)

At the owner's word (27 Nov 2026): no `make gate`, `make perf` or `make verify`; `make check`, the task's tests and
the slow files the change reaches, run by file. On AC power; load 17–45 (drop-frontend's Playwright run alongside).

- **`make check`** on `333c339` (final): ruff, format, mypy (changed files), **4,675 passed**, 1 skipped, import-linter
  6 kept / 0 broken.
- **The gate's static steps, by hand** on `333c339`: `mypy app tools tests migrations/env.py` (673 files, no
  issues), `bandit` (clean), `make openapi` (drift OK), `make golden` (no diff). `pip-audit` not run (no dependency
  change).
- `app/core` coverage 100 % (`tests/unit/core`: `lifecycle.py` 79/79, `schedule.py` 97/97); the lifecycle and
  schedule property tests at 500 examples pass.
- **Slow files, by file** (`pytest -m "slow and not perf and not load and not chaos"`):
  - on `af3bdd6`: batch 1 — `test_engine_lifecycle`, `test_admin_postpone_api`, `test_cancel_concurrency`,
    `test_b09_review_money`, `test_invariants`, `test_admin_drops_api`, `test_admin_lifecycle_api`,
    `test_b27b_dev_data`: **211 passed** (7 min). Batch 2 — `test_notifications`, `test_result_api`,
    `test_my_drops_api`, `test_b19b_results_api`, `test_daily_root`, `test_gateway_live`, contract `test_b07_…`,
    `test_b08_…`, `test_drops_api`, `test_reminders`, `test_inbox_notices`, `test_join_api`, `test_cancel_refunds`,
    `test_engine_leader`, `test_reports`, `test_render_predeploy::test_a_staging_product_makes_a_valid_drop`,
    `tests/meta/test_b13_gate.py`: **280 passed, 2 failed** — both `test_daily_root` at `_ended_at` (0020's
    `drops_time_floor_after_start`, before noon Addis time; pre-existing, one of them touches no B25a code): fixed
    in the test helper, then **12 passed**.
  - on the review fixes: `test_invariants`, `test_join_concurrency`, `test_cancel_refunds`, `test_cancel_concurrency`,
    `test_admin_lifecycle_api`: 113 passed, 1 failed (`test_join_between_check_and_insert_holds_off_the_start`:
    the test's stand-in lacks B20c's `safer_play=`, deterministic, pre-existing): fixed, the file **14 passed**.
  - on `333c339` (final): `test_admin_postpone_api`, `test_engine_lifecycle`, `test_join_api`, `test_b27b_dev_data`,
    `test_my_drops_api`, `test_notifications`, `test_daily_root`, `test_result_api`, `test_b19b_results_api`,
    `test_gateway_live::{test_snapshot_by_status, test_lifecycle_messages_forwarded}`: **188 passed** (4 min).
- **`make gate DRY=1`** on `333c339`: 63 changed paths; **slow tests 128 of 185 files** (1,995 of 2,977 tests; the
  wallet docstring and `invariants` widen it through the import graph); **perf paths** `app/entrypoints/engine.py`,
  `app/modules/lifecycle/{interface,service}.py`: **19 perf tests** (`make perf AB=main`).
- **Owed (BACKLOG §3):** `make gate` (the 128 files) and `make perf AB=main` (the 19), at the owner's word.
- `tools.timing_scan`: clean (the renamed and new "data" entries in `tests/meta/timed_in_verify.py`; the gate's
  two-engine guard and `test_start_runs_a_missed_gate_first` gone).

## 4. Reviews

Read-only (the machine was loaded; no reviewer ran tests), on `af3bdd6`. **No BLOCKER or MAJOR from any of the
three.** Fixes in `333c339`, not re-read by the reviewers.

- **ledger-money:** only a cancel can book a refund (the only `ENTRY_FEE_REFUND` writer is `_refund_entry` via
  `_refund_drop`, called by `_cancel` only; keys, limit room and user order unchanged); `legacy_gate_postpone`
  matches the removed `_gate` step by step.
  - **Fixed:** MINOR 1 (an invariant accepted refunds on any POSTPONED drop, and the DB still allows SCHEDULED →
    POSTPONED: new `postponed_without_gate`, a POSTPONED drop needs the gate's ENGINE `drop.postponed` audit row,
    with tests); MINOR 2 (rollback re-arms the gate: runbook and CHANGELOG notes, below); NIT 1 (helper
    `coalesce`), NIT 2 (`refund_spend`'s docstring).
  - **Left:** NIT 3 (the `[start]` leg moves no money: its docstring says it is the O6 regression), NIT 4
    (`moved_drop_gated`'s name), NIT 5 (an optional paid below-minimum → NO_WINNER test; the close never refunded).
- **concurrency-clock:** `start_drop` (lock, clock after it, outbox, audit last; no registration/wallet lock),
  `due_work`, `_ACTIONS` = `Action`, the lead's clock reads (after `lock_for_publish`; the approval after both
  locks) and the join/postpone/cancel races are fine; the B13a entries are right.
  - **Fixed:** MINOR 1 (rollback or the Render deploy overlap brings the gate back for drops made or postponed after
    B25a: the runbook's B25a note says engine first, nothing created, published or postponed until the new worker
    logs `engine_leader_acquired`, and gives the `UPDATE drops SET funding_checked_at … WHERE status =
    'SCHEDULED' AND funding_checked_at IS NULL` to run before any rollback past B25a; CHANGELOG too); NIT 2 (the
    join-race helper's dead `funding_checked_at` write); NIT 3 (stale gate texts: audit, users, registrations
    READMEs; `test_cancel_refunds`; the load scenario), NIT 4 (the two-engine test's docstring), NIT 5 (ADR-003:
    a missed start now starts hours late and keeps the entries).
  - **Left:** NIT 3's `registrations/service.py` `count_active` docstring (a bid-path module: §6); NIT 4's
    real-engine leg (§6).
- **contract-keeper:** not breaking (no request enum changed; every 0.13.34 message is valid under 0.13.33;
  drop-frontend validates frames in dev/tests only); patch bump right; descriptions match the code; no stale
  "until B25a" or gate text in force.
  - **Fixed:** MINOR 1 (the deploy note: wording, engine vs worker, overlap, rollback), MINOR 2 (four texts that
    said a postpone refunds: the bid 503, `smsReminders`, `dropsJoined`, `feesCollectedSantim`), NITs 3, 4, 5, 6, 8.
  - **Left:** NIT 7 (`postponed`'s seq is always 0 now: optional).

## 5. Deviations from the plan

- **The split:** the lead's (D1): the lead rules stayed in part 1, the refund trigger (0024) is proposed as B25d.
- **Two pre-existing stale tests fixed** (test only, they block evidence this task needs): `test_daily_root._ended_at`
  failed before noon Addis time since B21f's 0020 CHECK (it moves `started_at` ahead of `time_floor_at`);
  `test_join_between_check_and_insert_holds_off_the_start` timed out on every run since B20c's `safer_play=`
  (the BACKLOG §3 B22g row read it as load).
- **Added after review:** the `postponed_without_gate` invariant (a detection, no schema change); ADR-012's
  amendment (the engine's ADR, not in the plan's file list).
- **`moved_drop_gated`** keeps its status half instead of going (plan D4 as amended in the plan before the code).

## 6. Follow-ups

1. **B25d** (proposed, no spec): 0024, a `BEFORE INSERT` trigger on `ledger_entries` `WHEN (NEW.type =
   'ENTRY_FEE_REFUND')` that needs the drop CANCELLED (B13d: every perf test). Optionally tighten `guard_drop_status`
   (no SCHEDULED → POSTPONED) with it; tests then make old rows as the migrator.
2. Before launch, once staging's old POSTPONED rows are gone: remove the worker's `drop.postponed` handler, the
   gate's SMS lines (`POSTPONED`, `POSTPONED_REFUND` without `startAt`) and `tests/_drops.legacy_gate_postpone`'s
   users, or keep them for history (plan D5).
3. `registrations/service.py` `count_active`: unused since B25a, its docstring still names the gate (a bid-path
   module: with the next task that touches it).
4. Optional: a SCHEDULED leg in `tests/concurrency/test_engine_failover.py::test_two_engines_one_award_per_drop`
   (two real engines start one drop once); a paid below-minimum drop through start → NO_WINNER keeping its
   entries (ledger NIT 5).
5. B25c (with V14): admin create refuses `minRegistrations`; then the column can go (B25c's spec).
6. drop-frontend: sync 0.13.34 (WS `postponed`'s two times required; drop the "no `startAt` = the gate's stop"
   branch; fixtures); ADR-019's note "the funding gate is checked at the start" in drop-frontend's record.

## 7. Board changes for the merge (for /pm's board commit)

The project-lead's close (`close B25a`), as text for /pm's board commit; it edited no file. Line numbers are for
main `c47ecb7` (B25a's branch touches neither README nor BACKLOG, so they hold after the merge); apply the BACKLOG
edits from the bottom up. BACKLOG: +11 rows, 7 removed; no new spec (B25d is proposed in BACKLOG only).

- **README "Next up"** (main lines 27–59, the header paragraph and every bullet up to `## Parked`). Replace with:
  ```
  Updated 3 Dec 2026, main `<sha>` (contract 0.13.34, migration head 0023; next 0024). M1 built: the owner's
  AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c (V14). M3: B25c (V14), B23f (the photo);
  no funding gate since B25a. Staging: live on Render since 1 Dec (B28); products from Postman since B29. Before
  paid production: B20e (top-ups), P5, KYC.

  - **In flight:** none (B25a merged `<sha>`, 3 Dec 2026).
  - **Next:** [B30](B30/spec.md) part a — bound every wait on a socket's path, add a readiness check that catches a stuck
    gateway (M, ~2 h + gates; B30 is L, its scope splits it). Blocks a demo on Render; B25a, which it waited on, is merged.
  - **Then:** B25d (proposed, no spec yet) — 0024: only a cancel books an `ENTRY_FEE_REFUND` (S, every perf test;
    hardening); B30's second part (the drops measured on Render); [B16f](B16f/spec.md) when something reads delivery state.
  - **Alongside, own session:** [B21j](B21j/spec.md) — the leave's in-progress rule (020), contract 0.13.35, once D1
    is answered; no file shared with B30 (registrations, contract vs gateway, `live`, render.yaml). Never run two perf runs at once.
  - **Your asks:** push main and redeploy staging for B29 and B25a (render-staging.md's notes): between drops (none
    starting within 30 min), the worker first; create, publish or postpone nothing until its log shows
    `engine_leader_acquired`; then the gateway and the API; the photo hosts by a Blueprint sync. Test drops: `--start-in 20`
    after that deploy, `--start-in 60 --min-registrations 1` before it. Save `drop-staging-gateway`'s Render log
    for 2 Dec, 22:45–23:45 EAT (B30); the call-desk number (`SUPPORT_PHONE` / `SUPPORT_CALLS_FROM`, `SUPPORT_CHAT_URL`);
    B21j's D1; where DROP's media lives → B23f; `make sms-test STATUS_AFTER=20 LOCALE=am|om`; one quiet slot:
    `make gate DIFF=c6e974d..<sha>`, then `make perf AB=788b43c` (B22g…B25a); B16b's M1; wrong-try recount; rule 2,
    PRD; `endedAt`; join burst; KYC; `.env`. FYI: `smsReminders`, the free-entry SMS line (M6).
  - **Owed before launch:** §3 — demo: gates B21d…B25a and B27c, perf B20b…B20d, B26b, B22e, B16b, B22g, B23c, B23b,
    B25, B25a, B25's timed entries, full verify, rule 2/11, PRD, B27b's `make dev`; hosted phone demo: B16b's am/om
    sends; staging: the smoke checklist (B28), the B25a redeploy, the day-30 Postgres, 0017, 0020–0023 (`MEDIA_HOST`
    placeholder), break count; paid production: B20e, KYC, `PRODUCT_IMAGE_HOSTS` (B29); pilot: B18 A/B, B21a knee;
    launch: B12, B16b's M1 share, the gate's old-row code (B25a, §4 No task yet).
  - **Waiting on others:** drop-frontend's syncs: 0.13.32 done (F54, their `22bd61c0`, smoke 40/40, 3 Dec 2026);
    0.13.33 (admin only) and 0.13.34 (WS `postponed`'s two times required, the gate's branch dropped) in one task;
    older notes: 0.13.18 first, 0.13.19 the bell, 0.13.20 with V5; V5 → B21's deploy; V14 → B26c, B25c;
    AfroMessage's sender-name approval → production SMS; the media host (owner, ops) → B23f (staging on a
    placeholder); drop-frontend's host and its /d/ forward → share links on staging.
  ```
- **The Done line** (README has no Done section; B29's went in its spec): `docs/tasks/B25a/spec.md` line 4
  ("Proposed; its plan gate is to come.") becomes "Plan approved under the owner's standing approval (3 Dec 2026).",
  and after it: "Done: merged into main `<sha>` (3 Dec 2026): the engine's T−30 funding gate and its refunds removed
  (a drop starts at its time whatever its registrations; only a cancel refunds, the owner's O6), POSTPONED no longer
  produced, a 15-minute lead for create, publish and the postpone; contract 0.13.34, no migration. make gate and make
  perf AB=main owed (BACKLOG §3); part 2 proposed as B25d (0024, the refund trigger)."
- **BACKLOG §1, a new row after line 500** (B29's row ends there; `## 2.` is at 501): "- [ ] **B25a** — reviews on
  `af3bdd6`, read-only (the machine was loaded; no reviewer ran tests): ledger-money 0 BLOCKER, 0 MAJOR, 2 MINOR,
  5 NIT; concurrency-clock 0, 0, 1 MINOR, 4 NIT; contract-keeper 0, 0, 2 MINOR, 6 NIT; security-privacy not run.
  Fixes `333c339` (ledger MINOR 1: the `postponed_without_gate` invariant; MINOR 2 and concurrency MINOR 1 and
  contract MINOR 1: the deploy/rollback note in render-staging.md and the CHANGELOG; contract MINOR 2; ledger NITs
  1–2, concurrency NITs 2–5 except `count_active`, contract NITs 3–6 and 8), not re-read. Runs: `make check` 4,675
  passed on `333c339`. Slow files, by file: on `af3bdd6`, 211 passed, then 280 passed and 2 failed (the 2
  `test_daily_root` reds were already on main; fixed, 12 passed); after the review fixes, 113 passed and 1 failed
  (already on main; fixed, the file 14 passed); on `333c339`, 188 passed. Merged `<sha>`; `make gate` and `make perf
  AB=main` owed (§3). No BLOCKER or MAJOR open. Left: ledger NIT 3 (kept: its docstring says it is the O6
  regression), NIT 4 (§4 B12c), NIT 5 (§4 B25d); concurrency NIT 3's `count_active` (§4 B21j), NIT 4's real-engine
  leg (§4 B12c); contract NIT 7 (§4 No task yet)."
- **BACKLOG §1, B25's row:** line 485, "ledger MINOR 3 (race test, approval vs the gate: §4 B25a)" → "ledger MINOR 3
  (race test, approval vs the gate: moot, no gate since B25a, its plan D10)". Line 487, "contract NIT 13 (§4 B25a)"
  → "contract NIT 13 (done in B25a)".
- **BACKLOG §2:**
  - Remove the 0.13.32 sync row (lines 892–921): synced (F54, their `22bd61c0`, smoke 40/40, 3 Dec 2026), as README
    says since c47ecb7; its "until B25a" lines are void.
  - In its place: "- [ ] drop-frontend syncs contract 0.13.33 (B29, merged `cbdc5a9`: admin only) and 0.13.34 (B25a,
    merged `<sha>`, after B29's 0.13.33) in one task. Not breaking. WS `postponed.startAt` and `postponedFromStartAt`
    become required strings: every `postponed` is an admin's move (the drop stays SCHEDULED; show the new countdown).
    Drop the "no `startAt` = the gate's stop and refund" branch, and give every fixture and mock that builds a
    `postponed` both times. POSTPONED stays in `DropStatus`, `DropResult.status`, the results list and `/me/drops`
    for old drops only (staging has some: keep rendering them); no copy may promise a postpone or refund for too few
    players. **Admin (V14):** publish, admin create's `startAt` and a postpone's new start need 15 minutes (30
    before); `guardrail.registration_after_funding_gate` is gone; `minRegistrations` decides nothing (required until
    B25c). Marks table: B25a's five rows go (B21h 1, B23f 1, B25c 2, B26c 4 stay). Their ADR-019 note "the funding
    gate is checked at the start" is history. **Retires:** the gate branch. **Deploy:** none on their side —
    CHANGELOG 0.13.34, B25a report §6 item 6 — before V5/V3/V8 read a postponed drop"
- **BACKLOG §3:**
  - Remove the B22g timing row (lines 1379–1385). Closed by B25a: the TimeoutError in
    `test_join_between_check_and_insert_holds_off_the_start` was B20c's `safer_play=` missing from the test's
    stand-in; it failed every run, not under load. Fixed in `333c339`: the file 14 passed on AC power, and
    `::test_joins_racing_the_start_land_before_it_or_live` passed in the same run.
  - After line 1453 (the end of the B25 staging row): "- [ ] **B25a, at its staging deploy** (no migration): between
    drops, no drop starting within 30 min, the worker first (the engine runs in it); create, publish or postpone
    nothing until its log shows `engine_leader_acquired`; then the gateway and the API, in any order. Rolling the
    worker back past B25a turns the gate back on: fix forward, or first run the runbook's `UPDATE drops SET
    funding_checked_at …` as the database's owner. POSTPONED drops stay POSTPONED. After it, test drops with
    `--start-in 20` (no `--min-registrations`) — render-staging.md's B25a note, CHANGELOG 0.13.34, concurrency-clock
    MINOR 1 — closes at the owner's redeploy"
  - After line 1459 (the end of B29's §3 row): "- [ ] **B25a** (merged `<sha>`): `make gate` owed at the owner's word
    (27 Nov 2026). DRY=1 on `333c339`: 63 changed paths, 128 of 185 slow files (1,995 of 2,977 slow tests; the wallet
    docstring and `invariants` widen it through the import graph). Ran instead: B25a's §1 row. Command: `make gate
    DIFF=<sha>^1..<sha>`, or extend the quiet slot to `make gate DIFF=c6e974d..<sha>`. AC power, `make dev` stopped,
    alone — B25a report §3 — before the demo" and "- [ ] **B25a** (merged `<sha>`): `make perf AB=main` **required,
    owed**. Perf paths: `app/entrypoints/engine.py` (its docstring), `app/modules/lifecycle/{interface,service}.py`;
    19 perf tests. Expected neutral: no bid statement changed, `start_drop` touches no registration, wallet or ledger
    row, and `due_work` lost the gate's branch and its +30 min horizon. **Reusing the A/B:** the quiet slot's `make
    perf AB=788b43c` on main after `<sha>` measures B25a too, and a neutral result closes this row; otherwise `make
    perf AB=<sha>^1`. AC power, `make dev` stopped, alone, after the gate — B25a report §3 — before the demo"
- **BACKLOG §4:**
  - **"### B25a" (lines 1676–1697):** delete the section. Four rows close: the snapshot race (D6: kept as an old row
    made in SQL), the doc conflicts (plan §4, TDD v1.4, PRD note, ADR-003), NIT 13's pins (`test_no_b25a_mark_left`,
    C18, C26), and the approval-vs-gate race test (moot, D10). Put in its place: "### B25d (proposed at B25a's close,
    no spec yet)" with "- [ ] Only a cancel refunds, in the database: 0024, a `BEFORE INSERT` trigger on
    `ledger_entries` `WHEN (NEW.type = 'ENTRY_FEE_REFUND')` that refuses it unless the drop is CANCELLED (old gate
    rows stay: the trigger sees new rows only). Optionally `guard_drop_status` loses SCHEDULED → POSTPONED (tests then
    make old rows as the migrator). With it, ledger NIT 5's test: a paid drop under its minimum starts, ends NO_WINNER
    and keeps its entries. S (~45 min) + gates: `ledger_entries` is a bid-transaction table (B13d: every perf test).
    Takes B12c spec's refund-trigger bullet, narrowed to CANCELLED — B25a plan D1, report §6 items 1 and 4,
    ledger-money NIT 5 — hardening, before the pilot (assumed)"
  - **"### B25c" row, lines 1703–1704:** "B26c's plan may fold B25c only once B25a is merged: while the gate exists,
    admin create needs `minRegistrations`" → "B25a is merged (`<sha>`): B26c's plan may fold B25c;
    `minRegistrations` decides nothing since 0.13.34".
  - **"### B21j", after line 1656:** "- [ ] `registrations.service.count_active` has been unused since B25a, and its
    docstring still names the funding gate: remove it or fix the docstring (a bid-path module, kept out of B25a) —
    B25a concurrency-clock NIT 3 (left), plan D8, report §6 item 3 — B21j (it changes `app/modules/registrations` for
    the leave)"
  - **"### B12c", at its end (before `### B09f (parked)`, line 1867):** "- [ ] Invariant `moved_drop_gated` has checked
    only that a moved drop is never POSTPONED since B25a: rename it with the kinds list and its tests — B25a
    ledger-money NIT 4 (left), plan D4 — B12c (it adds invariants in the same module)" and "- [ ] A SCHEDULED leg in
    `tests/concurrency/test_engine_failover.py::test_two_engines_one_award_per_drop`: two real engines start one drop
    once — B25a concurrency-clock NIT 4 (left), report §6 item 4 — B12c (`tests/concurrency/`), optional"
  - **"### No task yet", at the end (after line 2110):** "- [ ] The funding gate's old-row code: the worker's
    `drop.postponed` handler, the gate's SMS lines (`POSTPONED`, `POSTPONED_REFUND` without `startAt`,
    `app/core/notices.py`), and the tests that use `tests/_drops.legacy_gate_postpone`. Remove them once staging's
    old POSTPONED rows and events are gone, or keep them for history — B25a plan D5, report §6 item 2 — before
    launch" and "- [ ] WS `postponed`'s `seq` is always 0 now: say so in the schema or give it a real seq — B25a
    contract-keeper NIT 7 (left, optional) — the next contract patch that touches WS `postponed`"
- **B12c's spec** (no BACKLOG row for the cap case): `docs/tasks/B12c/spec.md` lines 27–28 ("a postpone fails every
  tick") are moot since B25a (the cancel's 409 `BALANCE_CAP` stays, so criterion 3 at line 73 stays); lines 16–18,
  the trigger bullet, move to B25d, CANCELLED only. cancel-a-drop.md is already rewritten as history on the branch.
- **The line for drop-frontend's PM:** "drop-backend contract 0.13.34 (B25a, merged `<sha>`, 3 Dec 2026; a patch, not
  breaking; 0.13.33 was B29's admin-only patch). There is no funding gate now (O6). WS `postponed.startAt` and
  `postponedFromStartAt` are required strings: every `postponed` is an admin's move. Drop the "no startAt = the
  gate's stop and refund" branch and put both times in fixtures and mocks. Keep rendering POSTPONED for old drops
  (staging has some); no copy may promise a postpone or refund for too few players. Admin: 15 minutes for publish,
  create and a postpone's new start (was 30); `guardrail.registration_after_funding_gate` is gone;
  `minRegistrations` decides nothing (required until B25c). Marks table: the five B25a rows go. Your ADR-019 note
  "the funding gate is checked at the start" is history. Test drops on staging: `--start-in 60 --min-registrations
  1` until B25a is deployed there, then `--start-in 20`."
- **Drift the lead found** (fixed by the above): B25a spec line 4; BACKLOG §2's synced 0.13.32 row; B12c spec lines
  16–18 and 27–28; README's "M3: B25a" and "B25a part 2 … if split"; BACKLOG §1 B25 row's pointers (485, 487); B30
  spec lines 56–58 ("B25a in flight", harmless, drop at B30's scope).

## Next up

- **Next (the lead's pick):** B30 part a — bound every wait on a socket's path and add a readiness check that catches
  a stuck gateway (M, ~2 h + gates; B30 as specced is L, its scope splits it: B30a = scope 1, 2 and 4; B30b = scope 3
  plus the saved log). Why: B25a's merge cleared what B30 waited on, and it blocks a demo on Render. The README said
  B30 "waits for the owner's start" (498b2ad): if that was the owner's own hold, swap Next and Alongside.
- **Then:** B25d (the refund trigger; needs a spec; S, every perf test); B12c (money hardening).
- **Alongside:** B21j (no file shared with B30; contract 0.13.35; its D1 is the owner's). Never run two perf runs at once.
- **The owner's asks:** redeploy staging for B29 and B25a with the B25a rules (unblocks `--start-in 20` tests); B21j's
  D1; save the gateway's 2 Dec log (B30); one quiet slot: `make gate DIFF=c6e974d..<sha>`, then `make perf
  AB=788b43c`.
