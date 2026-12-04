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

(filled in below)

## 3. Runs

(filled in below)

## 4. Reviews

(filled in below)

## 5. Deviations from the plan

(filled in below)

## 6. Follow-ups

(filled in below)

## 7. Board changes for the merge

(filled in below)
