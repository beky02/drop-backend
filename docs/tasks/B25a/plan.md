# B25a plan — no funding gate (part 1): the engine's T−30 gate and its refunds removed

**auto-approved** (`/task B25a auto`, started by /pm in chain mode, 3 Dec 2026). The D-answers in §2 are the
recommended ones (the project-lead's scope brief and this plan), taken under **the owner's standing approval
(27 Nov 2026)**. The money rule is the owner's own: **O6, approved 1 Dec 2026** (B25 plan §3.1, ADR-020 §4,
`app/core/notices.py`): no automatic gate and no refunds of entry fees on a postpone; only a cancel refunds.

**Said at the gate (a money-path change):** the funding gate's `ENTRY_FEE_REFUND`s go. With the gate gone, a drop
with fewer than `min_registrations` ACTIVE registrations starts at its time and keeps its entry fees; one with no
bids ends NO_WINNER and refunds nothing. The cancel's refunds (entry fees and BALANCE bid fees) stay as they are.

Branch `task/B25a` from `main` `8e62fa2` (contract 0.13.32, migration head 0023). Contract **0.13.34** (patch,
not breaking; B29 holds 0.13.33 on `task/B29`, not merged: /pm merges in order and the version line and the
CHANGELOG's top collide only textually). **No migration** (head stays 0023). No golden file (`gen_golden.py` has
no gate or schedule case), no `ErrorCode`, no flag.

**Gates** (the spec says `make gate` and `make perf AB=main`; the owner's rule of 27 Nov 2026: neither for now,
owed in BACKLOG §3: §4 conflict 8): this task runs `make check`, its new and changed test files, and by file the
slow tests its change reaches (§6). `make gate` and `make perf AB=main` are **owed** (perf is required:
`app/modules/lifecycle` and `app/entrypoints/engine.py` are perf paths). Reviews: concurrency-clock and
ledger-money (the spec's Gates), and contract-keeper for 0.13.34 (WS `postponed`'s required fields, the enum
texts; the lead left it to this plan).

## 1. What changes
- **The gate goes.** `core.lifecycle`: `FUNDING_GATE_LEAD_MS`, `gate_due`, `gate_outcome`, `GateOutcome` removed.
  `modules/lifecycle`: `_gate`, `check_funding`, `_gate_at`, the `"gate"` action (`Action`, `_ACTIONS`) removed;
  `start_drop` no longer runs a missed gate (a SCHEDULED drop at or past its start goes LIVE, whatever its
  registrations); `due_work` lists starts, closes and `phase.soon` only and loses the +30 min on its horizon.
  `drops`: `mark_gate_checked`, `mark_postponed` (repo, service, interface) removed. `min_registrations` is
  stored and served (admin create still requires it until B25c) and read by nothing that decides.
- **No refund outside a cancel.** `_refund_drop` loses its `with_bids` switch (only the cancel calls it, always
  with the bid fees). No other code books an `ENTRY_FEE_REFUND`.
- **POSTPONED is no longer produced.** Nothing writes it (the gate was its only writer). It stays in
  `core.lifecycle.STATUSES` and in `ALLOWED_TRANSITIONS` (SCHEDULED → POSTPONED), which mirror 0005's
  `guard_drop_status` (D3); every reader of the old status (results, My drops, the public log, the live
  snapshot, the reports, the invariants) keeps it for old rows (staging has gate-POSTPONED drops).
- **An admin's postpone** stops writing `funding_checked_at` (`drops/repo.py` `_MOVE_START`; B25's bridge, Q3)
  and its audit row loses `fundingGateSettled`. The invariant `moved_drop_gated` keeps only its status half (D4). The column stays for
  the old-row readers (`reports`, `users/my_drops.py`).
- **The worker** keeps its `drop.postponed` handler and the gate's SMS copy (`POSTPONED`, `POSTPONED_REFUND` in
  `core.notices`) for events and rows written before this deploys (D5); the docs say "old events only".
- **The schedule's lead** (D2): `core.schedule.MIN_START_LEAD_MS = 15 min` replaces the gate's 30 minutes in
  `validate_schedule` (admin create, publish's re-check, the postpone's new start) and in publish's own 409.
  `REGISTRATION_AFTER_FUNDING_GATE` goes: registration only has to open before the start
  (`REGISTRATION_NOT_BEFORE_START`). `guardrail.start_too_soon` stays (15 minutes);
  `guardrail.registration_after_funding_gate` is no longer produced.
- **Tools:** `tools/staging_drops.py` `MIN_START_IN` 35 → 20 (the server's 15 plus the request's time),
  `--min-registrations` kept (admin create still requires it) with its "until B25a" help dropped;
  `tools/seed_drop.py`'s docstring (no gate to pass).

## 2. Decisions (recommended answers, the owner's standing approval)
| # | Question | Answer |
|---|---|---|
| D1 | The split | **B25a (this, part 1):** the gate and its refunds removed, POSTPONED no longer produced, the 15-minute lead, contract 0.13.34, the docs. **Part 2, proposed `B25d`** (no spec yet; or back to B12c): migration 0024, a `BEFORE INSERT` trigger on `ledger_entries` `WHEN (NEW.type = 'ENTRY_FEE_REFUND')` that needs the drop CANCELLED (S, ~45 min; `ledger_entries` is a bid-transaction table, so B13d runs every perf test: hardening, it can wait). The lead rules stay here: part 1 removes `FUNDING_GATE_LEAD_MS`, which `core.schedule` imports, and splitting them out would cost a second contract bump. |
| D2 | A minimum lead (the spec's plan question) | **15 minutes** for admin create's `startAt`, publish and the postpone's new start (`MIN_START_LEAD_MS`). The 30 minutes were the gate's window (B07 plan D3); what is left is players' notice: `REMINDER_15M` sends between T−15 and T−10 (`core.notices._REMINDER_WINDOWS`), so a drop published or moved less than 10 minutes ahead would never get it, and with no lead at all a postpone's notice could arrive after the new start. Registration only has to open before the start: a join stays open while LIVE (ADR-019), so a late opening loses nobody. |
| D3 | POSTPONED in the enums and the transitions | **Stays** as a legacy value: `DropStatus`, `DropResult.status`, `GET /drops`' results filter, `core.lifecycle.STATUSES` and `ALLOWED_TRANSITIONS` (the mirror of 0005's guard; tests make old rows with an UPDATE). Described as "not produced since 0.13.34, old drops only". Removing it would break drop-frontend (a request enum) and need a data migration. Tightening `guard_drop_status` is not proposed (the refund trigger, D1's part 2, backs O6's money half). |
| D4 | `funding_checked_at` and `moved_drop_gated` | The postpone stops writing the column; nothing else does. `moved_drop_gated` keeps its status half (a moved drop is never POSTPONED: O6's promise for moved drops) and drops its `funding_checked_at IS NULL` half, which would flag every drop postponed from now on. Not a removed protection: the half that goes guarded B25's bridge to the gate. `postpone_refund_missing` and `refund_without_cancel` keep their POSTPONED clauses for old rows. |
| D5 | The worker's `drop.postponed` and the gate's copy | **Kept for old events** (an event or SMS row written before the deploy may still be read after it). A new BACKLOG row removes them before launch, once staging's old rows are gone (the lead's close). |
| D6 | `test_snapshot_by_status[POSTPONED]` (BACKLOG §4 B25a) | **Kept** with the POSTPONED row made in SQL, as an old row: the race was with the gate, which goes. |
| D7 | Old gate-POSTPONED drops in tests | The tests of the old-row readers (result, My drops, the public log, the daily root, the worker's refund notice, the results contract) get them from a test helper, `tests/_drops.py::legacy_gate_postpone`, that writes what the gate wrote, in one transaction: POSTPONED with `funding_checked_at`, each paid entry refunded through `wallet.refund_spend` (`ENTRY_FEE_REFUND` naming its debit), the registrations REFUNDED, outbox `postponed` (no start) and `drop.postponed`, audit `drop.postponed` (ENGINE). A frozen copy of the removed code, for old rows only. |
| D8 | `registrations.count_active` | Left in place (a read; only the gate called it through the interface). Removing it would touch `app/modules/registrations`, a bid-path module, for nothing. |
| D9 | WS `postponed` | `startAt` and `postponedFromStartAt` **required** (tightening a server message: a patch). drop-frontend drops its "no `startAt` = the gate's stop and refund" branch. An old gate `postponed` still in the outbox at the deploy is a staging-only window (the gateway forwards it as stored). |
| D10 | The race test, the approval vs the gate (BACKLOG §4 B25a, ledger MINOR 3) | Closed as moot: no drop keeps the gate. |

## 3. Owner's decisions
None open: O6 (1 Dec 2026) is the money rule; the minimum lead (D2) is the spec's plan question, answered under
the standing approval. Nothing here is a breaking contract change, a golden change or a removed protection (the
gate is removed by the owner's O6; `moved_drop_gated` keeps its status check, and its gate half guarded the B25
bridge that goes with the gate).

## 4. Doc conflicts (listed, not picked silently)
1. `docs/tdd.md` §0 row 1 ("non-refundable unless the drop is cancelled or postponed") vs O6, ADR-020 and
   ADR-013's amendment. **Recommendation:** O6 wins (the owner, 25 Nov / 1 Dec 2026); a v1.4 note in the TDD
   header and the row's text say so.
2. TDD §3.2: `:172` (the gate → POSTPONED → reschedule), `:184` (refunds, "join again") vs `:510` ("no money has
   moved") vs O6. **Recommendation:** O6; §3.2's diagram and note and §5.3's gate bullet rewritten (v1.4).
3. TDD `:872` and `:931` (B7 "funding gate (refunds)"): history of B7; a v1.4 note, the rows say "removed by B25a".
4. PRD §9 items 2–3 (`:455–457`), the risk table (`:487`) and the metric "≥ funding gate" (`:496`) vs O6.
   **Recommendation:** a status-note line (3 Dec 2026): no funding gate since B25a; an admin postpones by hand,
   only a cancel refunds. The section's economics stay (the break-even maths still guide which drops to run).
5. ADR-003 `:12` "refunds on postpone/cancel" vs O6 (its `:24` note). **Recommendation:** an amendment (B25a):
   only a cancel refunds; a NO_WINNER or postponed drop refunds nothing.
6. The contract's 30-minute texts tied to the gate (publish, admin create, the postpone) vs D2: 15 minutes.
7. The gate's SMS copy in `app/core/notices.py` (`:162`, `:182`, "Join again for the new time"): legacy, kept for
   old rows (D5).
8. The spec's Gates line (`make gate`, `make perf AB=main`) vs the owner's rule of 27 Nov 2026: both owed.

## 5. Acceptance criteria → tests
| Criterion | Test(s) |
|---|---|
| `core.lifecycle` has no gate (no `gate_due`, `gate_outcome`, `FUNDING_GATE_LEAD_MS`); the transitions keep POSTPONED for old rows | `tests/unit/core/test_lifecycle.py::test_no_funding_gate`, `::test_transitions_match_tdd` (kept) |
| A SCHEDULED drop with fewer registrations than its minimum starts LIVE at its start: no refund, no ledger row, registrations ACTIVE, audit `drop.started` only | `tests/integration/test_engine_lifecycle.py::test_start_ignores_min_registrations` |
| A start with no registrations at all starts too; a start missed while the engine was down starts late, no gate | `…::test_start_with_no_registrations`, `…::test_late_start_after_downtime` (kept, without the gate's setup) |
| The engine has no gate action; `due_work` lists no gate (a drop 10 min ahead has no item before its start) | `…::test_due_work_has_no_gate`, `tests/unit/test_lifecycle_actions.py::test_no_gate_action` |
| The full path start → bids → close → award, audited `drop.started`, `drop.closed` | `…::test_start_bids_close_award` (was `test_gate_start_bids_close_award`), `…::test_every_transition_audited` |
| No ENTRY_FEE_REFUND outside a cancel: a start below the minimum keeps the entries; a waiting payment jams no start or cancel | `…::test_start_ignores_min_registrations`, `tests/integration/test_b09_review_money.py::test_waiting_payment_never_jams_a_drop[start, cancel]` |
| The cancel's refunds unchanged (entry and BALANCE bid fees, REFUNDED, invariants clean); a cancel racing bids and joins | `tests/concurrency/test_cancel_concurrency.py` (the gate leg replaced by a start leg), `tests/integration/test_admin_lifecycle_api.py` (kept) |
| Two engines starting one drop start it once (replaces "two engines gating one drop refund once") | `tests/concurrency/test_cancel_concurrency.py::test_two_engines_starting_one_drop_start_once` |
| Old gate-POSTPONED drops are still served: result + `refundedSantim`, My drops, the public log, the daily root, the live snapshot, the results contract | `test_result_api.py`, `test_my_drops_api.py`, `test_b19b_results_api.py`, `test_daily_root.py`, `test_gateway_live.py::test_snapshot_by_status[POSTPONED]`, `tests/contract/test_b07_responses_match_contract.py` (via `legacy_gate_postpone` or SQL) |
| The worker still sends the refund notice for an old `drop.postponed` event | `tests/integration/test_notifications.py` (its gate tests, via `legacy_gate_postpone`) |
| WS `postponed` always carries `startAt` and `postponedFromStartAt`; every server message type is produced (postponed by an admin) | `tests/contract/test_b08_ws_messages_match_schema.py`, `tests/integration/test_gateway_live.py::test_lifecycle_messages_forwarded[postponed]`, `tests/contract/test_b17_v2_contract.py::test_no_b25a_mark_left` |
| An admin's postpone writes no `funding_checked_at`, its audit has no `fundingGateSettled`; the engine starts it at the new start | `tests/integration/test_admin_postpone_api.py::test_outbox_and_audit`, `…::test_engine_after_postpone` |
| `moved_drop_gated` checks the status only; the old-row invariants kept | `tests/integration/test_invariants.py` (its kinds list, the B25 seed case) |
| The 15-minute lead: admin create, publish (409), the postpone's request and approval (422 `guardrail.start_too_soon`); registration only before the start | `tests/unit/core/test_schedule.py` (`validate_schedule`, `validate_postpone` boundaries), `tests/property/test_schedule_props.py`, `tests/integration/test_admin_drops_api.py::test_publish_lead_is_15_minutes`, `…::test_create_registration_opens_just_before_start`, `test_admin_postpone_api.py::test_refusals` (15 min) |
| The staging tool's minimum follows the server | `tests/unit/test_staging_drops.py` |
| Contract 0.13.34: no mark names B25a; the texts; drift | `tests/contract/test_b17_v2_contract.py` (C18, C26, `test_no_b25_mark_left`, `test_no_b25a_mark_left` with wording pins: B25 contract-keeper NIT 13), `make openapi` |

## 6. Files
- **Contract:** `contracts/openapi.yaml` (`info.version` 0.13.34; `/me/drops`, `GET /drops`, `/drops/{id}/result`,
  admin create, publish, postpone, `DropStatus`, `DropResult.status`, `AdminDropCreate`, `AdminDropRow`'s
  `minRegistrations` text), `contracts/ws-events.schema.json` (`postponed`), `contracts/CHANGELOG.md`.
- **Code:** `app/core/lifecycle.py`, `app/core/schedule.py`, `app/core/notices.py` (docstrings: the gate's lines
  for old rows); `app/modules/lifecycle/{service,interface,README}`; `app/modules/drops/{repo,service,interface,
  README}`; `app/modules/invariants/{service,README}`; `app/modules/notifications/{service,README}` (docs);
  `app/entrypoints/engine.py` (docstring); `tools/staging_drops.py`, `tools/seed_drop.py` (docstring).
- **Docs:** `docs/tdd.md` (v1.4 note, §0 row 1, §3.2, §5.3), `docs/prd.md` (status note), ADR-003's amendment,
  ADR-020's "As built (B25a)", `docs/runbooks/{render-staging,cancel-a-drop,engine-failover}.md`.
- **Tests:** §5's files, `tests/_drops.py` (`legacy_gate_postpone`), `tests/_public_log.py` (`postponed_drop`
  through it), `tests/unit/live/*` and `tests/unit/core/test_notices.py` docstrings where they say "until B25a".
- **Slow files run by file** (the change reaches them): `test_engine_lifecycle`, `test_admin_postpone_api`,
  `test_admin_drops_api`, `test_admin_lifecycle_api`, `test_cancel_concurrency`, `test_b09_review_money`,
  `test_b27b_dev_data`, `test_notifications`, `test_result_api`, `test_my_drops_api`, `test_b19b_results_api`,
  `test_daily_root`, `test_invariants`, `test_gateway_live`, `test_drops_api`, `test_reminders`,
  `test_inbox_notices`, `test_join_api`, contract `test_b07_…`, `test_b08_…`; `make gate DRY=1` for the report.

## 7. Backlog rows taken (BACKLOG §4 "### B25a")
The `test_snapshot_by_status[POSTPONED]` race (D6); B25 plan §4's doc conflicts (§4 here); more wording pins in
`test_no_b25_mark_left` (NIT 13); the race test, approval vs gate (closed as moot, D10). **Left:** the
`ENTRY_FEE_REFUND` trigger → B25d (D1); §4 B25c's rows (with V14); dropping `min_registrations` (B25c's).

## 8. Risks
- **Money (O6):** with paid flags ON, a drop under its minimum starts and keeps its entry fees; with 0 bids it
  ends NO_WINNER and refunds nothing. The owner's rule; ADR-003's amendment records it.
- **Engine:** `run_action(…, "gate")` (test helpers) fails once "gate" leaves `_ACTIONS`: the tests change with it.
  A deploy while an old engine runs: until the new engine takes over, the old one can still gate a drop (and
  refund it) under the old rules, which the old code allows; no migration, so nothing refuses it. Deploy between
  drops (no drop within 30 minutes of its start), worker first.
- **Contract:** an old gate `postponed` in the outbox at the deploy fails drop-frontend's stricter schema check:
  staging only, negligible.
- **Staging:** drops already POSTPONED stay POSTPONED (0005's guard); new drops start after the redeploy.
