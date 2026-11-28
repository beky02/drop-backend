# B21c plan — the bid decision ceiling (part 1)

**auto-approved** (chain mode, /pm). The recommended answers below are taken under **the owner's standing approval
(27 Nov 2026)**, the split included. D1 (the top-up route) is part 2's and the owner's (payments are parked): not
decided here.

Scope from the project-lead (in /pm's first message): B21c **part 1**, M (~1.5–2 h + gates), the critical path (spec
"Blocks: M2"; drop-frontend's V5 "Still checking" reads `bid.decisionCeilingMs`). Part 2 (020's in-progress helper
for every keyed route, D1, the `lock_user` vs `lock_key` row) is **B21e**; its spec is written here
(`docs/tasks/B21e/spec.md`). No migration, no golden change. Contract: patch **0.13.20** (after B22a's 0.13.19).

## 1. What changes

### 1.1 The ceiling (spec scope 1, criteria 1 and 3)
- **Where it starts:** the router's first line, `service.Ceiling.after_ms(settings.bid_decision_ceiling_ms)`, before
  the rate limits (their Redis calls count). Authentication and body validation run before any handler body, so
  they don't count; they take no lock. (P1)
- **`service.Ceiling`** (frozen dataclass): `at`, a `time.perf_counter()` value. A work bound on the process's
  monotonic clock: it decides nothing (spec; CLAUDE.md rule 2 is about auction deadlines, which stay on
  `clock_timestamp()` / `bid_now`). `left_ms()`, `passed()`.
- **`place_bid(..., ceiling: Ceiling | None)`**, a required keyword like B09l's `may_retry`, so a new caller can't
  leave it out by accident; `None` (no ceiling) for the tests that call the service directly. (P5)
- **The statement timeout, with no extra round trip** (P2): inside each try's transaction, right after the
  connection is checked out (so a pool wait is counted), `left = ceiling.left_ms()`; `left <= 0` → the 503 at once.
  Otherwise `repo.find` (the transaction's first statement: the replay lookup and the DB clock) also runs
  `set_config('statement_timeout', '<left>ms', true)`. Every later statement of that transaction (the drop row's
  wait above all) runs at most `left` ms. `tx()` is unchanged (its `SET LOCAL lock_timeout` stays the first
  statement): no change to `app/shared/db.py`, so the change stays in `app/modules/bids` (B13b's reach).
- **A strict decision point** (P3), all in-process, free: no try starts, no rejection is recorded and no COMMIT
  begins once the ceiling has passed (a check as the last step inside the transaction rolls it back). A busy
  wallet's pause is not slept when the ceiling comes first.
- **The answer** (P4): a 57014 (`query_canceled`: the statement timeout) or a passed ceiling → 503 `INTERNAL` +
  `Retry-After: 1`, nothing stored (the transaction rolled back; no REJECTED attempt). Its timing: `BUSY`, reason
  `CEILING`. Without this mapping a 57014 would be a 500 (`_handle_db` maps only 55P03). A 55P03 inside the bid
  (the 2 s `lock_timeout`, still first while more than 2 s are left) also gets its timing (`BUSY`, `LOCK_TIMEOUT`)
  and stays the shared handler's 503.
- **The rejection's own transaction** (P6): `tx(lock_timeout_ms=min(2000, left))` (tx()'s existing parameter, no
  round trip): its one possible wait (a same-key insert in flight) can't outlast the ceiling. **Dropped while
  implementing** (report §7): `tx()` writes the value into the SQL text, so each value is a new prepared statement
  per connection; the rejection keeps the 2 s default, and its wait ends in a replay of the other request's answer.
- **Limits, written in the README:** a second lock wait inside the locked part (only a key reused on another drop at
  the same moment: the `bid_attempts` unique index) has its own `left` timer, so its 503 can come up to `left` after
  the ceiling; the decision is still never later than the ceiling. A pool checkout before a transaction is bounded
  by `DB_POOL_TIMEOUT_S` (B12), not cut mid-wait.

### 1.2 A same-key repeat during the first (spec scope 2, criterion 2)
Behaviour already in place since B06 (plan D1): both requests miss the stored answer, queue on the drop row, and
`UNIQUE (user_id, idempotency_key)` decides: the second gets the first's decision (an `ALREADY_LEADING` whose record
conflicts, or the unique violation, both replay). If the first timed out it stored nothing, so the repeat is decided
afresh on its own ceiling. Pinned by a test forced both ways (§2).

### 1.3 Contract (spec scope 3, criterion 6) — contract first
- `POST /drops/{dropId}/bids`: its B21c `x-pending` entry removed (B20c's stays); the 503's description adds "or the
  bid wasn't decided within `bid.decisionCeilingMs`"; "Decided within 3 s (B21c)" → "(0.13.20)".
- `Config.bid`: its `x-pending` removed; `decisionCeilingMs`'s description loses "until then, the bid's own rules".
- The root `x-pending` (020, every keyed route) is part 2's: retagged **B21e**; the conventions' "Until B21c some
  routes may make the repeat wait" → "Until B21e".
- CHANGELOG entry "0.13.x (B21c)" until B22a merges, then 0.13.20 (and `info.version`). A patch: the 503 and the
  ceiling were described in 0.13.0; only marks go (/pm's assumption, checked: no field, status or code changes).
- `tests/contract/test_b17_v2_contract.py`: C28's rows (`()` → pending B21e; the bid op and `Config.bid` → here) and
  `test_no_b21c_mark_left`. Shared with B22a: told before the edit.

### 1.4 The fold-in (spec scope 4, criterion 4)
Remove `app/modules/bids/labels.py`, `BidLabel` and `bid_labels` from `interface.py`, and the README's B09 line.
`git grep` finds no other caller (checked at plan time).

## 2. Criteria → tests

| Criterion | Test(s) |
|---|---|
| 1. Held past the ceiling → 503 + `Retry-After`, no row for it, wallet unchanged, invariants green (forced on the drop row before it's held, and inside the transaction) | `tests/concurrency/test_bid_ceiling.py::test_bid_waiting_for_the_drop_row_past_the_ceiling_is_503`, `::test_bid_held_inside_its_transaction_past_the_ceiling_is_503` (HTTP, `bid_decision_ceiling_ms=1000` < the 2 s `lock_timeout`, so the timing's `CEILING` proves the cut; the rig checks the books at teardown), `::test_no_try_starts_after_the_ceiling` (time spent before a transaction counts) |
| 2. A same-key repeat during the first: its decision when it commits; a fresh one when it timed out | `::test_same_key_repeat_during_the_first_gets_its_decision`, `::test_same_key_repeat_after_the_first_timed_out_is_decided_afresh` (service level, each request its own ceiling: 500 ms for a first that must time out, 30 s for one that mustn't; the holder lets go only after the first answers, so nothing races) |
| 3. A bid that isn't held is unaffected | `tests/integration/test_bid_round_trips.py::test_accepted_bid_statement_count` (with a ceiling: still 13 statements, the first carrying the timeout); `make perf AB=main` **owed** (the owner's word: no gate/perf runs for now; in the report's board changes) |
| 4. `bid_labels` / `BidLabel` gone, no caller | `git grep` (report), `lint-imports` and the unit tests in `make check` |
| 6. No B21/B21a/B21b/B21c mark left | `tests/contract/test_b17_v2_contract.py::test_no_b21c_mark_left`, C28 rows |

B13a: the new tests read no clock and set no test-side deadline: the ceilings are server-side bounds the tests give
the service (B13a D2 = A leaves those to B13b), and every hold ends on the bid's answer, not on a timer. The scan
(`python -m tools.timing_scan`) is run to confirm.

## 3. Files
- `app/modules/bids/service.py` (Ceiling, the checks, 57014 → 503, timings), `router.py` (the ceiling), `repo.py`
  (the bounded find), `interface.py`, `labels.py` (deleted), `README.md`.
- `contracts/openapi.yaml`, `contracts/CHANGELOG.md`.
- Tests: new `tests/concurrency/test_bid_ceiling.py`; `ceiling=None` added to the direct `place_bid` callers
  (`test_b15_clock_step.py`, `test_bid_round_trips.py`, `test_bids_api.py`, `test_gateway_fanout_load.py`,
  `test_bid_perf.py`, `test_bid_wallet_wait.py`); `tests/contract/test_b17_v2_contract.py`.
- `docs/tasks/B21e/spec.md` (part 2). No migration, no golden file, no dependency.

## 4. Gates and reviews
- `make check`; the new and changed slow files run directly (`-o faulthandler_timeout=600`, output to a file),
  one slow run at a time with B22a (the handshake).
- `make perf AB=main` (bid path, B13) and `make gate`: **owed**, at the owner's word (27 Nov 2026), after the owed
  quiet slot; listed in the report's "Board changes for the merge".
- Reviews: **concurrency-clock** (the timeout, lock waits, the in-process checks), **contract-keeper**. ledger-money
  (in the spec's panel): its point (nothing stored on a timeout) is criterion 1's test with the books checked; run
  if time allows, else named in the report.

## 5. Risks and doc conflicts
- **No doc conflict found.** The spec's "the ceiling bounds work, it decides nothing" fits rule 2 (the process
  clock bounds work; deadlines stay on the database clock). PostgreSQL is 16 (`docker-compose.yml`,
  `tests/_db.py`): no `transaction_timeout`, as the spec says.
- A statement timeout during COMMIT: the server aborts the transaction (ERROR) or, past the commit record, finishes
  it (a WARNING at most), so a 57014 there still means nothing was stored.
- Perf: one `set_config` inside an existing statement and a few `perf_counter` reads; no round trip (the count test).
