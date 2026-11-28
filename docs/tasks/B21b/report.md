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
  account), no ACTIVE registration (`registrations.interface.registered_among`) 403 `NOT_REGISTERED`; SCHEDULED or
  ended (`PUBLIC_BID_LOG_STATUSES`, an allow-list: any other status is its players', fail closed) → the reader is
  ignored (a bad header too). The page is read in the same snapshot as the status that
  allowed it. 422s still come first, then 404, then 401 / 403.
- **`log.csv` is published once the drop ends** (`service.log_rows`): only at the result's statuses
  (`LOG_CSV_STATUSES`), else 409 `INVALID_STATE` (SCHEDULED, LIVE, PAUSED), for everyone; a drop that ended without
  starting gives the header alone.
- **`paused` carries `pausedAt` and `remainingMs`** (`app/modules/lifecycle/service.py` `_pause`, in its
  transaction's outbox payload; `live.messages.ALLOWED_FIELDS`), both required in the schema. The audit row's
  `pausedAt` / `leftMs` are the same values.
- **A pause and a resume on the drop's time** (B26a concurrency-clock NIT 2): the pause is
  `bid_now(clock, last bid's accepted_at or started_at)`, read under the drop lock with a new
  `bids.interface.bid_accepted_at` (one row on `UNIQUE (drop_id, seq)`, only on a pause); the resume
  floor read in its own statement after the lock is granted (it sees a bid the pause waited behind). After a
  database clock step back the pause can't precede the last bid (no extra time, no earlier phase on resume). A
  **resume read while the clock is behind its pause answers 503 `INTERNAL` with `Retry-After`** and changes nothing
  (the approval stays PENDING; approve again): the plan floored it to a 0 ms pause, and concurrency-clock MINOR 2
  showed the next bids could then be stamped before the resume and take an earlier phase's reset; before B21b it was
  a `resume_deadline` precondition failure, a 500. Both log `lifecycle.clock_behind`. The command is still checked
  on the raw clock first (it decides the same: every writer of `deadline_at` leaves it after the last bid); the
  approval's own times stay raw.
- **The ping rule** (`app/shared/config.py`): `Settings.client_ping_budget()` (a ping every
  `LIVE_MIN_PING_INTERVAL_MS` through `GATEWAY_CLIENT_MSG_WINDOW_S`, one more for a late one, plus
  `GATEWAY_MAX_SUBSCRIPTIONS` subs) must fit `GATEWAY_CLIENT_MSG_LIMIT`, or the settings refuse to load, in every
  process. Defaults: 5 + 1 + 10 ≤ 30.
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
| 4 | A pause after a clock step back is no earlier than the last bid; the resume gives no extra time | `test_b15_clock_step.py::test_a_pause_in_a_step_back_takes_the_drop_time` (paused at the bid's ms, 5:00 left, not 5:00.300), `::test_a_pause_before_any_bid_is_never_before_the_start`, `::test_a_resume_after_a_step_back_gives_no_extra_time` (the step crosses a phase boundary: 3:00 after the resume, not 5:00; still phase 1), `::test_a_resume_while_the_clock_is_behind_the_pause` (503 with `Retry-After`, nothing changed, then the same resume once the clock is past the pause), `::test_a_pause_that_waited_sees_the_bid_it_waited_for` (the floor sees the bid it queued behind) |
| 5 | Every time field of every server message type has ms | `tests/unit/live/test_ws_times.py::test_every_time_field_of_every_type_is_checked` (the check reaches every `date-time` of every type, and refuses each written to the second); `tests/_gateway.py` (every frame of every gateway test); `tests/contract/test_b08_ws_messages_match_schema.py` (every type produced by the real stack) |
| 6 | Pinging every 2 s for a minute on the injected clock is never 1008 | `tests/unit/live/test_budget.py::test_pinging_at_the_served_interval_never_reaches_1008` (8 offsets × 3 jitters, a sub in every slot), `::test_at_the_guards_edge_a_jittered_client_still_fits`, `::test_the_budget_still_closes_a_flood`, `::test_a_budget_that_could_close_a_pinging_client_refuses_to_start` |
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
- **After the review fixes** (`f565b4c`): `make check` 3,829 passed, 1 skipped, 5 xfailed; the fast tests as the gate
  runs them, with coverage: 100 %; bandit, `make golden` (no diff), `ruff format --check`, full mypy: clean;
  `python -m tools.timing_scan`: nothing unlisted (two new "data" entries). **Slow, batch 4** (the files the fixes
  touched): `test_b15_clock_step.py`, `test_public_log_api.py`, `test_b11_responses_match_contract.py`,
  `test_admin_lifecycle_api.py`: **74 passed** in 77 s. Batches 2 and 3 were not re-run (their code didn't change
  but for the resume's refusal, which only `test_b15_clock_step.py` reaches).
- **`make gate DRY=1`** (`9403197`, what the owed gate selects): 36 changed paths; slow tests 92 of 158 files, 1,405
  of 2,513 tests; perf tests 19 (`app/modules/lifecycle/service.py`, `app/modules/live/messages.py`,
  `app/modules/bids/interface.py`, `app/modules/bids/lifecycle.py` reach them: `test_engine_close_latency.py`,
  `test_gateway_fanout_load.py`, `test_bid_perf.py`, the wallet-wait and join-wait tests, `test_b09d_flood.py`,
  `test_b09b_reconcile.py`'s two).

## 4. Reviews
On `9403197` (main merged in), the plan's panel, read-only, no slow runs; every finding fixed in `f565b4c` unless
said. **No BLOCKER or MAJOR open.**
- **concurrency-clock** — 0 BLOCKER, 0 MAJOR, 2 MINOR, 5 NIT; the pause floor's snapshot, the raw-vs-floored
  decision, ms alignment, lock order and the bid log's one-connection-per-slot checked clean.
  - MINOR 1 no test of a pause that waited behind a bid → **fixed** (`test_a_pause_that_waited_sees_the_bid_it_waited_for`,
    and the snapshot reason in `_pause_floor`'s docstring).
  - MINOR 2 the floored resume turns a 500 into a window where the next bids take an earlier phase → **fixed**: the
    resume answers 503 with `Retry-After` while the clock is behind its pause (nothing changed); the wider
    pre-existing case (a step back after a resume, for a bid or a pause) is §8's row, worded as the reviewer asked.
  - NIT 1 the ping guard had no room for a late ping → **fixed** (`+ 1`); NIT 2 no log line when behind → **fixed**
    (`lifecycle.clock_behind`); NIT 3 the "floor before the deadline" rule named for every writer → **fixed**; NIT 4 a
    rolling deploy's `paused` without the new fields → **fixed** (CHANGELOG deploy order); NIT 5 the report's board
    changes → **fixed** (§6).
  - Outside the diff, pre-existing: **MAJOR** `bid_hash_chain` (`app/modules/invariants/service.py:443`) flags a
    drop paused longer than its time left and then bid on again (`accepted_at < prev_deadline` ignores the
    resume's new deadline) → **left**, §8's row; NIT the cancel's time on the raw clock → **left**, §8.
- **security-privacy** — 0 BLOCKER, 0 MAJOR, 2 MINOR, 4 NIT; the one-snapshot decision, newest-first pages, the
  answer order, the cap, the kept problem, attacker cost, no oracle, logging, `no-store`, rate limits and every
  other channel (lobby, result, winners, share page) checked clean.
  - MINOR 1 no reader who joined but hasn't bid → **fixed** (a joiner on the LIVE and PAUSED drops in the matrix);
    MINOR 2 the kept header problem only checked while LIVE → **fixed** (PAUSED end to end too).
  - NIT 1 the status rule failed open → **fixed** (two allow-lists, every status classified by a test); NIT 2 the
    router's stale caching note → **fixed**; NIT 3 "ignored" vs "verified, its answer discarded" → **fixed** (contract,
    README, CHANGELOG); NIT 4 no 403 `FORBIDDEN` contract body → **fixed** (`test_b11_responses_match_contract.py`).
- **contract-keeper** — 0 BLOCKER, 0 MAJOR, 3 MINOR, 7 NIT; the routes, `paused`, the marks, the version order,
  D6 (required) and D7 (no pattern) agreed; nothing breaking beyond 0.13.0's approved items.
  - MINOR 1 no "Retires" line → **fixed**; MINOR 2 no deploy-order note for the required fields → **fixed**; MINOR 3 the
    Frontend notes didn't name the fairness drop log screen → **fixed**.
  - NIT 1 `paused`'s description → **fixed**; NIT 2 `pausedAt` vs `serverTime` after a step back → **fixed** (described);
    NIT 3 "refuse to load, every process" → **fixed**; NIT 4 the README wrap → **fixed**; NIT 5 the summary → **fixed**;
    NIT 6 the check order → **fixed**; NIT 7 = security NIT 4 → **fixed**.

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
  `registered_among`; D3 the 409 statuses (as allow-lists after security NIT 1); D4 `bid_accepted_at`; D5 the resume
  never before its pause (planned as a floor on `paused_at`, built as a 503 while the clock is behind it after
  concurrency-clock MINOR 2), the approval's clock raw; D6 both `paused` fields required; D7 no contract `pattern` for milliseconds; D8 the ping guard in settings; D9
  `hub.py` unchanged. Doc conflicts C1–C4 (plan §5) taken as recommended.
- **Deviations from the spec:** scope 4 named the pause only; the resume changes too: while the database clock is
  behind its pause it answers 503 with `Retry-After` (it was a 500; flooring it, as planned, would have let the next
  bids take an earlier phase). Criterion 4's "no more than the time left at the pause"
  is read as the resume rule at the true pause time (C4). Criterion 5's "test over every server message type" is the
  tests' tightened schema on every gateway frame plus the every-type gateway test, not a contract pattern (D7).
  Beyond the spec: `app/modules/bids` gains `bid_accepted_at` (a read for the pause, off the bid path's
  transaction); `app/shared/config.py` gains the ping guard.
- **Risks:** (1) Every bid log read of an ended drop with an Authorization header now costs a session read that is
  thrown away (D1); anonymous reads cost nothing new. (2) A client that reads a live drop's log without its token
  now gets 401 (0.13.0's approved breaking item; V5 sends it). (3) Settings that passed before and break the ping
  budget now refuse to load (none in the repo's environments: the defaults leave 14 spare). (4) A resume approved
  during a step back of the database clock needs a second approval after `Retry-After` (seconds at most with a
  slewed clock); the console shows the 503 as for a lock wait.

## 8. Follow-ups (new BACKLOG §4 rows)
- **A step back after a resume** (pre-existing since B15; ADR-002's B21b amendment): a bid or a pause then takes
  the floor of the last bid (or the start), which a resume doesn't move, so it can be stamped before the resume, at
  a live time before the pause's, and take an earlier phase's reset (up to the difference between two resets of
  extra clock). Fix: one stored time floor, a `drops` column every bid, pause and resume sets, read by the bid lock
  and `_pause_floor` instead of the last bid (which also drops the last-bid subquery), with clock-step tests — a
  migration on a bid table, `make perf` — B21b concurrency-clock MINOR 2 — the next task that adds a `drops`
  migration.
- **`bid_hash_chain`'s false alarm after a pause** (pre-existing, the reviewer's MAJOR):
  `app/modules/invariants/service.py:443` requires `accepted_at < prev_deadline` (the previous bid's
  `deadline_after`), but a resume moves `drops.deadline_at`, so a drop paused longer than its time left and bid on
  again is flagged `error` every night. Fix without a migration: skip the clause when a `drop.resumed` audit row lies
  between the two bids (or store the deadline in force at each bid); a test of bid → long pause → resume → bid →
  `check_all` — B21b concurrency-clock (outside the diff) — soon: the next task that changes
  `app/modules/invariants` (before the pilot's nightly checks run on paused drops).
- **The cancel's time on the raw clock** (NIT, pre-existing): after a step back its `endedAt` (the `drop.cancelled`
  audit time) can precede the last bid — cosmetic — with the stored time floor above.
