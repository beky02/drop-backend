# B20a report — join while live: the lock, the early refusal, `joinOpen`, `maxBids`

Branch `task/B20a` from main `abe303e` (contract 0.13.11 → **0.13.13**, after B24's 0.13.12;
migration head 0016, no migration), in its own worktree alongside B24. Plan: `docs/tasks/B20a/plan.md` (auto-approved; **the owner, 28 Nov 2026: "choose the
best i do not know"** → D1 = (a) with the start time as the switch, the long runs owed).

## 1. What changed
- **`app/core/schedule.py`:** `join_open(status, opens_at, deadline_at, now)` (SCHEDULED from opens, also past the
  start; LIVE before the deadline; else closed) and `join_exclusive(status, start_at, now)` (LIVE, or SCHEDULED
  from `start_at`). `registration_open` removed (its one caller was the join). Unit and property tests; no golden
  CSV.
- **The join** (`modules/registrations`): owns its transactions, at most 3 tries; replay → ALREADY_JOINED (an
  unlocked read, before every 409) → the peek (FLAG_OFF, then JOIN_CLOSED, no lock) → the drop lock
  (**`FOR SHARE` before the start time, `FOR UPDATE` from it**) → the decision time (exclusive: `bid_now` with
  the last bid, and the user's row `FOR KEY SHARE NOWAIT`, one statement) → `join_open` again (decides) → the play
  gate → INSERT `RETURNING registered_at` → the entry fee (exclusive: wallet `NOWAIT`, no savepoint) → outbox
  `registered` → store. An exclusive try that meets a busy wallet or user row rolls back, pauses 20/50 ms, asks
  `may_retry` (the join limit), then 503 + `Retry-After`. A shared join keeps B09c's 50 ms wallet wait.
- **`modules/drops`:** the peek reads `deadline_at` and `entry_fee_santim`; `lock_for_registration(…,
  exclusive=False)` (B16e's rename keeps the share lock); `DropView.join_open(now)`; `joinOpen` on summaries and
  detail (the DB clock once per request); admin create passes its clock.
- **`maxBids`** (the ladder's length): `MyDropState`, WS `snapshot`, both `you` builders, the gateway's field list.
- **Contract 0.13.13:** B20a's marks removed (`joinOpen`, the three `maxBids`, `registrationClosesAt`'s and WS
  `registered`'s pending, the join's and the bid's B20a halves); the rest moved to **B20b** (body,
  ENTRY_FEE_ACK_REQUIRED, `entryFeeAcknowledged`) and **B20c** (limits/break 409, "no limit checks while safer
  play is off"); the 409 order reads EXCLUDED | ON_BREAK; the live join's 503 text. Answers request 019, part (the
  phase kinds it relies on are B26b's).
- **Docs:** CLAUDE.md rule 3 (join: `FOR SHARE` before the drop's start time), ADR-012's amendment, ADR-019's "As
  built", TDD §5.5, PRD §1.1 (Joining), §4.1 rule 1, §4.4's join line, the registrations, drops and core READMEs.
  Specs for B20a, B20b and B20c; B20's spec notes the split.

## 2. Criteria ↔ evidence
Every row's tests ran green on 28 Nov 2026 (`pytest -m "slow and not perf"` on the files named, Testcontainers;
the fast ones in `make check`), on the branch before and after the review fixes; criterion 12 is perf, owed.

| # | Criterion | Evidence |
|---|---|---|
| 1 | A LIVE drop takes joins before its deadline; the fee once; `registered` with the drop's `last_seq` | `tests/integration/test_join_live.py::test_live_join_before_deadline_charges_once`, `::test_live_join_writes_registered_with_the_drops_seq` |
| 2 | A SCHEDULED drop past `start_at` (no engine yet) takes joins | `test_join_api.py::test_join_after_start_at_before_the_engine_starts_it_joins`, `test_join_live.py::test_exclusive_join_refusals_write_nothing[past_start-*]`, `test_join_concurrency.py::test_start_rolled_back_past_start_at_the_join_still_joins` |
| 3 | JOIN_CLOSED writes nothing (not open yet, past 0:00, PAUSED, AWARDED, NO_WINNER, CANCELLED), refused before the lock | `test_join_live.py::test_join_closed_cases_write_nothing` (6 cases), `test_join_concurrency.py::test_closed_joins_never_queue_on_the_drop_lock` (past deadline, paused) |
| 4 | Join vs the close at 0:00 (O31) | `tests/concurrency/test_join_live_races.py::test_join_waiting_behind_the_close_is_join_closed` (lost to the close; met 0:00 first), `::test_joins_racing_the_close_register_before_it_or_are_refused` (both outcomes, every landing join before the close's clock, invariants clean) |
| 5 | Join vs bids and the start: exclusive from the start time, shared before, no queue jumping | `test_join_live_races.py::test_live_join_holds_the_drop_exclusively`, `::test_pre_start_join_shares_the_drop`, `::test_a_bid_queued_before_a_live_join_goes_first`, `::test_join_burst_with_bids_every_request_decided`; `test_join_concurrency.py::test_joins_racing_the_start_land_before_it_or_live` (50 joins across `start_at`: all land, the engine sees exactly those before its start), `::test_join_waits_for_the_start_then_joins_live` |
| 6 | Never waits while holding the drop: busy wallet / user row → retries → 503, nothing written; freed → 201 once; `may_retry` refused → 503 at once; the straggler follows the live rules; refusals on the no-savepoint path write nothing | `test_join_live_races.py::test_live_join_busy_retries_then_503_nothing_written[wallets,users]`, `::test_live_join_wallet_freed_between_tries_joins_once`, `::test_live_join_retry_limited_is_503_at_once`, `::test_a_straggler_on_a_live_drop_never_waits_for_a_rename`, `::test_pre_start_join_still_waits_for_a_renaming_user`; `test_join_live.py::test_exclusive_join_refusals_write_nothing` (INSUFFICIENT_FUNDS, LIMIT_REACHED_DAILY, the DRF01 backstop × live / past start) |
| 7 | The order: ALREADY_JOINED → FLAG_OFF → JOIN_CLOSED | `test_join_live.py::test_flag_off_comes_before_join_closed`, `::test_already_joined_answers_before_join_closed` |
| 8 | A late joiner bids from bid 1; NO_BIDS_LEFT at the ladder's length | `test_join_live.py::test_late_joiner_bids_from_the_first_fee`, `::test_no_bids_left_at_a_short_ladders_length` |
| 9 | `joinOpen`; `join_open` / `join_exclusive` | `tests/unit/core/test_schedule.py::test_join_open`, `::test_join_exclusive`, the type checks; `tests/property/test_schedule_props.py` (3 properties); `test_join_live.py::test_join_open_on_list_and_detail` |
| 10 | `maxBids` in `MyDropState`, the snapshot, `you` | `test_join_live.py::test_my_state_max_bids`, `::test_late_joiner_bids_from_the_first_fee`; `tests/integration/test_drops_api.py::test_my_drop_state`; `tests/unit/live/test_messages.py` (the gateway's fields = the schema's) |
| 11 | Contract 0.13.13 | `tools.contract_drift` OK; `tools.contract_marks` (B20b 3, B20c 6, no B20); `tests/contract` green incl. `test_b17_v2_contract.py::test_no_b20_mark_left`, `test_b05_responses_match_contract.py` (run, not edited) |
| 12 | The join-burst perf case | `tests/concurrency/test_bid_perf.py::test_bid_p99_under_a_join_burst`: written, **not run** (owed, §4) |
| — | A cancel refunds a late joiner | `test_join_live.py::test_cancel_refunds_a_late_joiner` (refund mirrors the debit, the counters' day and month back to 0, invariants clean) |

Also run green after the change (the slow files it reaches most): `test_drops_api.py`, `test_admin_drops_api.py`,
`test_bids_api.py`, `test_paid_bids_only.py`, `test_gateway_live.py`, `test_live_reads.py`, `test_join_wallet_wait.py`
(non-perf), `test_engine_locks.py`, `test_rename_races.py`, `test_bid_vs_closer.py`, `test_wallet_wait.py`,
`test_rate_limits.py`, `test_handle_rename_api.py`, `test_cancel_refunds.py`, `test_idempotency.py`,
`test_engine_lifecycle.py`, `test_review_fixes.py`, `tests/meta/test_b13_gate.py`, and the B05/B06/B08/B19a/B24
contract files. The first pass found 5 failures, all tests that hadn't caught up with the change
(`test_drops_api.py::test_my_drop_state`'s whole-body check without `maxBids`; four in `test_join_wallet_wait.py`
calling the join with a connection): fixed in `bf15315`. After the review fixes, one pass under load (the
owner's `make check` and other sessions, load average up to 50) failed two timing tests:
`test_joins_racing_the_start_land_before_it_or_live` (the start 818 ms after `start_at`, bound 500) and
`test_join_wallet_wait.py::test_join_wallet_wait_is_a_true_50_ms_under_a_chain` (500.4 ms, coarse bound 500). Alone,
three times, both pass: **the start 42 ms and 72 ms after `start_at`** (27–33 ms before B20a), the drop's longest
wait per join 58–68 ms (B09c's ~60–72). The first loaded pass of the race file also lost the close race (all 30
joins before the close): the test now closes after the first join lands and sends 20 more once the close holds the
row, so both outcomes are forced.

## 3. Reviews and their fixes
All three on `8c9dd12` (before the fixes): **0 BLOCKER, 0 MAJOR**.
- **concurrency-clock** (5 MINOR, 4 NIT). Fixed: MINOR 1, a straggler (a share lock granted after the start
  committed) follows the live rules (`live = exclusive or status == LIVE`: B15 clock, the user's row NOWAIT, wallet
  NOWAIT without a savepoint, retries); MINOR 2, `test_a_bid_queued_before_a_live_join_goes_first` proves the queue
  order (a FOR SHARE join would commit ahead of the waiting bid); MINOR 3, the close race asserts both outcomes
  and closes after the first join lands; NIT 6, stale "joins FOR SHARE" comments (`registrations/repo.py`,
  `shared/db.py`, the users README); NIT 7, the unlocked ALREADY_JOINED's staleness written down (README, service
  docstring); NIT 8, `registrations.clock_behind` logged like `bids.clock_behind`; NIT 9, the AWARDED case and the
  plan's test table. Left: MINOR 4 (the start race's `seen_ms` predates B20a: re-measure at the owed verify; the
  entry says so) and MINOR 5 (the join-burst number: owed with perf; ADR-012's amendment no longer claims it).
- **ledger-money** (3 MINOR, 1 NIT). Fixed: MINOR 1, refusals on the exclusive no-savepoint path
  (`test_exclusive_join_refusals_write_nothing`, 6 cases); MINOR 2, `test_cancel_refunds_a_late_joiner`; NIT 1, the
  README. Left: **MINOR 3, a product call**: the final-phase top-up rule (`topups._assert_not_final_phase`) blocks
  only users already in a final-phase drop; with live joins a non-member can top up in a final phase, join and
  bid. Inert while `TOPUP_ENABLED` is off and payments are deferred (board row, §6).
- **contract-keeper** (4 MINOR, 3 NIT), all fixed: the postponed wording ("also once it is live, until 0:00"); a
  REFUNDED registration no longer answers JOIN_CLOSED before FLAG_OFF (only ACTIVE answers early; the INSERT's
  conflict stays the backstop); the CHANGELOG's Frontend (admin) line, the breaking item named with its F14 sync and
  the two order changes; the `maxBids` sentence out of the safer-play paragraph; "019, part"; `test_no_b20_mark_left`.

## 4. Gates
- **Not run, security-privacy:** no auth, telebirr, admin-access or personal-data change; the one new log line,
  `registrations.clock_behind`, carries the drop id and a millisecond count only.
- **Ran:** `make check` (green after every step, the last on the final commit); the slow files above;
  `tools.contract_drift`, `tools.contract_marks`, `tools.timing_scan` (exit 0).
- **Owed at the owner's word** (27 Nov 2026: no `make gate` / `make perf` / `make verify` for now; the owner, 28 Nov:
  "choose the best", the recommended answer = owe them):
  - `make gate`: `make gate DRY=1` on the branch selected 142 slow test files (the bid path's routes and the join's
    helpers reach most of them) and 19 perf tests;
  - `make perf AB=cf43158` (B26a's) **then** B20a's A/B against main before its merge (`AB=363ad2a` today; bid
    path, registrations, live; ~15–20 min each, AC power, alone), which also gives the first number for
    `test_bid_p99_under_a_join_burst` (it has no main side: ADR-012's amendment takes the number);
  - the B13a re-measure of `test_joins_racing_the_start_land_before_it_or_live` (`DROP_MEASURE_DEADLINES=1` at the
    owed verify).

## 5. Deviations from the plan
- The tests live in `tests/concurrency/test_join_live_races.py` (not `test_join_live_concurrency.py`); the plan's
  table names the tests as built.
- Two rules found while building, both in the plan's direction: a share lock that finds the drop LIVE follows the
  live rules (review MINOR 1), and ALREADY_JOINED is answered from an unlocked read before every 409 (the contract's
  "before all of these"; a REFUNDED row is not, review MINOR 2).
- `joinOpen` needed the drops module and admin create (`detail_out` takes the clock), beyond the scope's file list.

## 6. Follow-ups
1. **The final-phase top-up rule with live joins** (ledger-money MINOR 3): the owner's product call, before
   `TOPUP_ENABLED` (BACKLOG §4 B09f below).
2. **The join-burst number** and B20a's A/B (concurrency-clock MINOR 5), and **the start race's re-measure**
   (MINOR 4): owed runs (§4).
3. drop-frontend syncs 0.13.13 with F14 (request 019, V4): **not told yet** — /pm or the owner tells drop-frontend
   at the merge.
4. B20b and B20c (specs written), B21 next on the critical path.

## 7. Board changes for the merge (the project-lead's close, read-only; /pm applies them)
**BACKLOG §1, add:**
- [ ] **B20a** — reviews on `8c9dd12`: concurrency-clock 0 BLOCKER, 0 MAJOR, 5 MINOR, 4 NIT; ledger-money 0, 0,
  3 MINOR, 1 NIT; contract-keeper 0, 0, 4 MINOR, 3 NIT; security-privacy not run (no auth or personal-data change;
  the new log line carries a drop id and ms). Fixed in `<fix sha>` (concurrency MINORs 1–3, NITs 6–9; money MINORs
  1–2, NIT 1; all of contract-keeper's); no reviewer re-read it. `make check` and the changed slow files green on
  `<fix sha>`; `make gate` and perf owed (§3). No BLOCKER or MAJOR open. Left: concurrency MINORs 4–5 (§3), money
  MINOR 3 (§4 B09f)
- In the B26a row: "(1 MAJOR on B20's design: §4 B20)" → "(… answered by B20a's D1)".

**§2, add:**
- [ ] drop-frontend syncs contract 0.13.13 (B20a, `<merge sha>`): the marks table loses `joinOpen`, the three
  `maxBids` and four pending marks (B20b's and B20c's stay); mocks: `joinOpen` on every `DropSummary`, `maxBids` on
  `MyDropState`, `snapshot` and `you`; the join mock open while LIVE before `deadlineAt`, FLAG_OFF first,
  ALREADY_JOINED before any 409, the live 503 with `Retry-After`, WS `registered` while LIVE; admin:
  `registeredCount` can grow while LIVE. Told by <who>, <date> — B20a report, CHANGELOG 0.13.13 — before F14 (019,
  V4) ships

**§3:**
- In the combined `make gate` row: add B20a ("all nine") and use `DIFF=12a1bd2..<merge sha>`; "B20a alone: 142 slow
  files (`DRY=1`), `make gate DIFF=363ad2a..<merge sha>`"; add B20a's slow files to what ran instead.
- [ ] B20a: `make perf AB=363ad2a` (main before its merge), owed at the owner's word (27 and 28 Nov 2026): after
  B26a's `AB=cf43158`, never at the same time; the 19 perf tests, ~15–20 min, AC power, nothing else running.
  Quote `test_bid_tx_p95_under_5ms_at_200_per_s`, `test_bid_http_p95_reported`, `test_join_wallet_wait.py` and the
  first number for `test_bid_p99_under_a_join_burst` (no main side; it goes into ADR-012's amendment) —
  concurrency-clock MINOR 5 — before B21's own A/B, before the demo at the latest
- [ ] B20a, B13a: re-measure `timed_in_verify.py`'s `test_joins_racing_the_start_land_before_it_or_live` (bound
  500 ms; its 33 ms seen predates B20a): `DROP_MEASURE_DEADLINES=1` at the owed full `make verify` (B18's row), then
  `python -m tools.timing_scan --measured` — concurrency-clock MINOR 4 — with that verify, before the demo
- In the safer-play row: "B20's guard" → "B20c's guard".

**§4:**
- **### B20:** rows 1, 2, 4 and 5 done by B20a (019 part, the lock MAJOR, `maxBids`/`registered`, B16e NIT 7):
  remove. Row 3 (the guard) moves to a new **### B20c** ("B20's spec allows either" → "B20c's plan picks the
  mechanism"). Delete the heading.
- **New ### B20b:** [ ] Migration 0017, or the next free number: whichever of B20b and B23d merges first takes it
  (### B23d) — at B20b's scope. In B23d's row: "B20's tick" → "B20b".
- **### B26b, add:** [ ] 019, rest: the phase kinds a live join relies on — CHANGELOG 0.13.13 "019, part" — B26b's
  Scope
- **### B25, add:** [ ] A postponed drop stays SCHEDULED and open to joins; the old POSTPONED status still answers
  JOIN_CLOSED — B20a plan §5 conflict 6 — B25's plan
- **### B09f (parked), add:** [ ] `topups._assert_not_final_phase` blocks only users already in a final-phase drop;
  since B20a a non-member can top up in a final phase, join live and bid. Inert while `TOPUP_ENABLED` is off. The
  owner's call, with the `in_final_phase` row (PRD §7.2) — B20a ledger-money MINOR 3 — at B09f's scope, before
  `TOPUP_ENABLED`
- **No task yet, the specs' Gates row:** B20a–c's specs say `make gate`; drop "B20a's close edits this row…".

**Specs and README:**
- `docs/tasks/B21/spec.md` and `docs/tasks/B22/spec.md` "Depends on: B19a, B20" → B20a for B21 (join while live);
  B22's needs B20b too (`Me.entryFeeAcknowledged`). B20's Parked line (split, like B19's).
- README "Next up" (the lead's pick): **B21 part a** (proposed B21a, players-only room: `sub` → room or
  `lobby`/`lobby.tick`, the bid log refused to non-players; M, ~2 h + gates, perf), splitting B21b (`paused`, 005)
  and B21c (the decision ceiling, 020); then B20b, B20c, B23b (after B26a's perf), B23d, B23c. B23e in flight
  (0.13.14). Your asks: merge `task/B20a`; B26a's `make perf AB=cf43158` then B20a's `AB=363ad2a`, AC power, alone.
