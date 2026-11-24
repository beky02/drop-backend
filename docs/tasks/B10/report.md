# B10 — Awards, claims call desk, notifications, share — report

**Date:** 24 Nov 2026 · **Branch:** `task/B10` from `main` 4b401f6 · **Contract** 0.10.2 → **0.11.0** ·
**Migration** 0011 · **Golden CSVs:** unchanged · **No new dependency** · **No PR:** the repository has no remote.

**Status: done, waiting for your review of D16–D18** (decided after approval; plan §9). All four criteria are met.
`make verify` exited 0 at 1477194 (all 8 steps green: 3,646 passed, `app/core` 100%). `make perf AB=main` ran on AC
power: every run passed, and the bid path is the same as `main` or better. The four reviews found two highs and
several mediums. All are fixed and tested.

## In plain words
- **Winners claim by phone call.** The winner confirms their details (the name is locked to the telebirr KYC
  name; only the contact phone can be changed), the call desk calls, and logs each call. Two unanswered calls at
  least 2 hours apart (or a wrong number) make the claim "unreachable": the winner gets an SMS and sees G7 with
  "call me again". The desk agrees a slot, sends the prize out and marks it delivered with a photo and an ID
  check. Then the award and the drop are FULFILLED.
- **Only the winner** gets an answer from the award routes; everyone else gets the same 403, also for drops
  with no award.
- **14 days:** at the deadline an award nobody claimed, or a winner nobody could reach, is FORFEITED by a job.
  A winner who confirmed and is waiting for our call is not punished for our delay: the queue shows it as
  overdue and Ops decides.
- **Contact phones** are visible only to Ops and Support (and to the winner, who typed them), never logged or
  audited, unreadable by the reporting role, and deleted 90 days after the claim ended.
- **Shipping a real prize needs `PRIZE_FULFILLMENT_ENABLED`** (plan D16): with the flag OFF, everything up to
  an agreed slot works, but "out for delivery" and "delivered" answer 409 `FLAG_OFF`.
- **Notifications** are rows in the database, sent by the worker: reminders 15 minutes (push + SMS by the
  user's switches) and 1 minute (push) before the start, results, refund notices with the exact amount, the
  "couldn't reach you" SMS, and new-drop alerts (marketing: never 23:00–07:00 Addis, at most 3 a week). The
  worker reads drop events from the outbox table, so nothing is lost while Redis is down.
- **Not yet live:** there is no real SMS gateway (its API is unknown: new question Q10, a launch blocker) and
  no push channel (telebirr Q6). In production nothing is sent until those are answered. The share link stays
  as B05 built it (Q8 unanswered). Outbid push is deferred (plan D9).

## What changed
| Area | Files |
|---|---|
| Contract | `contracts/openapi.yaml` 0.11.0 (award routes, call desk routes, `Claim` / `AdminClaimRow` exact, `contactPhone` nullable, `overdue`, D16 `FLAG_OFF`), `contracts/CHANGELOG.md` |
| Core (pure, 100 %) | `app/core/claims.py` (state machine, 2 h rule, deadline, purge timing), `app/core/notices.py` (reminder windows, channels, quiet hours, cap, am/en copy) |
| Migration | `0011_claims_notifications.py`: `prize_claims` (nullable phone, `round_started_at`, `finished_at`, `contact_purged_at`, CHECKs, `prize_claims_guard`), `awards` status CHECK + `awards_guard`, attempts index + note length, `notifications` / `notice_fanouts` / `notification_cursor` (+ guards), outbox `drops` index, grants (no DELETE on claims; readonly can't read the phone or the place) |
| Claims | `app/modules/claims/` (repo, service, schemas, router, interface, README) and `app/modules/admin/claims_router.py` |
| Notifications | `app/modules/notifications/` (repo, service, interface, README) |
| Other modules | awards (lock, get, status), drops (lock awarded, end status, notice info, starting soon), users (claim identity, notification contacts, alert audience), registrations (`registrant_ids`), wallet (`drop_refunds`, read only), outbox (`drops_events_after`), invariants (`claim_status_mismatch`, `award_unclaimed_past_deadline`) |
| Ports, adapters | `SmsPort` (+`locale`, `aclose`), `PushPort` (+`available`, `aclose`), `SmsUnavailable`, `PushUnavailable`; `adapters/sms/{sink,gateway}.py`, `adapters/push/` |
| Entrypoints, config | worker: `notifications_tick` (5 s), `forfeit_expired_claims` (1 min), `purge_claim_contacts` (daily 04:10 Addis); API: both routers; settings `SMS_SINK_URL`, `PUSH_MODE`, `NOTIFY_*`, `RATE_LIMIT_CLAIMS_*`; production refuses `PUSH_MODE=mock` |
| Tools, docs | `tools/sms_sink.py` (purpose, `/push`), TDD §2.4, §4.1, §7.1, §7.3, §8.2, §11.4, `docs/telebirr.md` Q10, `.env.example`, READMEs |

## Criteria and evidence
| # | Criterion | Evidence | Result |
|---|---|---|---|
| 1 | Non-winner calling award endpoints → 403 | `test_claims_api.py::test_non_winner_403` (3 routes × a loser, a stranger and another drop's winner: 403 `FORBIDDEN`, nothing written: claims, audit, keys, notifications, attempts counted before and after), `::test_no_award_403[live\|no_winner\|unknown_id]` (the same answer), `::test_suspended_winner_403`, `::test_admin_token_on_user_route_401`, `::test_winner_200` | Met |
| 2 | Claim state machine transitions covered; illegal ones rejected | Core, tests first (6eb6596): `test_claims.py::test_transition_table` (every status × event pair, 90 cases), `::test_allowed_transitions_are_exactly_the_steps`, the 2 h rule cases; `test_claims_props.py::test_random_event_sequences_stay_in_the_graph` (500 examples). API: `test_claims_api.py::test_illegal_user_transitions_409[…]`, `test_admin_claims_api.py::test_illegal_admin_transitions_409[…]`, `::test_full_happy_path` (to DELIVERED; one audit row per change; `check_all` clean as `drop_readonly`). DB backstop: `test_b10_db_guards.py::test_claim_status_guard[…]` (10 illegal pairs refused by 0011's trigger), `::test_award_status_guard[…]`, `::test_an_ended_claim_changes_only_by_the_purge` | Met |
| 3 | Reminder jobs fire at the right times for 3 drops in different locales (SMS sink snapshot) | `test_reminders.py::test_reminders_at_the_right_times_snapshot`: three drops (am, en, om registrants, with opt-outs, a suspended user and a refunded registration); a virtual clock stepped through the windows: the 15-min fan-out exactly at start − 15 min, the 1-min at start − 60 s, never twice; the real `tools/sms_sink.py` app (in-process) and the push mock compared with `tests/snapshots/b10_reminders_sms.json` / `…_push.json` (6 SMS, 12 pushes; om in English). `::test_reminders_on_the_db_clock` (the real tick on the real clock: created within 1 s of start − 60 s), `::test_late_window_skipped`, `::test_postponed_drop_no_reminders`, `::test_opt_out_after_fan_out_is_respected` | Met |
| 4 | Contact phones visible only to OPS/SUPPORT; purged 90 days after delivery (job test) | Roles: `test_admin_claims_api.py::test_queue_roles[OPS\|SUPPORT]`, `::test_queue_roles_403[ADMIN\|FINANCE\|COMPLIANCE]` (all three routes), `::test_support_can_call_but_not_patch`. Storage: `::test_contact_phone_not_in_audit_outbox_notifications_or_logs` (also both Idempotency-Key tables), `test_b10_db_guards.py::test_readonly_role_cannot_select_contact_phone` (9 hidden columns → 42501). Purge job: `test_claim_jobs.py::test_purge_90_days_after_delivery` (91 days purged, 89 kept, audit without the phone, invariants clean), `::test_purge_90_days_after_forfeit`, `::test_purge_is_idempotent`, `::test_purged_claim_reads_null`, `::test_replay_after_the_purge_has_no_phone`; `test_b10_db_guards.py::test_purge_refused_before_90_days`, `::test_a_claim_ends_at_the_database_clock` | Met |

Beyond the criteria: the 2 h rule and its SMS (`test_admin_claims_api.py`), the 14-day job (`test_claim_jobs.py`,
`tests/concurrency/test_claim_concurrency.py::test_forfeit_vs_claim_race`), results, refund notices (amounts equal
the ledger, also across two drops), new-drop alerts (opt-in, break, exclusion, consent, quiet hours, the weekly
cap), the outbox cursor and the sender (`test_notifications.py`, 27 tests), D16 (`::test_shipping_needs_the_fulfilment_flag`,
`test_b10_db_guards.py::test_out_for_delivery_needs_the_flag_in_the_database`), the contract
(`tests/contract/test_b10_responses_match_contract.py`), no PII in logs (`test_no_pii_in_logs.py::test_b10_flows_log_no_pii`),
invariants (`claim_status_mismatch`, `award_unclaimed_past_deadline`), migration 0011 up/down, the worker's crons,
the adapters and the settings guards.

## Verification
| Run | Result |
|---|---|
| Core tests first (6eb6596) | `test_claims.py`, `test_notices.py`, `test_claims_props.py`: pass, 100 % lines and branches |
| `make check` (093580c) | 2,038 passed, 5 xfailed; import-linter 6 of 6 |
| `make verify` #1 (87eeced, before the reviews) | Stopped at 21 %: it was already red on `test_b09j_bodies.py` (6, contract review H), and the fixes were due |
| `make verify` #2 (093580c), 00:56–01:20, AC | pytest: 3,642 passed, **1 failed** (`test_db_roles.py::test_every_table_has_explicit_grants`: the three new tables weren't in its list). pip-audit: **failed to reach pypi.org** (DNS). Both fixed or rerun: the roles test passes (1477194), pip-audit passes with the gate's arguments |
| `make perf AB=main` (ROUNDS=2), 06:46–07:00, AC power, load 2.5 | `main` and the branch: 14 passed, 1 xfailed, every round. Numbers below |
| **`make verify` #3 (1477194), 07:00–07:25, AC, load 3.4–4.1** | **Exit 0, all 8 steps green.** 3,646 passed, 1 skipped, 15 deselected (`perf`), 5 xfailed; `app/core` 100 %; contract drift OK; pip-audit OK |

### `make perf AB=main` (ms)
B10 doesn't change the bid path, the engine, the gateway or the webhook. It adds one read to
`modules/registrations` (`registrant_ids`), so B13 asks for this run.

| Metric | main r1 | branch r1 | main r2 | branch r2 |
|---|---|---|---|---|
| bid hold p50 / p95 / p99 | 5.4 / 7.4 / 10.4 | 5.4 / 7.0 / 9.1 | 5.4 / 7.1 / 9.3 | 5.4 / 7.2 / 9.6 |
| bid lock wait p95 | 139.0 | 136.6 | 141.2 | 140.8 |
| bid tx p95 (200 bids/s) | 1,511.1 | 1,306.6 | 1,430.3 | 1,348.9 |
| bid HTTP p50 / p95 | 25.3 / 44.2 | 25.2 / 43.8 | 25.0 / 44.4 | 24.7 / 44.1 |
| close latency, spread p95 | 77 | 74 | 77 | 75 |
| close latency, burst p95 | 94 | 111 | 95 | 112 |
| gateway fan-out latency p95 | 350 | 345 | 858 | 354 |
| exit | 0 | 0 | 0 | 0 |

The one consistent difference is the **burst close p95: +17 ms** in both rounds (100 drops with the same
deadline, whose commits queue on the audit lock). The likely cause is the new partial index
`outbox_drops_topic_idx`: every close writes one `drops` row. It is far inside the 1 s target and the 3 s burst
guard. Spread closes, the case the target is about, are unchanged. `main` r2's gateway fan-out is an outlier on
`main`'s side.

## Reviews
All four ran on the branch before the fixes (`git diff main...task/B10`). Every high and medium is fixed
(7283e79, 093580c); the lows are fixed or decided below.

| Review | # | Finding | What I did |
|---|---|---|---|
| security-privacy | H1 | The call desk's stored responses (phone, name, place) sat in `admin_idempotency_keys`, append-only and readable by `drop_readonly` (the gateway's role): criterion 4 broken at the DB level | Stored copies hold no personal data; a replay reads it now (plan D17). Readonly loses `response_json` and `request_hash` there. Tests scan both key tables |
| | H2 | The same in `idempotency_keys` for the winner's routes: kept forever, past the purge | Same fix; `test_replay_after_the_purge_has_no_phone` |
| | M1 | `idempotency_keys.request_hash` (readable) is an unkeyed hash of the contact phone: brute-forceable | Revoked from `drop_readonly` |
| | M2 | `\d` took Arabic-Indic / full-width digits: the DB CHECK then made it a 500 | `[0-9]` in the code and the contract; two test inputs |
| | L1 | `finished_at` was the app's word, so the 90-day guard could be cheated | The trigger requires the DB clock of the ending transaction (also `delivered_at`) |
| | L2 | The call desk locked any drop row, LIVE ones included, before its 404 | Unlocked 404 first, and the lock matches only drops with an award; `test_a_wrong_id_never_locks_a_live_drop` |
| | L3 | Notes / reasons: Ethiopic numerals and O/I/l for digits got through | Refused (claims schemas); readonly can't read notes |
| | L4 | Readonly read the KYC name and the proof | Revoked (status columns only) |
| | L5 | Staging could post real numbers to an http sink by default | `SMS_MODE` must be explicit in staging; a sink there must be https or local |
| | L6 | Queue reads (up to 500 phones) aren't audited | Decided not to audit reads: agents poll, and every audited row takes the global audit lock; the log line records who read how many. Noted in the README |
| | L7 | `_Locked` printed the claim row | `repr=False` |
| ledger-money | — | No money moves; `drop_refunds` matches B07's refunds exactly; invariants clean on every end state | — |
| | M1 | The prize flag was app-only (ADR-009 puts flags in the DB) | 0011 trigger `prize_claims_fulfilment_flag` |
| | L2 | = security L2 | Fixed |
| | L3 | `sum()` came back as a `Decimal` | `::bigint` |
| | L4 | With the flag OFF a prize already out couldn't be recorded as delivered | **Product call, decided by me (D16 refined):** only OUT_FOR_DELIVERY needs the flag. Please confirm |
| | L5 | One lock timeout stopped the whole forfeit run | Per-drop isolation; `test_a_busy_claim_doesnt_stop_the_forfeit_run` |
| | L6 | No `check_all` after real claim flows; no two-drop refund test | Added both |
| | L7 | `int(refund)` would truncate a float | `require_int` |
| | Info | The cancel notice doesn't mention a restored free token | Follow-up (M6 copy review) |
| concurrency-clock | H1 | A send pass could outlive its lease and arq's 60 s timeout: sent SMS never recorded, sent again every minute; `tries` overflow later | Hard per-send timeout, per-wave recording with a lease token, a settings check that a pass fits the lease (batch default 128), FAILED after the last try at lease time, sending as its own job with a longer timeout; 4 tests |
| | M1 | = security L2 | Fixed |
| | M2 | Overlapping ticks failed on the cursor lock and skipped sending; one long fan-out could block every event (arq's `unique` doesn't prevent overlap: the plan was wrong) | Cursor `SKIP LOCKED`, one transaction per event, NEW_DROP across transactions, step isolation; 2 tests |
| | L1 | The claim's clock could go back (a 500, or a call outside its round) | `_claim_now`: never before the round or the last call; test |
| | L2 | One bad row or event stalled a pipeline | Per-row and per-event isolation; tests |
| | L3 | Unbounded read of UNREACHABLE claims | LIMIT, oldest first |
| | L4 | One statement per whole fan-out | Inserts of 500 users |
| | L5 | The partial index might not be used with a bound topic | The literal `'drops'` (tested equal to `DROPS_TOPIC`) |
| contract-keeper | H | `test_b09j_bodies.py` sent ADMIN to every admin route; the call desk refuses ADMIN → 6 failures | The test uses OPS (allowed on every admin route) |
| | M | CHANGELOG pointed at `DropResult.mine.won` (anonymous route); breaking items not marked **Frontend**; the attempts text wrong for UNREACHABLE | Points at `GET /drops/{id}/me` → `isLeader`; every item marked; text fixed |
| | L | Same-number confirm while UNREACHABLE; photo URL pattern; `idChecked`; place 422 text; flag before 404; "tightened" wording; untriggered statuses | Wording and patterns fixed (`^https://\S+$`, `const: true`), flag after the 404. 429 and some 503s stay untriggered in the B10 contract test (the shared limiter and lock timeout are tested elsewhere) |

## Deviations from the plan
- **D16 added after approval**, then refined after the reviews (only OUT_FOR_DELIVERY is gated; enforced in the
  DB too). **D17** (no personal data with Idempotency-Keys; a replay reads it now: a second exception in
  CLAUDE.md rule 5, which I updated) and **D18** (tighter `drop_readonly` grants) came from the security
  review. Plan §9 lists them for your review.
- Sending is a second worker job (`send_notifications`), not a step of `notifications_tick`.
- The worker test is in `tests/unit/test_worker_schedule.py` (the plan said `test_worker.py`); the notification
  sink helpers are in `tests/_notify.py`, the claim helpers in `tests/_claims.py`.
- `NOTIFY_SEND_BATCH` defaults to 128 (the plan said 500 rows per transaction; a pass must fit its lease).
- The plan's risk 2 said an overrunning tick is skipped by `unique`: wrong (arq keys a cron run by its time).
  The steps now cope with overlap instead.

## Follow-ups
- **Launch blockers:** the real SMS gateway adapter (`docs/telebirr.md` Q10, plan D10) and push (Q6). Until
  then production sends nothing.
- **Outbid push** (plan D9) once Q6 is answered: needs presence from the gateway and a `make perf AB=main` run.
- **Share deep link** once Q8 is answered (switch `SHARE_URL_TEMPLATE`).
- **Claim reminders** to UNCLAIMED winners before the deadline (e.g. day 7 and day 12) and a forfeiture notice.
- **Copy:** the am/en drafts need the M6 review; Oromo copy; the cancel notice should mention a restored free
  token (ledger review, info).
- **B12:** purge old `notifications` rows with the outbox purge, which must keep `drops` rows above
  `notification_cursor`; a retention job for both Idempotency-Key tables (they now hold no claim PII, but other
  routes' copies are kept forever).
- **Products back to the pool** on FORFEITED (`products.stock` isn't modelled by drops today).
