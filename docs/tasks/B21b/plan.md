# B21b plan — the bid log for players only while live, `paused` with its times, the pause on the drop's time

**auto-approved** (chain mode, started by /pm). Every plan-gate answer below is the recommended one, taken under
**the owner's standing approval (27 Nov 2026)** and listed in §6. No owner ask: no money, golden file, new breaking
change (the 401 / 403 and the 409 are 0.13.0's approved breaking items, delivered as B21a delivered its own) or
removed protection.

Branch `task/B21b` from main `49eb855` (contract 0.13.15, migration head 0016), in its own worktree, alongside
**B23d** (the claim's typed name, 0017, contract 0.13.16, its own worktree). Shared with B23d:
`contracts/openapi.yaml` (different sections), the CHANGELOG head and `tests/contract/test_b17_v2_contract.py`
(B23d told before it is edited). B23d takes 0.13.16 and merges first; this entry is "0.13.x (B21b)" until then,
0.13.17 after `main` is merged in. Files left to B23d: `app/modules/claims`, `app/core/claims.py`,
`app/shared/redaction.py`, `app/shared/errors.py`, `migrations/`.

Scope brief: the project-lead (`scope B21b`, 28 Nov 2026): ready, M at the top of the band, no split (the fallback
split: criteria 1, 2, 7 here, 3–6 in a B21d, only if this runs past ~2 h).

## 1. Design

### 1.1 `GET /drops/{dropId}/bids`: players only while LIVE or PAUSED (ADR-019 §4, O5)
- The route takes the bearer credentials (`auth.interface.bearer_scheme`, `auto_error` off) without a dependency
  that answers 401 by itself. Under the log's cap (`PUBLIC_LOG_MAX_IN_FLIGHT`), and before the snapshot:
  - no Authorization header → no caller;
  - a header → `auth.interface.current_user` (JWT, then the session and the account on their own connection, given
    back before the snapshot opens: a slot holds one connection at a time, as today). Its 401 / 403 is **kept, not
    raised**.
- In the snapshot (REPEATABLE READ, READ ONLY): the drop (404 as today). If it is **LIVE or PAUSED**: no header →
  401 `UNAUTHENTICATED`; the kept problem → raised (401, or 403 `FORBIDDEN` for a suspended or closed account);
  no ACTIVE registration (`registrations.interface.registered_among`, the same read the gateway's member check
  uses) → 403 `NOT_REGISTERED`. Then the page, in the same snapshot as the status that allowed it.
- Any other status (SCHEDULED, ended): as today. The caller's result is thrown away, so a bad header, a stale one
  or a suspended account still reads the public log (the contract: "an Authorization header is ignored").
- `security: [{}, { bearer: [] }]` (the optional bearer form of `GET /drops/{dropId}`).
- 422s are decided before any of it, as today (B19b D2).

### 1.2 `GET /public/drops/{dropId}/log.csv`: 409 until the drop ends
- In the snapshot, after the drop's 404: SCHEDULED, LIVE or PAUSED → 409 `INVALID_STATE` ("the log is published
  once the drop ends"). Every other status gives the file as today: a drop that never started (CANCELLED before its
  start, the old POSTPONED status until B25) the header alone.
- Nothing about the caller is read: the route stays public at every status.

### 1.3 `paused` carries `pausedAt` and `remainingMs`
- `lifecycle._pause` writes them into the outbox payload in its transaction: `pausedAt` = the stored `paused_at`
  (ms-aligned, `iso_ms`), `remainingMs` = `deadline_at − paused_at` in ms (> 0: the pause is refused at or after the
  deadline, and the floor below is always before it). The audit row's `pausedAt` / `leftMs` are the same values.
- `live.messages.ALLOWED_FIELDS["paused"]` gains the two fields (the allow-list test pins it to the schema).
- Both become **required** in the schema (the server always sends them).

### 1.4 The pause and the resume on the drop's time (B26a concurrency-clock NIT 2; ADR-002, B15)
- **Pause:** `at = core.clock.bid_now(clock, floor)` with `floor` = the last bid's `accepted_at` (the drop's
  `started_at` before the first bid), read under the drop lock by a new `bids.interface.bid_accepted_at(conn,
  drop_id, seq)` (one row on `UNIQUE (drop_id, seq)`, only on a pause; not a subquery in the lifecycle lock,
  which the engine's start and close share). `paused_at = at`; after a database clock step back it can't precede
  the last bid, so the resume gives neither the step's extra time nor an earlier phase's reset.
- **Resume** (as reviewed: concurrency-clock MINOR 2 changed it to a refusal, see the report): never before the
  pause. A resume read while the clock is behind `paused_at` answers 503 with `Retry-After` (nothing changed).
  Planned: `at = bid_now(clock, paused_at)`, a 0 ms pause; the reviewer showed the next bids could then be stamped
  before the resume and take an earlier phase. Today a resume read while the clock is
  behind `paused_at` raises `ValueError` in `resume_deadline` (a 500 on the approval), and flooring the pause
  makes that likelier; the floor makes it a pause of 0 ms instead. Every resume value (total, deadline, phase
  index, audit `pausedMs`) uses `at`.
- `apply_command` still checks the command against the raw clock first. It decides the same as the floored time:
  the floor is always before the deadline (a deadline is a bid's or the start's time plus a reset ≥ 1 s), so
  `clock < deadline ⇔ max(clock, floor) < deadline`.
- The approval's `now` (`admin.router`: expiry, `mark_approved`) stays the raw clock: an approval is not drop time.
- A bid placed after a resume while the clock is still behind takes the B15 floor (`last bid` or `started_at`),
  which a resume doesn't move: it can be stamped before the resume. Pre-existing, needs the resume's time stored
  for the bid lock to read (a column: a migration, B23d holds `migrations/` now) → **a BACKLOG row** (§7), not
  built here.

### 1.5 Times with milliseconds, and the ping rule (request 005's rest)
- Every time the gateway sends already goes through `core.hashchain.iso_ms` (`YYYY-MM-DDTHH:MM:SS.mmmZ`), and the
  root description already says so. **No `pattern` in the contract** (§6 D7). The tests' copy of the schema
  (`tests/_gateway.py`'s validator) adds the millisecond pattern to every `date-time` field, so every frame every
  gateway test receives is checked, and `test_every_server_message_type_is_produced_and_valid` (every
  `ServerMessage` type, read from the schema) checks every type.
- **The ping rule** is today's budget (`GATEWAY_CLIENT_MSG_LIMIT` 30 per `GATEWAY_CLIENT_MSG_WINDOW_S` 10 s, pings
  counted): a ping every 2 s is 5 a window. New: a settings guard (`app/shared/config.py`) refuses a configuration
  where a client pinging at the served minimum (`LIVE_MIN_PING_INTERVAL_MS`) with a `sub` in every slot
  (`GATEWAY_MAX_SUBSCRIPTIONS`) could pass the limit: `ceil(window / interval) + max subscriptions ≤ limit`
  (defaults: 5 + 10 ≤ 30). A client that follows `/config` is never closed 1008 under any setting that starts.

### 1.6 Contract 0.13.x (B21b) → 0.13.17
- `GET /drops/{dropId}/bids`: the `x-pending` and the 401 / 403 marks go; security optional bearer; the
  description says the rule without "Until B21b".
- `GET /public/drops/{dropId}/log.csv`: the `x-pending` and the 409 mark go; the description's two statements
  reconciled (§5 C2).
- WS `paused`: the marks go, both fields required.
- CHANGELOG with Frontend notes; request 005 answered; `info.version` 0.13.17 after B23d's merge.
- No operation, `ErrorCode`, golden file or migration changes.

### 1.7 Docs
TDD §7.1 (the bid log row) and §7.4 (the log while live); ADR-019 "As built (B21b)"; ADR-002 a line on the pause and
resume on the drop's time; `public_log`, `lifecycle` and `live` READMEs; the spec's status.

## 2. Criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| 1 | The bid log access matrix: 401, 403 `NOT_REGISTERED`, 200 where the contract says; problem+json | `tests/integration/test_public_log_api.py::test_bid_log_access_matrix` (no session / signed in, not registered / registered × SCHEDULED, LIVE, PAUSED, ended), `::test_bid_log_header_ignored_unless_live` (a bad header and a suspended account read a SCHEDULED and an ended log; 401 / 403 `FORBIDDEN` while LIVE); `tests/contract/test_b11_responses_match_contract.py` (the 401 and 403 bodies against the contract) |
| 2 | `log.csv` 409 while SCHEDULED, LIVE, PAUSED; the file once ended | `test_public_log_api.py::test_log_csv_409_until_the_drop_ends` (+ the existing ended-drop tests); `test_b11_responses_match_contract.py` (the 409 body) |
| 3 | `paused` carries `pausedAt` = `drops.paused_at` and `remainingMs` = deadline − pause; validates | `tests/integration/test_admin_lifecycle_api.py` (the pause's outbox event), `tests/unit/live/test_messages.py` (the allow-list), `tests/contract/test_b08_ws_messages_match_schema.py` (the gateway sends it valid) |
| 4 | A pause after a clock step back is no earlier than the last bid; the resume gives no extra time | `tests/integration/test_b15_clock_step.py::test_a_pause_in_a_step_back_takes_the_drop_time`, `::test_a_resume_after_a_step_back_gives_no_extra_time` (a phase boundary crossed by the step: the reset stays the later phase's), `::test_a_resume_while_the_clock_is_behind_the_pause` (no 500); `tests/unit/core` none (`bid_now` / `resume_deadline` unchanged) |
| 5 | Every time field of every server message type has milliseconds | `tests/_gateway.py` (the ms pattern on every frame), `test_b08_ws_messages_match_schema.py` (every type), `tests/unit/live/test_messages.py::test_the_ms_check_reaches_every_time_field` (the walk finds every `date-time` of every `ServerMessage`; a time without ms fails it) |
| 6 | Pinging every 2 s for a minute on the injected clock is never 1008 | `tests/unit/test_gateway_ws.py` or a new `tests/unit/live/test_budget.py::test_pinging_at_the_served_interval_never_reaches_1008`; `tests/unit/test_shared_basics.py` or the config tests: `::test_ping_budget_guard` |
| 7 | No `x-task: B21b` mark left on these items | `tests/contract/test_b17_v2_contract.py::test_no_b21b_mark_left` (C26 / C29 rows `_here`) |

Existing tests that read a LIVE drop's log without a session or a `log.csv` before the end change to a player's
token or an ended drop (`test_public_log_api.py`, `test_b11_responses_match_contract.py`,
`test_b19b_results_api.py`, `test_handle_rename_api.py`, `test_daily_root.py`: each read, then fixed).

## 3. Files
- `contracts/openapi.yaml`, `contracts/ws-events.schema.json`, `contracts/CHANGELOG.md`
- `app/modules/public_log/router.py`, `app/modules/public_log/service.py` (the status sets), README
- `app/modules/lifecycle/service.py` (`_pause`, `_resume`), README
- `app/modules/bids/lifecycle.py`, `app/modules/bids/interface.py` (`bid_accepted_at`), README
- `app/modules/live/messages.py`, README
- `app/shared/config.py` (the ping guard)
- `docs/tdd.md`, `docs/decisions/ADR-019-join-while-live.md`, `docs/decisions/ADR-002-db-clock.md`,
  `docs/tasks/B21b/spec.md`
- tests (§2)

Not changed: `app/modules/live/hub.py` (so the `registered` recount row stays for the next task that changes it),
`app/modules/drops` (the lock query), migrations, golden files.

**Dependencies:** none added.

## 4. Gates, timing, reviews
- At the owner's word (27 Nov 2026): `make check` and the new and changed test files. Slow runs one session at a
  time with B23d (the handshake), each with a per-test timeout (`--timeout`).
- **Owed** (the report's "Board changes for the merge"): `make gate`; `make perf AB=main` (lifecycle is the engine,
  `live/messages.py` the gateway; at least `test_engine_close_latency.py`), after B26a's, B20a's and B21a's.
- B13a: the clock-step tests freeze the fake clock (exact numbers); `python -m tools.timing_scan` decides whether a
  new read needs a mark or a `timed_in_verify` entry.
- Reviews: **concurrency-clock** (the pause and resume floor, the snapshot decision), **security-privacy** (who
  reads the log while live, the header rule), **contract-keeper** (the routes, `paused`, the marks, the version
  order with B23d). Not ledger-money: no money moves.

## 5. Doc conflicts (listed, not picked silently; each has a recommendation, taken)
- **C1.** `docs/v2-joint-plan.md` §4 (line 173) and its B21 row (line 207) say the bid log and `log.csv` are refused
  while LIVE "to anyone not registered"; ADR-019 §4, the plan's own Appendix A6, the contract (0.13.0, the owner's
  approved breaking list) and the spec say `log.csv` is 409 for everyone until the end, and the bid log rule covers
  PAUSED too. **Taken:** ADR-019 (the later, accepted record); the joint plan's summary lines are left as history.
- **C2.** The contract's `log.csv` description says the header alone "before the drop starts (SCHEDULED, POSTPONED,
  cancelled before the start)", and its V2 text says 409 for SCHEDULED. **Taken:** 409 for SCHEDULED, LIVE, PAUSED
  (ADR-019 §4's list); the header alone for a drop that ended without starting (CANCELLED before its start, the old
  POSTPONED status until B25, after which a postponed drop stays SCHEDULED and is 409). The description says so.
- **C3.** TDD §7.1 ("Public bid log") and §7.4 describe the log as public at every status; ADR-019 replaces them
  "until B21 rewrites them". **Taken:** rewritten here.
- **C4.** Criterion 4 says a resume gives "no more than the time left at the pause"; `resume_deadline` (TDD §5.3)
  gives the longer of the time left and the pause phase's reset (nobody loses time). **Taken:** the test asserts the
  resume rule at the true pause time (the step adds nothing, the phase is the later one), not a cap at the time left.

## 6. Plan-gate answers (recommended, taken under the owner's standing approval, 27 Nov 2026)
- **D1** The session is checked before the snapshot when a header is sent, kept, and used only while LIVE or
  PAUSED (one session read plus one snapshot while live; a signed-in reader of an ended drop pays one session
  read that is thrown away). Rejected: the status first, then the session, then a second snapshot to decide again
  (three connections while live, the busy case); the session read on the snapshot's connection (a new auth
  function on its internals).
- **D2** The registration check is `registered_among` in the snapshot (ACTIVE only; no new registrations function:
  a bid-path module).
- **D3** `log.csv`'s 409 is for SCHEDULED, LIVE and PAUSED (C2).
- **D4** The pause's floor is read by a new `bids.interface.bid_accepted_at`, only on a pause.
- **D5** The resume is floored on `paused_at`; the approval's clock stays raw.
- **D6** `paused.pausedAt` and `remainingMs` are required.
- **D7** No millisecond `pattern` in the contract: drop-frontend validates every server message against the schema
  with ajv in its tests and dev builds, so a pattern would fail any hand-written fixture without ms on their next
  sync, for a promise the root description already makes. The backend's tests check it on every frame instead.
- **D8** The ping rule gets a settings guard, not only a test (a configuration that would close a client following
  `/config` refuses to start).
- **D9** `hub.py` unchanged; the `registered` recount row stays in BACKLOG §4.

## 7. Follow-ups expected
- BACKLOG: a bid after a resume while the clock is still behind can be stamped before the resume (§1.4): store the
  resume's time (a column the bid lock reads as part of its floor), with a clock-step test. Pre-existing since
  B15. For a task that adds a drops migration (B25's?).
- §2: drop-frontend syncs 0.13.17 (deploys with V5, as B21a).

## 8. Risks
- **The changed tests:** many existing log tests read a LIVE drop anonymously; each is read and moved to a player's
  token or an ended drop, never weakened.
- **Version order with B23d:** `main` is merged in before the final contract commit.
- **A slow run that hangs** (B23d's last one did): every slow run here has a per-test timeout.
