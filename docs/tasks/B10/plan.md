# B10 — Awards, claims call desk, notifications, share — plan

**Branch:** `task/B10` (from `main` 4b401f6) · **Status:** approved 23 Nov 2026 as written (recommended option for D1–D15).
**Sources:** `spec.md`; TDD §0 (rows 4, 5, 9, 10), §2.4, §3.2, §4 (`awards`), §4.1 (`prize_claims`,
`claim_contact_attempts`, claim rule), §7.1 (v1.1 endpoint changes), §7.3, §8.2 (phone privacy), §11.2, §11.4;
PRD §4.5, §5.2 E, §5.4, §8 (winner desk, roles); CLAUDE.md rules 1–11; ADR-002, -006, -010, -011, -012, -013;
B04 (users owns the preference columns, `SmsPort`/`PushPort`), B05 (share, `drop.published`), B07 hand-offs
(award row, `drops` topic events, refunds); `contracts/openapi.yaml` 0.10.2; `docs/telebirr.md` Q6, Q8.
**Golden CSVs:** unchanged, none new (the frontend computes nothing here).
**New dependencies:** none. The SMS sink adapter uses `httpx` (already a runtime dependency); the snapshot
file is plain JSON compared in the test (no snapshot library).
**`make perf`:** not required. B10 changes no bid path, engine, gateway or webhook code: the engine's
`create_award` stays as B07 wrote it, and the new worker jobs run in the worker process.

## 1. Acceptance criteria → tests

DB tests are `@pytest.mark.slow` (Testcontainers Postgres + Redis), API calls go through the real app
in-process (`httpx.ASGITransport`), as in B05–B09. AWARDED drops are made with the B07 helpers (a LIVE drop on
the DB clock, bids through the API, `lifecycle.close_due`), so every award is a real one.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | Non-winner calling award endpoints → 403 | `tests/integration/test_claims_api.py::test_non_winner_403[get\|claim\|callback]` × callers: another registrant who bid, a user who never joined, and the **winner of another drop**. Each → 403 `FORBIDDEN`; nothing written (no `prize_claims` row, no audit row, no idempotency row). `::test_no_award_403[live\|no_winner\|cancelled\|unknown_id]`: a drop without an award answers 403 too, the same body (D5). `::test_suspended_winner_403`, `::test_admin_token_on_user_route_401`, `::test_winner_200` (the control: the winner gets 200 on all three). |
| 2 | Claim state machine transitions covered by tests; illegal ones rejected | **Core, tests first:** `tests/unit/core/test_claims.py::test_transition_table` walks **every** (status × event) pair of §3.1 (9 statuses × confirm, callback, 4 attempt outcomes, 4 admin targets, deadline) against an expected table: allowed → the new status; refused → `ClaimRefused(reason)`. `::test_unreachable_after_two_no_answers_2h_apart`, `::test_two_no_answers_under_2h_stay_calling`, `::test_busy_does_not_count`, `::test_reached_resets_the_count`, `::test_callback_starts_a_new_round`, `::test_wrong_number_is_unreachable_at_once`, `::test_delivery_agreed_needs_a_reached_attempt`, `::test_final_statuses_absorb`. `tests/property/test_claims_props.py::test_random_event_sequences_stay_in_the_graph` (any sequence: every reached status is reachable in §3.1's graph, DELIVERED/FORFEITED never change, UNREACHABLE only after 2 counted NO_ANSWERs ≥ 2 h apart or a WRONG_NUMBER). **API:** `test_claims_api.py::test_illegal_user_transitions_409[...]` (claim when DELIVERY_AGREED / DELIVERED / FORFEITED, callback when UNCLAIMED / DELIVERY_AGREED / DELIVERED, claim or callback after the deadline) → 409 `INVALID_STATE`, nothing changed (and `::test_callback_when_details_confirmed_is_a_no_op` → 200, unchanged); `tests/integration/test_admin_claims_api.py::test_illegal_admin_transitions_409[...]` (OUT_FOR_DELIVERY from CALLING, DELIVERED from DELIVERY_AGREED, DELIVERY_AGREED without a REACHED attempt, anything after DELIVERED / FORFEITED, an attempt on UNCLAIMED / FORFEITED); `::test_full_happy_path` (confirm → NO_ANSWER → NO_ANSWER +2 h → UNREACHABLE (+ SMS row) → callback → REACHED → DELIVERY_AGREED → OUT_FOR_DELIVERY → DELIVERED: award FULFILLED, drop FULFILLED; one audit row per status change, the chain verifies). **DB backstop:** `tests/integration/test_b10_db_guards.py::test_claim_status_guard[...]` (raw `UPDATE` as `drop_app` of every illegal pair → refused by the 0011 trigger; `recipient_name` and `drop_id` immutable) and `::test_award_status_guard[...]`. |
| 3 | Reminder jobs fire at the right times for 3 drops in different locales (snapshot the SMS sink) | `tests/integration/test_reminders.py::test_reminders_at_the_right_times_snapshot`: three SCHEDULED drops (products "Galaxy A17", "LG TV 43", "Tecno Spark"), registrants with locale `am`, `en`, `om` respectively (each drop also has one registrant with `reminders_enabled = false`, one with `sms_reminders = false`, one SUSPENDED user and one REFUNDED registration). The fan-out takes `now` as an argument (production passes the DB clock), so the test sweeps a virtual clock from `start − 16 min` to `start + 1 min` in 1 s steps and records the first `now` at which each row appears: REMINDER_15M exactly at `start − 15 min`, REMINDER_1M exactly at `start − 60 s`, never twice. The sender then delivers to the **real SMS sink app** (`tools/sms_sink.py` in-process via `httpx.ASGITransport`, through `adapters/sms/sink.py`) and the mock push adapter. `GET /messages` of the sink is compared with `tests/snapshots/b10_reminders_sms.json` (to, text, locale, purpose; sorted), push messages with `b10_reminders_push.json`. `DROP_UPDATE_SNAPSHOTS=1` rewrites them. `::test_reminders_on_the_db_clock`: one drop at DB now + 62 s with the real `notifications_tick` every 0.5 s → the 1-min row's `created_at` is within [start − 60 s, start − 59 s]. `::test_late_window_skipped` (worker down: a 15-min reminder is still sent until `start − 10 min`, never after; D11), `::test_postponed_drop_no_reminders`, `::test_opt_out_after_fan_out_is_respected` (prefs re-read at send). Core: `tests/unit/core/test_notices.py::test_due_reminders_boundaries`, `::test_render_every_kind_every_locale` (om → en). |
| 4 | Contact phones visible only to OPS/SUPPORT; purged 90 days after delivery (job test) | `test_admin_claims_api.py::test_queue_roles[OPS\|SUPPORT]` → 200 with `contactPhone`; `::test_queue_roles_403[ADMIN\|FINANCE\|COMPLIANCE]` and the same for `POST …/attempts` and `PATCH` (D4). `::test_contact_phone_not_in_audit_outbox_or_logs` (every claim flow at DEBUG: no audit row, outbox payload, notification `params` or log line holds the contact phone or the MSISDN). `test_b10_db_guards.py::test_readonly_role_cannot_select_contact_phone` (`drop_readonly`: `SELECT contact_phone` → permission denied; the other columns readable). **Purge job:** `tests/integration/test_claim_jobs.py::test_purge_90_days_after_delivery`: claims DELIVERED 91 and 89 days ago (on the DB clock; `delivered_at`/`finished_at` set back as the migrator) → after `purge_claim_contacts`, the first has `contact_phone` NULL, `agreed_slot.place` removed, `contact_purged_at` set, one `claim.contact_purged` audit row (no phone in it); the second is untouched. `::test_purge_90_days_after_forfeit` (D3), `::test_purge_is_idempotent`, `::test_purged_claim_reads_null` (`GET /awards/…` and the queue show `contactPhone: null`), `test_b10_db_guards.py::test_purge_refused_before_90_days` (the trigger refuses a NULL phone on a claim finished < 90 days ago, and on an unfinished one). |

**Spec scope beyond the four criteria**

| Scope item | Test(s) |
|---|---|
| `POST /awards/{dropId}/claim`: name from KYC (read-only), contact phone editable | `test_claims_api.py::test_claim_copies_the_kyc_name` (a `recipientName` in the body → 422: unknown field), `::test_contact_phone_normalised_and_validated` (+2519…, +2517…; anything else 422), `::test_change_phone_until_delivery_agreed`, `::test_new_phone_when_unreachable_requests_a_callback` (D12), `::test_same_key_replays`, `::test_other_body_same_key_422`, `::test_unclaimed_get_prefills_msisdn` (UNCLAIMED: `contactPhone` = the owner's own MSISDN, D6) |
| `POST /awards/{dropId}/callback` | `::test_callback_from_unreachable_and_calling`, `::test_callback_twice_is_a_no_op`, `::test_callback_after_deadline_409` |
| `GET /admin/claims` (queue), `POST …/attempts`, `PATCH …` | `test_admin_claims_api.py::test_queue_order_and_contents` (CALLBACK_REQUESTED first, then DETAILS_CONFIRMED, CALLING, UNREACHABLE, DELIVERY_AGREED, OUT_FOR_DELIVERY; deadline ascending; UNCLAIMED and final ones left out; `overdue` after the deadline), `::test_attempt_logged_with_agent`, `::test_note_with_phone_number_422`, `::test_patch_requires_slot_proof_reason[...]`, `::test_delivered_needs_id_checked`, `::test_admin_forfeit_with_reason` (also from UNCLAIMED), `::test_admin_same_key_replays` |
| 2 NO_ANSWER ≥ 2 h apart → UNREACHABLE + SMS | `::test_second_no_answer_2h_later_unreachable_and_sms` (the 2 h are simulated by moving the first attempt's `attempted_at` back as the migrator; the DB clock decides), `::test_second_no_answer_under_2h_stays_calling`, `::test_unreachable_sms_goes_to_the_msisdn` (not the contact phone; one per round) |
| 14-day deadline → FORFEITED job | `test_claim_jobs.py::test_forfeit_unclaimed_after_14_days`, `::test_forfeit_unreachable_after_14_days`, `::test_no_forfeit_while_delivery_agreed_or_calling` (D1: left for OPS, `overdue` in the queue), `::test_forfeit_sets_award_and_drop` (award FORFEITED, drop FORFEITED via the 0005 guard, audit by the WORKER), `::test_forfeit_vs_claim_race` (`tests/concurrency/test_claim_concurrency.py`: a claim POST racing the job at the deadline → exactly one wins under the drop lock; the other sees the result) |
| Notifications: joined, 15-min, 1-min, result, refunds, limit near, new-drop alerts | Criterion 3, plus `tests/integration/test_notifications.py`: `::test_result_notices_winner_and_losers` (winner: push + SMS always; losers by prefs; D7), `::test_no_winner_notice`, `::test_postponed_refund_notice_amount_equals_ledger`, `::test_cancelled_refund_notice_amount_equals_ledger` (amount = Σ the drop's `ENTRY_FEE_REFUND` + `DROP_CANCEL_REFUND` rows of that user), `::test_free_drop_postponed_notice_by_prefs`. Joined and limit near stay in-app (D8): `::test_join_and_limit_near_send_nothing` |
| `drops` events read from the outbox table, not only the channel | `::test_events_read_from_outbox_with_redis_down` (Redis stopped: every `drop.published` / `drop.closed` / `drop.postponed` / `drop.cancelled` is still handled), `::test_cursor_never_skips_a_late_commit` (a `drops` row with a lower id committed after a higher one is still handled; §3.2), `::test_events_handled_once` (two ticks at once, a re-run after a crash: one notification per (user, kind, channel, ref)) |
| New-drop alerts (`new_drop_alerts`), quiet hours 23:00–07:00, ≤ 3 marketing per week | `::test_new_drop_alert_opted_in_only` (also skips users on a break, excluded, suspended, or without the current consent), `::test_quiet_hours_defer_to_0700_addis` (published at 23:30 Addis → `not_before` 07:00; core `test_notices.py::test_quiet_hours_release[22:59\|23:00\|03:00\|06:59\|07:00]`), `::test_weekly_cap_three` (the 4th in 7 days → SKIPPED `CAP`), `::test_alert_expires_at_start`, `::test_reminders_ignore_quiet_hours` |
| Outbid push when the app is in the background | **Not built** (D9): no push channel exists yet (telebirr Q6). Recorded as a follow-up |
| Share link | No change: `docs/telebirr.md` Q8 is still unanswered, so `SHARE_URL_TEMPLATE` stays. B05's tests cover it |
| SMS sink adapter, push mock, gateway placeholder | `tests/unit/adapters/test_sms_sink.py` (posts to the sink, maps errors to `SmsUnavailable`, never logs the number or text), `::test_gateway_placeholder_fails_closed` (D10) |
| Sender: commit first, send second; at least once; expiry | `test_notifications.py::test_sender_leases_then_sends`, `::test_crash_after_send_resends_after_lease` (accepted duplicate, risk 2), `::test_sms_down_retries_until_expiry_then_expired`, `::test_reminder_for_a_drop_no_longer_scheduled_skipped` |
| Invariants | `tests/integration/test_invariants.py`: `claim_status_mismatch` (award ↔ claim ↔ drop status disagree) and `award_unclaimed_past_deadline` (UNCLAIMED/UNREACHABLE more than 1 h past the deadline: the job is stuck) are each caught |
| Contract | `tests/contract/test_b10_responses_match_contract.py`: every new status of every B10 route against its declared schema; request schemas accept and refuse the same bodies as the code |
| Migration 0011 | `tests/integration/test_migrations.py` (up/down from empty, round trip, column set, grants) |
| No PII in logs (rule 11) | `tests/integration/test_no_pii_in_logs.py::test_b10_flows_log_no_pii` (claims, attempts, purge, fan-out, sender with the sink failing; at DEBUG) |
| Worker wiring | `tests/unit/test_worker.py::test_b10_jobs_registered` (`notifications_tick` every 5 s, `forfeit_expired_claims` every minute, `purge_claim_contacts` daily; all `unique=True`) |

## 2. Design

### 2.1 Claim state machine (`app/core/claims.py`, pure)

`Claim.status` is the `prize_claims.status` when a claim row exists, else the award's (`UNCLAIMED`, or
`FORFEITED` for an award forfeited before anyone confirmed). A **round** starts when details are confirmed and
at every callback; `prize_claims.round_started_at` marks it. Counted NO_ANSWERs: attempts of the round after its
last REACHED.

| From \ event | confirm (winner) | callback (winner) | attempt REACHED / BUSY | attempt NO_ANSWER | attempt WRONG_NUMBER | admin target | deadline job |
|---|---|---|---|---|---|---|---|
| UNCLAIMED | → DETAILS_CONFIRMED (new round) | 409 | 409 | 409 | 409 | FORFEITED (reason) | → FORFEITED |
| DETAILS_CONFIRMED | phone updated | 200, no change | → CALLING | → CALLING, or UNREACHABLE (rule) | → UNREACHABLE | FORFEITED | stays (overdue) |
| CALLING | phone updated | → CALLBACK_REQUESTED (new round) | → CALLING | rule | → UNREACHABLE | DELIVERY_AGREED (needs a REACHED in the round + slot), FORFEITED | stays (overdue) |
| CALLBACK_REQUESTED | phone updated | 200, no change | → CALLING | rule | → UNREACHABLE | FORFEITED | stays (overdue) |
| UNREACHABLE | phone updated → CALLBACK_REQUESTED (new round) | → CALLBACK_REQUESTED (new round) | → CALLING | stays | stays | FORFEITED | → FORFEITED |
| DELIVERY_AGREED | 409 | 409 | logged, no change | logged | logged | DELIVERY_AGREED (new slot), OUT_FOR_DELIVERY, FORFEITED | stays |
| OUT_FOR_DELIVERY | 409 | 409 | logged | logged | logged | DELIVERED (proof, `idChecked`), DELIVERY_AGREED (failed delivery, new slot), FORFEITED | stays |
| DELIVERED, FORFEITED | 409 | 409 | 409 | 409 | 409 | 409 | — |

- **Rule:** UNREACHABLE when the round has ≥ 2 counted NO_ANSWERs and the first and last are ≥ 2 h apart
  (`attempted_at`, DB clock). Entering UNREACHABLE queues `CLAIM_UNREACHABLE` (SMS to the telebirr MSISDN +
  push; `ref_id` = that attempt, so once per round).
- **Deadline:** winner actions (confirm, callback) after `claim_deadline` → 409 `INVALID_STATE`, decided on the DB
  clock in the transaction, whether or not the job ran. Admin actions still work after it.
- DELIVERED → award `FULFILLED`, drop `FULFILLED`; FORFEITED → award `FORFEITED`, drop `FORFEITED` (the 0005 drop
  guard already allows AWARDED → FULFILLED / FORFEITED). Both set `finished_at`, the start of the 90-day clock.
- **Locks** (every claim write, rule 3): Idempotency `lock_key` → replay → `drops` `FOR UPDATE` (an AWARDED drop
  has no bids, so no contention) → `awards` `FOR UPDATE` → `prize_claims` `FOR UPDATE` → DB clock → change →
  notification rows → store the response → audit last. The forfeit and purge jobs take the same order.
- `awards.fulfilment_status` ∈ UNCLAIMED → CLAIMED → FULFILLED, and UNCLAIMED/CLAIMED → FORFEITED (D13).

### 2.2 Notifications pipeline (`modules/notifications`)

```
worker: notifications_tick (every 5 s, unique)            ── one job, three steps, in order
  1. reminders   SCHEDULED drops whose window is open (core.notices.due_reminders) and no marker
                 → notice_fanouts(drop_id, kind) marker + one row per ACTIVE registrant per allowed channel
  2. events      outbox rows, topic 'drops', id > cursor → drop.published | drop.closed | drop.postponed |
                 drop.cancelled → markers + rows (results, refund notices, new-drop alerts)
  3. send        PENDING rows with not_before ≤ now < expires_at, FOR UPDATE SKIP LOCKED, lease 60 s → commit
                 → render (current locale, prefs re-checked) → SmsPort / PushPort outside any tx → SENT,
                 or retry with backoff until expires_at → EXPIRED
```

- **Rows hold no PII** (rule 11): `params` are the product name, amounts, the public winner handle. The MSISDN
  and open id are read at send time through `users.interface.notification_contacts` and go straight to the port.
  Text is rendered at send time, so a locale change or an opt-out between fan-out and send is respected.
- **Once:** `UNIQUE (user_id, kind, channel, ref_id)` + `ON CONFLICT DO NOTHING`, and the per-drop marker makes a
  re-run a no-op. **At least once** on the send side: a crash after the SMS left and before `SENT` resends it after
  the lease (accepted: a duplicate reminder beats a lost one).
- **Cursor:** `notification_cursor.outbox_id`. Each tick reads `drops` rows with `id > cursor` (a new partial
  index `outbox (id) WHERE topic = 'drops'`), handles all of them idempotently, and moves the cursor only past rows
  older than `NOTIFY_CURSOR_LAG_S` (300 s). A bigserial id can commit after a higher one; a row that late is
  still re-read. The relay's `published_at` is not used: these rows are read whether Redis works or not.
- **Times:** fan-out and the sender read `now` from the DB clock (`db_now_ms`); the functions take it as an
  argument so criterion 3 can sweep it.

### 2.3 Channel policy (D7; `core.notices.channels`)

| Kind | Push | SMS | Marketing (quiet hours, cap) |
|---|---|---|---|
| `REMINDER_15M` | `reminders_enabled` | `sms_reminders` | no |
| `REMINDER_1M` | `reminders_enabled` | — | no |
| `RESULT_WON` | always | always | no |
| `RESULT_LOST`, `NO_WINNER` | `reminders_enabled` | `sms_reminders` | no |
| `POSTPONED` / `CANCELLED`, refund > 0 ("ETB X is back in your balance") | always | always | no |
| `POSTPONED` / `CANCELLED`, nothing to refund (free drop) | `reminders_enabled` | `sms_reminders` | no |
| `NEW_DROP` | `new_drop_alerts` (push when available, else SMS) | | **yes**: not 23:00–07:00 Addis (deferred to 07:00), ≤ 3 per rolling 7 days, expires at start |
| `CLAIM_UNREACHABLE` | always | always (to the MSISDN) | no |

Only ACTIVE users are notified; `NEW_DROP` also skips users without the current consent, on a break or excluded
(`limits.restricted_user_ids`). With `PUSH_MODE=none` (production until Q6), push rows are not created.
Copy: am + en drafts for the M6 review, `om` → en (as the share text).

### 2.4 Worker jobs (`app/entrypoints/worker.py`)

| Job | When | What |
|---|---|---|
| `notifications_tick` | every 5 s, `unique`, `max_tries=1` | §2.2 |
| `forfeit_expired_claims` | every minute, `unique` | awards past `claim_deadline` that are UNCLAIMED or UNREACHABLE → FORFEITED, one tx per drop (§2.1 lock order), audited as the WORKER |
| `purge_claim_contacts` | daily 04:10 Addis, `unique` | claims finished ≥ 90 days ago with a phone → phone NULL, slot `place` removed, `contact_purged_at`; audited (no phone in `data`) |

## 3. Files

### 3.1 Contract first (`contracts/openapi.yaml` 0.10.2 → **0.11.0**, CHANGELOG with **Frontend** notes)

Minor bump (breaking while < 1.0: `contactPhone` becomes nullable). Committed before any code.
- `GET /awards/{dropId}`: 200 `Claim`; 401; 403 `FORBIDDEN` (not the winner, or no award: D5); 422.
- `POST /awards/{dropId}/claim`: body `{contactPhone}` exact (`additionalProperties: false`); 200 `Claim`; 401;
  403 (`FORBIDDEN`, `CONSENT_REQUIRED`); 409 `INVALID_STATE` (status, or the deadline passed); 422; 503 Busy.
- `POST /awards/{dropId}/callback`: no body; same statuses.
- `Claim`: `contactPhone` → `[string, null]` (null after the 90-day purge); descriptions map statuses to screens
  (E2, E3, G7); `attempts` = calls logged; `supportNumber` from `SUPPORT_PHONE`.
- `GET /admin/claims`: roles OPS, SUPPORT (D4); 401/403; `AdminClaimRow.status` enum, `contactPhone` nullable,
  new `overdue` (past the deadline, not final), order described; at most 500 rows.
- `POST /admin/claims/{dropId}/attempts`: `note` ≤ 500 characters, no phone numbers; 200 `Claim`; 401/403; 404
  (no award); 409 `INVALID_STATE`; 422; 503.
- `PATCH /admin/claims/{dropId}`: `status` required; `agreedSlot {at, place ≤ 200}` required with
  DELIVERY_AGREED; `proof {photoUrl https, idChecked: true}` with DELIVERED; `reason` (5–500, no personal data)
  with FORFEITED; `additionalProperties: false`; roles OPS only (D4); same error statuses.
- No new `ErrorCode`.

### 3.2 Migration `0011_claims_notifications.py` (new; 0001–0010 untouched)

- `prize_claims`: `contact_phone` DROP NOT NULL; ADD `round_started_at timestamptz NOT NULL`,
  `finished_at timestamptz`, `contact_purged_at timestamptz`; CHECKs: `(contact_phone IS NULL) =
  (contact_purged_at IS NOT NULL)`, purged ⇒ finished, DELIVERED ⇒ `delivered_at` and `proof`; trigger
  `prize_claims_guard` (allowed status pairs of §2.1, `drop_id`/`recipient_name` immutable, the phone changes only
  before DELIVERY_AGREED or to NULL when `finished_at ≤ clock_timestamp() − 90 days`).
  `REVOKE DELETE ON prize_claims FROM drop_app` (D3); `drop_readonly` gets column SELECT without `contact_phone`.
- `awards`: CHECK `fulfilment_status IN ('UNCLAIMED','CLAIMED','FULFILLED','FORFEITED')`; trigger
  `awards_guard` (allowed pairs; winner, bid, `closed_at`, `claim_deadline` immutable).
- `claim_contact_attempts`: index `(drop_id, attempted_at)`.
- New `notifications` (§2.2: `id, user_id, drop_id, kind, channel, ref_id, params, marketing, status,
  skip_reason, not_before, expires_at, lease_until, tries, provider_ref, created_at, sent_at`, the unique key, a
  partial index on due rows), `notice_fanouts (drop_id, kind) PK`, `notification_cursor` (one row). App role:
  SELECT, INSERT, UPDATE; readonly: SELECT.
- `outbox`: partial index `(id) WHERE topic = 'drops'`.

### 3.3 Code

| Area | Files |
|---|---|
| core (pure, 100 % coverage, tests first) | `app/core/claims.py` (statuses, events, `transition`, the 2 h rule, `forfeits_at_deadline`, constants), `app/core/notices.py` (kinds, `due_reminders`, `channels`, `quiet_release`, `render` with the am/en copy) |
| `modules/claims` (owns `prize_claims`, `claim_contact_attempts`) | `repo.py`, `service.py` (confirm, callback, log_attempt, admin_update, forfeit_due, purge_due, queue), `schemas.py`, `router.py` (the three `/awards` routes), `interface.py`, `README.md` |
| `modules/awards` | `lock_award`, `get_award`, `set_fulfilment`, `due_for_forfeit` in repo/service/interface; README |
| `modules/drops` | `lock_awarded` (`FOR UPDATE`), `mark_fulfilled`, `mark_forfeited`, `notice_info` (product name, start, entry fee, status) |
| `modules/admin` | `claims_router.py` (queue, attempts, PATCH via `claims.interface`); README |
| `modules/notifications` (owns the three new tables) | `repo.py`, `service.py` (fan-out, events, send), `interface.py` (`enqueue_notice` for claims, `tick`), `README.md` |
| `modules/users` | `notification_contacts(conn, ids)` (MSISDN, open id, locale, prefs, status, consent: the only way out of `users` for an MSISDN, documented), `kyc_name(conn, id)` |
| `modules/registrations` | `active_user_ids(conn, drop_id, after, limit)` (keyset) |
| `modules/wallet` | `drop_refunds(conn, drop_id) -> {user_id: santim}` (read only: Σ `ENTRY_FEE_REFUND` by registration + `DROP_CANCEL_REFUND` by the drop's bids) |
| `modules/outbox` | `drops_events_after(conn, cursor, limit)` |
| `modules/invariants` | `claim_status_mismatch`, `award_unclaimed_past_deadline` |
| ports and adapters | `SmsPort.send_sms(..., purpose, locale)`; `SmsUnavailable`, `PushUnavailable`; `app/adapters/sms/sink.py`, `app/adapters/sms/gateway.py` (placeholder: always `SmsUnavailable`, D10), `app/adapters/push/{__init__,mock}.py`; builders `build_sms`, `build_push` |
| entrypoints | `worker.py` (§2.4 jobs, SMS/push built at startup), `api.py` (claims and admin claims routers) |
| config | `PUSH_MODE` (`none`/`mock`, default `none`), `SMS_SINK_URL`, `NOTIFY_SEND_CONCURRENCY` (16), `NOTIFY_CURSOR_LAG_S` (300); `SUPPORT_PHONE` exists |
| tools | `tools/sms_sink.py`: store `purpose`; add `POST/GET /push` for dev |
| docs | TDD §4.1 (new columns, purge by NULL), §7.1 (403 rule), §11.4 (SMS gateway question); `docs/telebirr.md` new row: SMS gateway API (D10); module READMEs; `docs/tasks/B10/report.md` |

## 4. Decisions (recommended option first; approving the plan as written means the first option)

- **D1 Deadline forfeits.** At `claim_deadline` the job forfeits **UNCLAIMED and UNREACHABLE only**. A winner who
  confirmed and is waiting for our call (DETAILS_CONFIRMED, CALLING, CALLBACK_REQUESTED) or has a delivery agreed
  is not forfeited for our delay: the queue marks it `overdue` and OPS decides. Winner actions are refused after the
  deadline, so the next NO_ANSWERs make it UNREACHABLE and the job forfeits it. *Alt B:* forfeit everything
  before DELIVERY_AGREED. *Alt C:* forfeit UNCLAIMED only.
- **D2 What counts as "no answer".** NO_ANSWER only (BUSY doesn't count), counted in the round after its last
  REACHED. WRONG_NUMBER → UNREACHABLE at once (the winner fixes the number). *Alt:* BUSY counts too.
- **D3 The 90-day purge sets the phone to NULL** (and drops `agreed_slot.place`), keeping the claim row, the
  delivery proof and the attempts as evidence. It also applies 90 days after FORFEITED. 0001 granted DELETE for
  the purge, but deleting the row is impossible (the insert-only attempts reference it) and would destroy the
  delivery record: the DELETE grant is revoked. *Alt:* also purge `recipient_name` and `proof`.
- **D4 Roles.** Queue and attempts: OPS, SUPPORT. PATCH (delivery, forfeit): OPS only. ADMIN, FINANCE and
  COMPLIANCE get 403 on all three (criterion 4 names OPS/SUPPORT only). `drop_readonly` can't read
  `contact_phone`. *Alt:* PATCH for SUPPORT too.
- **D5 One answer for "not yours".** Every non-winner gets 403, also for a drop with no award or an unknown id.
  *Alt:* 404 for unknown drops.
- **D6 The owner sees their own full contact phone** in every `Claim` response (prefilled with their MSISDN while
  UNCLAIMED). TDD §8.2 says the owner sees it "only on E1 and E2": the screens decide where to show it.
  *Alt:* mask it in `GET`.
- **D7 Channel policy** as §2.3: money and win notices always go out; everything else follows the user's
  switches. *Alt:* PRD §5.4 literally (result by push + SMS to every registrant).
- **D8 Joined and limit near stay in-app.** The join's 201 and the `you` event (`todaySpentSantim`,
  `dailyLimitSantim`, B06/B08) already carry them (PRD §5.4 channel "In-app"); the worker sends nothing.
- **D9 Outbid push is deferred** to a follow-up task: telebirr hasn't said whether merchant push exists (Q6), and
  "app in background" needs presence from the gateway, which is perf-sensitive (B13). *Alt:* build presence now
  and run `make perf AB=main`.
- **D10 Adapters.** `PUSH_MODE=none|mock` (mock records in memory; dev also posts to the sink). The `gateway`
  SMS adapter is a placeholder that fails closed (rows retry and then EXPIRE), since the Ethio Telecom SMS API is
  unknown; production already requires `SMS_MODE=gateway`, so production sends no SMS until a new question row in
  `docs/telebirr.md` is answered (a launch blocker, listed in the report).
- **D11 Reminder windows.** 15-min: `[start − 15 min, start − 10 min)`; 1-min: `[start − 60 s, start)`. Missed
  windows are skipped, never sent late. The 5 s tick + send keeps the 1-min reminder within ~10 s.
- **D12 Contact phone edits** are allowed until DELIVERY_AGREED and before the deadline; a new phone while
  UNREACHABLE counts as "call me again".
- **D13 Two status columns, guarded.** `awards.fulfilment_status` is coarse (UNCLAIMED, CLAIMED, FULFILLED,
  FORFEITED), `prize_claims.status` is the call-desk detail; both change in one transaction with the drop's status,
  DB triggers refuse illegal pairs and a nightly invariant compares them.
- **D14 Forfeit by one OPS admin with a reason**, audited (TDD names no second approver for it). *Alt:* two
  admins (ADR-013), as for pause and cancel.
- **D15 Weekly marketing cap** = rolling 7 days, counting PENDING and SENT marketing rows. *Alt:* Addis calendar
  week.

- **D16 (added after approval, 23 Nov 2026; the plan missed it) `PRIZE_FULFILLMENT_ENABLED`.** PRD §11 ties the
  flag to "shipping real prizes" (tax treatment confirmed); rule 9 says it is enforced on the server, default OFF.
  While it is OFF, `PATCH` to OUT_FOR_DELIVERY or DELIVERED answers 409 `FLAG_OFF`; confirming details, calls,
  agreeing a slot and forfeiting work. The deadline job is unaffected: it forfeits only what the winner left
  (never confirmed, or unreachable), which doesn't depend on our being able to ship. *Alt:* gate the whole claim
  flow, or pause the deadline while the flag is OFF.

## 5. Conflicts between docs (none resolved silently)

1. **Spec vs PRD §5.4, marketing:** the spec names quiet hours only; PRD §5.4 also caps marketing at 3 a week.
   Planned: both (D15).
2. **Spec "joined" and "limit near" in the worker vs PRD §5.4 "In-app":** planned in-app only (D8).
3. **PRD §5.4 "Result: Push + SMS"** for everyone vs the opt-ins in TDD §4.1 (`sms_reminders`) and SMS cost:
   D7.
4. **PRD §5.2 E** (choose delivery or pickup, track Preparing → Out for delivery → Delivered) vs **TDD §0 row 4**
   (phone-call flow E1 → E2 → E3, G7): TDD §0 wins (CLAUDE.md). Delivery or pickup is agreed on the call
   (`agreedSlot.place`).
5. **TDD §7.1 v1.0** `POST /awards/:dropId/claim` "delivery or pickup details" vs the v1.1 row `{contactPhone}`:
   v1.1 wins. **TDD §7.3** `/admin/v1/awards (verify, ship, proof)` vs the v1.1 `/admin/v1/claims` routes: the
   claims routes replace it; the TDD line gets a note.
6. **TDD §8.2** "the owner sees their own full number only on E1 and E2" vs the `Claim` schema returning
   `contactPhone` on every read (E3, G7): D6.
7. **0001 grants DELETE on `prize_claims` for the purge** vs the insert-only `claim_contact_attempts` that
   references it and the delivery evidence: D3 (purge by NULL; 0011 drops `NOT NULL` and revokes DELETE).
8. **`Claim.contactPhone` is a required string** in the contract vs the 90-day purge: nullable in 0.11.0.
9. **"14 days to claim"** (PRD §4.5, TDD §3.2 "not claimed in 14 days") doesn't say whether a confirmed winner
   still waiting for our call is forfeited: D1.
10. **TDD §4.1 "2 attempts with no answer"** vs the spec's "2 NO_ANSWER": whether BUSY and WRONG_NUMBER count: D2.
11. **The contact phone is purged "90 days after delivery"**: nothing says when for a forfeited claim: D3.
12. **Settings already require `SMS_MODE=gateway` in production**, but no gateway API is known (TDD §11.4 Q3 is
    about short codes only): D10.
13. **PRD §4.5 "the product returns to the pool and this is published"**: the FORFEITED drop status is public in
    the results list; returning stock to the pool isn't modelled (`products.stock` isn't decremented by a drop
    today). Planned: nothing beyond the status; listed as a follow-up.

## 6. Risks

1. **Outbox tailing:** a `drops` row committed more than `NOTIFY_CURSOR_LAG_S` after its insert would be missed.
   Transactions here are bounded by 5 s statement and lock timeouts, so 300 s is wide. The B12 outbox purge must
   keep `drops` rows above the cursor (noted in `modules/outbox/README.md`).
2. **Duplicates and volume:** at-least-once sending can repeat an SMS after a crash; a big drop fans out thousands
   of rows. Batches of 500 rows per transaction, 16 sends at once, 5 s port timeouts; a tick that overruns is
   skipped by `unique`.
3. **No real SMS gateway or push yet** (D9, D10): in production nothing leaves until the questions are answered.
   Launch blocker, in the report.
4. **Copy:** am/en drafts, `om` → en. Needs the M6 review.
5. **`make verify` takes ~19 min**; new slow tests add perhaps a minute. Criterion 3 sweeps a virtual clock
   instead of waiting 15 minutes.
6. **Two status columns** (D13) can drift; the triggers and the invariant are the guard.

## 7. Follow-ups (not in B10)

- Outbid push (D9) once telebirr answers Q6; it needs gateway presence and a `make perf` run.
- Real SMS gateway adapter once its API is known (D10).
- Share deep link once Q8 is answered (spec: switch `SHARE_URL_TEMPLATE` only then).
- A claim reminder to UNCLAIMED winners before the deadline (e.g. day 7 and day 12), and a forfeiture notice.
- Purge of old `notifications` rows (B12, with the outbox purge).
- Product stock back to the pool on FORFEITED (conflict 13).

## 8. Commit plan

1. Contract 0.11.0 + CHANGELOG (alone, first).
2. `core.claims` + `core.notices` with their unit and property tests (tests first).
3. Migration 0011 + DB guard tests.
4. `modules/claims`, `awards`, `drops` additions, user routes + criterion 1/2 API tests.
5. Admin claims routes + criterion 4 role tests.
6. Ports, SMS/push adapters, sink changes.
7. `modules/notifications` (fan-out, events, sender) + criterion 3 snapshot tests.
8. Worker jobs (forfeit, purge, tick) + job tests; invariants.
9. Docs (TDD, telebirr.md, READMEs), reviewer-agent fixes, `make verify`, report.

## 9. Changes after the reviews (24 Nov 2026; decided by me, for your review)

The four reviews (security-privacy, concurrency-clock, ledger-money, contract-keeper) found two highs I had
missed and several mediums. What changed (the report lists every finding):

- **D16 refined:** only OUT_FOR_DELIVERY (the prize ships) needs `PRIZE_FULFILLMENT_ENABLED`; recording the
  delivery of a prize already out does not (ledger review L4). The flag is now also enforced in the database
  (0011 trigger `prize_claims_fulfilment_flag`, ADR-009's `require_feature_flag`; ledger M1), and checked after
  the 404.
- **D17 (security H1/H2): Idempotency-Key copies hold no personal data.** The key tables are append-only and
  the purge can't reach them, so a stored claim response has no name, phone or place; a replay returns it with
  those fields read now (after the purge: none). This is a second exception to CLAUDE.md rule 5's "a replay
  returns the stored response" (rule 5 updated; contract descriptions say so).
- **D18: what `drop_readonly` reads** shrinks: a claim's status columns only (not the name, phone, address or
  proof), not an attempt's note, not `admin_idempotency_keys.response_json` / `request_hash`, not
  `idempotency_keys.request_hash` (a claim's is a brute-forceable hash of the phone: security M1).
- **The sender** (concurrency H1): a hard timeout per send, outcomes recorded per wave with a lease token, a
  settings check that a pass fits inside its lease (`NOTIFY_SEND_BATCH` default 200 → 128), FAILED after the
  last try at lease time, sending in its own job (`send_notifications`). Risk 2's "a tick that overruns is
  skipped by `unique`" was wrong: arq keys a cron run by its time.
- **The event reader** (concurrency M2): the cursor `SKIP LOCKED` (a second tick skips the step), one
  transaction per event, NEW_DROP audiences across transactions, errors isolated per step and per row.
- Smaller: ASCII digits only in the phone pattern (a non-ASCII digit was a 500); notes refuse Ethiopic numerals
  and O/I/l for digits; the claim's clock never goes before its round or last call; a wrong id on the call desk
  never locks a LIVE drop; end times pinned to the DB clock by the trigger; staging must set `SMS_MODE` and a
  sink there must be https; a forfeit lock timeout skips one drop, not the run; `sum(...)::bigint`.

