# B20a plan — join while live: the lock, the early refusal, `joinOpen`, `maxBids`

**auto-approved** (chain mode, started by /pm), except **two owner asks** (§6.1): **D1, the live-join lock**
(it rewords CLAUDE.md rule 3 and ADR-019, the owner's), and **the long runs** (`make perf AB=cf43158` then
`make perf AB=main`, ~15–20 min each). Every other plan-gate answer is the recommended one, taken under **the
owner's standing approval (27 Nov 2026)** and listed in §6.2. **The owner answered on 28 Nov 2026: "choose the
best i do not know"**, so both take the recommended answer: **D1 = (a) with the start time as the switch** (§1.2),
CLAUDE.md rule 3 and ADR-019 reworded to it; **the long runs are owed** (BACKLOG §3), with B26a's.

Branch `task/B20a` from main `abe303e` (contract 0.13.11, migration head 0016), in its own worktree, alongside
**B24** (ledger presentation, its own worktree: shared files are `contracts/openapi.yaml`, different sections, and
`contracts/CHANGELOG.md`; whichever merges first takes 0.13.12). Scope brief: the project-lead (`scope B20`, as
B20a), READY TO PLAN yes once D1 is answered. Specs: `docs/tasks/B20a/spec.md` (this task), `docs/tasks/B20b/spec.md`
(the tick, 0017) and `docs/tasks/B20c/spec.md` (safer play off, the guard).

## 1. Design

### 1.1 Why the lock changes (the MAJOR)
Postgres grants a `FOR SHARE` request at once when only share lockers hold the row, **even while a `FOR UPDATE`
request is waiting** (`heap_lock_tuple` sleeps only on a conflicting holder, never on the waiter queue). So a
steady stream of joins under `FOR SHARE` can keep the drop row share-locked for as long as they keep coming. Every
bid, the closer, the start and a pause wait behind them, up to the bid's 2 s `lock_timeout` (503) or the engine's
5 s (BUSY, retried next tick). With joins open until 0:00 in a 0:10 Last call, that is a wrong ending: a bid sent in
time comes back 503 or TOO_LATE. Pre-B20 it couldn't last: the peek closed joins at `start_at`, so only the tail of
share holders was left when the start came.

### 1.2 D1, recommended: (a) with the start time as the switch
- **From `start_at` on, a join takes the drop `FOR UPDATE`**: a SCHEDULED drop the engine hasn't started yet, and
  LIVE. `FOR UPDATE` requests queue first-come first-served on the tuple lock, so a join never jumps a waiting bid,
  closer, start or pause, and a join burst delays a bid by the joins that arrived before it (each about one bid's
  hold), never indefinitely. The join decides against the same deadline the close and the bids decide against:
  nothing can move it while the join holds the row.
- **Before `start_at`, joins keep `FOR SHARE`** (today's, B05/B09c): the pre-start burst stays parallel. The start
  fires at `start_at`, when new joins switch to `FOR UPDATE` and queue behind it, so it waits only for the share
  holders that peeked just before `start_at`: a bounded tail, as today. Admin cancel (and B25's postpone) before
  `start_at` can still be kept waiting by a sustained pre-start burst (BUSY, retried): ADR-012's accepted case,
  unchanged.
- **Which lock** is picked on the unlocked peek's database clock (`core.schedule.join_exclusive`: LIVE, or
  `now ≥ start_at`). A join that peeked SCHEDULED before `start_at` and got its share lock only after the start
  committed sees LIVE under the lock: it decides as a live join (the share lock still conflicts with every bid's and
  the closer's `FOR UPDATE`, so the decision holds to its commit); it is one straggler right at the start, bounded.
- **The bids' lock doesn't change**, nor the closer's, the start's or pause's.
- **A join holding the drop `FOR UPDATE` never waits on anything else:** the wallet `NOWAIT` (as a bid's), and the
  user's own row `FOR KEY SHARE NOWAIT`, taken in the clock statement after the drop lock (no extra round trip).
  Without the second, a live join's INSERT would wait on its foreign-key check behind its own user's rename
  (B16e holds `users` `FOR UPDATE` through its unique check and its audit row), with every bid of the drop waiting
  behind it. Either miss rolls the whole transaction back, so the drop is released, then pauses 20 ms and 50 ms as
  the bid path does (B09c), each retry first taking a hit of the per-user join limit (`may_retry`, as B09l), then
  503 + `Retry-After`, nothing charged or stored. A `FOR SHARE` join keeps B09c's true 50 ms wallet wait and no
  retries (D2).
- **Rule 3's wording** (the owner's): "Bid, join, close, pause, cancel all take `SELECT … FOR UPDATE` on the `drops`
  row first (join: `FOR SHARE` before the drop's start time, B20)."

**Rejected, (b): bids `FOR NO KEY UPDATE`, joins `FOR KEY SHARE`.** Joins and bids would stop conflicting, which is
good for bid latency, but:
- the closer, the start and pause keep `FOR UPDATE`, which `KEY SHARE` blocks, and `KEY SHARE` jumps a waiting
  `FOR UPDATE` like `FOR SHARE` does. So a join burst still starves the start past `start_at` (indefinitely, while
  joins keep coming) and pause while LIVE. The close is held up only by the joins that peeked before 0:00, since the
  peek refuses after it;
- a join would decide against a deadline that a concurrent bid may be moving. A join just after the old deadline,
  with a bid in flight that extends it, gets a false JOIN_CLOSED;
- it changes the hot path's lock on every bid (the B06/B13 perf baselines, B09c's tests).

**Option (a), all joins `FOR UPDATE`** (also before the start) is simpler to state. But it serialises the pre-start
burst, and B09c's 50 ms wallet wait would then hold the drop exclusively, so every join would need NOWAIT and
retries, rewriting B09c's tests. Nothing gains from it before the start, since no bid or close is waiting then.

### 1.3 The join, as built (TDD §5.5 rewritten)
`registrations.service.join(engine, …, may_retry)` owns its transactions (the router passes the engine, as bids do):
for each try (at most 3), one `tx()`:
0. the join gate (B09l), `lock_key`, the replay: unchanged;
1. **the peek** (no lock; `drops.peek_registration`: status, `registration_opens_at`, `start_at`, `deadline_at`,
   `entry_fee_santim`, the DB clock in one statement): a paid entry while `PAID_BIDDING_ENABLED` is off → 409
   `FLAG_OFF` (first, as the contract orders it; the ADR-009 trigger stays the backstop for a flag switched after
   this read, DRF01 → FLAG_OFF as today). Then not open by `core.schedule.join_open` → 409 `JOIN_CLOSED`. Both
   are refused before any drop lock: a closed window can reopen only by a resume (PAUSED), and a refusal right now
   is right;
2. **the lock:** `drops.lock_for_registration(conn, id, exclusive=core.schedule.join_exclusive(peek))`: `FOR UPDATE`
   or `FOR SHARE`;
3. **the clock** (`registrations.repo.join_clock`): one statement after the lock with `clock_timestamp()`, the
   drop's last bid time (B15) and the user's row `FOR KEY SHARE NOWAIT` (in exclusive mode; a plain read in share
   mode); `now = core.clock.bid_now(clock, last bid or started_at)` (the spec's "B15 clock": since a deadline is
   always later than the last bid, the decision is the raw clock's, and the close's; `registered_at` is never
   earlier than the drop's last bid);
4. `join_open` again under the lock → `JOIN_CLOSED` (O31: lost to the closer, or paused meanwhile; nothing written);
5. `limits.assert_can_play` (EXCLUDED → ON_BREAK), unchanged (B20c changes it);
6. the INSERT (`RETURNING registered_at`, which drops the later `repo.get`), ALREADY_JOINED as today;
7. a paid entry: `wallet.spend(ENTRY_FEE_DEBIT, …)`. Exclusive: `wallet_wait_ms=0` and `savepoint=False` (two
   round trips fewer while the drop is held; every refusal is raised before a write and the transaction rolls back
   on any error, as the bid's); share: as today (50 ms, savepoint);
8. the outbox `registered` (the drop's `last_seq` and the ACTIVE count), the stored 201. COMMIT.
A busy miss in exclusive mode (the wallet or the user's row) → pause, `may_retry`, next try; after the third, or
when `may_retry` refuses, 503 + `Retry-After: 1`, nothing stored. In share mode a miss is that 503 at once (B09c).

About a dozen round trips hold the drop on a live paid join (a bid holds it for 10): the lock, the clock, the
limits read, the INSERT, the wallet's statements (as a bid's: lock, counters, ledger row and balance), the entry
link, the count, the outbox, the stored key. The perf case measures what that costs bids (§4).

### 1.4 `joinOpen`, `maxBids`, NO_BIDS_LEFT, `registered`
- `core.schedule.join_open(status, opens_at, deadline_at, now)` (pure, epoch ms): SCHEDULED and `now ≥ opens_at`;
  LIVE and `deadline_at` set and `now < deadline_at`; else False. `join_exclusive(status, start_at, now)`: LIVE, or
  SCHEDULED and `now ≥ start_at`. Unit and property tests, **no golden CSV** (the server serves `joinOpen`; rule 8
  isn't touched). `registration_open` goes (its only caller was the join).
- `DropSummary.joinOpen` (list, by code, detail): `join_open` with the DB clock read once per request
  (`db_now_ms` in the read's snapshot; the drops routes aren't a perf path).
- `maxBids` = the ladder's length: `MyDropState` (`my_state`), WS `snapshot` (`live/snapshot.py`) and both `you`
  builders (`bids/you.py`). Required in the contract once served (as B19a did with `code`).
- NO_BIDS_LEFT at the ladder's length is already `core.fees.next_fee`'s None at `len(ladder)`: an integration test
  with a 3-fee ladder proves it on the wire; the bid op's `x-pending` loses that half.
- WS `registered` after a late join: the join already enqueues it and the gateway relays it in any status; a test
  of the outbox row while LIVE (its `seq` is the drop's `last_seq` under the lock) and the gateway path; the mark
  goes.

### 1.5 Files
- `app/core/schedule.py` (+ `app/core/README.md`): `join_open`, `join_exclusive`; `registration_open` removed.
- `app/modules/drops/repo.py`, `service.py`: `_PEEK` (+ `deadline_at`, `entry_fee_santim`), `JoinWindow`,
  `_LOCK_SHARE` (+ `deadline_at`, `started_at`) and a `FOR UPDATE` twin, `DropForJoin` (+ both),
  `lock_for_registration(…, exclusive=False)` (B16e's rename keeps the share lock). `schemas.py`, `router.py`:
  `joinOpen`. README.
- `app/modules/registrations/service.py`, `repo.py`, `router.py`, `schemas.py`, README: the join as in §1.3,
  `maxBids`.
- `app/modules/bids/you.py`, `app/modules/live/snapshot.py` (and `messages.py`'s key sets if they list keys).
- Contract: `contracts/openapi.yaml`, `ws-events.schema.json`, `CHANGELOG.md`, `app/entrypoints/api.py`'s version.
- Docs: ADR-012's amendment, ADR-019's "As built", TDD §5.5, §0 row 7 (the join half), PRD §1.1 Joining, §4.1 rule
  1, §4.4 (the join half; ADR-019 says B20 rewrites them), CLAUDE.md rule 3 (at D1), `docs/tasks/B20/spec.md`'s
  status line (split).
- **No migration** (0017 is B20b's). Nothing in the database refuses `registered_at ≥ start_at` (0003's guard
  doesn't check it), so a late registration needs no schema change.

## 2. Acceptance criteria → tests

| # | Criterion | Tests |
|---|---|---|
| 1 | A LIVE drop takes joins before its deadline: 201, the entry charged once, `registered_at` = the decision time, a `registered` outbox row with the drop's `last_seq` and the count | `tests/integration/test_join_live.py::test_live_join_before_deadline_charges_once`, `::test_live_join_writes_registered_with_the_drops_seq` |
| 2 | A SCHEDULED drop past `start_at` (not started yet) takes joins | `test_join_live.py::test_join_past_start_at_before_the_engine_starts_it`; `tests/integration/test_join_api.py::test_join_after_start_at_join_closed` rewritten |
| 3 | JOIN_CLOSED with nothing written: LIVE past its deadline (the closer not run yet), PAUSED, AWARDED / NO_WINNER / CANCELLED, before `registrationOpensAt`; refused by the peek without taking the drop lock | `test_join_live.py::test_join_closed_cases_write_nothing` (parametrised), `tests/concurrency/test_join_concurrency.py::test_closed_joins_never_queue_on_the_drop_lock` (the drop held `FOR UPDATE` on a side connection: past-deadline and PAUSED joins answer at once) |
| 4 | **Join vs closer at the deadline:** every join either commits before the close or is JOIN_CLOSED with nothing charged; a join waiting behind the close's lock is JOIN_CLOSED; invariants clean | `tests/concurrency/test_join_live_races.py::test_joins_racing_the_close_register_before_it_or_are_refused`, `::test_join_waiting_behind_the_close_is_join_closed` (lost to the close; met 0:00 before it) |
| 5 | **Join vs bid:** a live join holds the drop exclusively (a side `FOR SHARE NOWAIT` fails while it holds it; a pre-start join's doesn't), a bid queued behind a share lock goes before a later live join, and a join burst with bids leaves every request decided and the invariants clean | `test_join_live_races.py::test_live_join_holds_the_drop_exclusively`, `::test_pre_start_join_shares_the_drop`, `::test_a_bid_queued_before_a_live_join_goes_first`, `::test_join_burst_with_bids_every_request_decided`; the start race `test_join_concurrency.py::test_joins_racing_the_start_land_before_it_or_live` |
| 6 | A live join never waits while it holds the drop: a busy wallet or a renaming user's row → the whole try rolled back (the drop free before each pause), two retries, then 503 + `Retry-After`, nothing charged or stored; freed in between → 201 once; `may_retry` refused → 503 at once; a straggler (share lock, drop LIVE) follows the live rules | `test_join_live_races.py::test_live_join_busy_retries_then_503_nothing_written` (wallet, user row), `::test_live_join_wallet_freed_between_tries_joins_once`, `::test_live_join_retry_limited_is_503_at_once`, `::test_a_straggler_on_a_live_drop_never_waits_for_a_rename`, `::test_pre_start_join_still_waits_for_a_renaming_user`; refusals on the exclusive path: `test_join_live.py::test_exclusive_join_refusals_write_nothing` |
| 7 | The check order: FLAG_OFF before JOIN_CLOSED (a paid drop with paid bidding off answers FLAG_OFF also when closed) | `test_join_live.py::test_flag_off_comes_before_join_closed`, `::test_already_joined_answers_before_join_closed` |
| 8 | A late joiner bids from bid 1 at the ladder's first fee; NO_BIDS_LEFT at the ladder's length | `test_join_live.py::test_late_joiner_bids_from_the_first_fee`, `::test_no_bids_left_at_a_short_ladders_length` |
| 9 | `joinOpen` on summaries and detail; `core.schedule.join_open` / `join_exclusive` | `tests/unit/core/test_schedule.py::test_join_open`, `::test_join_exclusive`, `tests/property/test_schedule_props.py` (the B20a window properties), `test_join_live.py::test_join_open_on_list_and_detail` |
| 10 | `maxBids` in `MyDropState`, WS `snapshot`, both `you` builders | `test_join_live.py::test_my_state_max_bids`, `::test_late_joiner_bids_from_the_first_fee` (the bidder's `you`), `tests/unit/live/test_messages.py` (fields = the schema's), `tests/integration/test_drops_api.py::test_my_drop_state` |
| 11 | The contract (0.13.12 or 0.13.13): marks removed or moved to B20b / B20c, CHANGELOG, drift | `make check` (contract drift, marks), `tests/contract/*` (not B24's `test_b05_responses_match_contract.py`) |
| 12 | The join-burst perf case: bid p99 in a 10 s phase with a join burst, against the same rate without it | `tests/concurrency/test_bid_perf.py::test_bid_p99_under_a_join_burst` (`perf`; run by `make perf`) |

Existing tests whose rule changes (joins no longer close at `start_at`): `test_join_api.py::
test_join_after_start_at_join_closed`, `test_join_concurrency.py::test_join_waits_for_start_lock_then_join_closed`,
`::test_start_lock_rolled_back_clock_still_decides`, `::test_joins_racing_start_never_register_after_it`,
`::test_late_joins_never_queue_on_the_drop_lock`: rewritten to the new rule (the start race: every join lands before
the start or as a live join, none lost; the never-queue test moves to a LIVE drop past its deadline). Every new
clock-reading test is marked `perf` or listed in `tests/meta/timed_in_verify.py` (B13a).

## 3. Contract (patch, 0.13.12 if B20a merges before B24, else 0.13.13)
- Marks removed: `DropSummary.joinOpen` (required), `MyDropState.maxBids`, WS `snapshot.maxBids`, `you.maxBids`
  (required), `DropDetail.registrationClosesAt`'s pending, WS `registered`'s pending; the join's `x-pending` and the
  bid's lose their B20a halves.
- **Moved** (`python -m tools.contract_marks`): the join's `requestBody`, `ENTRY_FEE_ACK_REQUIRED`,
  `Me.entryFeeAcknowledged` → **B20b**; `PUT /me/limits` / `POST /me/break` 409, the join's and the bid's "no limit
  checks while safer play is off" → **B20c**.
- Wording: the join's 503 (a live join never waits for the wallet: two retries, then 503; before the start the 50 ms
  wait stays); the 409 order reads `EXCLUDED | ON_BREAK` (D6).
- Not breaking: `JOIN_CLOSED`'s narrowing and the order were announced in 0.13.0 (approved breaking list); new
  required fields are always sent. **Answers request 019.**

## 4. Gates, reviews, timing
- **Tests now (the owner, 27 Nov 2026: no long make runs):** `make check`, the new and changed test files (slow ones
  one session at a time with B24: "starting X now" / "X ended").
- **Owed at the owner's word (§6.1 ask 2):** `make perf AB=cf43158` (B26a's), then `make perf AB=main` on the perf
  tests B20a reaches (`test_bid_perf.py` with the new case, `test_join_wallet_wait.py`, `test_bid_wallet_wait.py`,
  `test_engine_close_latency.py`), then one `make gate` on the final commit.
- **Reviews:** concurrency-clock (the lock modes, the NOWAITs and retries, the close race, the clock), ledger-money
  (a live entry fee, nothing charged on any refusal or retry, savepoint off), contract-keeper (marks, the split ids,
  CHANGELOG). Before or after a gate, never alongside.

## 5. Risks and doc conflicts
**Risks:** a large join burst while LIVE queues ahead of bids that arrive after it (each join ~ a bid's hold): the
perf case sizes it; a 2 s queue answers the bid 503 (as any bid queue would). The join's `registered` count is read
under the drop lock (one `count(*)` per join); the gateway recounts anyway.

**Doc conflicts (listed, not resolved silently):**
1. **The lock:** the B20 spec's Scope, the joint plan's §5 B20 row and CLAUDE.md rule 3 say "drop FOR SHARE"; the
   B26a concurrency-clock MAJOR shows it starves bids. → D1 (the owner).
2. **FLAG_OFF vs JOIN_CLOSED:** the contract and ADR-019 put FLAG_OFF first; the code (TDD §5.5) checks the window
   first. → the contract's order (it is the published one, 0.13.0); TDD §5.5 rewritten.
3. **EXCLUDED vs ON_BREAK:** the contract's join 409 lists ON_BREAK before EXCLUDED; the code, the bid path and
   `test_join_excluded_checked_before_break` check EXCLUDED first; ADR-019 says "ON_BREAK / EXCLUDED". → D6.
4. **The wallet wait:** the spec says NOWAIT with retries; the contract's join 503 says a 50 ms wait (B09c). → both:
   NOWAIT and retries from the start time, 50 ms before it (D2); the contract says so.
5. **Joining closes at the start:** TDD §0 row 7, §5.5 and §6, PRD §1.1, §4.1 rule 1 and §4.4: ADR-019 replaces
   them until B20 and B21 rewrite them. → B20a rewrites the join's half (TDD §6 and the spectator lines are B21's).
6. **POSTPONED:** request 019 item 2 counts POSTPONED as JOIN_CLOSED; ADR-019 and the contract keep a postponed drop
   open (it stays SCHEDULED from B25). → B20a leaves the old POSTPONED status closed, as today; B25 changes postpone.

## 6. Decisions
### 6.1 For the owner (asked at this gate)
- **D1, the live-join lock** (§1.2): **recommended (a)** with the start time as the switch: joins `FOR UPDATE` from
  `start_at` (LIVE, and SCHEDULED past it), `FOR SHARE` before it (pre-start joins unchanged); CLAUDE.md rule 3 and
  ADR-019 reworded. Alternatives: (a) for every join, also before the start; (b) bids `FOR NO KEY UPDATE`, joins
  `FOR KEY SHARE`.
- **The long runs:** `make perf AB=cf43158` (B26a's, owed) then `make perf AB=main` (~15–20 min each, AC power,
  alone), then one `make gate`. **Recommended: owe them** (BACKLOG §3, as the owner said on 27 Nov 2026), and run
  them together with B26a's before the demo.

### 6.2 Taken under the standing approval (recommended answers)
- **D2:** pre-start (`FOR SHARE`) joins keep B09c's true 50 ms wallet wait and no retries; exclusive joins NOWAIT +
  two retries (20, 50 ms) + `may_retry` on the join limit (the bid path's B09c/B09l rules).
- **D3:** the project-lead's further split (a B20d with `joinOpen`, `maxBids` and the NO_BIDS_LEFT test) is
  declined. They are small, `joinOpen` shares `join_open` with the peek, and another contract patch and review round
  costs more than it saves. B20a stays as /pm scoped it.
- **D4:** the join's time is `core.clock.bid_now` (the spec's "B15 clock"), read in one statement after the lock.
- **D5:** the user's row `FOR KEY SHARE NOWAIT` in that statement (exclusive mode), a miss retried like the wallet's.
- **D6:** EXCLUDED → ON_BREAK stays (the code, the bid path); the contract's 409 list is corrected to that order (a
  wording fix of a 0.13.0 description, no behaviour change).
- **D7:** `joinOpen` uses the DB clock read once per list / detail request.
- **D8:** no golden CSV for the join window: unit and property tests on `app/core` only.
- **The split:** B20b = the entry-fee tick + migration 0017 on `users`; B20c = safer play off + the production
  guard (specs written).

## 7. Backlog rows taken (from the lead's brief)
- §4 B20: 019 (join while live; items 1–5); the live-join lock MAJOR with `_PEEK` and the perf case; WS
  `snapshot.maxBids`, `you.maxBids` and `registered` while LIVE; the registrations README note (B16e NIT 7: a late
  join is still an INSERT, and now never waits on the user's row while it holds the drop exclusively).
- B20's share of "specs' Gates still say make verify" (§4 No task yet): B20a's spec says `make gate`.
- To B20b: §4 B23d's 0017 row (whichever merges first). To B20c: the production-guard row.
