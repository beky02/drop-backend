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
_(filled in below as they finish)_
