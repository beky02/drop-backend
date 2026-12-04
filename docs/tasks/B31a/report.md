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
| 2. a read in flight across the change never stores or replays the old answer | `tests/unit/test_shared_reads.py`: `test_a_read_in_flight_across_a_drop_change_is_never_kept_or_replayed`, `test_a_request_after_a_drop_change_never_joins_an_older_read`, `test_a_waiter_never_replays_an_entry_from_before_a_change` (the change heard after the leader kept its answer and released its waiters, before they run), `test_a_change_never_touches_a_read_that_isnt_a_drop_read` (control). With the stamp check disabled (on `1d2ecf2`), the first and third fail and the second hung (a request joins the older read; since `a7c510b` it fails after 100 loop turns instead). After the concurrency review: `test_the_waiters_of_a_read_from_before_a_change_regather`, `test_a_takeover_from_before_a_change_holds_no_one`, `test_a_waiters_own_read_from_before_a_change_is_not_kept`, and the plan's `test_a_stale_entry_is_replaced_whatever_its_age` as `test_store_replaces_a_stale_entry_whatever_its_age` (direct: `_store`'s stale rule is defensive, unreachable through `__call__`, concurrency MINOR 1). |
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
    `app/shared/shared_reads.py` isn't in that list (nor in CLAUDE.md's perf paths): the gate's path rules count it
    through `app/entrypoints/api.py`, the HTTP stack it sits in, which is a perf path either way.

## 4. Reviews

Both read-only (no runs, by request): contract-keeper on `e2249b8`, concurrency-clock on `fe35ab6` (the branch moved
while it read). **No BLOCKER and no MAJOR.** Fixes on `fe35ab6` (contract)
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

## 7. Board changes for the merge (for /pm's board commit)

The project-lead's close (`close B31a`), as text for /pm's board commit; it edited no file. Its three corrections to
this report are applied (§2's AC2 row, §4's reviewer commits, §3's note on `shared_reads.py`); E8's commits are
confirmed (contract-keeper `e2249b8`, concurrency-clock `fe35ab6`). Write B31a's merge sha for `<merge>`. BACKLOG line
numbers are for main `e4ef63d` (2,501 lines), bottom-up; the branch touches neither BACKLOG, README nor B31a's spec.

```
BACKLOG: +10 rows (§1 B31a; §2 drop-frontend's 0.13.38 sync and request 025; §3 B31a make gate, B31a make perf
  AB=main, B31a's staging check; §4 No task yet ×4 [a prize's end ends the copies, RedisFeed channels=/want(),
  RedisFeed.stop's swallowed cancel, the chaos test's subscription count]; §4 B12b ×1 [the API's Redis user needs
  SUBSCRIBE on drops]), 1 amended in place (§3 B31's perf row: one quiet-slot run closes both), 1 ticked (§4 No
  task yet's eviction row), 0 removed, §1 row: yes, §3: make gate (DIFF=<merge>^1..<merge>, or the quiet slot's
  c6e974d..<merge>), make perf AB=main (19 perf tests; the quiet slot's AB=788b43c on main after <merge> covers it
  and B31's), the staging postpone check after both drop-staging-api and drop-staging-worker run B31a
NEW TASKS: none (no BLOCKER or MAJOR open; every follow-up is optional or folds into B12b, the next task on
  app/modules/live/feed.py, the claims flow or tests/chaos)
```

### 7.1 B31a's spec: Status and Done lines

`docs/tasks/B31a/spec.md` keeps its Status paragraph (lines 3–5). Insert after line 5 ("answering "Shall I start the
admin-edit fix next?")."), before `**Depends on:** B31 …`:
```
Done: merged into main `<merge>` (4 Dec 2026). An admin's or the engine's change to a drop (publish, postpone,
cancel, pause, resume, start, close) ends every public API process's shared copies of `GET /drops/{dropId}`,
`GET /drops/by-code/{code}` and every `GET /drops` page within about a second. Each such process subscribes to the
relay's `drops` channel (`RedisFeed`); each message and each confirmed (re)subscription makes older copies and
reads in flight stale (never replayed, joined or stored). Start, pause, resume and postpone (`drop.rescheduled`)
gained their `drops` rows, written before the socket event in all six lifecycle changes. While the channel is down
or behind, the 5 s bound holds; bids never evict. Contract 0.13.38 (patch, descriptions only; request 025 →
`in-contract`); no migration, golden, `ErrorCode`, flag, WS event or money path. `make gate` and
`make perf AB=main` owed (BACKLOG §3).
```
The board counts B31a done once it is merged. No Parked line.

### 7.2 BACKLOG edits, bottom-up, main `e4ef63d`

**E1. After line 2489** (the end of §4 No task yet's eviction row, before the `test_join_live_races.py` row), insert:
```
- [ ] Optional: a prize's end (AWARDED → FULFILLED / FORFEITED, `drops/repo.py` `_MARK_CLAIM_ENDED`, the claim
  flow) ends the drop copies too: a `drops` row (`{type, dropId}`) in the claims transaction, so the detail and the
  results list follow within about a second (today up to 5 s; `/result` 30). The claims transaction puts
  ledger-money on the panel; a contract patch takes "a prize's end" out of what stays N — B31a plan D6, report §6
  item 4 — only if drop-frontend asks (CHANGELOG 0.13.38: "yours to ask"), with the task that takes their request
- [ ] Optional: `RedisFeed(channels=…)` or a `want()` method (`app/modules/live/feed.py`), so the API's
  `want_drops` stops leaning on a feed that records a channel asked for while it is down (pinned today by
  `tests/unit/test_api_drop_feed.py`'s pre-start ask) — B31a concurrency-clock NIT 7, report §6 item 4 — the next
  task that changes `feed.py`
- [ ] Optional: `RedisFeed.stop` swallows an outer cancel (it awaits the task it cancelled); use
  `self._task.cancel(); await asyncio.wait({self._task})`. The gateway's code, now in the API's shutdown too —
  B31a concurrency-clock NIT 5, report §6 item 4 — with the row above (same file)
- [ ] Optional: the chaos test's "both gateways' subscriptions" (`tests/chaos/test_chaos.py`, `assert killed and
  killed[0] >= 2` after `CLIENT KILL TYPE pubsub`) now also counts the API's `drops` subscription (B31a), so one
  gateway's plus the API's can pass it. Count the gateways' by client name (`CLIENT SETNAME`, then `CLIENT LIST`)
  — B31a concurrency-clock NIT 8, report §6 item 4 — before §3's B12 `make chaos` run is read as proof, or the
  next task that touches `tests/chaos`
```

**E2. Lines 2479 and 2489** (the eviction row, ### No task yet): tick it. On line 2479 replace `- [ ] Evict` with
`- [x] Evict`. On line 2489 replace `— [B31a](B31a/spec.md) (spec 4 Dec 2026; started that day)` with:
```
— **B31a** (merged `<merge>`, 4 Dec 2026, contract 0.13.38; built on the `drops` channel, ending every
  drop-state copy of the process rather than indexing by drop id: plan D1, D2)
```
Remove it at the next close.

**E3. After line 2085** (the end of ### B12b's "/docs and /openapi.json off outside dev" row, before `### B12i`),
insert:
```
- [ ] Redis ACLs (criterion 3's documented ACL): the API's Redis user needs SUBSCRIBE on `drops` (B31a: each public
  API process subscribes to the relay's `drops` channel to end its shared drop copies). Without it the feed gets
  NOPERM and retries with a warning each second, and the copies fall back to N (5 s) with no other sign. Grant
  it, and add a test or a check that the API's user can subscribe — B31a concurrency-clock NIT 9, report §6 item 4
  — B12b, with its Redis ACLs
```

**E4. After line 1742** (the end of B16g's `make gate` row, before B28's first-deploy row), insert:
```
- [ ] **B31a** (merged `<merge>`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 on `a7c510b` (report
  §3): 156 of 190 slow files, 2,519 of 3,076 slow tests (`tests/_api.py`'s `start_api` gained `drop_feed=`, so
  every suite that starts the API is reached); perf on the perf paths (the row below); no migration. Ran instead:
  B31a's §1 row (15 slow files by file, 279 passed). Command: `make gate DIFF=<merge>^1..<merge>`, or extend the
  quiet slot to `make gate DIFF=c6e974d..<merge>` with the 7 fixture files' `EXTRA=` (B12c, B12d). AC power,
  `make dev` stopped, alone — B31a report §3, §6 item 1 — before the demo (assumed, as the other gate rows)
- [ ] **B31a** (merged `<merge>`): `make perf AB=main` **required, owed**. Perf paths: `app/entrypoints/api.py` (the
  drop feed in the lifespan; the stamps in `SharedReadCache`, `app/shared/shared_reads.py`, in front of every
  route), `app/modules/lifecycle/service.py` (the engine: one `drops` insert more in start, pause, resume and
  postpone, under the drop lock), `app/modules/live/interface.py` (a re-export). DRY=1 on `a7c510b`: 19 perf tests
  (`test_b09d_flood` ×2, `test_bid_perf` ×3, `test_bid_wallet_wait` ×4, `test_engine_close_latency` ×2,
  `test_gateway_fanout_load::test_5000_sockets_50_bids_per_s_p95_under_1s`, `test_join_wallet_wait` ×3,
  `test_b09b_reconcile` ×2, `test_wallet_wait` ×2). It decides concurrency-clock NIT 4: fold the start's two
  outbox rows into one insert only if the start's drift moves. **Reusing the A/B:** the quiet slot's `make perf
  AB=788b43c`, run on main after `<merge>`, reaches these tests and B31's (788b43c is before B31's 589980a; assumed:
  it runs every perf test, as B31's row says). A neutral result closes this row and B31's; otherwise
  `make perf AB=<merge>^1` isolates B31a. AC power, `make dev` stopped, alone, after the gate — B31a report §3,
  §6 item 1 — before the demo
```

**E5. Line 1687** (the end of B31's `make perf AB=main` row): replace
`  alone, after the gate — B31 report §3, §6 — before the demo` with:
```
  alone, after the gate. B31a's perf row (below) reaches the same 6 tests: one quiet-slot run on main after B31a's
  merge closes both — B31 report §3, §6 — before the demo
```

**E6. After line 1637** (the end of B12c's staging row, before B28's `make gate` row), insert:
```
- [ ] **B31a, at its staging deploy** (contract 0.13.38, no migration; in the one push with the pending B29 + B25a +
  B30 + B31 + B25d + B26c + B12c + B12d + B16g redeploy): both `drop-staging-api` (the subscription) and
  `drop-staging-worker` (the admin surface and the engine, which write the four new `drops` rows) must run it, in
  either order (assumed: nothing old reads the new types, and the notifications worker ignores them). After both,
  and after B31's curl check: read a SCHEDULED test drop's Detail anonymously (`GET /v1/drops/{id}`, no token) so a
  copy is held, postpone the drop from the admin surface, and read it again anonymously within a second. Expect
  the new `startAt`, `postponedFromStartAt` set and no `age` header. A stale answer means the API's subscription
  isn't up: look for the `live_feed_*` lines in the API's log. One more Redis connection per public API process
  (Render Key Value's connection limit not checked, plan §7). render-staging.md has no B31a note (assumed none
  needed). Then drop-frontend's F64 smoke can drop its 6 s wait (§2) — B31a report §6 item 3 — closes at the
  owner's check
```

**E7. After line 1072** (the end of §2's "drop-frontend syncs contract 0.13.37" row), insert:
```
- [ ] drop-frontend syncs contract 0.13.38 (B31a, merged `<merge>`, after B16g's 0.13.37; a patch, descriptions
  only) and moves its request 025 (`requested_by: F64`, still `proposed` in their tree on 4 Dec 2026) to
  `accepted` (B31a's plan, auto-approved 4 Dec) and then `in-contract` (the merge). The front matter is theirs to
  move (contract-keeper NIT 9). **Mini-app:** nothing to build; keep applying a socket event's own fields. An
  admin's or the engine's change (publish, postpone, cancel, pause, resume, start, close) ends the server's shared
  copies of the detail, by-code and every list page within about a second. The end is sent just before the drop's
  socket event, so a re-read on the event is fresh in the common case. The bound is "usually about a second, up to
  5 s": while the server can't hear changes, a Detail can still get a copy up to 5 s old and keep it for the app's
  10 minutes (whether a SCHEDULED drop's answer lives that long is their call). Still up to N: counts, a LIVE
  drop's `deadlineAt`, a `joinOpen` that turns with time, a prize's end and a winner's handle (the last two are
  theirs to ask: §4 No task yet). **Types and marks:** doc comments only on the three drop reads (CHANGELOG
  0.13.38: descriptions only). **Staging:** F64's smoke keeps reading past the shared age (6 s) until both
  `drop-staging-api` and `drop-staging-worker` run B31a (§3's staging row). /pm tells their PM at the merge —
  B31a report §6 item 2, CHANGELOG 0.13.38 — before F64's smoke drops its 6 s wait
```

**E8. After line 624** (the end of B16g's §1 row, right before `## 2.`), insert:
```
- [ ] **B31a** — reviews, read-only (no runs, by request): contract-keeper on `e2249b8` 0 BLOCKER, 0 MAJOR,
  5 MINOR, 9 NIT; concurrency-clock (required: the race, the subscription, across processes) on `fe35ab6` 0, 0,
  4 MINOR, 9 NIT; security-privacy and ledger-money not on the panel (`{type, dropId}` payloads, no money path).
  Fixes: `fe35ab6` (contract MINORs 1–5: the earlier list no longer names a postponed `startAt`; a prize's end and
  a winner's handle are named among what stays N; "about a second after"; CHANGELOG's frontend line gives the
  outage bound and both staging redeploys. NITs 1–8, including `RELAY_IDLE_MS` capped at 500), not re-read by
  contract-keeper. `a7c510b` (concurrency MINORs 1–4: `_store`'s stale rule documented as defensive and tested
  directly; the pre-start ask asserts `drops`; tests for a stale takeover and a waiter's own stale read; the
  never-joins test can't hang. NITs 1, 2 (the waiters of a stale read re-gather: one read, not one each), 3 (the
  `drops` row before the socket event in all six changes) and 6), not re-read by concurrency-clock. Runs
  (Testcontainers only, AC power): `make check` on `e2249b8` 5,007 passed, 1 skipped; on `a7c510b` 5,014 passed,
  1 skipped; `make openapi` drift OK on both. Slow by file: 10 files on `e2249b8` (259 passed, load 15–16), the
  same plus the 5 that the moved close/cancel rows reach on `a7c510b` (279 passed, load 18).
  `tools/timing_scan.py`: nothing unlisted (report §3). Merged `<merge>`; `make gate` and `make perf AB=main`
  owed (§3). No BLOCKER or MAJOR open. Left: contract NIT 9 (request 025's front matter, drop-frontend's: §2's
  0.13.38 row); concurrency NIT 4 (§3's perf row decides), NITs 5, 7, 8 (§4 No task yet), NIT 9 (§4 B12b)
```

### 7.3 README "## Next up" (replace the whole section)

```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 4 Dec 2026, main `<merge>` (contract 0.13.38, migration head 0024; 0025 kept for B12e). M1 built: the owner's
AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c merged; V14 / F11 builds on it. M3: B23f (the
photo). B31a merged: an admin's or the engine's change to a drop reaches the anonymous drop reads within about a
second (drop-frontend's 025). B12c and B12d part A merged (invariants); the rest is B12e–B12h and [B12i](B12i/spec.md).
Staging: live on Render since 1 Dec (B28); B25a, B30, B31, 0024, B26c, B12c, B12d, B16g and B31a wait for one
redeploy. Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B12i](B12i/spec.md) criterion 1 — the placement's order checks, B12d's part B (S–M, ~1–1.5 h + `make
  gate` with `EXTRA=` the 7 fixture files, BACKLOG §3). The only ready task whose first part waits on no one.
- **Then:** [B30a](B30a/spec.md) — the socket drops on staging, after the redeploy and drop-frontend's socket log;
  [B21j](B21j/spec.md) — the leave's in-progress rule, after D1 and the quiet slot's perf (0.13.39);
  [B12h](B12h/spec.md) — 503s in the contract, after B21j's bump.
- **Alongside, own session:** none. B21j would share no file with B12i (assumed: the leave and the contract against
  the invariants), but it waits on D1 and the perf run. Never two slow runs at once.
- **Not to pick yet:** [B23f](B23f/spec.md) — after the media answer. [B12e](B12e/spec.md) — needs your go for every
  perf test (0025); [B12f](B12f/spec.md) after it (the S4 run, the ETB 2,000 ceiling); [B12g](B12g/spec.md) — the
  timeout value, perf if it lands in `api.py`; [B16f](B16f/spec.md) — until B12a or V14 reads delivery state.
- **Your asks:** push main and redeploy staging for B29, B25a, B30, B31, B25d, B26c, B12c, B12d, B16g and B31a, between
  drops (none starting within 30 min), per BACKLOG §3's staging rows and render-staging.md's B25a, B30, 0024 and B26c
  notes: 0024's pre-check `0 | 0 | 0` first; the worker first, nothing created until `engine_leader_acquired` (a
  failed worker deploy: B25a's `funding_checked_at` SQL); the API, then B31's curl check (`s-maxage=5`,
  `cf-cache-status: DYNAMIC`, `age` on a second read) and B31a's (postpone a test drop: its anonymous Detail within a
  second shows the new start); the gateway, `/livez`; the Blueprint sync, the Postman re-import (B26c), old 6–8-phase
  or over-an-hour DRAFTs created again, the 6–8-phase query; then the invariants once (B12c, B12d). Then one live drop
  with drop-frontend logging its sockets (B30a). B21j's D1. One quiet slot: `make gate DIFF=c6e974d..<main's head>`
  (EXTRA= the 7 fixture files, BACKLOG §3 B12c/B12d; covers B12d's, B16g's and B31a's gates), then `make perf
  AB=788b43c` (B22g…B25d, B31 and B31a, B12c's two `_due_now` tests, B12d's `check_all` perf tests; B21j's leave
  waits on it). B18a's MINORs 3/4 (the revoke → B12e, the invariants → B12i). Test drops: `--start-in 20`, after the
  redeploy. The call-desk number (`SUPPORT_PHONE` / `SUPPORT_CALLS_FROM`, `SUPPORT_CHAT_URL`); where DROP's media
  lives → B23f; `make sms-test STATUS_AFTER=20 LOCALE=am|om`; B16b's M1; wrong-try recount; rule 2, PRD; `endedAt`;
  join burst; KYC; `.env`. FYI: B31a merged with its required `make perf AB=main` owed under your standing word
  (27 Nov 2026); B16g's full cost (ADR-018 "As built · B16g": `REFRESH_RETRY_WINDOW_S=0` turns the retry off);
  B12c's D1 (a dispute refund keeps its spend counted), `smsReminders`, the free-entry SMS line (M6). The gateway
  stays on the free plan ("B31 only", 3 Dec 2026); Render's edge caching stays off (BACKLOG §4).
- **Owed before launch:** §3 — demo: gates B21d…B31, B25d, B26c, B27c, B12c, B12d, B16g and B31a, perf B20b…B20d, B26b,
  B22e, B16b, B22g, B23c, B23b, B25, B25a, B30, B31, B31a, B25d, B12c's two `_due_now` tests and B12d's `check_all`
  perf tests, the timed entries of B25 and B30, full verify, rule 2/11, PRD, B27b's `make dev`; hosted phone demo:
  B16b's am/om sends; staging: the smoke checklist (B28), the B25a…B31a redeploy (0024's pre-check, B31's curl check,
  B31a's postpone check, the Postman re-import, the invariants once), the day-30 Postgres, 0017, 0020–0024
  (`MEDIA_HOST` placeholder), break count; paid production: B20e, KYC, `PRODUCT_IMAGE_HOSTS` (B29); pilot: B18 A/B,
  B21a knee (with B30's K), B18a's MINORs 3/4; launch: B12 (S3, S4 → B12f, S2, K), B16b's M1 share, the gate's
  old-row code (B25a, with `as_migrator_without`'s `STATUS_GUARD` users), the 6–8-phase query (§4).
- **Waiting on others:** drop-frontend: the live client's socket log for one staging drop after the redeploy (each
  replaced socket's rule, close code and time; pong gaps) → B30a; their sync of 0.13.33–0.13.38 (F59, if it hasn't
  started; 0.13.37 is F63's follow-up, the one refresh retry; 0.13.38 has nothing to build, and F64's smoke keeps its
  6 s wait until the redeploy; BACKLOG §2) and their 024 and 025 → `in-contract`; V14 / F11 builds on 0.13.36.
  Older notes: 0.13.18 first, 0.13.19 the bell, 0.13.20 with V5; V5 → B21's deploy. Your admin UI design (§2) →
  V14's plan. AfroMessage's sender-name approval → production SMS. The media host (owner, ops) → B23f.
  drop-frontend's host and its /d/ forward → share links on staging.
```

### 7.4 The lead's picks and drift

```
NEXT: B12i criterion 1 — bid_hash_chain flags a resume whose lastSeq and time disagree (B12d's part B) · S–M
  (~1–1.5 h + make gate; one file, app/modules/invariants/service.py, and its unit and property tests; no
  migration, no contract) · why: rule 2; the only ready task whose first part waits on no one (B30a waits on the
  redeploy and drop-frontend's log, B21j on D1 and the quiet slot's perf, B12e on the owner's perf go, B12g on the
  timeout value, B23f on the media answer, B16f on B12a/V14; B12a and B12b are hardening, after features per the
  30 Nov order) · start: /task B12i (its spec says "Not approved yet": approved at the plan gate; EXTRA= the 7
  fixture files)
THEN: 1. B30a — after the staging redeploy (now with B31a) and drop-frontend's socket log  2. B21j — after D1 and
  the quiet slot's make perf AB=788b43c; contract 0.13.39. B12h follows B21j's bump
ALONGSIDE: none (never two slow runs at once)
ASKS FOR THE OWNER:
- the staging redeploy, now with B31a on both the API and the worker, then B31a's postpone check → B30a,
  drop-frontend's F64 smoke dropping its 6 s wait, §3's staging rows
- B21j's D1 → B21j
- one quiet slot: make gate DIFF=c6e974d..<merge> (EXTRA= the 7 fixture files; covers B12d, B16g, B31a), then
  make perf AB=788b43c on main after <merge> (covers B31's and B31a's required perf) → B21j's leave, §3's rows
- FYI: B31a was merged with its required make perf AB=main owed under the standing word (27 Nov 2026)
DRIFT:
- README Next up: "In flight: B31a" and no **Next:** line → fixed by 7.3
- §4 No task yet's eviction row (main 2479–2489): its sketch (drop:<id>, index by drop id) differs from what was
  built → fixed by E2 (ticked, with what was built)
- request 025's front matter is still `proposed` in ../drop-frontend (4 Dec 2026) → theirs to move (contract-keeper
  NIT 9); /pm tells their PM (E7)
- §3's ticked rows at main lines 1115, 1237, 1751, 1758, 1764 (the 28 Nov owed-run block and the B19a, B26a, B20a
  perf rows it ran) → remove at /pm's call
- make board from the worktree can't see drop-frontend ("set DROP_FRONTEND_DIR") → known, §4's tools/board.py row
```

## 8. In plain words (for the owner)

- **What players get:** when an admin moves, cancels, publishes, pauses or resumes a drop, or a drop starts or ends,
  the drop screens that load without a sign-in (Detail, the lists, a code link) show it within about a second. Before
  this, a Detail opened a few seconds after a postpone could show the old start, and the app then kept it for
  10 minutes.
- **What it costs:** each public API process keeps one more connection to Redis; a drop change makes each process
  re-read its cached drop screens once. Bids don't touch any of this.
- **If Redis has a problem:** nothing breaks; the screens fall back to "up to 5 seconds old", as they were before.
- **For you:** nothing to decide. Owed under your standing word: the full change-scoped check (`make gate`) and the
  timing run (`make perf AB=main`), in one quiet slot with the others. On staging, it works once both the API and the
  worker are redeployed.
