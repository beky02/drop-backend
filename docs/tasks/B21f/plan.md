# B21f plan — one stored time floor for bids, pauses and resumes; the cancel on it

**auto-approved.** The owner's standing approval (27 Nov 2026, "Yeah lets accept there recommendations") takes the
recommended answers below (D1–D5). Run by /pm in parallel with B21e part 1 (its own worktree). Branch `task/B21f`
from `main` at `776fef2` (contract 0.13.21, migration head `0019_notifications_inbox`).

## 0. Fixes to the spec (stale facts, not doc conflicts)

- The spec says migration "0019" on head "0018" and depends on B20b for it. Head is now **0019**, so this is
  **`0020_drop_time_floor` on `0019_notifications_inbox`**. B20b is merged.
- The lead proposed calling the split **B21g**, but B21g is taken (the connect storm), and B21h is B21e's split
  (on `task/B21e`; review MINOR 2). The split is **B21i**
  (§6).
- **Criterion 2 can't be met as written** (the lead's scope; checked in the code). No `ended_at` column exists.
  A cancel's public `endedAt` (`DropResult`, the daily roots' `_ENDED_IN`, `public_log/repo.py`) and the
  monthly report's are the `drop.cancelled` audit row's `at`. That is the raw `db_now_ms`, read by
  `audit.write`. `_cancel`'s `now` reaches only `_MARK_CANCELLED`'s `deadline_at > :now` guard, and the floor
  never changes that decision (the floor is always before the deadline). Restated (D3):
  - the cancel decides on `bid_now(clock, floor)`;
  - it logs `lifecycle.clock_behind` (`command="cancel"`);
  - it writes that floored time as `cancelledAt` into the `drop.cancelled` audit data.

  `endedAt` keeps its source. Changing a public, root-hashed rule is the owner's call, so it becomes a new
  §4 row (Follow-ups).

## 1. Design

### 1.1 The column (D1 = A)
`drops.time_floor_at timestamptz NULL` is **the drop's time floor**: the time of its latest start, bid, pause or
resume. No later event of the drop is stamped before it.
- It is NULL until the start.
- 0001's ms convention applies: `CHECK (time_floor_at = date_trunc('milliseconds', time_floor_at))`, plus
  `CHECK (time_floor_at >= started_at)`. The second CHECK passes when either value is NULL.
- No index: only its own row reads it, under that row's lock.

**Writers** set it in the UPDATE each one already runs. No new statement and no new round trip.

| Event | Statement | New value |
|---|---|---|
| start (`mark_live`) | `_MARK_LIVE` | `started_at` |
| bid (`record_drop_bid`) | `_RECORD_BID` | the bid's `accepted_at` (`bid_now`) |
| pause (`mark_paused`) | `_MARK_PAUSED` | `paused_at` (`bid_now`, as since B21b) |
| resume (`mark_resumed`) | `_MARK_RESUMED` | the resume's time (≥ `paused_at`) |

The cancel ends the drop. It reads the floor and writes none: no reader of the floor runs on an ended drop.

**Readers** read `greatest(time_floor_at, started_at) AS floor_at` in their own drop lock statement:
- `_LOCK_BID`: the bid;
- `_LOCK_LIFECYCLE`: pause, resume, cancel;
- `_JOIN_COLS`: the live join (B20a), recommended by the lead.

`greatest` ignores NULLs. A drop that a test's stand-in started (`tests/_bidders.start_drop`, `move_status`:
`started_at` set without a floor) keeps B15's floor before its first bid, the start. That makes it exactly
B15's rule "never before the start". The B15 bids subquery goes from `_LOCK_FOR_BID` and `_JOIN_CLOCK`, and
`_pause_floor` and `bids.interface.bid_accepted_at` go too (no other caller).

**Why reading it in the lock statement is current** (the reason B15 used a second statement for the last bid):
- In READ COMMITTED, a `SELECT … FOR UPDATE` that waited for the row re-reads the row's newest committed version
  (EvalPlanQual). It returns that version's columns, and expressions of those columns, as it already does for
  `last_seq` and `deadline_at`.
- Only a *subquery* there keeps the statement's snapshot from before the wait.
- `greatest(time_floor_at, started_at)` uses the row's own columns only.
- `test_a_bid_that_waited_sees_the_bid_it_waited_for` and `test_a_pause_that_waited_sees_the_bid_it_waited_for`
  (clock falling 1 ms per read, the waiter behind the bid) must stay green. They prove it.

The DB clock is still read after the lock: the registration lock statement for a bid, `db_now_ms` for a
command, `_JOIN_CLOCK` for a live join. Lock order is unchanged (drop first).

### 1.2 The events (criterion 1)
- **Bid:** `now = bid_now(clock, drop.floor_at)`, then `record_drop_bid(…, at=now)`.
- **Pause:** `bid_now(clock, drop.floor_at)`. That is the same as today until a resume moves the floor.
- **Resume:** still `bid_now(clock, paused_at)` with B21b's 503. While PAUSED the floor *is* `paused_at`: the
  pause set it, and nothing moves it while PAUSED. Then `mark_resumed(…, at=at)` sets the floor. A step back
  after the resume now leaves bids and pauses at the resume, at the pause's live time and phase.
- **Cancel (D3):** `bid_now(clock, drop.floor_at)` for the decision (raw clock before the start: NULL floor),
  `lifecycle.clock_behind` when behind, and `cancelledAt` in its audit data.
- **Live join:** the floor from `_JOIN_COLS` instead of the last bid. `registered_at` stays in step with the drop's
  time. The join writes no floor: it is not on the bid chain.

### 1.3 B21d's invariant stays exact
B21d reads a resume's time of record as its pause's `pausedAt` + `pausedMs` (= the resume's `at`). With every
bid after a resume floored at that resume, a bid accepted after it has `accepted_at ≥` the resume, and a bid
before the pause has `accepted_at ≤` `pausedAt`. The [P, N] window then places every resume exactly. No
change to `modules/invariants`.

### 1.4 Audit data written now, read later (D4)
Audit rows can't be backfilled, so these are written from now on:
- `drop.paused` and `drop.resumed` carry `lastSeq` (the drop's `last_seq` at the command);
- `drop.resumed` also carries `resumedAt`.

Nothing reads them yet. B21i places a resume between bids by `lastSeq`, which closes BACKLOG §4 B21f row 3.
`cancelledAt` (D3) is the same kind. No contract names audit data keys (`grep pausedMs contracts/` finds
nothing).

### 1.5 D2 = fold B12c's "`deadline_at` never decreases" (zero cost)
WHERE-clause guards in the same statements, no trigger:
- `_RECORD_BID` gets `AND deadline_at <= :dl`;
- `_MARK_RESUMED` gets `AND deadline_at <= :deadline`;
- every floor writer except the start gets `AND (time_floor_at IS NULL OR time_floor_at <= :at)`. The start
  writes over a NULL floor.

A miss is `rowcount 0`, which raises the caller-bug `RuntimeError` (a 500 and a rollback) as a wrong status
already does. `core.clock` already proves both (properties, golden). The guards catch a future writer.

### 1.6 Migration 0020 (criterion 3)
- `SET LOCAL lock_timeout = '2s'`, `LOCK TABLE drops IN ACCESS EXCLUSIVE MODE`.
- Then **55006 `object_in_use` while any drop is LIVE or PAUSED**: apply it between drops (D5). This is 0015's
  and 0016's rule, from B26a concurrency MINOR 1. `ADD COLUMN` needs the table exclusive, and every bid queues
  behind it.
- Then `ADD COLUMN` with the two named CHECKs (`drops_time_floor_ms`, `drops_time_floor_after_start`) and a
  column comment.
- **No backfill.** No drop runs at the upgrade, and the floor is read only while a drop runs. Every drop that
  ended before 0020 keeps NULL.
- The downgrade has the same lock and refusal, then `DROP COLUMN`.
- Grants: `drop_app` has table-level `SELECT, INSERT, UPDATE` on `drops` (0001 `APP_RW`), so nothing to grant.
- 0003's `drops_terms_frozen` and 0005's status and cancel-reason guards name their own columns, so the new
  column passes them.
- **Deploy order:** migrate, then the code, between drops, with no drop starting until the new code runs. Old
  code doesn't write the floor: a drop it started or bid on would leave the floor behind its bids. Rolling the
  code back is safe: old code ignores the column. Downgrade only between drops.

## 2. Acceptance criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| 1 | A step back after a resume: the next bid is no earlier than the resume, its phase comes from the true live time, and `check_all` finds no `bid_hash_chain` violation | `test_b15_clock_step.py::test_a_bid_in_a_step_back_after_a_resume_takes_the_resume_time`. It fails on main: the bid is stamped 300 ms before the resume, in phase 0 (reset 5:00 instead of 3:00), and `bid_hash_chain` reports it |
| 1 | …and no pause before the resume | `test_a_pause_in_a_step_back_after_a_resume_takes_the_resume_time` |
| 1 | every event moves the floor (start, bid, pause, resume); the cancel leaves it | `test_every_event_sets_the_drops_time_floor` |
| 1 | the floor read in the lock statement is current after a wait | the two existing `…_that_waited_sees_the_bid_it_waited_for` tests, unchanged |
| 1 | the live join takes the floor | `test_a_live_join_in_a_step_back_after_a_resume_takes_the_resume_time` |
| 2 (restated, D3) | a cancel in a step back: decided at the floored time, logged, `cancelledAt` ≥ the last bid's `accepted_at` | `test_a_cancel_in_a_step_back_takes_the_drop_time` |
| 3 | 0020 up and down, its test; the column list | `tests/integration/test_b21f_migration.py` (column, CHECKs, comment at head; up, down, up on the migration DB; refusal while LIVE or PAUSED, both ways); `test_migrations.py` `EXPECTED_COLUMNS` |
| D2 | no writer lowers `deadline_at` or the floor | `test_b21f_migration.py::test_no_writer_lowers_the_deadline_or_the_floor` (repo calls at head) |
| D4 | `lastSeq` / `resumedAt` in the pause and resume audit rows | asserted in the B21f section's tests |
| 4 | `make perf AB=main`: `test_bid_tx_p95_under_5ms_at_200_per_s`, `test_bid_http_p95_reported` within noise | **owed** (the owner's word, 27 Nov 2026: no gate, perf or verify runs for now) |

Existing tests that must stay green include B15, B21b, B21d (the B15 file), `test_admin_lifecycle_api.py`,
B20a's live joins, and the migration tests. All the new clock-step tests run on the frozen fake clock (exact
numbers on a slow machine). `tools/timing_scan` runs on the changed files, and any new clock read gets a
`timed_in_verify.py` entry (B13a).

## 3. Files
- `migrations/versions/0020_drop_time_floor.py` (new)
- `app/modules/drops/repo.py`, `service.py`, `interface.py` if needed, `README.md`: the column read and written, the
  guards, `floor_at` on `DropForBid` / `DropForLifecycle` / `DropForJoin`
- `app/modules/bids/service.py`, `lifecycle.py`, `interface.py`, `README.md`: the floor from the drop lock;
  `bid_accepted_at` removed
- `app/modules/registrations/repo.py`, `service.py`, `README.md`: `_LOCK_FOR_BID` / `_JOIN_CLOCK` without the
  bids subquery
- `app/modules/lifecycle/service.py`, `README.md`: pause, resume, cancel; audit data
- `app/core/clock.py`: docstring only (the floor's definition)
- `docs/decisions/ADR-002-db-clock.md`: B21f amendment (closes "Left"); `docs/tdd.md` §5.2's `now` line
- tests: `tests/integration/test_b15_clock_step.py` (B21f section), `tests/integration/test_b21f_migration.py`
  (new), `tests/integration/test_migrations.py` (column list)

No contract change (no field, status or behaviour the API shows; audit data keys are not in `contracts/`). No
golden change. No new dependency. Outside B21e part 1's files: `app/shared/idempotency.py` is only *imported* by
the B15 test, as before. `tests/conftest.py`, `tests/_db.py`, `pyproject.toml` and `uv.lock` are untouched.

## 4. Gates, reviews, timing
- **Run now** (the owner's word, 27 Nov 2026), with `-o faulthandler_timeout=600` and output to a file:
  - `make check`;
  - `tests/integration/test_b21f_migration.py`, `test_migrations.py`, `test_b15_clock_step.py`;
  - the changed modules' slow files: `test_admin_lifecycle_api.py`, the B20a live-join tests, the
    B06/B07 lifecycle and bid tests found by `tools/selection.py DRY`;
  - all run one session at a time with B21e (the handshake).
- **Owed** (report "Board changes for the merge"):
  - `make perf AB=main`, every perf test: a migration on a bid-transaction table (B13d), and lifecycle and
    bids are perf paths;
  - `make gate`.
- **Review:** concurrency-clock (must). It covers the floor's reads after a lock wait, the writers, the guards,
  the migration's lock and refusal, and the deploy order. No ledger-money (the refunds are unchanged), no
  contract-keeper (no contract change), no security-privacy (audit data holds times and a seq only).

## 5. Risks
- **A wrong reading of EvalPlanQual** would make a waiter miss the bid it waited for. The two waited-for tests
  catch it.
- **Mixed versions while a drop runs:** old code doesn't move the floor (§1.6). The ops rule is the same as
  0015 and 0016.
- **`make dev` on the owner's dev database:** after the merge it migrates to 0020 first, and that refuses while
  a dev drop is LIVE or PAUSED. A LIVE seed drop ends on its own (the engine closes it). A PAUSED one needs a
  cancel. The hand-over says so.
- **Perf:** `_RECORD_BID` writes one more column, and the guards add three comparisons. `_LOCK_FOR_BID` loses
  a probe of `UNIQUE (drop_id, seq)`. Expect neutral. Owed.

## 6. D-decisions (taken under the owner's standing approval, 27 Nov 2026)
- **D1 = A:** a `drops` column set by every writer. It is one value for four readers, it removes a subquery from
  the bid path, and it is ADR-002's "Left". B, a stored resume time with `greatest()` of three values in four
  places, keeps more code reading `bids`.
- **D2 = fold:** the zero-cost WHERE guards (§1.5). They sit in the same statements and go into the same owed
  perf run. This closes BACKLOG §4 B12c's "`deadline_at` never decreases" row (B26a concurrency-clock NIT 3).
- **D3 = restate criterion 2:** the cancel's decision, log and audit `cancelledAt` are floored, and `endedAt`
  keeps the audit `at`. Changing `endedAt`'s source is the owner's call (Follow-ups).
- **D4 = write `lastSeq` / `resumedAt` now, read in B21i:** the lead's split. B21f stays M, and B21i is S
  (`modules/invariants` only, no migration, no perf path).
- **D5 = 0020 refuses while a drop runs**, both ways, with no backfill (0015's and 0016's rule).

## 7. Doc notes (no conflict to resolve)
- `docs/tdd.md` §5.2 (`now = max(clock_timestamp(), last accepted_at)`), ADR-002's B15 amendment and CLAUDE.md
  rule 2 ("never earlier than the drop's last bid, or its start before the first bid") describe B15's floor.
  B21f's floor is never below it, so they stay true; they are just weaker.
  - This task amends ADR-002 and TDD §5.2.
  - CLAUDE.md is the owner's file. The report proposes its new wording for rule 2.
