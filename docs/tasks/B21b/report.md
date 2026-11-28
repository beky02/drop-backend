# B21b report — the bid log for players only while live, `log.csv` once ended, `paused` with its times

Branch `task/B21b` from main `49eb855` (contract 0.13.15 → **0.13.17**, after B23d's 0.13.16; migration head 0016 →
0017 from B23d's merge, no migration here), in its own worktree alongside B23d. Plan: `docs/tasks/B21b/plan.md`
(auto-approved; every plan-gate answer the recommended one, under **the owner's standing approval (27 Nov 2026)**).
Spec: `docs/tasks/B21b/spec.md`. Scope brief: the project-lead (`scope B21b`): ready, M, no split.

## 1. What changed
- **The bid log while a drop runs is its players'** (`app/modules/public_log/router.py`, `service.py`):
  `GET /drops/{dropId}/bids` takes the bearer credentials without a dependency that answers 401 by itself. Under
  the log's cap, before the snapshot, a sent Authorization header is checked with `auth.interface.current_user`
  (its session read on its own connection, given back before the snapshot opens) and its answer **kept** (the user,
  or its 401 / 403 problem). In the snapshot, `service.check_reader` decides from the drop's status: LIVE or PAUSED
  → no header 401 `UNAUTHENTICATED`, the kept problem raised (401, or 403 `FORBIDDEN` for a suspended or closed
  account), no ACTIVE registration (`registrations.interface.registered_among`) 403 `NOT_REGISTERED`; any other
  status → the reader is ignored (a bad header too). The page is read in the same snapshot as the status that
  allowed it. 422s still come first, then 404, then 401 / 403.
- **`log.csv` is published once the drop ends** (`service.log_rows`): 409 `INVALID_STATE` while SCHEDULED, LIVE or
  PAUSED (`UNENDED_STATUSES`), for everyone; a drop that ended without starting gives the header alone.
- **`paused` carries `pausedAt` and `remainingMs`** (`app/modules/lifecycle/service.py` `_pause`, in its
  transaction's outbox payload; `live.messages.ALLOWED_FIELDS`), both required in the schema. The audit row's
  `pausedAt` / `leftMs` are the same values.
- **A pause and a resume on the drop's time** (B26a concurrency-clock NIT 2): the pause is
  `bid_now(clock, last bid's accepted_at or started_at)`, read under the drop lock with a new
  `bids.interface.bid_accepted_at` (one row on `UNIQUE (drop_id, seq)`, only on a pause); the resume
  `bid_now(clock, paused_at)`. After a database clock step back the pause can't precede the last bid (no extra
  time, no earlier phase on resume), and a resume read while the clock is behind its pause is a pause of 0 ms, not
  a `resume_deadline` precondition failure (a 500 on the approval before). The command is still checked on the raw
  clock first (it decides the same: the floor is always before the deadline); the approval's own times stay raw.
- **The ping rule** (`app/shared/config.py`): `Settings.client_ping_budget()` (a ping every
  `LIVE_MIN_PING_INTERVAL_MS` through `GATEWAY_CLIENT_MSG_WINDOW_S`, plus `GATEWAY_MAX_SUBSCRIPTIONS` subs) must fit
  `GATEWAY_CLIENT_MSG_LIMIT`, or the settings refuse to load. Defaults: 5 + 10 ≤ 30.
- **Times with milliseconds**: no contract pattern (plan D7); `tests/_ws_times.py` puts the millisecond pattern on
  every `date-time` of the tests' schema copy, which `tests/_gateway.py`'s `LiveClient` validates every frame with.
- **Contract 0.13.17** (`contracts/openapi.yaml`, `ws-events.schema.json`, CHANGELOG with Frontend notes): the B21b
  marks and pendings removed; the bid log's `security: [{}, { bearer: [] }]`; `log.csv`'s description reconciled
  (plan §5 C2); `paused`'s two fields required. Request 005 answered.
- **Docs**: TDD §6.2 (`paused`), §7.1 (the bid log row), §7.4 (`log.csv`); ADR-019 "As built (B21b)"; ADR-002's
  amendment (the pause and resume on the drop's time, and the bid-after-resume case left); the `public_log`,
  `lifecycle`, `live` and `bids` READMEs; the spec's status.

## 2. Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| 1 | The bid log access matrix, problem+json | `tests/integration/test_public_log_api.py::test_bid_log_access_matrix` (no session / signed in, not registered / registered × SCHEDULED, LIVE, PAUSED, AWARDED: 401, 403 `NOT_REGISTERED`, 200; 404 before 401), `::test_bid_log_header_ignored_unless_live` (junk, `Basic`, a logged-out session and a suspended account read SCHEDULED and ended logs; while LIVE 401, 401, 401, 403 `FORBIDDEN`); `tests/contract/test_b11_responses_match_contract.py` (the 401 and 403 bodies against the contract, `seen`); `tests/unit/test_b19b_public_log_rules.py` (`check_reader` without a database) |
| 2 | `log.csv` 409 until the end | `test_public_log_api.py::test_log_csv_409_until_the_drop_ends` (SCHEDULED, LIVE, PAUSED × no header, a player, a junk header; still 409 after another bid; the file once AWARDED; the header alone for a drop cancelled before its start); `test_b11_responses_match_contract.py` (the 409 body) |
| 3 | `paused` carries `pausedAt` = `paused_at`, `remainingMs` = deadline − pause; validates | `tests/integration/test_admin_lifecycle_api.py::test_pause_needs_a_second_admin` (the outbox event, and the audit row's same values), `tests/integration/test_b15_clock_step.py::test_a_pause_in_a_step_back_takes_the_drop_time`, `tests/unit/live/test_messages.py::test_allowed_fields_are_the_schemas` (the allow-list), `::test_every_builder_validates` |
| 4 | A pause after a clock step back is no earlier than the last bid; the resume gives no extra time | `test_b15_clock_step.py::test_a_pause_in_a_step_back_takes_the_drop_time` (paused at the bid's ms, 5:00 left, not 5:00.300), `::test_a_pause_before_any_bid_is_never_before_the_start`, `::test_a_resume_after_a_step_back_gives_no_extra_time` (the step crosses a phase boundary: 3:00 after the resume, not 5:00; still phase 1), `::test_a_resume_while_the_clock_is_behind_the_pause` (no 500: a 0 ms pause) |
| 5 | Every time field of every server message type has ms | `tests/unit/live/test_ws_times.py::test_every_time_field_of_every_type_is_checked` (the check reaches every `date-time` of every type, and refuses each written to the second); `tests/_gateway.py` (every frame of every gateway test); `tests/contract/test_b08_ws_messages_match_schema.py` (every type produced by the real stack) |
| 6 | Pinging every 2 s for a minute on the injected clock is never 1008 | `tests/unit/live/test_budget.py::test_pinging_at_the_served_interval_never_reaches_1008` (8 offsets, a sub in every slot), `::test_the_budget_still_closes_a_flood`, `::test_a_budget_that_could_close_a_pinging_client_refuses_to_start` |
| 7 | No B21b mark left | `tests/contract/test_b17_v2_contract.py::test_no_b21b_mark_left` (and C26 / C29 `_here`); `make openapi`: "contract drift: OK", no B21b in the marks per task |

## 3. Runs
At the owner's word (27 Nov 2026): `make check` and the new and changed test files; `make gate` and `make perf
AB=main` owed (§5). Slow runs one at a time with B23d (it said go; merged meanwhile), each under a 20-minute kill timer
(`perl -e 'alarm 1200; exec …'`: no pytest-timeout in the lock file). The machine was on battery with load 8–25
(drop-frontend's test workers): no timing was judged from these runs.
- **`make check`**: green on `25a9b3e` (after fixing the one unit test that called `bids_page` without its new
  `reader`) and, after main's merge (`ef2e24e`), 3,797 passed, 1 skipped, 5 xfailed; ruff, mypy, import-linter clean.
- **`make openapi`** (the drift tool): "contract drift: OK"; marks per task with no B21b row.
- **Slow, batch 1** (`1b299c9`): `test_public_log_api.py`, `test_b11_responses_match_contract.py`,
  `test_b19b_results_api.py`, `test_admin_lifecycle_api.py`, `test_b15_clock_step.py`, `test_handle_rename_api.py`,
  `test_daily_root.py`: **146 passed**.
- **Slow, batch 2** (`1b299c9`, the ms check on every frame): `test_b08_ws_messages_match_schema.py`,
  `test_gateway_live.py`, `test_gateway_feed.py`, `test_gateway_sessions.py`, `test_admin_sessions_revoke.py`,
  `test_no_pii_in_logs.py`: **80 passed** in 131 s.
- **Slow, batch 3** (`9403197`, after main's merge; the other files that pause, resume or join while paused):
  `test_b07_responses_match_contract.py`, `test_engine_lifecycle.py`, `test_join_live.py`, `test_cancel_refunds.py`,
  `test_bids_api.py`, `test_join_api.py`, `test_result_api.py`, `test_drops_api.py`, `test_admin_drops_api.py`,
  `test_live_reads.py`: **274 passed** in 195 s.
- **`make gate DRY=1`** (`9403197`, what the owed gate selects): 36 changed paths; slow tests 92 of 158 files, 1,405
  of 2,513 tests; perf tests 19 (`app/modules/lifecycle/service.py`, `app/modules/live/messages.py`,
  `app/modules/bids/interface.py`, `app/modules/bids/lifecycle.py` reach them: `test_engine_close_latency.py`,
  `test_gateway_fanout_load.py`, `test_bid_perf.py`, the wallet-wait and join-wait tests, `test_b09d_flood.py`,
  `test_b09b_reconcile.py`'s two).

## 4. Reviews
REVIEWS

## 5. Gates not run, owed
- **`make perf AB=main`** (required: lifecycle is the engine, `live/messages.py` the gateway, and `bids/lifecycle.py`
  is in the bid module): **owed at the owner's word** (27 Nov 2026; /pm, 28 Nov 2026: perf stays owed while `make dev`
  serves drop-frontend). The base is main before B21b's merge; fourth, after B26a's `AB=cf43158`, B20a's `AB=363ad2a`
  and B21a's `AB=22602bb`, in one quiet slot, AC power, `make dev` stopped. The 19 perf tests above (`make gate
  DRY=1`). No slowdown expected on the bid path (the bid transaction doesn't change; a pause reads one more indexed
  row; the gateway's allow-list has two more names), not measured.
- **`make gate`**: owed with the others in §3's row (one run on `main` covers it; this branch alone:
  `make gate DIFF=<main before the merge>..<the merge>`, 92 of 158 slow files above).
- **`make verify`**: not run (the owner's word).
- **The new `timed_in_verify.py` entry** is "data" (no bound): nothing to measure.

## 6. Board changes for the merge
For /pm (this branch edits neither `docs/tasks/README.md` nor `BACKLOG.md`):
- **README "Next up"**: B21b done (at /pm's merge, contract 0.13.17); next as the lead's close says (B20b after B21b's
  merge; B21c never alongside another bid-path task).
- **BACKLOG §4 "### B21b"**: the 005 row and the pause row done (B21b); the `registered` recount row stays, re-tagged
  to the next task that changes `app/modules/live/hub.py` (B21b left `hub.py` alone: plan D9). §1: B26a's "NIT 2 (§4
  B21b)" ticked.
- **BACKLOG §3 (owed runs)**: add B21b's `make perf AB=<main before its merge>` (fourth, after B26a's, B20a's and
  B21a's, the same quiet slot) and add B21b to the owed `make gate` row (its `DIFF` range).
- **BACKLOG §2**: "drop-frontend syncs contract 0.13.17 (B21b, merged `<sha>`)": a non-player's bid log read while
  LIVE or PAUSED is 401 / 403, `log.csv` is 409 until the end, `paused` has `pausedAt` / `remainingMs` (required); the
  marks table loses the B21b rows; request 005 → `synced` on their side. It lands with V5, as B21a's.
- **New §4 rows**: §8.

## 7. Decisions, deviations, risks
- **Decisions** (the owner's standing approval, plan §6): D1 the header checked before the snapshot and kept; D2
  `registered_among`; D3 the 409 statuses; D4 `bid_accepted_at`; D5 the resume on `paused_at`, the approval's clock
  raw; D6 both `paused` fields required; D7 no contract `pattern` for milliseconds; D8 the ping guard in settings; D9
  `hub.py` unchanged. Doc conflicts C1–C4 (plan §5) taken as recommended.
- **Deviations from the spec:** scope 4 named the pause only; the resume is floored too (plan §1.4: flooring the
  pause alone would make a resume during a step back a 500). Criterion 4's "no more than the time left at the pause"
  is read as the resume rule at the true pause time (C4). Criterion 5's "test over every server message type" is the
  tests' tightened schema on every gateway frame plus the every-type gateway test, not a contract pattern (D7).
  Beyond the spec: `app/modules/bids` gains `bid_accepted_at` (a read for the pause, off the bid path's
  transaction); `app/shared/config.py` gains the ping guard.
- **Risks:** (1) Every bid log read of an ended drop with an Authorization header now costs a session read that is
  thrown away (D1); anonymous reads cost nothing new. (2) A client that reads a live drop's log without its token
  now gets 401 (0.13.0's approved breaking item; V5 sends it). (3) Settings that passed before and break the ping
  budget now refuse to start (none in the repo's environments: the defaults leave 15 spare).

## 8. Follow-ups (new BACKLOG §4 rows)
- A bid after a resume while the database clock is still behind takes the B15 floor (the last bid or `started_at`),
  which a resume doesn't move: it can be stamped before the resume, so its phase is computed from a live time before
  the pause's and its reset can be an earlier phase's. Store the resume's time where the bid lock reads its floor (a
  `drops` column, a migration on a bid table: perf), with a clock-step test. Pre-existing since B15 (ADR-002's B21b
  amendment) — B21b plan §1.4 — the next task that adds a `drops` migration (B25?).
