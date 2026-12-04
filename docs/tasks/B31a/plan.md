# B31a plan: an admin's or the engine's change to a drop ends the API's shared copies of it

**auto-approved** (chain mode, /pm's session; the owner's standing approval of 27 Nov 2026 takes the recommended
answers: no money, golden file, breaking contract change or removed protection here). Branch `task/B31a` from main
`e4ef63d` (contract 0.13.37, migration head 0024; 0025 stays B12e's).

## 0. What is built, in one paragraph
Every API process that serves the public reads subscribes in Redis to the outbox relay's **`drops` channel**, through
the gateway's `RedisFeed` (confirmed subscription, no silent resubscribe, pings for a half-open link). Each message on
it, and each confirmed (re)subscription, moves a counter on (`DropChanges.seen`). The cache stamps every entry and every
read in flight of the three drop-state reads (`GET /drops`, `GET /drops/by-code/{code}`, `GET /drops/{dropId}`) with
the counter at the read's start; one from an older count is never replayed, joined or stored. Four lifecycle
transactions that wrote no `drops` row (start, pause, resume, postpone) get one, so all seven changes reach the
channel. Bids and joins never write to `drops`, so they never evict.

## 1. Scope 1: the writes these answers show, who makes them, and their outbox rows today

| Change | Process in production | Code | `drop.<id>` (sockets) | `drops` today | B31a |
|---|---|---|---|---|---|
| publish | admin surface (worker process on Render) | `drops/service.py` `publish` | none | `drop.published` | kept |
| postpone (`drop.rescheduled`) | admin surface, two admins | `lifecycle/service.py` `postpone` | `postponed` | **none** (on purpose: see conflict 1) | **+ `drop.rescheduled`** |
| cancel | admin surface, two admins | `lifecycle/service.py` `_cancel` | `cancelled` | `drop.cancelled` | kept |
| pause | admin surface, two admins | `_pause` | `paused` | **none** | **+ `drop.paused`** |
| resume | admin surface, two admins | `_resume` | `resumed` | **none** | **+ `drop.resumed`** |
| start | engine | `start_drop` | `started` | **none** | **+ `drop.started`** |
| close | engine | `close_in` | `closed` | `drop.closed` | kept |

Each new row is one `enqueue(conn, DROPS_TOPIC, {"type": …, "dropId": …})` right after the transaction's existing
`drop.<id>` row, under the drop lock it already holds (rule 6: commit first, broadcast second; nothing published from
a handler). Four one-line additions in one file: the work stays M (no split; postpone, the bug drop-frontend hit, is
one of the four).

Other writes that change what these answers carry, not taken:
- **Bids and joins** (counts, `lastSeq`, a LIVE drop's `deadlineAt`, the leader): live state, up to N s by design;
  they write only `drop.<id>` / `user.<id>`. Criterion 3.
- **`phase.soon`** (`phase_soon_index`): live state, `drop.<id>` only.
- **The prize end** (AWARDED → FULFILLED / FORFEITED, `drops/repo.py` `_MARK_CLAIM_ENDED`, from the claim flow):
  writes no outbox row; changes `status` in the detail, the results list and `/result`. Not one of the seven, no
  player decides by it, and request 025 doesn't ask: left at N s (5, `/result` 30), BACKLOG §4 row (D6).
- **`joinOpen` with time** (at `registrationOpensAt`, at a LIVE drop's `deadlineAt`): no write happens, so nothing to
  hear; stays up to N s (the sentence says so, D5).
- No admin edit of a published drop's fields or product exists (the only `UPDATE drops` are the ones above; no
  `UPDATE products`). No engine auto-cancel exists (conflict 2).

## 2. Decisions (recommended answers, taken)

- **D1 channel: `drops`.** Today it carries 3 events per drop and nobody subscribes in Redis (the notifications
  worker reads the table; the gateway never forwards it). With the four new types, a drop's whole life is about 4–7
  messages; a live drop's bids put **nothing** on it. The alternative, `drop:*`, needs a pattern subscribe
  (`RedisFeed` has none), sends every bid and join to every API process to be filtered out, and still misses publish
  (on `drops` only). New type names: `drop.started`, `drop.paused`, `drop.resumed`, **`drop.rescheduled`** (the audit
  action's name; never `drop.postponed`, which the worker reads as the old funding gate's refund notice). Payload
  `{type, dropId}`: no personal data (rule 11); the notifications worker ignores unknown types (`return 0`) and needs
  `dropId` (else it logs `notifications.bad_event`).
- **D2 what a change drops: every drop-state read this process holds**, not only drop D's. `SharedRead.drop_state`
  marks the lists, by-code and the detail. Why not per drop: the lists (the most read keys) go on every change anyway;
  by-code keys name a code, not an id; the detail's path can spell one id several ways (upper case, no hyphens,
  braces: FastAPI parses them all), so a per-id match could miss a spelling and serve a stale copy. Changes are rare
  (a drop has 4–7 in its life), so the price is one database read per cached drop key per process per change.
  `GET /drops/{dropId}/result` and `GET /winners` are not drop-state reads: a result's 200 exists only for a drop that
  is over, which none of the seven changes touches (the prize end is D6), and `/winners` is out of scope.
- **D3 the race (scope 4): one counter, stamped at the read's start.** `DropChanges.seen` (an int) is read when a
  drop-state read starts (`_fetch`), kept on its flight and on the entry it stores. An entry, a flight or a handed-over
  entry whose stamp isn't the current count is stale: `_fresh` drops it, `_usable` refuses it (a waiter never replays
  it), `_join` never waits on such a flight (a request after the change leads a new read), `_fetch` never stores such
  a read (its waiters are released empty and read for themselves, or replay a newer entry), and `_store` replaces a
  stale held entry whatever its age. A read that started before the change and landed before the eviction was stored
  and is dropped at the eviction: that window is the stated lag (D5). A read that starts after the eviction runs after
  the change committed (the relay read the committed row before publishing it), so it sees the change. No clock is
  read for this; the single-flight rules stay as B31 left them. Stale entries are dropped lazily (at their next
  lookup, or by the LRU), never by a scan.
- **D4 fallback: keep the N s bound** (scope 5, the spec's recommendation). While the feed is down nothing changes: a
  copy lasts its N, as before B31a. **Every confirmed subscription moves the counter on (`on_up`), the first one
  included**: what was published while it was down is lost (pub/sub keeps nothing), and copies stored before the first
  subscription could have missed an event. The process starts empty; startup never waits for Redis (as the limiter).
  `RedisFeed` finds a half-open link by pings (1 s, dead after 3 s), reconnects with backoff, and reports `on_up` only
  after Redis confirms the subscription.
- **D5 the sentence (scope 6, the honest bound).** Request 025's "at once" isn't honest: the eviction follows the
  commit by the relay's lag (its idle poll, 50 ms, plus a Redis publish and delivery). The contract says **"within
  about a second of the change"**, and "while the server can't hear these changes, up to N seconds old, as before";
  a cache outside the server (none stands in front today) may still serve one for N s; counts, a LIVE drop's
  `deadlineAt` and a `joinOpen` that turns with time stay up to N s old. Text in §4.
- **D6 the prize end: out.** BACKLOG §4 row "a prize end ends the shared copies" (an outbox row in the claims
  transaction → ledger-money review; only if drop-frontend asks).
- **D7 wiring.** `AppResources.drop_feed: Feed | None`: `build_resources` makes `RedisFeed(settings.redis_url)` (the
  gateway's defaults) when `PUBLIC_READ_CACHE_BYTES > 0` and the surface isn't `admin` (an admin process's cache never
  sees a public read: the surface guard is outside it). The lifespan asks it for `drops` **before** `start` (so the
  first connection subscribes it and `on_up` follows Redis's confirmation), starts it with `app.state.drop_changes`,
  and stops it at shutdown. Tests inject their own feed (`start_api(..., drop_feed=…)`) or none. `FeedDownError` joins
  `app.modules.live.interface`'s exports (a re-export: the API's pre-start `subscribe` raises it by design). One more
  Redis connection per public API process.

## 3. Acceptance criteria → tests

| AC | Test(s) |
|---|---|
| 1. each of the seven changes, made by the process that makes it, ends the copies of the detail, by-code and lists; the next read answers the new state | slow `tests/integration/test_b31a_drop_changes.py` (API with its own `RedisFeed`, the engine's leader loops via `running_engine`: its relay, starter and closer, real Redis; the cache's clock is the test's, so no copy expires by itself): `test_a_publish_and_a_postpone_end_the_copies` (admin API), `test_the_engine_start_ends_the_copies`, `test_a_pause_and_a_resume_end_the_copies_and_a_bid_does_not`, `test_the_engine_close_ends_the_copies`, `test_a_cancel_ends_the_copies` (status, `startAt`, `postponedFromStartAt`, `joinOpen`, list membership; each read after the eviction has no `Age`); each test also checks the drop's `drops` rows |
| 2. a read in flight across the change never stores or replays the old answer | unit `tests/unit/test_shared_reads.py`: `test_a_read_in_flight_across_a_drop_change_is_never_kept_or_replayed`, `test_a_request_after_a_drop_change_never_joins_an_older_read`, `test_a_waiter_never_replays_an_entry_from_before_a_change`, `test_a_stale_entry_is_replaced_whatever_its_age` |
| 3. a bid never evicts | slow `test_a_pause_and_a_resume_end_the_copies_and_a_bid_does_not` (a replay after a bid; the pause that follows moves the count by exactly one, so the bid sent nothing on `drops` before it; the bid wrote no `drops` row); unit `test_drop_changes_count_only_the_drops_channel` |
| 4. Redis down / subscription lost: the bound holds; re-subscribing drops every entry | slow `test_a_lost_subscription_keeps_the_bound_and_a_new_one_ends_every_copy` (the API's feed through `TcpProxy`: cut, a cancel it can't hear, the copy until N, restore, every copy gone); unit `test_down_keeps_the_bound_and_up_ends_every_drop_copy`; API wiring unit `tests/unit/test_api_drop_feed.py` (`drops` asked before start, started with the app's `DropChanges`, stopped at shutdown; none when the cache is off or on the admin surface) |
| 5. B31's tests green; drift passes; the sentence matches what is built | `tests/integration/test_b31_shared_reads.py`, `tests/unit/test_shared_reads.py`, `test_drops_api.py::test_cache_headers` (unchanged, run); `tests/contract/test_b31_contract.py::test_a_drop_change_ends_the_drop_copies` (the seven changes, the three reads = `SHARED_READS` with `drop_state`, "within about a second", the N s fallback) and `test_each_drop_read_points_to_the_rule`; `make check` (contract drift) |
| — the new `drops` events | slow: start, pause/resume, postpone, cancel rows checked in the B31a file; `tests/integration/test_notifications.py::test_the_new_drops_events_queue_nothing` (the worker passes them, cursor moves) |
| — the table | unit `test_the_drop_state_reads` (lists, by-code, detail; not result, winners) |

## 4. Contract 0.13.38 (patch, descriptions only; contract first)
- info.description, the shared-reads paragraph, after "…and a shared cache may too.":
  "**An admin's or the engine's change to a drop** (publish, postpone, cancel, pause, resume, start, close; B31a,
  0.13.38) **ends the server's own shared copies of the drop reads** (`GET /drops/{dropId}`,
  `GET /drops/by-code/{code}` and every `GET /drops` page): within about a second of the change, no read is answered
  from a copy made before it. While the server can't hear these changes (an outage of its event channel) a copy may
  still be up to N seconds old, as before; a cache outside the server (none stands in front today) may serve one for up
  to N seconds. Counts, a LIVE drop's `deadlineAt` and a `joinOpen` that turns with time (at `registrationOpensAt`, at
  `deadlineAt`) aren't such changes: they stay up to N seconds old."
- `GET /drops`, by-code, `GET /drops/{dropId}`: keep "may be up to 5 s old" (pinned by `test_b31_contract.py`), add
  "except after an admin's or the engine's change to the drop (see the `Cache-Control` rule)". The detail's list
  ("its counts, `status`, `joinOpen`, `startAt` …") is reworded so `status` and `startAt` follow the rule.
- CHANGELOG 0.13.38; version bump. No schema, path, status, `ErrorCode` or WS change (`drops` is internal, never sent
  to sockets). Request 025 → `accepted` (plan approved) now, `in-contract` on merge (/pm tells drop-frontend's PM).

## 5. Files
- `contracts/openapi.yaml`, `contracts/CHANGELOG.md` (first).
- `app/shared/shared_reads.py`: `SharedRead.drop_state`, `DropChanges`, the stamps (D3); docstring.
- `app/entrypoints/api.py`: `AppResources.drop_feed`, `build_resources`, the lifespan (D7); docstring.
- `app/modules/live/interface.py`: export `FeedDownError` (re-export only).
- `app/modules/lifecycle/service.py`: the four `drops` rows; postpone's docstring.
- `app/shared/outbox.py` docstring, `app/modules/outbox/README.md`, `app/modules/lifecycle/README.md`,
  `app/modules/notifications/README.md` (the worker ignores the new types), `docs/tdd.md` §5.4 (the `drops` channel
  and the API's subscription).
- Tests: as §3; `tests/_api.py` `start_api(drop_feed=…)`; `tests/meta/timed_in_verify.py` if `tools/timing_scan.py`
  finds a new deadline.
- No migration (head 0024), no golden change, no new dependency, no flag, no money path.

## 6. Backlog, gates, reviews
- **Taken:** BACKLOG §4 "Evict a drop's shared copies when it changes" (this task; ticked at the close).
- **Left (the lead's list):** §4 `_route_path`/`shared_read` twice and `_HEALTH` (only if the owed perf run shows a
  cost); `api_engine` command_timeout (B12g); Render edge caching (the owner's); `/config` single-flight (B12c); §3
  B31's `make perf AB=main` (one quiet-slot run covers B31 and B31a).
- **Gates:** `make check`; the new tests; the slow files by file: `test_b31a_drop_changes.py`,
  `test_b31_shared_reads.py`, `test_drops_api.py`, `test_engine_lifecycle.py`, `test_admin_lifecycle_api.py`,
  `test_admin_postpone_api.py`, `test_admin_drops_api.py`, `test_notifications.py`, `test_api_startup.py`,
  `test_gateway_feed.py` (the feed's interface export). **Owed (BACKLOG §3, the owner's standing word of 27 Nov 2026):**
  `make gate`, and `make perf AB=main` — perf paths touched: `app/entrypoints/api.py`, `app/shared/shared_reads.py`
  (the HTTP stack), `app/modules/lifecycle` (the engine: one insert more in start, pause and resume under the drop
  lock), `app/modules/live/interface.py` (a re-export).
- **Reviews:** concurrency-clock (required: D3's race, the first subscription, loss across processes, the extra insert
  under the drop lock), contract-keeper (the sentence against what is built, 0.13.38, the three operations, request
  025). security-privacy and ledger-money not needed (payloads are ids only; no money).

## 7. Risks
- The lazy stale drop keeps stale bytes until a lookup or the LRU: bounded by `max_bytes`, as now.
- A read replica behind the API would break D3's "a read after the eviction sees the change" (none exists; noted in
  the docstring).
- One more Redis connection per public API process (Render Key Value's connection limit: not checked; a handful of
  processes).
- The feed's log lines are `live_feed_*` (its module's names) in the API's log too.

## 8. Doc conflicts (listed, not resolved silently)
1. `app/shared/outbox.py`'s docstring lists B07's `drop.postponed` on `drops`; postpone's docstring and B25a say no
   postpone event goes there now. Resolved by naming the new row `drop.rescheduled` and correcting the docstring
   (`drop.postponed` is only on old rows).
2. The spec names "the auto-cancel" among the engine's changes; the code and TDD v1.4 have none (B25a removed the
   funding gate). Only the admin cancel exists; it is covered.
3. Request 025 says "at once"; the relay's lag makes "within about a second" the honest bound (D5). drop-frontend's
   PM is told by /pm with the rest of 0.13.38.
4. The contract's three operation sentences ("`status`, `startAt` … may be up to 5 s old") against the new rule:
   reworded (§4).

## 9. Owner decisions
None (no D-decision in the spec; all of §2 take the recommended answers under the standing approval).
