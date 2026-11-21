# B07 — Drop engine — plan

**Branch:** `task/B07` (from `main` e232bc4) · **Status:** approved 21 Nov 2026 as written (recommended option for D1–D19);
review-driven changes after approval in §7 (D20–D29), decided 21 Nov 2026 (the user left the open calls to me).
**Sources:** `spec.md`; TDD §0, §1.1–1.3, §3.2–3.4, §4 (`drops`, `awards`, `free_tokens`, `outbox`, `audit_log`),
§4.1, §5.1, §5.3, §5.4, §6.2, §7.3, §8.1, §10.1–10.3, §11.2; PRD §4.3, §4.5, §4.6, §5.4, §7.2, §8, §9; CLAUDE.md
rules 1–11; ADR-002, -003, -006, -008, -009 (both amendments), -010, -011; B02 plan C8, B03 plan K7, B04 report
(decisions 1 and 3), B05 plan D10/D14 and report (concurrency L3, migration 0003 guards), B06 plan and report
(hand-offs); `contracts/openapi.yaml` 0.4.0, `ws-events.schema.json`, `golden/clock_cases.csv`, `phase_cases.csv`,
`hash_chain_cases.csv`.
**Golden CSVs:** existing files unchanged. One **new** generated file, `resume_cases.csv`, if D11 is approved
(drop-frontend must be told; the mini-app doesn't need to compute it).
**No new dependencies:** `redis.asyncio` (relay) and `asyncpg` are already installed.

## 1. Acceptance criteria → tests

DB tests are `@pytest.mark.slow` (Testcontainers Postgres 16 + Redis 7) and run in `make verify`. API calls go
through the real app in-process (`httpx.ASGITransport`), as in B05/B06. "The engine" in a test is either
`leader_loops(...)` run in-process with its own pool (real ticks, timers and relay), or
`python -m app.entrypoints.engine` as a **subprocess** where a kill or a failover is the point. LIVE drops for
timing tests are made on the DB clock (`tests/_bidders.live_drop`), with short resets that the admin guardrails
would refuse (≥ 30 s) but the engine handles the same way. Every test that moves money ends with
`invariants.check_all` → `[]`.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | Close latency (deadline → `closed` in outbox) p95 < 1 s over 100 test drops | `tests/concurrency/test_engine_close_latency.py::test_close_latency_p95_under_1s_over_100_drops`: 100 LIVE drops with deadlines spread over 3–13 s; half get one or two bids through the API first (they close AWARDED), the rest close NO_WINNER. The engine runs in-process (ticks, timers, relay to the test Redis). Per drop, latency = `outbox.created_at` of its `closed` event − `deadline_at`. Asserts p95 < 1,000 ms; every drop closed exactly once (`closed_at = deadline_at`, one `closed` event, one award per AWARDED drop); invariants clean. Writes p50/p95/p99/max to `build/close_latency.json` for the report. `::test_close_latency_burst_reported`: 100 drops with the **same** deadline (their commits queue on the global audit lock). Same checks and numbers; p95 is reported, with a 3 s regression guard (risk 1). |
| 2 | Kill the engine mid-drop; restart → overdue drop closed by the sweeper with `closed_at = deadline_at` | `tests/concurrency/test_engine_failover.py::test_kill_engine_mid_drop_restart_sweeps_overdue`: engine #1 is a subprocess (test DB and Redis in its env). It starts a SCHEDULED drop at `start_at` (2 s ahead, 4 s reset, two registrations), two bidders bid through the API, then engine #1 gets **SIGKILL** before the deadline. The test waits until the deadline has passed and checks that nothing closed the drop, then starts engine #2. Engine #2's boot sweep closes it: AWARDED; `closed_at = deadline_at` = the last bid's `deadline_after`; the award names the last bidder and bid; one `closed` event; the close is audited by engine #2 (`data.engineId`), after it started; invariants clean. `::test_boot_sweep_runs_before_timers` (in-process: drops already overdue at boot are closed by the first sweep, before any timer is armed). |
| 3 | Two engines running → still exactly one award per drop | `test_engine_failover.py::test_two_engines_one_award_per_drop`: two engines in-process, **both acting** (`leader_loops` twice, separate pools, leadership bypassed), over 50 LIVE drops with bids and deadlines spread over ~5 s. Per drop: one `awards` row, one `closed` event, one `drop.closed` audit row, status AWARDED or NO_WINNER, `closed_at = deadline_at`; the losing engine's attempts saw "not LIVE" (counted, > 0, so the race really happened). `::test_standby_takes_over_when_leader_dies`: two engine subprocesses; `pg_locks` shows exactly one holder of advisory lock 42, and only that engine audits anything. SIGKILL the leader → the standby holds the lock within `ENGINE_STANDBY_POLL_S` + 1 s and closes the next drop. |
| 4 | Cancel a live drop with 50 bidders → refunds sum equals fees collected; invariants hold | `tests/integration/test_cancel_refunds.py::test_cancel_live_drop_50_bidders_refunds_everything`: paid entry (ETB 10); 50 bidders funded and joined through the API; ~150 bids through the API, about 20 % with free tokens. Admin A requests the cancel (202), admin B approves it (200, CANCELLED). Asserts:<br>• Σ `ENTRY_FEE_REFUND` + `DROP_CANCEL_REFUND` of the drop = Σ `ENTRY_FEE_DEBIT` + `BID_DEBIT` of the drop = `feesCollectedSantim` read just before the cancel;<br>• every refund names its debit (`reverses_entry_id`);<br>• every bidder's balance is back to its value before joining;<br>• every token bid has exactly one restored token (usable, 30-day expiry);<br>• every registration is REFUNDED; `bids_used` / `spent_santim` unchanged (0003 guard);<br>• spend counters back to their pre-join values (D4);<br>• one `cancelled` event (the request's reason), one `drop.cancelled` on `drops`, one audit row naming both admins;<br>• `check_all` → `[]`;<br>• a bid afterwards → 409 `NOT_LIVE`, not charged; the approver's same-key retry replays the 200 and books nothing.<br>Writes the cancel transaction's duration to `build/cancel_50.json` (risk 2). |
| 5 | Pause 5 min then resume → phases computed with paused time excluded (`clock_cases.csv: paused_shifts_phase`) | `tests/integration/test_admin_lifecycle_api.py::test_pause_5_min_then_resume_excludes_paused_time` replays the golden row on a real drop. The drop is LIVE and started 18:20 ago: phase 1 (5:00 reset), with phase 2 due at 20:00. Pause it (two admins). The 5 minutes are simulated by moving `started_at`, `paused_at` and `deadline_at` back 5 min: nobody waits, and the DB clock still decides every comparison. Resume it (two admins). Then:<br>• `paused_total_ms` = 300,000 + the test's own few ms (asserted to the ms from `paused_at`);<br>• `resumed {deadlineAt, pausedTotalMs}` = `core.clock.resume_deadline(...)`;<br>• a bid at wall time 23:20 gets `resetS` 300 and `phaseIndex` 0 (without the exclusion it would be phase 2's 180 s), and its deadline = `core.clock.new_deadline(...)`.<br>Also `tests/golden/test_clock_cases.py` (the row itself, existing), `tests/golden/test_resume_cases.py` (D11), `tests/unit/core/test_clock.py::test_resume_*`, and `tests/property/test_lifecycle_props.py::test_resume_never_loses_time` (deadline − now ≥ the time left at the pause; never past the new hard stop; the phase is frozen while paused). |
| 6 | As the app role, `ADMIN_ADJUSTMENT` refused without a valid two-admin approval; a second entry for one approval refused; an approved one goes through | `tests/integration/test_b07_db_guards.py::test_admin_adjustment_refused[no_approval\|pending_only\|same_admin_twice\|other_user\|other_amount\|drop_approval\|second_entry]`: raw `INSERT` and `wallet.credit/debit` as `drop_app`, each refused (`check_violation` or the unique index), nothing booked. `same_admin_twice` is refused when the approval is made (the approvals guard), and again by the ledger trigger itself on a row forged with triggers off (superuser, `session_replication_role = replica`). `::test_admin_adjustment_approved_goes_through[credit\|debit]`: admin A requests, admin B approves (`approvals.interface`), then `wallet.credit/debit(ADMIN_ADJUSTMENT, ADMIN, approval_id)` succeeds, also with every paid flag OFF (ADR-009 never gates it). |

**Spec scope beyond the six criteria**

| Scope item | Test(s) |
|---|---|
| Leader election (`pg_try_advisory_lock(42)`); the standby loops until it gets the lock | `tests/integration/test_engine_leader.py::test_one_leader_one_standby`, `::test_standby_polls_until_the_lock_is_free`, `::test_leader_steps_down_when_its_lock_connection_dies` (its backend is ended with `pg_terminate_backend`; the loops stop within a tick and it goes back to standby) |
| Funding gate at T−30 min | `tests/integration/test_engine_lifecycle.py`:<br>• `::test_funding_gate_postpones_and_refunds`: 1 of 2 required joined with a paid entry → POSTPONED; `ENTRY_FEE_REFUND` naming the debit; REFUNDED; counters back; `postponed` + `drop.postponed`; audited. A join afterwards → `JOIN_CLOSED`; the drop is listed under `upcoming` as POSTPONED.<br>• `::test_funding_gate_passes_once`: enough joined → stays SCHEDULED with `funding_checked_at` set; a later leave doesn't postpone it.<br>• `::test_gate_not_before_t_minus_30`, `::test_free_drop_postponed_without_ledger_rows`, `::test_start_runs_a_missed_gate_first`. |
| Start at `start_at` | `::test_start_at_start_at` (LIVE, `started_at` = DB clock ≥ `start_at`, deadline = `core.clock.start_deadline`, `genesis_hash` = `h0`, `started` valid against the WS schema, audited), `::test_no_start_before_start_at`, `::test_late_start_after_downtime` (D17). `tests/concurrency/test_join_concurrency.py`: the start-race tests rerun with the engine's start (its `_engine_start` stand-in goes away). |
| Closer: award, `closed` with `finalHash` | `::test_close_awards_last_bidder` (award winner = leader = the last bid's user; winning bid = max seq; `claim_deadline = closed_at + 14 d`; `closed {closedAt, winnerHandle, totalBids, finalHash = last_bid_hash}`; `drop.closed` on `drops`; audited), `::test_close_no_bids_no_winner_final_hash_is_genesis`, `::test_close_at_safety_stop`, `::test_bid_extends_the_deadline_closer_rearms` |
| The closer replaces `tests/_closer.py` (B06 race rerun) | `tests/concurrency/test_bid_vs_closer.py`: all four tests use `lifecycle.close_due` / `close_in`. `tests/_closer.py` is deleted. They expect AWARDED / NO_WINNER instead of CLOSED (D7), keep `closed_at = deadline_at` and the re-check of `clock_timestamp() >= deadline_at` under `FOR UPDATE`, and still require both orders. |
| Sweeper every 1 s; on boot, sweep first | `::test_sweeper_closes_overdue_drops`; criterion 2's tests |
| `phase.soon` 60 s before each phase boundary | `::test_phase_soon_60s_before_boundary` (a LIVE drop 61 s before its phase-2 boundary: the event's `created_at` is the boundary − 60 s, within one tick; `{nextPhaseIndex, at, newResetS}` valid), `::test_phase_soon_once_per_boundary` (two engines → one event), `::test_phase_soon_again_after_a_resume_moves_the_boundary`, `::test_no_phase_soon_past_the_safety_stop`, `::test_no_phase_soon_while_paused` |
| Admin pause/resume/cancel with a second approver | `tests/integration/test_admin_lifecycle_api.py`:<br>• `::test_pause_needs_a_second_admin`: A → 202 `AdminApproval` PENDING, the drop unchanged; A again with the `approvalId` → 409 `NEEDS_APPROVAL`; B → 200 `AdminDropRow` PAUSED; `paused {reason}`; bids → `NOT_LIVE`.<br>• `::test_resume_needs_a_second_admin`, `::test_cancel_not_approved_by_its_scheduler` (the admin who published it → 409 `NEEDS_APPROVAL`, D9).<br>• `::test_expired_approval_409`, `::test_approval_for_another_drop_or_action_422`, `::test_second_request_while_one_is_pending_409`.<br>• `::test_wrong_state_409[pause_scheduled\|pause_after_deadline\|resume_live\|cancel_postponed\|cancel_awarded\|cancel_after_deadline]`.<br>• `::test_same_key_replays_202_and_200`, `::test_roles_403[FINANCE\|SUPPORT\|COMPLIANCE]`, `::test_reason_with_personal_data_422`, `::test_pending_approvals_in_the_admin_list`, `::test_failed_apply_leaves_the_approval_pending`. |
| Cancel refunds every entry fee and bid fee, restores tokens | Criterion 4, plus in `test_cancel_refunds.py`: `::test_cancel_scheduled_refunds_entry_fees`, `::test_cancel_paused_drop`, `::test_restored_tokens_ignore_the_3_held_cap` (D5), `::test_refund_gives_limit_room_back` (D4), `::test_cancel_with_paid_flags_off_still_refunds`.<br>`tests/concurrency/test_cancel_concurrency.py`: `::test_cancel_vs_bids` (bids racing the cancel: every 201 committed before it and is refunded; afterwards `NOT_LIVE`), `::test_overlapping_cancels_and_postpones_no_deadlock` (users in several drops refunded at once; wallets locked in user-id order). |
| `modules/outbox` relay | `tests/integration/test_outbox_relay.py`: `::test_relay_publishes_in_id_order_to_channels` (`drop.<id>` → `drop:<id>`, `user.<id>` → `user:<id>`, `drops` → `drops`; payload JSON-equal; `published_at` set), `::test_two_relays_skip_locked_publish_once`, `::test_redis_down_rows_wait_then_catch_up` (nothing marked while Redis is stopped; one warning; catches up after), `::test_redis_down_never_delays_closes` (an engine whose publisher fails still closes on time) |
| `ADMIN_ADJUSTMENT` guard | Criterion 6, plus `test_b07_db_guards.py::test_approval_rows[insert_not_pending\|approve_own\|change_after_approval\|delete\|amount_over_1000\|kind_columns]` |
| Audit stays synchronous (B04 decision 3) | `test_engine_lifecycle.py::test_every_transition_audited` (one row per transition, in its transaction; the ENGINE, or both admins; the chain verifies) |
| From B05: reschedule = new drop; wrong state → 409; start `FOR UPDATE` vs join `FOR SHARE`; publish < 30 min; lock waits | `::test_postponed_stays_postponed` (the 0005 status guard refuses POSTPONED → SCHEDULED); the 409 tests above; the join-vs-start reruns; `test_admin_drops_api.py::test_publish_within_30_min_of_start_409` and `::test_create_with_registration_opening_after_the_gate_422` (D3); `tests/concurrency/test_engine_locks.py::test_start_outwaits_a_join_stuck_on_a_wallet` (a join holds `FOR SHARE` ~2 s on a wallet wait; the start's 5 s `lock_timeout` outlasts it) and `::test_lock_timeout_is_retried` (55P03 → retried next tick, no half state) |
| From B06: genesis at the start; no final status → LIVE; every `BID_DEBIT` refunded; tokens restored; counters never go down | `::test_start_sets_genesis`; `test_b07_db_guards.py::test_drop_status_transitions[...]` (every allowed transition passes, the rest are refused; D2); criterion 4 |
| Invariants | `tests/integration/test_invariants.py`: each new kind is caught (§2.5 `invariants`) |
| Contract | `tests/contract/test_b07_responses_match_contract.py`: the command route's 202 / 200 / 403 / 404 / 409 (`INVALID_STATE`, `NEEDS_APPROVAL`) / 422 against their declared schemas; `AdminDropRow.pendingApprovals`; every new WS payload (`started`, `phase.soon`, `paused`, `resumed`, `closed`, `cancelled`, `postponed`) with `serverTime` added, as B08 will; the request schema accepts and refuses the same bodies as the code |
| Migration 0005 | `tests/integration/test_migrations.py` (up/down from empty, round trip, column set) |
| No PII in logs (rule 11) | `tests/integration/test_no_pii_in_logs.py::test_b07_flows_log_no_pii` (engine loops including relay errors, admin commands with reasons, refunds; at DEBUG) |
| Core logic, tests first | `tests/unit/core/test_lifecycle.py`, `tests/unit/core/test_clock.py` (resume), `tests/unit/core/test_schedule.py` (D3 rules), `tests/property/test_lifecycle_props.py` (allowed transitions; resume; `phase.soon` at most once per boundary; the gate) |

## 2. Files

### 2.1 Contract first (`contracts/openapi.yaml` 0.4.0 → **0.5.0**, CHANGELOG with **Frontend** notes; D19)

Committed before any code.
- `POST /admin/drops/{dropId}/{action}`, for `pause`, `resume`, `cancel` (D8):
  - roles ADMIN, OPS;
  - without `approvalId` → **202 `AdminApproval`** (PENDING; expires after `ADMIN_APPROVAL_TTL_S`, 15 min by
    default);
  - a **different** admin sends the same action with that `approvalId` → **200 `AdminDropRow`** (applied);
  - 409 `NEEDS_APPROVAL`: approving your own request, or the cancel of a drop you created or published (D9);
  - 409 `INVALID_STATE`: the status doesn't allow it, the deadline has passed (D10), another request for this action
    is pending, or the approval expired or was used;
  - 422 `VALIDATION`: an `approvalId` that isn't a UUID, doesn't exist, or is for another drop or action;
  - the `reason` of pause and cancel is shown to users (WS `paused` / `cancelled`, `DropResult.cancelReason`),
    and the approver's `reason` is their note in the audit log (D12).
- `publish`: also 409 `INVALID_STATE` when `startAt` is less than 30 min away (D3).
- New `AdminApproval` schema: `approvalId`, `dropId`, `action`, `status` (PENDING, APPROVED, EXPIRED),
  `requestedBy`, `requestedAt`, `expiresAt`, `reason`, `approvedBy`, `approvedAt`.
- `AdminDropRow.pendingApprovals` (required array of `AdminApproval`): what the console's Approve button needs.
- `AdminDropCreate` description: `startAt` at least 30 min ahead; `registrationOpensAt` at most `startAt` − 30 min
  (D3).
- `DropStatus` description: POSTPONED is final (a new date is a new drop); the close goes straight to AWARDED or
  NO_WINNER, so CLOSED isn't produced (D7).
- `ws-events.schema.json`:
  - new `postponed` message (D12);
  - `paused.reason` / `cancelled.reason` are the public reason;
  - `phase.soon` is sent again when a resume moves the boundary;
  - `closed.finalHash` is the genesis hash when there were no bids.
- `info.version` 0.5.0 in the contract and in `create_app`.
- Golden (D11): `tools/gen_golden.py` gains `resume_cases()` → `contracts/golden/resume_cases.csv` (regenerated,
  never hand-edited; noted in the CHANGELOG for drop-frontend).

### 2.2 Migration `0005_engine_approvals` (0001–0004 untouched)

- **`admin_approvals`**, one table for drop commands and ledger adjustments (D18):
  - `id uuid PK`, `kind` (`DROP_PAUSE`, `DROP_RESUME`, `DROP_CANCEL`, `ADMIN_ADJUSTMENT`), `drop_id` (drop kinds),
    `user_id` + `amount_santim` (adjustments: signed, ≠ 0, |amount| ≤ ETB 1,000 per PRD §8);
  - `reason` (5–500), `requested_by uuid`, `requested_at` (ms), `expires_at`;
  - `status` (PENDING, APPROVED, EXPIRED), `approved_by`, `approved_at`, `approval_note`;
  - CHECKs tie the columns to the kind and to the status.
- **`guard_admin_approval_write`** (BEFORE INSERT OR UPDATE):
  - an insert is PENDING with no approver;
  - an update only goes PENDING → APPROVED (`approved_by` ≠ `requested_by`, set once) or PENDING → EXPIRED;
  - every other column is frozen, and APPROVED / EXPIRED are final.
  - Grants: `drop_app` SELECT, INSERT, UPDATE (no DELETE); `drop_readonly` SELECT.
  - A partial unique index: one PENDING request per (drop, kind).
- **`require_approved_admin_adjustment`** (ADR-009 amendment; BEFORE INSERT ON `ledger_entries` WHEN
  `type = 'ADMIN_ADJUSTMENT'`): an APPROVED `ADMIN_ADJUSTMENT` approval with `id = NEW.ref_id`, the same user and the
  same signed amount, and an approver who isn't the requester. Pinned `search_path`, schema-qualified names, fails
  closed. Plus `CREATE UNIQUE INDEX … ON ledger_entries (ref_id) WHERE type = 'ADMIN_ADJUSTMENT'`: each approval backs
  at most one entry.
- **`drops`**: `funding_checked_at timestamptz` (ms), `phase_soon_index smallint NOT NULL DEFAULT 0` (D13),
  `cancel_reason text` (5–500, D12).
- **`drops_status_guard`** (BEFORE UPDATE OF status; D2): only the TDD §3.2 transitions:
  - DRAFT → SCHEDULED;
  - SCHEDULED → LIVE, POSTPONED, CANCELLED;
  - LIVE → PAUSED, CLOSED, AWARDED, NO_WINNER, CANCELLED;
  - PAUSED → LIVE, CANCELLED;
  - CLOSED → AWARDED, NO_WINNER;
  - AWARDED → FULFILLED, FORFEITED (B10).
  - So a final status never goes back to LIVE (the B06 status cache relies on it), and POSTPONED never goes back to
    SCHEDULED (B05 D14).
- **`free_tokens.restores_bid_id uuid UNIQUE REFERENCES bids`**: a token restored for a cancelled token bid,
  at most one per bid (D5).
- Downgrade drops all of it. Same rules as 0002–0004 (statements one by one, pinned `search_path`).

### 2.3 `app/core` (tests first; stays at 100 % coverage)

- `clock.py`: `resume_deadline(started_at, paused_total_ms, paused_at, deadline_at, now, phases, max_duration_s) ->
  (paused_total_ms, deadline)` (D11):
  - total = previous total + (now − paused_at);
  - deadline = min(now + max(deadline_at − paused_at, reset × 1000), new hard stop);
  - reset = the phase's reset at the pause (frozen while paused).
- New `lifecycle.py`:
  - constants: `FUNDING_GATE_LEAD_MS` (30 min), `PHASE_SOON_LEAD_MS` (60 s), `CLAIM_WINDOW` (14 days),
    `RESTORED_TOKEN_VALIDITY` (30 days);
  - `gate_due` / `gate_outcome`; `close_check` (CLOSE / NOT_DUE / NOT_LIVE); `command_check(action, status, now,
    deadline)` (D10);
  - `phase_soon(started_at, paused_total_ms, now, phases, max_duration_s, announced_index)` and its due time;
  - `ALLOWED_TRANSITIONS` (mirrors the DB guard; a test pins them equal).
- `schedule.py`: `validate_schedule` also returns `START_TOO_SOON` and `REGISTRATION_AFTER_FUNDING_GATE` (D3).

### 2.4 `app/shared`

- `db.py`: `tx(engine, lock_timeout_ms=…)`; `LIFECYCLE_LOCK_TIMEOUT_MS = 5000` (D15).
- `outbox.py`: the new events (§3.4) in the docstring; the Redis message is the payload as stored (D16).
- `config.py`: the settings in §3.5, validated (positive).

### 2.5 Modules (imports only through `interface.py`)

- **`modules/lifecycle`** (new; no tables of its own): the TDD §3.2 transitions, used by the engine process and
  the admin commands. A separate module because the transitions need drops, registrations, bids, wallet,
  free_tokens, awards and audit, while registrations and bids already import drops (one module doing it all would
  import in a cycle).
  - Engine side: `start_drop`, `check_funding`, `close_due` / `close_in` (the latter in the caller's transaction,
    for the race tests), `announce_phase`, `due_work`.
  - Admin side: `lock`, `pause`, `resume`, `cancel` (in the caller's transaction, on a drop it already locked).
  - README.
- **`modules/outbox`** (new): `relay_once(engine, publisher, batch)` and `run_relay(...)`; `channel_for(topic)`;
  a `Publisher` protocol and `RedisPublisher` (timeout, one warning per outage, never logs payloads). README.
- **`modules/approvals`** (new; owns `admin_approvals`): `request(...)`, `lock_for_approval(...)`,
  `mark_approved(...)`, `pending_for_drops(...)`, the same for `ADMIN_ADJUSTMENT` (no route uses those in B07: D18).
  README.
- **`modules/awards`** (first code; owns `awards`): `create_award(conn, drop_id, winner, bid_id, closed_at)`. B10
  builds the rest. README status.
- **`modules/drops`**:
  - `lock_for_lifecycle` (`FOR UPDATE`, the whole row);
  - the state writers `mark_live`, `mark_closed`, `mark_paused`, `mark_resumed`, `mark_cancelled`,
    `mark_postponed`, `mark_gate_checked`, `mark_phase_announced`, each guarded by the expected old status;
  - `due_work` (the sweep query, with the DB clock);
  - `peek_for_command` (unlocked, for approval requests);
  - README.
- **`modules/registrations`**: `lock_for_refund(conn, drop_id)` (`FOR UPDATE`, in user-id order), `mark_refunded`,
  `count_active` in the interface. README.
- **`modules/bids`**: `bids_for_refund(conn, drop_id)` (id, user, paid_with, ledger entry, fee, token,
  `accepted_at`) and `winning_bid(conn, drop_id, seq)` (id, user, handle, hash). README: final statuses are now
  DB-guarded.
- **`modules/wallet`**: `refund_spend(conn, user_id, debit_entry_id, type_, ref_type, ref_id, idem_key, *,
  charged_at)`. In one savepoint it books `credit(..., reverses=)` and gives the spend counters back (D4). A replay
  gives nothing back twice. `ledger-money` review.
- **`modules/limits`**: `give_back_counters(conn, user_id, amount, charged_at)`. It takes back exactly what
  `charge_counters` added on that Addis day and month, under the same row locks, after the wallet lock. README:
  K7 settled.
- **`modules/free_tokens`**: `restore_for_bid(conn, user_id, bid_id, now)` (new token, `grant_day` NULL,
  `expires_at = now + 30 d`, `ON CONFLICT (restores_bid_id) DO NOTHING`). README.
- **`modules/audit`**: `actors_of(conn, entity, entity_id, actions)` (who created / published a drop; D9).
- **`modules/admin`**: router (request / approve for pause, resume, cancel; the publish lead time), schemas
  (`AdminApprovalOut`, `pendingApprovals`), README.
- **`modules/invariants`**, new kinds:
  - `award_missing`: a winner status without an award, or an award on any other status;
  - `close_time_wrong`: a finished drop with `closed_at` ≠ `deadline_at`;
  - `cancel_refund_missing`: a CANCELLED drop with an unrefunded `BID_DEBIT` or entry fee, a registration that
    isn't REFUNDED, or a token bid without its restored token;
  - `postpone_refund_missing`;
  - `refund_without_cancel`: a `DROP_CANCEL_REFUND` or `ENTRY_FEE_REFUND` for a drop that isn't CANCELLED or
    POSTPONED;
  - `restored_token_link`.

### 2.6 Entrypoints

- `app/entrypoints/engine.py` (§3.1): leader election, `leader_loops` (tick / sweeper, timers, relay), clean
  shutdown, `assert_deployment_env` at boot (like the worker), an `engineId` per process (logged, put in its audit
  rows).
- `app/entrypoints/api.py`: version 0.5.0.

### 2.7 Tests and helpers

- New `tests/_engine.py`: run `leader_loops` in-process against the test DB and Redis; spawn and SIGKILL an engine
  subprocess (env from `DbUrls` and the Redis URL); `wait_until(predicate, timeout)` polling the DB.
- `tests/_api.py`: two-admin helpers (`command(...)`, `approve(...)`, admin subs A and B).
- Delete `tests/_closer.py`. Update:
  - `test_bid_vs_closer.py` and the join start-race tests (as in §1);
  - `test_admin_drops_api.py::test_other_commands_not_available_yet` (only unknown actions → 422 now);
  - `tests/unit/test_shared_basics.py::test_engine_heartbeats_until_stopped` (the new loop);
  - any status helper the 0005 guard refuses (e.g. `test_drops_api._set_status` goes SCHEDULED → LIVE → AWARDED
    instead of jumping).

### 2.8 Docs

- **ADR-012** "Drop engine": one leader on advisory lock 42; ticks plus one-shot timers; the DB is re-read rather
  than the outbox; a relay that never sits on the clock path; lock timeouts and retries.
- **ADR-013** "Two-person admin approvals": the 202 / `approvalId` flow, `NEEDS_APPROVAL`, the scheduler rule, TTL,
  the approvals table and its guard.
- ADR-009 amendment marked implemented (migration 0005).
- Module READMEs as listed.
- `infra/README.md`: the engine needs a direct, session-mode DB connection (no transaction pooler: the advisory
  lock is per session); run one active engine plus one standby; Redis isn't needed for closes.
- Hand-offs written into the B08, B10, B11 and B12 specs (§6). `report.md` at the end.

## 3. Behaviour (so you can veto)

### 3.1 The engine process (`python -m app.entrypoints.engine`)

- **Standby.** A dedicated connection, outside the action pool, runs `SELECT pg_try_advisory_lock(42)` every
  `ENGINE_STANDBY_POLL_S` until it gets the lock. The lock is held by the session, so it is released when the process
  or that connection dies.
- **Leader.** It sweeps once at boot, then runs three asyncio tasks: the tick, the timers and the relay.
  - Every tick first checks the lock connection (`SELECT 1`). On an error the engine steps down: it cancels its
    tasks, drops the connection and goes back to standby.
  - Until it notices (at most one tick), another engine may already be acting. That is safe: every action re-checks
    its state under `FOR UPDATE` (criterion 3).
- **Tick = the sweeper, every `ENGINE_TICK_S` (1 s).** One query (`drops.due_work`, with `clock_timestamp()`)
  returns two lists:
  - **due now**:
    - LIVE past its deadline → close;
    - SCHEDULED, at or past `start_at` − 30 min, and not gate-checked → gate;
    - SCHEDULED at or past `start_at` → start (the gate runs first if it was missed);
    - LIVE with its next boundary at most 60 s away and not announced → `phase.soon`;
  - **due before the next tick** (plus a margin): the same kinds, with their DB due times.

  Due-now work runs at once, with at most `ENGINE_MAX_CONCURRENCY` (8) actions at a time and one per drop. The rest
  arms one-shot timers:
  - close at `deadline_at` + `ENGINE_CLOSE_DELAY_MS` (50 ms, TDD);
  - start at `start_at`;
  - gate at `start_at` − 30 min;
  - `phase.soon` at the boundary − 60 s.

  DB times become local monotonic times through the offset the tick query measures.
- **Why the DB and not the outbox for timers (D13).** Deadlines only move later: a bid never shortens the clock,
  and a resume adds the paused time. So a timer armed from an old deadline can only fire **early**. It then finds
  "not due" under the lock and re-arms from the deadline it read. Re-reading the DB every tick picks up drops the
  engine didn't start itself. The outbox adds nothing here.
- **Failures.**
  - 55P03 (`lock_timeout`) → the action is retried at the next tick.
  - Any other error → logged with safe fields only, then retried at the next tick. The leader loop never dies of
    one drop.
  - SIGTERM → stop arming timers, let running actions finish, unlock, exit.
- **Late start (D17).** If the engine was down at `start_at`, the drop starts when the engine is back:
  `started_at` = now, with an audited `lateByMs`. Joins closed at `start_at` regardless.

### 3.2 The transactions

Each one: `tx(lock_timeout 5 s)` → `drops … FOR UPDATE` first → `now = db_now_ms()` after the lock → re-check the
state → writes → outbox → audit last. No network calls. Lock order everywhere: drop → (approval) → registration →
wallet → spend_counters → free_tokens (new rows only) → audit, with users always in ascending id order, so two
refunding transactions can't deadlock.

1. **Gate.** Runs when the drop is SCHEDULED, `funding_checked_at` is NULL and `now ≥ start_at − 30 min`. It counts
   ACTIVE registrations. With at least `min_registrations`: `funding_checked_at = now`, and the outcome PASS is
   audited (`drop.funding_gate`). Otherwise it postpones.
2. **Postpone.**
   - POSTPONED, `funding_checked_at = now`.
   - The drop's registrations `FOR UPDATE`, in user-id order. Each paid one gets `wallet.refund_spend(
     ENTRY_FEE_REFUND, REGISTRATION, drop_id, "refund:<entry id>", reverses = entry id,
     charged_at = registered_at)` and is then marked REFUNDED (0003: refund first). Unpaid ones are just marked
     REFUNDED.
   - Outbox: `postponed` (`drop.<id>`) and `drop.postponed` (`drops`).
   - Audit `drop.postponed` {registered, minRegistrations, refunds, refundedSantim}.
3. **Start.** Runs when the drop is SCHEDULED and `now ≥ start_at`.
   - The gate runs first if `funding_checked_at` is NULL, and may postpone instead.
   - LIVE; `started_at = now`; `deadline_at = core.clock.start_deadline(now, phases, max_duration_s)`;
     `genesis_hash = coalesce(genesis_hash, h0(drop, start_at, ladder, phases))`; `phase_soon_index = 0`.
   - Outbox `started {seq 0, startedAt, deadlineAt, resetS}`. Audit `drop.started` {startedAt, lateByMs}.
   - Joins waiting on `FOR SHARE` then see LIVE → `JOIN_CLOSED` (B05).
4. **Close (TDD §5.3 exactly).** Runs when the drop is LIVE and `now ≥ deadline_at`. Otherwise: "not due" (the
   deadline it read is returned, and the timer re-arms) or "not live" (the timer is dropped).
   - `closed_at = deadline_at`.
   - `last_seq = 0` → NO_WINNER; the final hash is `genesis_hash` (or `h0` when an older start left it NULL).
   - Otherwise the bid with `seq = last_seq` gets an `awards` row: winner = that bid's user, which must equal
     `leader_user_id`; `claim_deadline = closed_at + 14 d`. Status AWARDED; the final hash is `last_bid_hash`.
   - Outbox `closed {seq, closedAt, winnerHandle (the bid's hashed handle snapshot), totalBids = last_seq,
     finalHash}` and `drop.closed {status, closedAt}` (`drops`).
   - Audit `drop.closed` {status, totalBids, finalHash, winningBidId, driftMs = now − deadline}.
   - CLOSED is never committed (D7).
5. **`phase.soon`.** Runs when the drop is LIVE. `core.lifecycle.phase_soon(started_at, paused_total_ms, now,
   phases, max_duration_s, phase_soon_index)` gives `{nextPhaseIndex, at, newResetS}` when the next boundary before
   the safety stop is at most 60 s away and hasn't been announced. Then `phase_soon_index = nextPhaseIndex` and
   outbox `phase.soon` (seq = `last_seq`). Not a transition, so no audit row.
6. **Pause (admin).** Allowed when LIVE and `now < deadline_at` (else 409 `INVALID_STATE`: "not live", or "the
   deadline has passed; the drop is closing", D10). PAUSED, `paused_at = now`. Outbox `paused {reason}`. Audited.
7. **Resume (admin).** Allowed when PAUSED.
   - `(paused_total_ms, deadline_at) = core.clock.resume_deadline(...)`.
   - LIVE; `paused_at = NULL`; `phase_soon_index` = the current phase index, so a boundary the pause moved is
     announced again.
   - Outbox `resumed {deadlineAt, pausedTotalMs}`. Audited.
8. **Cancel (admin).** Allowed when SCHEDULED, PAUSED, or LIVE before its deadline (D10).
   - CANCELLED; `cancel_reason`.
   - Registrations `FOR UPDATE`, in user-id order. For each user:
     - the entry fee → `ENTRY_FEE_REFUND`, as in the postpone;
     - each BALANCE bid → `DROP_CANCEL_REFUND` (ref BID, `reverses` = the bid's `BID_DEBIT`, key
       `refund:<debit id>`, `charged_at = accepted_at`);
     - each FREE_TOKEN bid → `free_tokens.restore_for_bid`;
     - then REFUNDED.
   - `bids_used` and `spent_santim` stay as they are (0003).
   - Outbox `cancelled {reason}` and `drop.cancelled`.
   - Audit `drop.cancelled` {reason, approvalId, requestedBy, approvedBy, refunds, refundedSantim, tokensRestored}.

### 3.3 Admin commands and approvals

**Request (no `approvalId`):**
1. `lock_key` + replay (admin scope).
2. An unlocked `drops.peek_for_command`: 404, or 409 `INVALID_STATE` if the action doesn't apply now.
3. `approvals.request(kind, drop, reason, requested_by, now)`. A pending request that has expired is marked
   EXPIRED; a live one → 409 `INVALID_STATE` ("a cancel request is already waiting for approval").
4. Store the 202 `AdminApproval`; audit `approval.requested`.

**Approve (with `approvalId`):**
1. `lock_key` + replay.
2. `lifecycle.lock` (the drop `FOR UPDATE`), then `now`.
3. `approvals.lock_for_approval` (`FOR UPDATE`):
   - unknown, or for another drop or action → 422;
   - expired (by time or status) or already APPROVED → 409 `INVALID_STATE`;
   - requested by the caller → 409 `NEEDS_APPROVAL`;
   - for a cancel, the caller created or published the drop (`audit.actors_of`) → 409 `NEEDS_APPROVAL` (D9).
4. `lifecycle.pause | resume | cancel(conn, drop, now, reason = the request's reason, …)`. A 409 `INVALID_STATE`
   rolls everything back, and the approval stays PENDING.
5. `approvals.mark_approved(approver, note = body.reason, now)`.
6. Store the 200 `AdminDropRow`; the transition's audit row goes last and names both admins and the approval.

### 3.4 Events (outbox; B08 adds `serverTime`)

| Topic | `type` | Payload (besides `type`, `dropId`) | Written by |
|---|---|---|---|
| `drop.<id>` | `started` | `seq` 0, `startedAt`, `deadlineAt`, `resetS` | start |
| `drop.<id>` | `phase.soon` | `seq`, `nextPhaseIndex`, `at`, `newResetS` | phase.soon |
| `drop.<id>` | `paused` | `seq`, `reason` | pause |
| `drop.<id>` | `resumed` | `seq`, `deadlineAt`, `pausedTotalMs` | resume |
| `drop.<id>` | `closed` | `seq`, `closedAt`, `winnerHandle`, `totalBids`, `finalHash` | close |
| `drop.<id>` | `cancelled` | `seq`, `reason` | cancel |
| `drop.<id>` | `postponed` (new, D12) | `seq` | postpone |
| `drops` | `drop.closed` | `status`, `closedAt` | close (B10 result notices) |
| `drops` | `drop.postponed`, `drop.cancelled` | — | postpone, cancel (B10 refund notices) |

No PII in any payload. No per-user `you` events on cancel or postpone: there would be up to one per registration,
and the client refetches `/drops/{id}/me` (and later `/wallet`) on `cancelled` or `postponed`. The relay publishes
each stored payload unchanged to `drop:<id>`, `user:<id>` or `drops`, in id order. Delivery is at least once:
after a failed batch, the published prefix is marked and the rest is retried.

### 3.5 Settings (defaults)

| Setting | Default | |
|---|---|---|
| `ENGINE_TICK_S` | 1.0 | the sweeper interval (spec: every 1 s) |
| `ENGINE_CLOSE_DELAY_MS` | 50 | the close timer at `deadline_at` + 50 ms (TDD §5.3) |
| `ENGINE_STANDBY_POLL_S` | 1.0 | a standby retries the lock this often |
| `ENGINE_MAX_CONCURRENCY` | 8 | actions at once (each holds one pooled connection) |
| `RELAY_BATCH` / `RELAY_IDLE_MS` / `RELAY_REDIS_TIMEOUT_MS` | 500 / 50 / 1000 | |
| `ADMIN_APPROVAL_TTL_S` | 900 | a pending request expires after 15 min |

Product rules stay constants, not settings: the gate at T−30 min, `phase.soon` 60 s ahead, the 14-day claim window,
the 30-day restored token, lock 42, and the 5 s lifecycle `lock_timeout`.

## 4. Conflicts and decisions (not resolved silently)

| # | Topic | What the docs say | Recommendation |
|---|---|---|---|
| D1 | Funding gate: refunds and threshold | TDD §5.3: "No money has moved, so nothing needs refunding" (pre-v1.1 text). TDD §0, §3.2 and the spec: postponing refunds every entry fee. PRD §9: the threshold is "break-even bidders ÷ activation rate". | Refund (TDD §0 beats older sections; CLAUDE.md). The threshold is the drop's `min_registrations`: the admin console derives it from the break-even. |
| D2 | Reschedule and status transitions | TDD §3.2: POSTPONED → reschedule → SCHEDULED. B05 D14: a reschedule is a new drop. B06: no transition may take a final status back to LIVE. | Follow D14. Migration 0005 adds `drops_status_guard` with exactly the §3.2 transitions (minus POSTPONED → SCHEDULED), so the B06 status cache can't be wrong even after a code bug. Test helpers that jump statuses walk real transitions instead. |
| D3 | Publishing less than 30 min before the start (B05 hand-off) | A publish at T−20 would meet the gate at once and, with registration just open, always postpone. A drop whose registration opens after T−30 has the same problem. Nothing in the docs. | Create and publish require `startAt` at least 30 min ahead (create: 422 `VALIDATION`, `guardrail.start_too_soon`; publish: 409 `INVALID_STATE`). Create also requires `registrationOpensAt ≤ startAt − 30 min` (422, `guardrail.registration_after_funding_gate`). The gate then always runs on a full window. **Product call**: a longer minimum is easy to add. |
| D4 | Do refunds give spend-limit room back? (B03 K7) | TDD §3.4: `ENTRY_FEE_DEBIT` and `ENTRY_FEE_REFUND` "both count in spend_counters". `charge_counters` only adds today. | Yes. A refund takes back exactly what its debit added, on the Addis day and month of the charge (`registered_at` for an entry fee, `accepted_at` for a bid: the `now` the charge used). A user whose drop was cancelled isn't left locked out of today's limit for money they got back. `/me` today's spend goes down after a refund. Alternative: counters only ever grow (simpler, stricter). |
| D5 | Restoring free tokens | TDD §5.3: "restored with a 30-day expiry". PRD §7.3: at most 3 held; grants need `FREE_TOKENS_ENABLED`. The used token can't be "unused" (`free_token_link` invariant). | Insert a new token per cancelled token bid (`restores_bid_id` unique, `grant_day` NULL, 30 days), even past the 3-held cap and with the flag OFF: it gives back what the user had, like refunds (never gated, ADR-009). While the flag is OFF it simply can't be used. |
| D6 | Ledger types on cancel | Spec: "Cancel refunds every entry fee and bid fee (`DROP_CANCEL_REFUND`)". Migration 0002 lets `DROP_CANCEL_REFUND` reverse only a `BID_DEBIT`; TDD §3.2 refunds entry fees as `ENTRY_FEE_REFUND`. | Entry fees → `ENTRY_FEE_REFUND`, bid fees → `DROP_CANCEL_REFUND`. Each names its debit (`reverses`), so the DB checks every amount. |
| D7 | CLOSED as a stored status | TDD §3.2: LIVE → CLOSED → AWARDED / NO_WINNER. TDD §5.3 does all of it in one transaction ("status → AWARDED"). B06's race test expects CLOSED. | The close commits AWARDED or NO_WINNER directly; CLOSED is never stored (it stays in the enum and in `FINAL_STATUSES`). The contract says so, and the race test is updated. The WS `closed` event plus `drop.closed` on `drops` are TDD §5.3's "drop.closed + drop.result". For a drop with no bids, `finalHash` is the genesis hash (the chain head). |
| D8 | The two-person flow | Spec: "`NEEDS_APPROVAL` → approval record → apply". Contract: the body has `approvalId` ("second approver's approval id"), 202 "awaiting approval", 200 "applied"; `NEEDS_APPROVAL` is in `ErrorCode`. No approval schema, no TTL, no list. | The first admin's command → **202 `AdminApproval`** (stored, so a same-key retry replays it). A different admin repeats the command with the `approvalId` → applied, 200. `NEEDS_APPROVAL` (409) answers an admin who tries to approve their own request (or, for a cancel, a drop they scheduled: D9). TTL 15 min; one pending request per drop and action; roles ADMIN and OPS for both steps. `AdminDropRow.pendingApprovals` gives the console what it needs for an Approve button. Alternative: the first call answers 409 `NEEDS_APPROVAL` with the `approvalId` in the problem body. Not stored by the convention, so a retry would make a second record. |
| D9 | "Nobody can both schedule a drop and approve its cancellation" (PRD §8; narrowed to the creator by D29) | No mechanism anywhere. The B05 audit rows record who created and who published each drop. | Enforce it for cancel: an admin who created or published the drop may request its cancel but not approve it (409 `NEEDS_APPROVAL`). Not for pause or resume (the PRD names cancellation only). Two admins are enough: the scheduler requests, the other approves. |
| D10 | Pause or cancel after the deadline but before the close | Not specified. TDD: "a bid and the closer can never both succeed"; the deadline decides. | 409 `INVALID_STATE` ("the drop has ended and is being closed"). The closer awards it within ~50 ms, so a late pause can't reopen a won drop, and a late cancel can't take a win away. Cancel stays possible for SCHEDULED, PAUSED and LIVE before the deadline. POSTPONED, DRAFT and the final statuses → 409. |
| D11 | Resume maths | TDD §5.3: `deadline = now + max(remaining_at_pause, reset_s)`, uncapped. B02 C8: cap it at the new hard stop (or the next bid would *shorten* the clock), "add golden rows via the generator". | `core.clock.resume_deadline`, capped at the new hard stop, the reset of the phase at the pause. Golden `resume_cases.csv` generated by `tools/gen_golden.py` (an independent reference for a clock rule). Drop-frontend is told, though the mini-app doesn't compute it. Alternative: core unit and property tests only, with no new golden file. |
| D12 | Postpone notice and public reasons | TDD §5.3: "move to POSTPONED and notify"; the WS schema has no postponed event. The contract says the command `reason` goes into the audit log. WS `paused.reason` / `cancelled.reason` and `DropResult.cancelReason` show a reason to users. TDD §6.2 says `paused` / `resumed` carry "deadline"; the schema says `paused {reason}`, `resumed {deadlineAt, pausedTotalMs}`. | Add WS `postponed` (waiting-room users otherwise watch a countdown that never starts), and `drop.postponed` for B10's SMS/push. The requester's reason is public: it is sent in `paused` / `cancelled`, and a cancel's is also stored as `drops.cancel_reason`. It is already refused if it holds personal data, and the contract will say it is public. The approver's reason stays in the audit log. The schema wins over the TDD §6.2 table. |
| D13 | Engine state in the DB | TDD: the closer's timers are "updated from outbox events"; spec: "refresh from outbox/DB". `phase.soon` and the gate have no stored state, so a restart or a second engine would repeat or miss them. | Timers come from the DB every tick, plus the re-check under the lock (§3.1: a timer can only be early). `drops.funding_checked_at`: the gate runs once, at T−30, as the PRD says; a later leave can't postpone the drop. `drops.phase_soon_index`: each boundary is announced once, and again if a resume moved it. |
| D14 | Cancel or postpone in one transaction | TDD §5.3: "in one transaction". At launch size (thousands of registrations) that holds the drop and every refunded wallet for seconds. | One transaction, as the TDD says: it is atomic and needs no "refunds pending" state. Criterion 4 measures it at 50 bidders. If the numbers say it won't scale, B12 gets a batched cancel (CANCELLED first, refunds per user batch, idempotent per debit). |
| D15 | Lock waits (B05 concurrency L3) | Spec: give start, cancel and postpone a longer `lock_timeout` than the join's (2 s), and retry on 55P03. | 5 s for every engine and admin lifecycle transaction (`tx(lock_timeout_ms=5000)`). The engine retries at the next tick. An admin command answers 503 + `Retry-After` (the contract convention); retrying with the same key is safe. |
| D16 | Where the relay runs, and what it publishes | TDD §1.3: "Engine = its own asyncio process (Postgres only)… Clock-critical logic never depends on Redis". TDD §12 and the spec put the relay with the engine. B06/B08: payloads are complete except `serverTime`. | The relay runs in the engine process as its own task. A Redis outage delays events, never a close (tested). Each Redis message is the stored payload unchanged; B08 adds `serverTime`. Topics → channels as in `app/shared/outbox.py`. |
| D17 | A start after engine downtime | TDD: `started_at = clock_timestamp()`. No rule for "very late". | Start late, audit `lateByMs`, log a warning; the gate runs first if it was missed too. Alternative (**product call**): postpone a drop that is more than N minutes late. |
| D18 | `ADMIN_ADJUSTMENT` approvals (ADR-009 amendment) | "An approved record signed by two different admins that names the same user and amount; each approval backs at most one entry." No adjustment API in the contract or the spec. PRD §8: adjustments never above ETB 1,000. | One `admin_approvals` table for drop commands and adjustments, with its own write guard, plus the ledger trigger and the unique index. Amounts are capped at ETB 1,000. B07 adds **no adjustment route** (none is in the contract); the A1 / B11 ledger admin builds request → approve → book on `approvals.interface`. The trigger stops bugs and misuse of the app role's normal paths, not a fully compromised app role, which could forge both rows (ADR-009 already rejected a separate role). |
| D19 | Contract version | README: breaking → minor bump while < 1.0. The admin console gets a 202 body, new create and publish rules and `pendingApprovals`; the mini-app gets a new WS message type. | **0.5.0**, with "Breaking for the admin console" and "Breaking for the mini-app" sections and **Frontend** notes, as in 0.3.0 and 0.4.0. |

## 5. Risks

1. **Close latency in a burst.** 100 drops closing at the same instant commit one after another on the global
   audit lock, and the pool bounds concurrency. The spread case should sit near 60–100 ms. The burst case is
   reported and guarded at 3 s; if it exceeds 1 s, the report says so and B12 gets the numbers.
2. **Large cancels and postpones (D14).** One transaction locks every refunded wallet until commit. While it runs,
   those users' bids in other drops can wait up to their 2 s `lock_timeout` and get 503. That is fine at pilot size
   (1 drop a day); the measured duration goes into the report.
3. **The ETB 2,000 hard ceiling (DB CHECK).** A refund can't push a balance past it, and if one would, the whole
   cancel or postpone fails. In practice the top-up cap (ETB 1,000) and the monthly limit make that need many
   concurrently cancelled drops for one user. It is recorded, not handled.
4. **Subprocess timing in the failover tests.** Python startup takes ~1–2 s. The tests poll the DB with deadlines
   instead of sleeping, use generous timeouts, and kill every child process in a `finally`.
5. **Advisory locks and connection poolers.** A transaction-mode pooler (pgbouncer) would break the leader lock.
   The infra README says the engine connects directly.
6. **Leadership overlap.** Up to one tick of two engines acting at once. Safe by construction (criterion 3's
   test).
7. **Relay order.** Outbox ids are taken at insert, so a lower id can commit after a higher one. Per drop, `bid`
   events still go out in seq order (the drop lock serialises them). Clients dedupe on seq and resync on gaps (WS
   schema). The relay publishes at least once.
8. **Backdated times in tests** (the 5-minute pause, overdue drops). The DB clock still decides every comparison
   the code makes; only the stored history is shifted.
9. **The status guard (D2)** may break test helpers that jump statuses. They get fixed in this task; no production
   code jumps.
10. **`make verify` time** grows by roughly 1–2 min (latency, failover, the 50-bidder cancel). The report gives the
    number.
11. **Frontend.** A new WS type; for the admin console a 202 body, new create and publish rules, and
    `pendingApprovals`. The CHANGELOG marks each one.

## 6. Follow-ups (outside B07)

- **B08:** forward `started`, `phase.soon`, `paused`, `resumed`, `closed`, `cancelled` and `postponed`, adding
  `serverTime`. A PAUSED snapshot freezes the phase (`now = paused_at`). The Redis message is the outbox payload.
- **B10:** result and refund notices from `drop.closed`, `drop.postponed` and `drop.cancelled`. Redis pub/sub
  loses messages while nobody listens, so read the `drops` topic rows from the outbox table (or a stream) for
  anything that must not be missed. Awards rows with `claim_deadline`; AWARDED → FORFEITED is allowed by the
  guard.
- **B11 (or whoever builds D1–D4):** `GET /drops/{id}/result`: `cancelReason` from `drops.cancel_reason`,
  `refundedSantim` from the refunds, and the genesis hash as `finalHash` for NO_WINNER (the daily root covers those
  drops too).
- **B12:** close latency on the target hardware; a batched cancel if D14's numbers call for it; purging published
  outbox rows; engine metrics (close drift, timer lateness, relay lag) on OpenTelemetry; the engine failover
  runbook; an optional spend-counter invariant (counters = net spend per period).
- **A1 / B11:** the ledger adjustment API on `approvals` (D18).
- **Ops:** one engine leader plus a standby, each with a direct (session-mode) DB connection.

## 7. After approval: changes from the four reviews (21 Nov 2026)

The reviewer agents (`ledger-money`, `concurrency-clock`, `security-privacy`, `contract-keeper`) found no HIGH
issue in the money, locking or security code, and one HIGH in the contract (D20). These decisions were made
while addressing their findings. None was in the approved plan, so each is listed here.

**Decided 21 Nov 2026** (the user left the open calls to me): keep D20–D28 as made; D21 stays `results`;
D29 bars the creator only (below); D3 and D17 stay as approved.

| # | Topic | Finding | Decision |
|---|---|---|---|
| D20 | WS `seq` dedupe | contract HIGH: the schema's blanket "clients dedupe on seq" would throw away `closed`, `paused`, `cancelled` and a re-sent `phase.soon`: every lifecycle message carries the last bid's seq. TDD §5.4 says "clients dedupe on `seq`". | Contract 0.5.0: only `bid` messages are deduped and gap-checked on seq; lifecycle messages are always applied (re-`sub` when one disagrees with the client's state). TDD §5.4's sentence is read as being about bids, as B05 and B06 already did for `registered` and `you`. |
| D21 | Where POSTPONED is listed | contract MEDIUM: POSTPONED is final (D2), but `upcoming` listed it, so postponed drops (start passed) sort first there forever. | `results` lists it with the other final statuses. **Decided:** kept. Keeping it in `upcoming` until its start time would make the lists depend on the clock (a drop moving between pages while someone pages) for 30 minutes of visibility the `postponed` event and B10's notices already give. |
| D22 | `isLeader` on a cancelled drop | contract LOW: it stayed true for the last bidder. | Always false on a CANCELLED drop. |
| D23 | One pending request per drop and command (D8) | security MEDIUM: one admin, or a stolen admin token, can hold the pause or cancel of a drop for everyone, with no way to withdraw it. | One PENDING request per drop, command and **requester**. Applying one sets the others for that command aside (`SUPERSEDED`), so none of them applies a stale intent later. |
| D24 | Personal data in reasons | security LOW: bypasses of the B05 rule (commas, stars, wide spaces, full-width digits or `＠`, "(at)", links, bidi or NUL characters); the reason is now public. | One check (`redaction.public_text_problem`: NFKC first) in the API, in `approvals` and in the cancel writer. A NUL is a 422 now, not a 500. |
| D25 | A leader that disappears without closing its connection | concurrency MEDIUM, security LOW: no keepalive, so the session (and lock 42) could outlive a frozen or unplugged leader for about 2 h. | The lock session starts with TCP keepalives, `tcp_user_timeout` 10 s and `idle_session_timeout` = the new `ENGINE_LOCK_IDLE_TIMEOUT_S` (30 s; at least 3 ticks). The lock check has a time limit. A hanging unlock drops the session. A standby logs `engine_work_overdue` with the lock holder's pid. Timers use the monotonic clock. |
| D26 | Approval times and lifetimes | money and security LOW | `requested_at` and `approved_at` must be the DB clock (within a minute); a request is open for at most 24 h (DB CHECK and the service). An `ADMIN_ADJUSTMENT` is booked before its approval expires. `cancel_reason` is final once set. A nightly `admin_adjustment_unapproved` invariant. |
| D27 | Redis in production | security LOW: the relay now publishes private `user:<id>` events. | Production refuses a `REDIS_URL` that isn't set explicitly or has no credentials. TLS is recommended (infra README), not enforced. |
| D28 | Migration 0005 edited after it was first written | — | 0005 is unmerged and has only run in throwaway Testcontainers databases, so it was changed in place rather than adding a 0006. CLAUDE.md's rule covers applied migrations. A local dev database that already ran the old 0005 needs `alembic downgrade 0004_bids` and then `upgrade head`. |
| D29 | D9 with only two admins | security LOW: when one admin creates a drop and the other publishes it, neither may approve its cancel. | **Decided:** bar only the admin who **created** the drop. PRD §8 says "schedule", and the PRD's "Drop scheduler" is the create form (pick a product, start time, ladder, phases; it "blocks scheduling" on a guardrail): the TDD's publish is a later review step. Barring the publisher too (as D9 first did) left no way to cancel a drop, an emergency control that refunds everyone, when two admins split creating and publishing. Now two admins can always cancel: the creator requests, the other approves. The approver is still never the scheduler. |
