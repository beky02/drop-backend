# B31a report — a drop change ends the API's shared copies of the drop reads

Branch `task/B31a`, cut from main `e4ef63d` (contract 0.13.37, migration head 0024), in worktree
`task-b31a-0cbb0d`. /pm started it (`/task B31a auto`, chain mode), from drop-frontend's request 025 and BACKLOG §4's
eviction row; the owner said start it (4 Dec 2026). Summary:
- **Contract 0.13.38** (patch, descriptions only). Answers request 025 (→ `accepted` at the plan, `in-contract` on
  the merge; drop-frontend moves its own front matter, /pm tells their PM).
- **No migration** (head 0024; 0025 stays B12e's), no golden file, `ErrorCode`, flag, WS event, dependency or money
  path.
- Not pushed, not merged. The shared dev database was not touched (Testcontainers only).

## 1. What changed

- **What a player sees.** An admin's postpone, cancel, publish, pause or resume, or the engine's start or close, now
  reaches the anonymous drop reads (Detail, the lists, a code link) within about a second, instead of up to 5 s
  behind. A Detail opened right after a postpone shows the new start and "moved from". Counts and a LIVE drop's
  countdown still follow the 5 s window and the socket, as drop-frontend chose.
- **`app/shared/shared_reads.py`:**
  - `SharedRead.drop_state`: the lists, by-code and the detail (not a result, not `/winners`).
  - `DropChanges`: a `FeedHandler` by its shape. Each message on the `drops` channel, and each confirmed
    (re)subscription, moves `seen` on; `hearing` says whether a subscription stands.
  - The cache stamps every drop-state read with `seen` when it starts, on its flight and on its entry. A stale stamp
    is never replayed (`_fresh`, `_usable`: a waiter never replays it), never joined (`_join`: a request after the
    change leads a new read), never stored (`_fetch`: its waiters read for themselves; the leader's own client still
    gets its answer), and a held stale entry is replaced whatever its age (`_store`). Lazy: no scan.
- **`app/entrypoints/api.py`:** `AppResources.drop_feed` (a `RedisFeed` from `build_drop_feed`: only with the cache
  on and off the admin surface); the lifespan asks it for `drops` before its start (`want_drops`), starts it with
  `app.state.drop_changes` (the object the cache reads), never waits for it, stops it at shutdown.
- **`app/modules/live/interface.py`:** re-exports `FeedDownError` (the pre-start ask raises it by design).
- **`app/modules/lifecycle/service.py`:** `_drop_changed` writes `drop.started`, `drop.paused`, `drop.resumed`
  and `drop.rescheduled` on the `drops` topic (`{type, dropId}`), in the change's transaction after its drop row's
  write. Publish, cancel and close already had theirs. The postpone's row is never `drop.postponed` (the worker's
  old refund notice).
- **Contract 0.13.38:** the shared-reads paragraph (the seven changes, the three reads, "within about a second",
  up to N while the server can't hear changes, a cache outside the server, what stays N); `GET /drops`, by-code and
  the detail's descriptions; CHANGELOG.
- **Docs:** `app/shared/outbox.py`'s topic list, the outbox, lifecycle and notifications READMEs, TDD §5.4.
- **Tests:** see §2.

## 2. Criteria ↔ evidence

| AC | Evidence |
|---|---|
| 1. each of the seven changes, made by the process that makes it, ends the copies of the detail, by-code and lists; the next read shows the new state | `tests/integration/test_b31a_drop_changes.py` (slow, 6 tests): the API with its own `RedisFeed`, the engine's leader loops (`running_engine`: relay, starter, closer) and real Redis; the cache's clock never moves, so only an eviction can give a fresh answer (`_fresh`: no `Age`). `test_a_publish_and_a_postpone_end_the_copies` (a DRAFT's list → listed at once; `startAt`, `postponedFromStartAt`), `test_a_cancel_ends_the_copies` (status CANCELLED, `joinOpen` false, upcoming → results), `test_a_pause_and_a_resume_end_the_copies_and_a_bid_does_not` (PAUSED / LIVE, `joinOpen`), `test_the_engine_start_ends_the_copies` (SCHEDULED → LIVE, upcoming → live), `test_the_engine_close_ends_the_copies` (LIVE → NO_WINNER, live → results). Each checks the drop's `drops` rows. `Heard.settle` waits until every outbox row is published and every `drops` row published since the first subscription was heard, so no step reads by luck. Green on `e2249b8` (6 in 26–40 s, three runs). |
| 2. a read in flight across the change never stores or replays the old answer | `tests/unit/test_shared_reads.py`: `test_a_read_in_flight_across_a_drop_change_is_never_kept_or_replayed`, `test_a_request_after_a_drop_change_never_joins_an_older_read`, `test_a_waiter_never_replays_an_entry_from_before_a_change` (the change heard after the leader kept its answer and released its waiters, before they run), `test_a_change_never_touches_a_read_that_isnt_a_drop_read` (control). With the stamp check disabled, the first and third fail and the second hangs (a request joins the older read): checked by hand. The plan's `test_a_stale_entry_is_replaced_whatever_its_age` became part of `test_a_drop_change_ends_every_drop_copy` (the clock never moves, so a copy made after the change is kept only through `_store`'s new rule). |
| 3. a bid never evicts | `test_a_pause_and_a_resume_end_the_copies_and_a_bid_does_not`: after a bid and a settle (every published `drops` row heard; the bid's own rows published), each read is still the copy, body unchanged; the drop's `drops` rows are only `drop.paused`, `drop.resumed`. Unit: `test_drop_changes_count_only_the_drops_channel`. |
| 4. Redis down / subscription lost: the bound holds; a re-subscription ends every copy | `test_a_lost_subscription_keeps_the_bound_and_a_new_one_ends_every_copy` (slow: the API's feed through `TcpProxy`; cut → a cancel it can't hear → the copy until N → fresh at N; a second cancel unheard; restore → a new confirmed subscription → the detail and the list are fresh within their N). Unit: `test_down_keeps_the_bound_and_up_ends_every_drop_copy`; wiring `tests/unit/test_api_drop_feed.py` (5 tests: `drops` asked before the start, started with the app's `DropChanges`, stopped at shutdown; none with the cache off; `build_drop_feed` per surface; the pre-start ask; the relay poll's cap). |
| 5. B31's tests green; drift passes; the sentence matches what is built | `test_b31_shared_reads.py`, `test_drops_api.py` (incl. `test_cache_headers`) and the B31 unit tests green, unchanged; `make openapi`: contract drift OK; `tests/contract/test_b31_contract.py`: `test_a_drop_change_ends_the_drop_copies` (the seven changes; the reads it names = `SHARED_READS` with `drop_state`; about a second; the fallback; what no change ends), `test_each_drop_read_says_a_change_ends_its_copy` (the plan's `test_each_drop_read_points_to_the_rule`), `test_a_result_and_the_winners_keep_their_n`. |
| the new `drops` events | the slow tests above; `tests/integration/test_notifications.py::test_the_cache_events_queue_nothing` (the plan's `test_the_new_drops_events_queue_nothing`): nothing queued with registrants and fans, the cursor passes them. |
| the table | `test_the_drop_state_reads`. |

## 3. Runs

- **`make check`** on `e2249b8` (before the reviews): green — 5,007 passed, 1 skipped; ruff, mypy, import-linter (6 contracts kept).
- **`make openapi`** (contract drift): OK.
- **Slow files by file** on `e2249b8`, on AC power at load 15–16: `test_b31a_drop_changes.py`, `test_b31_shared_reads.py`,
  `test_drops_api.py`, `test_engine_lifecycle.py`, `test_admin_lifecycle_api.py`, `test_admin_postpone_api.py`,
  `test_admin_drops_api.py`, `test_notifications.py`, `test_api_startup.py`, `test_gateway_feed.py`: **259 passed** in
  250 s.
- **After the review fixes** (`a7c510b`, see §4): `make check` green — **5,014 passed**, 1 skipped; `make openapi`:
  drift OK; the slow files again plus the suites the moved close/cancel rows reach (`test_outbox_relay.py`,
  `tests/concurrency/test_cancel_concurrency.py`, `test_bid_vs_closer.py`, `test_engine_failover.py`,
  `tests/contract/test_b07_responses_match_contract.py`): **279 passed** in 268 s (AC power, load 18).
- **`tools/timing_scan.py`:** nothing unlisted (the start and close tests first raced a 5 s start and a 4 s deadline
  against their first reads; they now make their copies before the engine runs, so there is no race to list).
- **Not run (owed, BACKLOG §3, the owner's standing word of 27 Nov 2026):**
  - `make gate`: `DRY=1` on `a7c510b` picks **156 of 190 slow files, 2,519 of 3,076 tests** (`tests/_api.py`'s
    `start_api` gained a parameter, so every suite that starts the API is reached).
  - `make perf AB=main`: perf paths `app/entrypoints/api.py` (the HTTP stack), `app/modules/lifecycle/service.py`
    (the engine: one insert more in start, pause, resume and postpone under the drop lock) and
    `app/modules/live/interface.py` (a re-export); `DRY=1` picks **19 perf tests**: `test_b09d_flood` ×2,
    `test_bid_perf` ×3, `test_bid_wallet_wait` ×4, `test_engine_close_latency` ×2,
    `test_gateway_fanout_load::test_5000_sockets_50_bids_per_s_p95_under_1s`, `test_join_wallet_wait` ×3,
    `test_b09b_reconcile` ×2, `test_wallet_wait` ×2. One quiet-slot run can cover B31's owed perf too.

## 4. Reviews

Both read-only (no runs, by request), on `e2249b8`/`fe35ab6`. **No BLOCKER and no MAJOR.** Fixes on `fe35ab6` (contract)
and `a7c510b` (concurrency); not re-read by a reviewer.

**contract-keeper** (5 MINOR, 9 NIT). The contract says what is built and no more: the seven changes, the three reads
= `drop_state`, the fallback, the admin process's missing feed, `/result` and `/winners` unnamed; the shape is
unchanged with every description removed.
- Fixed: MINOR 1 (the earlier list dropped "`startAt` after a postpone"; "for up to N seconds"), MINOR 2 (a prize's
  end and a winner's handle named among what stays N, in the rule and the detail), MINOR 3 ("about a second after",
  not "except after", which read backwards), MINOR 4 and 5 (CHANGELOG's frontend line: "usually about a second, up to
  5 s" and their 10-minute cache; staging needs both the API and the worker process redeployed, F64 keeps 6 s until
  then), NIT 1 (the parenthesis), NIT 2 ("down or behind": a leader handover, a backlog), NIT 3 (`RELAY_IDLE_MS`
  capped at 500, tested), NIT 4 (no deployment fact in the contract), NIT 5 (the quote), NIT 6 (pins: what stays N;
  `/result` and `/winners` claim nothing), NIT 7 (real test names in §2), NIT 8 (with concurrency NIT 3: the `drops`
  row now goes first).
- Left for /pm: NIT 9 (request 025's front matter is drop-frontend's to move: `accepted` now, `in-contract` on the
  merge).

**concurrency-clock** (4 MINOR, 9 NIT). What holds: every stamp is taken in the same synchronous step as the lookup
that drops a stale entry, and only a read still current when it finishes stores or lands an entry (no await between
the check and `_store`/`_land`); a waiter re-checks what it is handed; a stale flight is never joined; a read stamped
after the counter moved sees the change (READ COMMITTED relay, the outbox row commits with the drop row, the route's
snapshot taken after the stamp, no replica); `want_drops` before `start` and `on_up` only after confirmation; the
extra insert keeps the lock order; bids and joins never write `drops`; rule 2 untouched; no slow assertion can pass
by luck (frozen clock, "no `Age`").
- Fixed: MINOR 1 (`_store`'s stale rule is defensive and unreachable through `__call__`: documented, tested
  directly; the report's AC2 row corrected), MINOR 2 (the pre-start ask now asserts `drops` is recorded), MINOR 3
  (tests for a takeover from before a change and a waiter's own stale read), MINOR 4 (the never-joins test can't hang:
  100 loop turns, then `done()`), NIT 1 (a stale read releases its waiters before its own client's send), NIT 2 (the
  waiters of a stale read re-gather: one read more, not one each; tested), NIT 3 (the `drops` row first in all six
  changes), NIT 6 (`hearing` documented as diagnostic).
- Left (§6): NIT 4 (one more round trip under the drop lock at the start: the owed perf run decides), NIT 5
  (`RedisFeed.stop` swallows an outer cancel: the gateway's code), NIT 7 (`want_drops` leans on `RedisFeed` recording
  a channel while down: pinned by a test, a `channels=` argument later), NIT 8 (the chaos test's "both gateways'
  subscriptions" count now includes the API's), NIT 9 (Redis ACLs: the API needs SUBSCRIBE on `drops`).

## 5. Deviations from the plan

- **The order of the rows** (plan §1 said "right after the transaction's existing `drop.<id>` row"): the `drops` row
  now goes **before** it, in all six lifecycle changes (close and cancel moved too), so the eviction is published
  before the socket event (both reviews).
- **The waiters of a read from before a change** re-gather instead of each reading for itself (plan D3 said "read
  for themselves"): concurrency NIT 2.
- **`RELAY_IDLE_MS`** is capped at 500 (was 5000; nobody sets it): the contract's "about a second" leans on it
  (contract NIT 3). `app/shared/config.py` is touched for that alone.
- **Contract text** grew past plan §4: what stays N names a prize's end and a winner's handle; "about a second after"
  replaces "except after"; "down or behind" replaces "an outage"; no deployment fact.
- **Test names** differ from plan §3 in places: §2 gives the real ones. The plan's
  `test_a_stale_entry_is_replaced_whatever_its_age` is `test_store_replaces_a_stale_entry_whatever_its_age` (direct).
- **The engine tests** make their copies before the engine runs (no timing race to list in
  `tests/meta/timed_in_verify.py`); the close test moves the deadline to now by SQL (setup), the close is the engine's.

## 6. Follow-ups

1. **Owed (BACKLOG §3):** `make gate` and `make perf AB=main` (perf paths: §3). The perf run decides concurrency NIT 4
   (fold the start's two outbox rows into one insert only if the start's drift moves).
2. **drop-frontend (through /pm):** 0.13.38 answers request 025 (→ `accepted` now, `in-contract` on the merge); tell
   them "usually about a second, up to 5 s", their 10-minute cache of a SCHEDULED drop is their call, keep applying
   socket events' own fields, and the staging smoke keeps 6 s until both `drop-staging-api` and
   `drop-staging-worker` run B31a. A prize's end and a winner's handle on the drop reads are theirs to ask.
3. **Staging check after the redeploy** (BACKLOG row): with both processes on B31a, postpone a drop and read its
   Detail anonymously within a second: new start, `postponedFromStartAt` set. Also B31's own staging check is still
   open.
4. **Optional, BACKLOG §4:**
   - a prize's end (AWARDED → FULFILLED / FORFEITED) ends the drop copies: a `drops` row in the claims transaction
     (ledger-money review) — only if drop-frontend asks (plan D6);
   - `RedisFeed(channels=…)` or `want()`, so the API stops leaning on a down feed recording a channel (concurrency
     NIT 7);
   - `RedisFeed.stop` should not swallow an outer cancel (`self._task.cancel(); await asyncio.wait({self._task})`,
     concurrency NIT 5);
   - the chaos test counts the gateways' subscriptions by client name (concurrency NIT 8);
   - B12b's Redis ACLs: the API's user needs SUBSCRIBE on `drops`; on NOPERM the feed retries (a warning a second)
     and copies quietly fall back to N (concurrency NIT 9).

## 7. Board changes for the merge

(filled in below)
