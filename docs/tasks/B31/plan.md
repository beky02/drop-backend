# B31 plan — lighter client load: the bell without a poll, shared public reads

**auto-approved** (`/task B31 auto`, started by /pm with the owner's "Start B31", 3 Dec 2026). The D-answers in §2
are the recommended ones (the project-lead's scope brief and this plan), taken under **the owner's standing approval
(27 Nov 2026)**. The one point the spec sends to the owner if it weakens a protection (item 3, the mask's opt-out
under `s-maxage`) is answered here by **D4, which keeps "an opt-out hides it at once" true**: a body that shows a
mask or a photo is never shared. So no protection is weakened and nothing waits on the owner; security-privacy
reviews D4 all the same.

Branch `task/B31` from `main` `1f2196c` (contract 0.13.34, migration head 0023). Contract **0.13.35** (patch, not
breaking: descriptions and response headers only; B21j also plans 0.13.35 but hasn't started, so whichever lands
second takes 0.13.36; B30 changes no contract file). **No migration**, no golden file, no `ErrorCode`, no flag, no
money path, no lock, no new deadline. Answers drop-frontend's contract request **024** (their `c9df15ca`).

**Gates** (the owner's rule of 27 Nov 2026: no `make gate` / `make perf` / `make verify` for now): `make check`, this
task's new and changed test files, and by file the slow tests the change reaches (§6). `make gate` and
`make perf AB=main` are **owed** (BACKLOG §3): `app/entrypoints/api.py` is a perf path (`_cache_headers` runs on
every answer, a bid's included, and the new middleware sits in front of every route). Reviews: contract-keeper
(0.13.35, the departure from 024 B's `Vary`), security-privacy (shared bodies, D4, the token rule, the cache's
memory bound against user-chosen keys), concurrency-clock (the cache's single-flight under asyncio, stale
database-clock fields served for N s).

## 1. What changes
- **The bell (spec item 1, 024 A).** `GET /me/notifications` stops asking for a 60-second poll: read `unreadCount`
  when the app comes back into view after being away and after the user's own actions that can change it, never
  on an interval. Contract text only.
- **Shared public reads (spec item 2, 024 B, C).** The anonymous 200s (no `Authorization` header at all, the auth
  dependency's own test) of `GET /drops`, `GET /drops/{dropId}`, `GET /drops/by-code/{code}`, `GET /winners` (any
  `q`, `cursor`) and `GET /drops/{dropId}/result` go out `Cache-Control: public, max-age=0, s-maxage=<N>` with
  `Vary: Authorization, Origin`, instead of no `Cache-Control` (the drop reads today) or `no-store` (`/winners`,
  `/result` today). Everything else stays as it is: a token's answer, every error, every other path → `no-store`.
  `isRegistered`'s description points token-less clients to `GET /me/drops`.
- **The in-process cache (spec item 2's plan question).** No shared cache is in front of the API (D2), so this
  process keeps each shared body for its N seconds: `app/shared/shared_reads.py` `SharedReadCache`, an ASGI
  middleware inside the guards and CORS. A burst of the same anonymous read (the close's result reads, a tab's
  list) costs one database read per key per N seconds.
- **Privacy (spec item 3, 024 D).** A body that shows a `winnerPhoneMask` (or, from B23f, a `deliveryPhotoUrl`)
  is never shared: `/winners` and `/result` send `no-store` themselves for it, the middleware keeps a route's own
  `no-store`, and the cache never keeps it (D4). The contract says a shared answer may be up to N s old (counts,
  statuses, a handle), and that an opt-out still hides the mask at once.

## 2. Decisions (recommended answers, the owner's standing approval)
- **D1 — one branch, no split.** The lead proposed B31a for the cache. /pm's brief puts the cache in B31 when no
  shared cache is found (D2), and it is the only part that saves anything on Render or in production as
  configured. Size L (~3 h).
- **D2 — no shared cache in front of the API.** The lead's probe of staging (3 Dec 2026): an anonymous
  `GET /v1/drops?status=results` came back `server: cloudflare`, `cf-cache-status: DYNAMIC`, no `Age`. Render's
  docs: edge caching for web services "is not available for free web services", is opt-in per service on paid
  ones, and needs `public` with `max-age` or `s-maxage` above 0. Production's nginx ingress has no `proxy_cache`
  for the API. So `s-maxage` alone saves nothing today: the in-process cache does. **A latent hazard this fixes:**
  with no `Cache-Control`, Render's edge (if it were ever enabled for all file types) caches a 200 for 120 minutes
  by default; today's anonymous drop reads carry none. Enabling Render's edge caching later is its own decision
  (it is unclear whether it honours `Vary`): a BACKLOG §4 row.
- **D3 — N per route:** 5 s for the drop lists, a drop and by-code (`joinOpen`, `status`, counts move; the lead:
  keep these at 5 s or less), 10 s for `/winners`, 30 s for `/result` (every 200 is a drop that is over; AWARDED
  still moves to FULFILLED/FORFEITED, which may show up to 30 s late). The contract gives the values and says they
  may change without a contract bump, never above 60 s.
- **D4 — a body showing a mask or a photo is never shared (the lead's recommended option).** `public_log/service.py`
  `shareable(body)`: no `winnerPhoneMask` and no `deliveryPhotoUrl` that isn't null, in the body or any item. The
  `/winners` and `/result` routes answer `Cache-Control: no-store` when it is false; `ResponseHeadersMiddleware`
  keeps a route's own `no-store` (today it overwrites every route's `Cache-Control`); the cache stores only a 200
  the route sent without a `Cache-Control` of its own. So an opt-out hides the mask at once (the contract's promise
  stays as it is), and only an opt-in may wait up to N s to appear. Masks are opt-in and off by default, so most
  pages stay shared. This also meets B19b security MINOR 1's "never the mask" (BACKLOG B12c row).
- **D5 — `Vary: Authorization, Origin` stays** on all five reads, both answers (024 B asks for `Vary: Origin`). With
  `Authorization` in it, a shared cache never answers a token request from the anonymous body, nor the reverse;
  drop-frontend is told (§7 of the report).
- **D6 — the token rule is uniform:** any `Authorization` header → `no-store`, never answered from the cache and
  never stored, `/winners` included (it ignores the token, but one rule is simpler to review, and 024 asks for
  "requests without an Authorization header"). A bad token's 401/403 stays (the routes run as before).
- **D7 — prose, not declared headers.** The rule in `info.description` gives the header and the N values (as for
  the drop reads today). A declared `const` header (as `/config`'s) would pin N into the contract, and the header
  depends on the token. A fast contract test checks that the rule names every shared read with its N (§5, AC9).
- **D8 — the cache's design.** An ASGI middleware added first in `create_app` (innermost: inside `RawPathGuard`,
  `SurfaceGuard`, CORS, the response headers and the request id, so a refused path never reaches it, and every
  answer from it gets its own CORS origin, `X-Server-Time`, `X-Request-ID` and `Cache-Control` on the way out). One
  route table (`SHARED_READS`: route regex → N) serves both `_cache_headers` and the cache. Key: the route path and
  the raw query string. Only `GET` (HEAD, other methods, a path not in the table, any request with an
  `Authorization` header pass straight through). Stores only a complete 200 without a route `Cache-Control`;
  headers are copied before they are sent on (CORS adds its own to the same list). Fresh for N s from the
  request's start; a replay carries `Age` (whole seconds), so a shared cache added later can't stretch the lag past
  N. **Single-flight:** concurrent misses of one key wait for the first request; if it ends without a storable
  answer (an error, a 409, a body with a mask), or raises, or is cancelled, they are released and each runs on its
  own. **Bounded:** `PUBLIC_READ_CACHE_BYTES` (default 4 MiB, `0` turns it off and the middleware isn't added),
  keys and bodies counted, least recently used out first; a body over an eighth of the bound isn't kept. The clock
  is injected (monotonic seconds by default); tests pass their own (B13a).
- **D9 — tests' settings.** The integration rig (`tests/_api.py` `api_settings`) turns the cache off, so the suites
  that read after a write stay exact; this task's own cache tests turn it on. Processes started from the environment
  (`tests/_stack.py`: smoke, e2e, load, chaos) keep the default, on, as a deployment does; none of them reads a
  public drop anonymously after a write (`tests/load/_clients.py` only bids).
- **D10 — the `X-Server-Time` rule** ("never take the offset from `GET /config`") names the shared reads'
  anonymous answers too: a shared cache could hand them out with an old header. (This process adds the header after
  its own cache, so its answers carry the current one.)
- **D11 — board files.** README's Next up and BACKLOG aren't edited on this branch (B30's branch edits README too):
  the report's §7 lists the board changes for /pm.

## 3. Owner's decisions
None. D4 keeps the opt-out promise, so the spec's item 3 has nothing to bring to the owner unless security-privacy
finds that D4 still weakens a protection; then the task stops and asks.

## 4. Doc conflicts (listed, not picked silently)
1. **024 B's `Vary: Origin`** vs the contract (line 162) and `api.py`'s `Vary: Authorization, Origin`: D5 keeps
   `Authorization`; told to drop-frontend.
2. **"An opt-out hides it at once"** (`DropResult.winnerPhoneMask`, `Winner.winnerPhoneMask`) vs spec item 3 and
   024 D's "within N seconds": D4 keeps "at once" true; the contract's sentence stays, and 024 D's lag sentence is
   written for counts and statuses, with the mask's rule beside it.
3. **B19b security MINOR 1's "never the mask"** (BACKLOG B12c) vs caching whole `/result` bodies: D4 meets it.
4. **`docs/v2-joint-plan.md` V9** says "refetch on focus and every 60 s": the contract (0.13.35, from the spec the
   owner started) supersedes it. The joint plan is a dated plan that later tasks haven't edited (B25a didn't); left
   as it is, named here and in the CHANGELOG.
5. **The `X-Server-Time` rule** names only `/config` as possibly cached: D10.

## 5. Acceptance criteria → tests
| # | Criterion | Test(s) |
|---|---|---|
| AC1 | Each shared read's anonymous 200 (GET or HEAD) is `public, max-age=0, s-maxage=N` with `Vary: Authorization, Origin`, N per D3 | `tests/unit/test_api_headers.py::test_shared_reads_anonymous_200` |
| AC2 | With any `Authorization` header, or any status but 200, a shared read is `no-store` with the same `Vary`; other paths, writes and a refused path stay `no-store`; `/healthz` and `/config` unchanged | `test_api_headers.py::test_shared_reads_with_a_token_are_private`, `::test_shared_read_errors_are_no_store`, `::test_other_paths_are_never_shared`, `::test_a_write_is_never_shared`, existing `/config` tests |
| AC3 | A route's own `no-store` wins over the shared header | `test_api_headers.py::test_a_routes_no_store_wins` |
| AC4 | A body that shows a mask or a photo is never shared, and an opt-out hides the mask at once with the cache on | `tests/unit/test_shared_reads.py::test_shareable`; `tests/integration/test_b31_shared_reads.py::test_a_mask_is_never_shared` (slow) |
| AC5 | A cached (shared) body never carries a per-user field; a token request is never answered from the cache, either order | `test_b31_shared_reads.py::test_drop_reads_never_share_is_registered`, `::test_result_never_shares_mine` (slow) |
| AC6 | A burst of anonymous reads of one key reaches the route once; a leader without a storable answer, raising or cancelled releases its waiters, which each run | `test_shared_reads.py::test_a_burst_reads_once`, `::test_waiters_run_after_a_non_200`, `::test_waiters_run_after_the_leader_raises`, `::test_waiters_run_after_the_leader_is_cancelled` |
| AC7 | Fresh for N s on an injected clock, then read again; a replay carries `Age` | `test_shared_reads.py::test_fresh_for_n_seconds`, `::test_age_on_a_replay` |
| AC8 | Bounded: least recently used out past the byte bound; a body over an eighth isn't kept; `0` adds no middleware | `test_shared_reads.py::test_bounded_by_bytes`, `::test_a_large_body_is_not_kept`, `test_api_headers.py::test_cache_off_adds_no_middleware` |
| AC9 | Only anonymous GETs of the table's paths are cached: HEAD, a token, another path, a non-200, a route `Cache-Control` pass through; the query string is part of the key | `test_shared_reads.py::test_what_is_never_cached`, `::test_query_string_is_part_of_the_key` |
| AC10 | Through the whole app: a replay gets its own CORS origin, `X-Request-ID`, `X-Server-Time` and the shared `Cache-Control`; a token request runs the route | `test_api_headers.py::test_a_replay_gets_fresh_outer_headers` |
| AC11 | The contract: the bell never polls; the `Cache-Control` rule names every shared read with its N (the code's table); `isRegistered` points to `/me/drops`; the lag and mask sentences; 0.13.35 | `tests/contract/test_b31_contract.py` (fast); contract-keeper |
| AC12 | Existing header tests follow the new rule | `tests/integration/test_drops_api.py::test_cache_headers` (updated, slow), `test_api_headers.py` (updated) |

## 6. Files
- `contracts/openapi.yaml` (0.13.35: the `X-Server-Time` and `Cache-Control` rules, `/me/notifications`, the five
  reads' descriptions, `DropSummary.isRegistered`, the two `winnerPhoneMask` descriptions), `contracts/CHANGELOG.md`.
- `app/shared/shared_reads.py` (new): `SHARED_READS`, `shared_max_age`, `has_authorization`, `SharedReadCache`.
- `app/entrypoints/api.py`: `_cache_headers` from the table, a route's `no-store` kept, the middleware added first
  when `PUBLIC_READ_CACHE_BYTES` > 0.
- `app/shared/config.py`: `public_read_cache_bytes`. `.env.example`: the setting.
- `app/modules/public_log/service.py` (`shareable`), `app/modules/public_log/router.py` (`/winners`, `/result`:
  `no-store` when not shareable; the module docstring).
- Tests: `tests/unit/test_shared_reads.py` (new), `tests/unit/test_api_headers.py`, `tests/contract/test_b31_contract.py`
  (new), `tests/integration/test_b31_shared_reads.py` (new, slow), `tests/integration/test_drops_api.py`,
  `tests/_api.py` (the cache off in the rig).
- Slow tests run by file: `test_b31_shared_reads.py`, `test_drops_api.py`, `test_public_log_api.py`,
  `test_b23a_winners_api.py`, `tests/contract/test_b23a_responses_match_contract.py`.

## 7. Backlog rows taken
- BACKLOG B12c row "`/result` has no in-flight cap … optionally a per-process cache of (`bidderCount`, cancel
  time) by drop id … never the mask": its optional cache is taken (whole anonymous result bodies, 30 s, never one
  with a mask). The cap, its 503 contract change and the result-rush load scenario stay in B12c.

## 8. Risks
- **Perf path.** `_cache_headers` and the new middleware run on every request: the bid's path pays a method check
  and a path prefix test (no regex unless the path starts with `/v1/drops` or `/v1/winners`). Measured by
  `make perf AB=main`, owed.
- **Stale display fields.** `joinOpen`, `status`, `deadlineAt`, counts may be up to N s old in a shared answer.
  Display only: the join and every bid decide on the database clock (rule 2). The live room reads the socket.
- **Memory.** User-chosen keys (`q`, `cursor`, junk query parameters) can churn the cache; the byte bound caps it,
  and churn only falls back to today's database reads.
- **Coalescing a slow leader.** Waiters wait as long as the leader's own read (bounded by the pool timeout and,
  on `/winners`, the statement limit); they take no pool connection while they wait. *Corrected after review
  (concurrency-clock MAJOR 1): only the pool checkout and the connect are bounded, not the read itself (a
  half-open connection can hang for minutes). The waiters now wait at most `lead_bound_s` (the API passes
  `DB_POOL_TIMEOUT_S + DB_CONNECT_TIMEOUT_S + 1`), and a read older than that no longer holds new requests.*
- **Load and chaos runs** start processes with the cache on (the default). None reads a public drop anonymously
  after a write today; a future one must turn it off (`PUBLIC_READ_CACHE_BYTES=0`) or allow N s.
