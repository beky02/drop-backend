# B31 report — lighter client load: the bell without a poll, shared public reads

Branch `task/B31` from main `1f2196c`, in worktree `gallant-heisenberg-88ec2a`, started by /pm with the owner's
"Start B31" (3 Dec 2026). Contract **0.13.35** (patch, not breaking: descriptions and response headers only). **No
migration** (head stays 0023); no golden file, `ErrorCode`, flag, money path, lock or new deadline. Plan
auto-approved under **the owner's standing approval (27 Nov 2026)**. Answers drop-frontend's contract request
**024** (their `c9df15ca`). Not pushed, not merged.

**No protection weakened (the spec's item 3):** a body that shows a winner's `winnerPhoneMask` (or, from B23f, a
`deliveryPhotoUrl`) is never shared: `/winners` and `/result` answer `no-store` themselves, the API keeps a route's
own `Cache-Control`, and the in-process cache never stores it. So "an opt-out hides it at once" stays true, with
the cache on (`test_a_mask_is_never_shared`). Only an opt-in may take up to N seconds to show. security-privacy: §4.

## 1. What changed
- **Contract 0.13.35** (`75b2e51`; `contracts/openapi.yaml`, `CHANGELOG.md`):
  - **The bell (024 A):** `GET /me/notifications` reads `unreadCount` when the app comes back into view after being
    away and after the user's own actions, **never on an interval** (was "refetch on focus and every 60 s").
  - **The `Cache-Control` rule (024 B):** the anonymous 200s (no `Authorization` header) of `GET /drops`,
    `GET /drops/{dropId}`, `GET /drops/by-code/{code}`, `GET /winners` (any `q`, `cursor`) and
    `GET /drops/{dropId}/result` send `public, max-age=0, s-maxage=N`: N = 5 for the drop lists, a drop and by-code,
    10 for `/winners`, 30 for a result (may change without a bump, never above 60). Such an answer may be up to N s
    old and may carry `Age`. A request with any `Authorization` header gets `no-store` (`/winners` included).
    Errors stay `no-store`. `Vary: Authorization, Origin` on all five (024 asked for `Vary: Origin`: §5).
  - **`isRegistered` (024 C):** only with a token; for the shared answer take "joined" from `GET /me/drops`.
  - **Privacy (024 D):** the five reads' descriptions say how old a shared answer may be; `/winners`, `/result`
    and both `winnerPhoneMask` descriptions say a body showing a mask (or photo) is never shared, so an opt-out
    hides it at once.
  - **Server time:** never take the offset from a shared read's anonymous answer either (as `/config`).
  - **After review:** the lag list names `startAt` (after a postpone) and a LIVE drop's `deadlineAt` (count down
    from the socket in the live room); an opt-in may take up to N s; a change of N is a contract patch (the test
    pins N to the code); `Age` is for caches; WS `registered`'s "trust `GET /drops/{id}`" now says with a token;
    the CHANGELOG's sync line lists every doc comment that changes.
- **`app/shared/shared_reads.py` (new):** `SHARED_READS` (operation, route regex, N, the route's query
  parameters), `shared_read(route_path)` (a prefix test, then one alternation regex), `has_authorization`,
  `sets_cache_control`, `personal`, and `SharedReadCache`, an ASGI middleware:
  - keyed on the route path and the raw query string; only `GET`, only without an `Authorization` header, only a
    query made of the route's own parameters (`status`/`cursor`, `cursor`/`q`; a junk one isn't a key);
  - a 200 without a route `Cache-Control` is **held back until whole**, stored (unless over an eighth of the bound
    or `personal`: a non-null mask, photo URL or phone in the body, fail closed), the waiters released, and only
    then sent on to the first request's client; fresh for N s from that request's start; a replay carries `Age`,
    rounded up;
  - single-flight: concurrent misses of one key wait (`asyncio.shield`) for the first, **at most `lead_bound_s`**
    (the API passes `DB_POOL_TIMEOUT_S + DB_CONNECT_TIMEOUT_S + 1`, 5 s); a read older than that no longer holds
    new requests (the next one leads, and its answer releases the stuck one's waiters); when the first ends without
    a storable answer, raises or is cancelled, each waiter looks for a fresh entry and else reads for itself;
  - a key whose last 200 couldn't be kept (a mask, too large) goes straight to the route for N s, as without the
    cache (errors don't mark: a 409 before the close turns into the close's 200s);
  - bounded by bytes (keys, headers, bodies, 768 bytes' overhead each, approximate), least recently used out first;
    the clock and the waiters' wait injected (monotonic and `asyncio.wait_for` by default).
- **`app/entrypoints/api.py`:** `_cache_headers` reads the table (a shared read's anonymous 200 →
  `public, max-age=0, s-maxage=N` + `Vary: Authorization, Origin`; with a token, any other status, or a route's own
  `Cache-Control` → `no-store` + the same `Vary`; writes and other paths `no-store`; `/config` and `/healthz` as
  before). `ResponseHeadersMiddleware` passes the route's headers in; they are scanned only for a shared read (no
  extra work on a bid's answer). `create_app` adds the
  cache when `PUBLIC_READ_CACHE_BYTES` > 0, right after `install_problem_handlers`: inside the guards, CORS, the
  response headers and the request id; only the unhandled-error middleware is inside it (a route that raises reaches
  it as a 500, never kept). `_PUBLIC_DROP_READ` is gone.
- **`app/shared/config.py`, `.env.example`:** `PUBLIC_READ_CACHE_BYTES` (default 4 MiB, `0` = off, at most 256 MiB).
- **`app/modules/public_log`:** `service.shareable(body)` (no non-null `winnerPhoneMask` / `deliveryPhotoUrl` in the
  body or any item); the result and `/winners` routes answer through `_public_json`, `no-store` when not shareable.
- **Tests:** `tests/unit/test_shared_reads.py` (new, 75), `tests/unit/test_api_headers.py` (the `_cache_headers`
  cases per route, token and status; the cache's place in the stack; a replay through the whole app with a stand-in
  route), `tests/contract/test_b31_contract.py` (new, 18: the rule's N and regexes pinned to the table, and no
  unchecked personal field in the five reads' 200 schemas), 
  `tests/integration/test_b31_shared_reads.py` (new, 4, slow), `tests/integration/test_drops_api.py::test_cache_headers`
  (the new header). `tests/_api.py`: the rig runs with the cache off (`public_read_cache_bytes: 0`, plan D9) and
  `start_api(app_hook=…)` lets a test reach the app before its first request (the cache's clock).

## 2. Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| AC1 | anonymous 200 → `public, max-age=0, s-maxage=N` + `Vary`, GET and HEAD | `test_api_headers.py::test_shared_reads_anonymous_200` (6 paths) ✓; integration `test_cache_headers`, `test_b31_shared_reads.py` ✓ |
| AC2 | token / non-200 / other paths / writes → `no-store`; `/healthz`, `/config` unchanged | `::test_shared_reads_with_a_token_are_private`, `::test_shared_read_errors_are_no_store` (14 statuses × 6), `::test_other_paths_are_never_shared`, `::test_a_write_is_never_shared`, `::test_health_and_config_are_unchanged` ✓ |
| AC3 | a route's own `no-store` wins | `::test_a_routes_no_store_wins` ✓ |
| AC4 | a mask or photo is never shared; an opt-out hides it at once with the cache on | `test_shared_reads.py::test_shareable` ✓; `test_b31_shared_reads.py::test_a_mask_is_never_shared` (slow) ✓ |
| AC5 | a shared body never carries a per-user field; a token request never gets it, either order | `::test_drop_reads_never_share_is_registered` (detail, list, by-code), `::test_result_never_shares_mine` (slow) ✓ |
| AC6 | a burst reads once; waiters run after a non-200, a non-shared body, a raise, a cancel; never on the leader's client; bounded; a stuck leader taken over | `test_shared_reads.py::test_a_burst_reads_once` (20 → 1), `::test_waiters_run_after_*` (4), `::test_a_waiters_cancel_leaves_the_leader`, `::test_other_keys_do_not_wait`, `::test_waiters_never_wait_on_the_leaders_own_client`, `::test_a_waiter_reads_for_itself_after_the_bound`, `::test_a_stuck_leader_is_taken_over`, `::test_a_200_that_is_not_shared_marks_its_key`, `::test_an_error_does_not_mark_its_key`, `::test_a_send_that_raises`, `::test_a_route_that_stops_early` ✓ |
| AC7 | fresh for N on an injected clock; `Age` | `::test_fresh_for_n_seconds`, `::test_n_follows_the_route`, `::test_age_on_a_replay`; `test_b31_shared_reads.py::test_a_shared_drop_read_is_one_read_per_n_seconds` ✓ |
| AC8 | bounded; an eighth; `0` adds no middleware | `::test_bounded_by_bytes`, `::test_a_large_body_is_not_kept`, `::test_an_expired_entry_gives_its_bytes_back`, `::test_zero_bytes_is_refused`, `test_api_headers.py::test_the_cache_is_inside_the_guards_and_off_at_zero` ✓ |
| AC9 | only anonymous GETs of the table cached; the query is in the key; only the route's own parameters; nothing personal kept | `::test_what_is_never_cached` (11 cases), `::test_a_token_request_never_gets_the_cached_body`, `::test_query_string_is_part_of_the_key`, `::test_only_the_routes_own_parameters_are_keys` (10), `::test_headers_are_copied_before_they_are_sent_on`, `::test_a_body_showing_personal_data_is_never_kept` (4), `::test_null_personal_fields_are_kept` ✓ |
| AC10 | a replay gets its own CORS origin, request id, server time, Cache-Control | `test_api_headers.py::test_a_replay_gets_fresh_outer_headers`, `::test_a_refused_path_never_reaches_the_cache` ✓ |
| AC11 | the contract text, pinned to the table | `tests/contract/test_b31_contract.py` (18, incl. `::test_a_shared_read_holds_no_unchecked_personal_field`) ✓; contract-keeper §4 |
| AC12 | existing header tests follow the rule | `test_drops_api.py::test_cache_headers` ✓, `test_api_headers.py` ✓ |

## 3. Runs (at the owner's word: no `make gate`, `make perf` or `make verify`)
On AC power; load 2–9 (B30's session alongside); disk 11 GiB free.
- **`make check`** on `7f655fd`: ruff, format, mypy (changed files), **4,824 passed**, 1 skipped, import-linter
  6 kept / 0 broken.
- **By hand:** `mypy app tools tests migrations/env.py` (677 files, no issues); `python -m tools.contract_drift`
  (OK; marks unchanged: B21h 1, B23f 1, B25c 2, B26c 4); `bandit` on the changed app files (clean);
  `tools.timing_scan`: none of the new tests is listed (no real clock or deadline in them: B13a).
- **Slow files, by file** (`pytest -m slow`) on `7f655fd`: `test_b31_shared_reads.py` **4 passed** (42 s);
  `test_drops_api`, `test_public_log_api`, `test_b23a_winners_api`, `test_config_api`, contract `test_b05_…`,
  `test_b11_…`, `test_b18_…`, `test_b19a_…`, `test_b23a_…`, `test_b23c_…`: **119 passed**.
- **`make gate DRY=1`** on `7f655fd`: slow tests **151 of 186 files** (2,437 of 2,981 tests: `tests/_api.py`'s
  change reaches every suite built on the rig); **perf path** `app/entrypoints/api.py`: **6 perf tests**
  (`test_b09d_flood` ×2, `test_bid_perf::test_bid_http_p95_reported`, `test_bid_wallet_wait` ×3).
- **The review fixes (`9ae22b0`):** `make check` **4,853 passed**, 1 skipped; slow, by file:
  `test_b31_shared_reads.py`, `test_drops_api`, `test_public_log_api`, `test_b23a_winners_api`, `test_config_api`,
  contract `test_b05_…`, `test_b08_ws_messages_match_schema`, `test_b11_…`, `test_b18_…`, `test_b19a_…`,
  `test_b23a_…`, `test_b23c_…`: **124 passed**. `make gate DRY=1`: the same 151 of 186 slow files and 6 perf tests.
- **Rebased onto main `d460120`** (B30 merged, `de36489`; no conflict: B30's `config.py` and `.env.example` lines
  don't touch B31's): `make check` **4,884 passed**, 1 skipped, import-linter 6 kept; contract drift OK;
  `test_b31_shared_reads.py` and `test_drops_api::test_cache_headers`: **5 passed**.
- **The re-read fixes (`d47cabe`):** `make check` **4,896 passed**, 1 skipped, import-linter 6 kept;
  `tests/unit/test_shared_reads.py` 87 passed with warnings as errors; `tools.timing_scan`: none of the new tests
  listed; slow, by file: `test_b31_shared_reads.py`, `test_drops_api`, `test_b23a_winners_api`, contract
  `test_b23a_…`: **81 passed**.
- **Owed (BACKLOG §3):** `make gate` (the 151 files) and `make perf AB=main` (the 6), at the owner's word.

## 4. Reviews
Run on `7f655fd` alongside the slow files (read-only agents; no `make gate` ran, so nothing timed was loaded by
them). Every finding below was fixed in `9ae22b0` unless marked left.

- **security-privacy: no BLOCKER or MAJOR; no protection weakened.** "An opt-out hides it at once" holds with the
  header and the cache (no process stores a mask body, and `no-store` keeps standard caches from it); an opt-in
  waiting up to N s holds back only what the user has just agreed to show. So nothing goes to the owner under the
  spec's item 3.
  - MINOR 1 (waiters tied to the leader's client write, a pipelining client could hold a key): **fixed** (the
    answer is held until whole, stored and the waiters released before it is sent; the wait is bounded).
  - MINOR 2 (`shareable` is a deny-list on two routes; a new field could skip it): **fixed** both ways: a contract
    test walks the five reads' 200 schemas for any `mask|phone|photo|msisdn` field beyond the three checked ones,
    and the cache never keeps a body that shows one (`personal`, fail closed).
  - NIT 1 (`Age` rounded down): fixed (`math.ceil`). NIT 2 (overhead undercounted): fixed (768, "approximate").
    NIT 3 (junk parameters churn the cache): fixed (only the route's own parameters are keys). NIT 4 (masked
    results come in waves): fixed by the unshared mark; the result-rush load scenario stays in B12c (§6).
    NIT 5 (say an opt-in may take N s): fixed in the rule.
- **contract-keeper: no BLOCKER or MAJOR.** 0.13.35 is the next free patch and not breaking (11 values differ from
  main, all descriptions and `info.version`); the rule matches the code; 024 A–D answered, the `Vary` departure
  stated.
  - MINOR 1 (the CHANGELOG's sync line too short): fixed. MINOR 2 (WS `registered`'s "trust `GET /drops/{id}`" is
    now false for a token-less read): fixed (description only: "with a token"). MINOR 3 (`deadlineAt`, `startAt`
    missing from the lag list): fixed, in the rule and `GET /drops/{dropId}`. MINOR 4 (the test ties the rule to
    the table only in part): fixed (regex ↔ contract path, the header constants).
  - NIT 1 (`Age`: for caches; not CORS-exposed): the rule says the app needn't read it. NIT 2: fixed (ceil).
    NIT 3, 4 (CHANGELOG labels): fixed. NIT 5 (HEAD: FastAPI's GET routes answer 405, so AC1's "or HEAD" is moot):
    **left**, harmless (`_cache_headers` would label a HEAD 200 the same). NIT 6 ("without a bump" vs a test that
    pins N): fixed ("a change of N is a contract patch"). NIT 7 (the drop reads hold no mask only by schema): fixed
    by the schema walk.
- **concurrency-clock: 1 MAJOR, no BLOCKER.** No lock, transaction, deadline or outbox write; rule 2 holds (nothing
  on the server decides from a cached value).
  - MAJOR 1 (a stuck leader, e.g. a half-open connection, held every anonymous read of its key with no limit; plan
    §8 wrongly said "bounded by the pool timeout"): **fixed**: waiters wait at most `lead_bound_s` (5 s, from the
    settings), a read older than that is taken over by the next request, whose answer also releases the stuck
    one's waiters; plan §8 corrected. Tested on the injected clock and an injected wait (no real timer, B13a).
  - MINOR 1 (keys never storable pay double latency): fixed (the unshared mark; errors don't mark). MINOR 2
    (waiters released only after the leader's client got the body): fixed (held, stored, released, then sent).
    MINOR 3 (`Age` rounded down): fixed. MINOR 4 (send raising, a start with no body, `_in_flight` left clean):
    fixed (tests).
  - NIT 1 (per-request cost; bids pay about what they did on main): partly fixed (one alternation regex; the
    route's headers scanned only for a shared read); **left**: `_route_path`/`shared_read` run in both the cache
    and `_cache_headers`, and the pre-existing `_HEALTH` regex (to `make perf AB=main`, §6). NIT 2 (a released
    waiter looks for a fresh entry first): fixed. NIT 3: fixed (768). NIT 4 (HEAD not served from the cache):
    **left** (plan D8). NIT 5 (`_all_waiting`'s docstring): fixed. NIT 6 (float sums in two tests): fixed (absolute
    times). NIT 7 (the cache helps only token-less reads): told to drop-frontend (§7).
- **Re-read by concurrency-clock** (asked by /pm before the merge, 3 Dec 2026, read-only, on `425540d`): MAJOR 1
  closed; rule 2 holds; cancellation, exceptions never stored, the Authorization gate and the event-loop cost
  checked fine. Three MINORs against the cache's own purpose, **fixed in `d47cabe`**:
  - MINOR 1, a takeover stampede (every waiter of a flight ran out at the same `started + bound` and then all read
    at once, uncoalesced; the `stuck.done` release was dead code): waiters whose wait runs out now re-gather once:
    the first takes over and leads, the others wait on it; after that each reads for itself. The dead release is
    gone. `test_a_takeover_is_one_read` (5 waiters → one more read), `test_a_second_stall_ends_the_waiting`, on a
    fake clock that also drives the waiters' timeouts (`Clock.wait`, no real timer).
  - MINOR 2, a late store evicted a fresher entry: `_store` skips an entry already past its N, or older than (or as
    old as) the one held. `test_a_late_read_never_replaces_a_fresher_one`, and the takeover tests.
  - MINOR 3 (latent), staler than N: the bound is `min(lead_bound_s, N)`; a read leaves the flights the moment it
    lands (before its own client's send); a waiter rechecks the entry's `expires_at` before replaying.
    `test_the_bound_is_never_more_than_n`, `test_a_waiter_never_replays_past_n`,
    `test_waiters_never_wait_on_the_leaders_own_client` (off the flights while that client stalls).
  - NIT, the key wasn't normalised: the key is now the query as the route reads it (decoded as Starlette decodes
    it, the last value of each name, sorted; at most 512 bytes), so `&&&`, repeated names and percent-encoded
    names share one key; the unshared marks have a budget of their own (an eighth of `max_bytes`).
    `test_one_key_for_one_reading_of_the_query` (6), `test_a_long_query_is_not_a_key`, `test_the_marks_have_a_budget`.
  - Noted, not B31's: `api_engine` sets no asyncpg `command_timeout` (`app/entrypoints/api.py`, pre-existing): a
    §4 No task yet row (§7).
- The re-read's fixes weren't re-read again.

## 5. Deviations from the plan
- **The cache's place (D8):** "added first, innermost" in the plan; in the code it is added right after
  `install_problem_handlers`, whose unhandled-error middleware stays innermost. Everything the plan needs holds (the
  guards, CORS, the response headers and the request id are outside it), and a route that raises reaches the cache
  as a 500, which is never kept. The test checks the order.
- **`tests/_api.py` `start_api(app_hook=…)`:** not in the plan's file list; it puts the cache's clock under the
  integration test's hand, so no test waits on real time (B13a).
- **024 B's `Vary: Origin`:** `Vary: Authorization, Origin` kept (plan D5); in the CHANGELOG for drop-frontend.

## 6. Follow-ups
- **Owed (BACKLOG §3):** `make gate` on the final commit (151 of 186 slow files: `tests/_api.py` reaches every
  suite on the rig) and `make perf AB=main` on the 6 perf tests `app/entrypoints/api.py` reaches
  (`test_b09d_flood` ×2, `test_bid_perf::test_bid_http_p95_reported`, `test_bid_wallet_wait` ×3), at the owner's
  word. The review fixes were re-checked by `make check` and the reached slow files, not by a reviewer.
- **`api_engine` has no asyncpg `command_timeout`** (pre-existing, the re-read's note): a read on a half-open
  connection can hang for minutes; B31's cache now bounds how long others wait on it, not the read itself. §4 No
  task yet (§7).
- **Staging check after the deploy:** `curl -sD - -o /dev/null https://drop-staging-api-n5km.onrender.com/v1/drops?status=results`
  should show `cache-control: public, max-age=0, s-maxage=5` and still `cf-cache-status: DYNAMIC` (a HIT would mean
  a shared cache after all); a second read within 5 s carries `age`.
- **Render edge caching** stays off: turning it on (a paid plan, opt-in per service) is its own decision, after
  checking how it treats `Vary: Authorization, Origin` and token requests (No task yet).
- **B12c:** its `/result` row's optional per-process cache is done (B31: whole anonymous result bodies, 30 s, never
  one with a mask). The cap, the 503 and the result-rush load scenario stay; the scenario should include a winner
  with the mask on (that result is never coalesced: security NIT 4). `/config`'s single-flight refill (B12c) could
  reuse `SharedReadCache`'s pattern.
- **Perf, with `make perf AB=main`:** if the numbers show it, compute `_route_path`/`shared_read` once per request
  (the cache and `_cache_headers` each do), and replace the pre-existing `_HEALTH` regex with `endswith`
  (concurrency NIT 1).
- **`tools/board.py`:** a task branch with no commit ahead of main reads as done (B31 did until its plan commit):
  "a task with no report.md isn't done" (the lead's drift note).
- **drop-frontend (024):** the saving comes only from reads sent **without** the token (the cache and `s-maxage`
  never touch a token request); `/result` keeps the token only where `mine`/`refundedSantim` are needed.

## 7. Board changes for the merge (for /pm's board commit)

The project-lead's close (`close B31`), written as text for /pm's board commit. The lead edited no board file.
**Line numbers are for main `d460120`, not `1f2196c`**: B30's merge (`de36489`) and its board commits (`9048dcf`,
`d460120`) have changed README and BACKLOG since B31 branched. B31's branch touches neither file, so the numbers
still hold after the merge. `git merge-tree main 9ae22b0` merges cleanly; B30 also changed `.env.example` and
`app/shared/config.py`, and git merged those on its own. Apply the BACKLOG edits from the bottom up. `<sha>` is
B31's merge commit. BACKLOG: 7 rows added (§1 1, §3 3, §4 3), 4 amended (§2 1, §4 3), none ticked or removed. No
new spec.

- **README "Next up"** (main lines 27–63: the header paragraph and every bullet down to the blank line before
  `## Parked`; lines 22–26 stay). Replace with:
  ```
  Updated 3 Dec 2026, main `<sha>` (contract 0.13.35, migration head 0023; next 0024). M1 built: the owner's
  AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c (V14). M3: B25c (V14), B23f (the photo);
  no funding gate since B25a. Staging: live on Render since 1 Dec (B28); products from Postman since B29; Render
  restarts a stuck gateway (`/livez`) once B30 is deployed; anonymous public reads are shared (5–30 s) once B31 is.
  Before paid production: B20e (top-ups), P5, KYC.

  - **In flight:** none (B31 merged `<sha>`, 3 Dec 2026: the bell without a poll, shared public reads; contract
    0.13.35, answering drop-frontend's 024). B30 merged `de36489`; its part B is [B30a](B30a/spec.md).
  - **Next:** B25d (proposed; its spec is still to write, from BACKLOG §4's B25d row) — 0024: only a cancel books an
    `ENTRY_FEE_REFUND` (S, ~45 min + gates; every perf test). Money hardening before the pilot, and the only pick
    with no outside wait.
  - **Then:** [B30a](B30a/spec.md) — the socket drops measured on staging, then recommended (S–M), after the B30 deploy
    and drop-frontend's client log; [B12c](B12c/spec.md) — money and capacity hardening (L: split at its scope; its
    `/result` row starts from B31's cache); [B16f](B16f/spec.md) when something reads delivery state.
  - **Alongside, own session:** [B21j](B21j/spec.md) — the leave's in-progress rule (020), once D1 is answered; its
    contract bump is 0.13.36 now (B31 took 0.13.35); no file shared with B25d (registrations and the contract vs
    0024 on `ledger_entries`). Never run two perf runs at once.
  - **Not to pick yet:** [B26c](B26c/spec.md), then [B25c](B25c/spec.md) — with V14; [B23f](B23f/spec.md) — after the
    media answer.
  - **Your asks:** push main and redeploy staging for B29, B25a, B30 and B31, between drops (none starting within 30
    min). The worker first, and create, publish or postpone nothing until its log shows `engine_leader_acquired`. The
    API, then B31's check: `curl -sD - -o /dev/null https://drop-staging-api-n5km.onrender.com/v1/drops?status=results`
    → `cache-control: public, max-age=0, s-maxage=5` and still `cf-cache-status: DYNAMIC`; a second read within 5 s
    carries `age`. The gateway's new code, then `curl -s https://<gateway>/livez` → `{"status":"ok"}`. Then the
    Blueprint sync (photo hosts, `/livez`, the worker's shutdown delay). Sources: render-staging.md's B25a and B30
    notes, B31 report §6. Then one live drop with drop-frontend logging its sockets (B30a). B21j's D1. Test drops:
    `--start-in 20` after that deploy, `--start-in 60 --min-registrations 1` before it. The call-desk number
    (`SUPPORT_PHONE` / `SUPPORT_CALLS_FROM`, `SUPPORT_CHAT_URL`); where DROP's media lives → B23f; `make sms-test
    STATUS_AFTER=20 LOCALE=am|om`; one quiet slot: `make gate DIFF=c6e974d..<sha>`, then `make perf AB=788b43c`
    (B22g…B31); B16b's M1; wrong-try recount; rule 2, PRD; `endedAt`; join burst; KYC; `.env`. FYI:
    `smsReminders`, the free-entry SMS line (M6). The gateway stays on the free plan for now (the owner, 3 Dec 2026:
    "B31 only"); Render's edge caching stays off (its own decision: BACKLOG §4 No task yet).
  - **Owed before launch:** §3 — demo: gates B21d…B31 and B27c, perf B20b…B20d, B26b, B22e, B16b, B22g, B23c, B23b,
    B25, B25a, B30, B31, the timed entries of B25 and B30, full verify, rule 2/11, PRD, B27b's `make dev`; hosted
    phone demo: B16b's am/om sends; staging: the smoke checklist (B28), the B25a + B30 + B31 redeploy (B31's curl
    check), the day-30 Postgres, 0017, 0020–0023 (`MEDIA_HOST` placeholder), break count; paid production: B20e, KYC,
    `PRODUCT_IMAGE_HOSTS` (B29); pilot: B18 A/B, B21a knee (with B30's K); launch: B12, B16b's M1 share, the gate's
    old-row code (B25a).
  - **Waiting on others:** drop-frontend: the live client's socket log for one staging drop after B30's deploy (each
    replaced socket's rule, close code and time; pong gaps) → B30a; their sync of 0.13.33 (admin only), 0.13.34 (WS
    `postponed`'s two times required) and 0.13.35 (doc comments: the bell stops polling, shared reads go without the
    token; their 024 → `in-contract`) in one task (F59, if it hasn't started); older notes: 0.13.18 first, 0.13.19
    the bell, 0.13.20 with V5; V5 → B21's deploy; V14 → B26c, B25c; AfroMessage's sender-name approval → production
    SMS; the media host (owner, ops) → B23f (staging on a placeholder); drop-frontend's host and its /d/ forward →
    share links on staging.
  ```
- **The Done line** (README has no Done section; B25a's and B29's went in their specs): after
  `docs/tasks/B31/spec.md` line 8 ("protection, to the owner."), add:
  ```
  Plan auto-approved under the owner's standing approval (3 Dec 2026): D4 keeps "an opt-out hides it at once", so
  nothing went to the owner. Done: merged into main `<sha>` (3 Dec 2026): the bell never polls; the anonymous 200s of
  the drop lists, a drop, by-code, `/winners` and a result are shared (`public, max-age=0, s-maxage=` 5 / 10 / 30 s,
  `Vary: Authorization, Origin`) and kept per process by a bounded single-flight cache; a body that shows a mask or a
  photo is never shared. Contract 0.13.35 (answers drop-frontend's 024), no migration. make gate and make perf
  AB=main owed (BACKLOG §3).
  ```
- **BACKLOG §4 "### No task yet", at the end (after line 2183, the file's last line):** add
  ```
  - [ ] Render's edge caching for the API stays off. Turning it on (paid plans only, opt-in per service) is its own
    decision. First check how Render's edge treats `Vary: Authorization, Origin` and requests with a token (since
    0.13.35 an anonymous shared read carries `public, max-age=0, s-maxage=N`, and a token's answer `no-store`). If
    "all file types" were ever cached, a 200 with no `Cache-Control` would be kept 120 minutes by default — B31 plan
    D2, report §6 — the owner, before Render's edge caching is turned on
  - [ ] Per-request cost in `app/entrypoints/api.py`: `_route_path` and `shared_read` run twice on each request (in
    `SharedReadCache` and in `_cache_headers`). Compute them once (e.g. in the ASGI scope), and replace the
    pre-existing `_HEALTH` regex with `endswith` — B31 concurrency-clock NIT 1 (left, partly fixed), report §6 — only
    if B31's owed `make perf AB=main` (§3) shows a cost on the bid path; then the next task that changes `api.py`
  - [ ] `api_engine` (`app/entrypoints/api.py`) sets no asyncpg `command_timeout` (nor a role `statement_timeout`):
    a read on a half-open connection (a failover, a network blip after `pool_pre_ping`) hangs until TCP gives up,
    minutes. Only `/winners` has a statement limit. B31's cache bounds how long other requests wait on such a read
    (`min(lead_bound_s, N)`), not the read itself. Set a `command_timeout` on the API's engine, above the slowest
    honest read, with its 503 path — B31 concurrency-clock re-read (a note, pre-existing) — before the pilot
    (assumed), with B12c
  ```
- **BACKLOG §4 "### No task yet", the `make board` row (lines 1999–2006):** line 2006 is `  close`. Replace it with:
  ```
    close. A task branch with no commit ahead of `main` also reads as done (it counts as merged): B31 did on 3 Dec
    2026 until its plan commit. A task whose branch has no `report.md` isn't done — B31 report §6 (the lead's drift
    note)
  ```
- **BACKLOG §4 "### B12c":**
  - **The `/result` row (lines 1881–1884).** Replace with:
    ```
    - [ ] `/result` has no in-flight cap and runs more statements since 0.13.9: put it under
      `PUBLIC_LOG_MAX_IN_FLIGHT` or its own cap (a 503 + `Retry-After` in the contract first), and add a B12 load
      scenario for the result rush at a drop's end. Include a winner who shows the mask, and readers with a token: those
      results are never shared, so every such read reaches the database (B31 security-privacy NIT 4). The optional
      per-process cache is done (B31, merged `<sha>`): whole anonymous result bodies for 30 s, never one with a mask;
      concurrent misses wait for the first — B19b security-privacy MINOR 1's follow-up, report Follow-ups 1; B31
      report §6 — before the pilot (assumed)
    ```
  - **The `/config` row (lines 1879–1880).** Replace with:
    ```
    - [ ] `/config` under a saturated pool: each request still waits up to `DB_POOL_TIMEOUT_S` before it serves the last
      flags; a single-flight refill would spare the pool — B18 security-privacy (M4's nit). B31's `SharedReadCache`
      (`app/shared/shared_reads.py`) has a bounded single-flight to reuse (waiters wait at most `lead_bound_s`, then
      take over) — B31 report §6
    ```
- **BACKLOG §3:**
  - **After line 1507** (the end of B30's `make load SCENARIO=k` row; B28's first-deploy row starts at 1508), add:
    ```
    - [ ] **B31** (merged `<sha>`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1
      (`DIFF=1f2196c..9ae22b0`, run by the lead at the close): 16 changed paths, 151 of 186 slow files (2,437 of 2,981
      slow tests: the change to `tests/_api.py` reaches every suite built on the rig). Ran instead: B31's §1 row.
      Command: `make gate DIFF=<sha>^1..<sha>`, or extend the quiet slot to `make gate DIFF=c6e974d..<sha>`. AC power,
      `make dev` stopped, alone — B31 report §3 — before the demo
    - [ ] **B31** (merged `<sha>`): `make perf AB=main` **required, owed**. Perf path: `app/entrypoints/api.py`.
      `_cache_headers` reads the shared-read table on every answer, a bid's included, and `SharedReadCache` sits in
      front of every route while `PUBLIC_READ_CACHE_BYTES` > 0 (the default, 4 MiB). 6 perf tests:
      `test_b09d_flood.py` ×2, `test_bid_perf.py::test_bid_http_p95_reported`, `test_bid_wallet_wait.py` ×3.
      Expected: a method check and a path-prefix test per request outside the table, so the bid's p95 stays in line
      with main. **Reusing the A/B:** the quiet slot's `make perf AB=788b43c` on main after `<sha>` reaches these
      tests too (assumed: it runs every perf test, as B30's row says). A neutral result closes this row; otherwise
      `make perf AB=<sha>^1`. If it shows a cost: §4 No task yet's `_route_path` row. AC power, `make dev` stopped,
      alone, after the gate — B31 report §3, §6 — before the demo
    ```
  - **After line 1471** (the end of B30's staging-deploy row), add:
    ```
    - [ ] **B31, at its staging deploy** (no migration; the API's code only; `PUBLIC_READ_CACHE_BYTES` isn't in
      render.yaml, so the 4 MiB default applies). After the API's redeploy, run
      `curl -sD - -o /dev/null https://drop-staging-api-n5km.onrender.com/v1/drops?status=results`. It should show
      `cache-control: public, max-age=0, s-maxage=5` and still `cf-cache-status: DYNAMIC`; a HIT would mean a shared
      cache in front after all (stop and tell the lead). A second read within 5 s carries `age`. Goes with the B25a +
      B30 redeploy — B31 report §6 — closes at the owner's check
    ```
- **BACKLOG §2, the drop-frontend sync row (lines 923–933).** Replace with:
  ```
  - [ ] drop-frontend syncs contract 0.13.33 (B29, merged `cbdc5a9`: admin only), 0.13.34 (B25a, merged `444bb93`,
    after B29's 0.13.33) and 0.13.35 (B31, merged `<sha>`) in one task (README's F59; if it has started, 0.13.35 in
    the next). Not breaking. WS `postponed.startAt` and `postponedFromStartAt` become required strings: every
    `postponed` is an admin's move (the drop stays SCHEDULED; show the new countdown). Drop the "no `startAt` = the
    gate's stop and refund" branch, and give every fixture and mock that builds a `postponed` both times. POSTPONED
    stays in `DropStatus`, `DropResult.status`, the results list and `/me/drops` for old drops only (staging has
    some: keep rendering them); no copy may promise a postpone or refund for too few players. **Admin (V14):**
    publish, admin create's `startAt` and a postpone's new start need 15 minutes (30 before);
    `guardrail.registration_after_funding_gate` is gone; `minRegistrations` decides nothing (required until B25c).
    Marks table: B25a's five rows go (B21h 1, B23f 1, B25c 2, B26c 4 stay). Their ADR-019 note "the funding gate is
    checked at the start" is history. **0.13.35** (doc comments only and WS `registered`'s description; no type
    change, no mark added or removed; answers their request 024 → front matter `in-contract`, then `synced`). The bell
    reads `unreadCount` on return (they use 30 s away) and after the user's own actions, never on an interval. The
    drop lists, Detail, by-code, `/winners` and a result go without the token: the saving comes only from reads sent
    without one. `/result` keeps the token only where `mine` or `refundedSantim` is needed. Take "joined" from
    `GET /me/drops` (or `GET /drops/{dropId}/me`). A shared answer may be up to N s old (5 / 10 / 30): in the live
    room a LIVE drop's `deadlineAt` counts down from the socket. Never take the clock offset from a shared read's
    anonymous answer. Write no "within N seconds" copy for the mask: an answer that shows it is never shared. They
    get `Vary: Authorization, Origin`, not 024's `Vary: Origin` (nothing to do). WS `registered`: trust
    `GET /drops/{id}` with a token. **Retires:** the gate branch, the bell's 60 s interval. **Deploy:** none on their
    side — CHANGELOG 0.13.34 and 0.13.35, B25a report §6 item 6, B31 report §6 — before V5/V3/V8 read a postponed
    drop
  ```
- **BACKLOG §1, a new row after line 529** (B30's row ends there; `## 2.` is at 530):
  ```
  - [ ] **B31** — reviews on `7f655fd`, read-only (they ran alongside the slow files; no reviewer ran tests):
    security-privacy 0 BLOCKER, 0 MAJOR, 2 MINOR, 5 NIT (no protection weakened: a body that shows a mask or a photo
    is never shared, so nothing went to the owner); contract-keeper 0, 0, 4 MINOR, 7 NIT; concurrency-clock 0,
    1 MAJOR, 4 MINOR, 7 NIT. Fixes in `9ae22b0`; re-read by concurrency-clock on 3 Dec 2026: MAJOR 1 closed; its
    three MINORs (a takeover stampede, a late store evicting a fresher entry, a bound not capped at N) and its NIT
    (the key not normalised) fixed in `d47cabe`, not re-read again. Concurrency MAJOR 1: a stuck leader held every
    anonymous read of its key. Now waiters wait at most `lead_bound_s` (5 s), and the next request takes over a read
    older than that; plan §8 is corrected. Also fixed: concurrency MINORs 1–4, NITs 2, 3, 5, 6 and NIT 1 in part;
    security MINOR 1 (the answer is held until whole, stored and the waiters released before it is sent), MINOR 2
    (a contract test walks the five reads' 200 schemas for personal fields, and the cache never keeps a body that
    shows one), NITs 1–5; contract MINORs 1–4, NITs 1–4, 6, 7. Runs: `make check` 4,824 passed, 1 skipped on
    `7f655fd`. By hand: mypy (677 files), contract drift and bandit, all clean. Slow files by file on `7f655fd`:
    `test_b31_shared_reads.py` 4 passed, 10 more files 119 passed. On `9ae22b0` (the review fixes): `make check`
    4,853 passed; 12 slow files 124 passed. Rebased onto main `d460120` (B30): `make check` 4,884 passed, contract
    drift OK, `test_b31_shared_reads.py` + `test_drops_api::test_cache_headers` 5 passed. On `d47cabe` (the re-read
    fixes): `make check` 4,896 passed; 4 slow files 81 passed. Merged `<sha>`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open. Left:
    concurrency NIT 1's rest (`_route_path`/`shared_read` computed twice, the `_HEALTH` regex: §4 No task yet, after
    the perf); NIT 4 (HEAD isn't served from the cache, plan D8); contract NIT 5 (FastAPI's GET routes answer HEAD
    with 405, so AC1's "or HEAD" is moot; harmless); concurrency NIT 7 (the cache helps only reads sent without a
    token) told to drop-frontend (§2)
  ```
- **The line for drop-frontend's PM:** "drop-backend contract 0.13.35 (B31, merged `<sha>`, 3 Dec 2026; a patch, not
  breaking: doc comments only, plus WS `registered`'s description). Your request 024 is answered: move its front
  matter to `in-contract`. A: the bell reads `unreadCount` on return and after the user's own actions, never on an
  interval. B: the anonymous 200s of the drop lists, Detail, by-code, `/winners` and a result send `public,
  max-age=0, s-maxage=N` (5 / 10 / 30 s). They send `Vary: Authorization, Origin`, not `Vary: Origin`, which leaves
  nothing for you to do. The saving comes only from reads sent **without** the token: the server's cache and
  `s-maxage` never touch a token request. Keep the token on `/result` only where you need `mine` or
  `refundedSantim`. C: take "joined" from `GET /me/drops`. D: a shared answer may be up to N s old (in the live room,
  count `deadlineAt` down from the socket); an answer that shows a mask is never shared, so write no 'within N
  seconds' copy for it. Never take the clock offset from a shared read's anonymous answer. Sync 0.13.35 with 0.13.33
  and 0.13.34 in one task if F59 hasn't started. Staging serves this once the owner redeploys the API."
- **Drift the lead found:**
  - `docs/tasks/B31/spec.md` Status: still says "proposed". The Done line above fixes it.
  - README line 27 says "contract 0.13.34" and line 60 says "their 024 → B31". The Next up text above fixes both.
  - `docs/tasks/B30a/spec.md` line 8, "**Depends on:** B30 (merged `<sha>`)": the placeholder should be `de36489`.
  - BACKLOG §3 line 1491, B30's gate row: "`make gate DIFF={M}^1..{M}`" should be `DIFF=de36489^1..de36489`.
  - BACKLOG §3 still has 5 ticked rows from 28 Nov 2026 (lines 976, 1098, 1516, 1523, 1529), from tasks that are
    merged. Earlier closes kept them as the owed-run block's record, and other rows cite "the block above". Left as
    they are; remove them only with those citations.
  - Not drift on main: `make board` run from this worktree reads the README at `1f2196c` (so its Next is B30 part a),
    and it can't find drop-frontend (BACKLOG's `make board` row already covers that).

## Next up

**Next (the lead's pick): B25d.** It makes the database refuse an `ENTRY_FEE_REFUND` unless the drop is CANCELLED
(0024, a `BEFORE INSERT` trigger on `ledger_entries`; S, ~45 min + gates; `ledger_entries` is a bid-transaction
table, so every perf test is owed, B13d). First its spec has to be written from BACKLOG §4's B25d row: the board
won't list B25d until it has one. Why: once the owner merges B31 (the first ask), nothing is open. Every feature
left waits on something outside: B26c and B25c on V14, B23f on the media host, B21j on the owner's D1, B30a on the
B30 deploy and drop-frontend's socket log, B16f on something that reads delivery state. So README's order since B30's
close stands: B25d is money hardening before the pilot (rule 5) with no outside wait. Then B30a once its waits clear,
and B12c (split at its scope). Alongside, in its own session: B21j once D1 is answered (its contract is 0.13.36 now).
Never run two perf runs at once.
