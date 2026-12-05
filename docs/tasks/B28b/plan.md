# B28b — plan: a request-body cap in the app (Render staging)

**auto-approved** (chain mode, `/task B28b auto`; the owner's "Yes, start both", 5 Dec 2026; standing approval
of 27 Nov 2026: the recommended answers below). Branch `task/B28b` from main `f140824`.

## What
One ASGI middleware, `BodyCap`, in `app/entrypoints/api.py` next to the other guards. It refuses a request body
over the contract's numbers with 413 `VALIDATION` before routing, so before any dependency (token, consent,
Idempotency-Key):
- 16 KiB (16,384 bytes) on every path but the admin ones and the webhook, 64 KiB (65,536) on `/v1/admin…`, raised
  to 128 KiB (131,072) after the report, on the owner's word (doc conflict 4). The
  webhook (`/v1/webhooks/telebirr/payment`) is left to its own rule (8 KiB, 400, rate-limited, evidence kept).
- `Content-Length` over the cap: 413 at once. The app isn't called and no byte of the body is read.
  `Connection: close`, so uvicorn doesn't drain the rest.
- `Content-Length` within the cap that frames the body: the request goes on untouched. That means only one, all
  digits, and no `Transfer-Encoding` beside it. uvicorn (h11 and httptools) frames the body by it, so the body can't
  carry more. Bids take this path.
- Otherwise (chunked, or no `Content-Length`): the body is read here first, to its end or to the first message that
  takes it past the cap (then 413, `Connection: close`). At most that one message past the cap is read. It is as
  large as the server read it (up to 256 KiB with uvloop) and held only until the answer. Read whole, the messages
  are handed to the app as they came, then the server's own `receive` takes over.

## Decisions (recommended answers taken)
- **D1, where: a middleware ahead of routing, not `JsonRequest`.** FastAPI reads `request.body()` (not `json()`) for
  every route with a body parameter, before its dependencies. It never reads the body of a route without one
  (`POST /auth/logout`, `/live/ticket`, a 404 or 405). `registrations/router.py:45` also calls `request.body()`
  itself. A cap in `JsonRequest` would need `body()` overridden and still couldn't refuse by `Content-Length`
  "at once" on those routes. One middleware covers every path, the 404s and 405s, and a later route that reads
  the stream itself. Non-JSON routes: none. Every `/v1` route is a `JsonRoute` (B09j), there's no multipart or upload
  route (B23f is later), and the only stream reader is the webhook, which is excluded.
- **D2, where in the stack:** inside `RawPathGuard` and `SurfaceGuard`, outside `SharedReadCache` and the app. A
  path a guard refuses stays 404 whatever its size, and the cap is picked from a path the guards already passed:
  plain, on this process's surface. CORS, `ResponseHeadersMiddleware` and `RequestIdMiddleware` stay outside it,
  so the 413 is readable cross-origin and carries `no-store`, `X-Server-Time` and `X-Request-ID`.
- **D3, by path, not only by surface.** The admin test is `SurfaceGuard`'s (`_is_admin` on the route path).
  A public process applies only the 16 KiB. An admin process applies 64 KiB to its admin paths (`/healthz` is a
  GET). `API_SURFACE=all` (dev, test) applies each path's own number, as the two ingresses would.
- **D4, a body without a framing length is read before routing**, up to the cap. A first draft counted bytes in
  the app's `receive` instead, and swapped the app's answer for the 413. That draft missed a route that never reads
  its body (`POST /live/ticket`, a 404): a chunked body there reached the route's dependencies. Reading first gives
  every route the same 413 before any dependency. It needs no exception through FastAPI's body read and no answer
  swap. FastAPI holds a body route's whole body anyway. The only stream reader, the webhook, is excluded. The cost
  is nil for a framed body, which goes on untouched.
- **D5, the answer:** `ProblemError(VALIDATION, 413, "the request body is over <cap> bytes", close=True)` as
  problem+json. It quotes no body byte (review F4's rule). Same `type`, `title`, `status` and `code` as nginx's
  (`problems.conf`), plus `detail`, `X-Request-ID`, `X-Server-Time`, CORS, and `Connection: close`. The plan
  said "no log line: uvicorn's access line records the 413". That was wrong: deployed processes run with
  `--no-access-log`. Security review m3 is fixed with `body_cap.refused`, a warning at most once a minute per
  process, with the count and the cap only.
- **D8 (security review m1): no answer leaves a body unread on a kept connection.** The guards' 404 and a CORS
  preflight answer outside `BodyCap`; they now carry `Connection: close` when the request declared a body. The
  webhook is exempt for `POST` only: another method on its path is capped, so its 405 never leaves a body unread.
- **D6, settings:** `PUBLIC_MAX_BODY_BYTES` (16,384) and `ADMIN_MAX_BODY_BYTES` (65,536; 131,072 after doc conflict 4), `Field(ge=1024,
  le=1_048_576)`. In staging and production (any env but dev and test: fail closed) each must be exactly the
  contract's number:
  - below it, the API refuses what the contract accepts and nginx passes;
  - above it, staging misses the contract's 413, and production's second line would be looser than its first.

  Dev and test may set others. Render's defaults stand, so `render.yaml` and the runbook's environment table are
  unchanged. The backlog's `REFRESH_RETRY_WINDOW_S` row stays where it is, as the lead advised.
- **D7, contract 0.13.42** (after B33's 0.13.41; told B33's session). Descriptions only: the ingress paragraph
  says the API answers the same 413 itself, before any check, wherever no ingress stands, and behind one as a
  second line. It says how the API's answer differs from the ingress's. No operation, schema, `ErrorCode`, WS or
  golden change. If B28b reaches main before B33, /pm renumbers it to 0.13.41 (or holds it).

## Acceptance criteria → tests
| # | Criterion | Test(s) |
|---|---|---|
| 1 | Over the cap by `Content-Length` → 413 at once, nothing read, app not called (public, admin, a 404 path) | `tests/unit/test_b28b_body_cap.py::test_content_length_over_the_cap_is_413_at_once` |
| 1 | Chunked: stops at the first message past the cap, never reads further; the app isn't called | `::test_a_streamed_body_stops_at_the_first_chunk_past_the_cap`, `::test_a_length_that_frames_nothing_is_counted` |
| 1 | At the cap → accepted, read whole; a framed body goes on untouched | `::test_at_the_cap_a_streamed_body_is_read_whole`, `::test_a_framed_body_within_the_cap_goes_through_untouched`, `::test_public_at_the_cap_reaches_the_route`, `::test_a_disconnect_mid_body_reaches_the_app_as_it_came` |
| 1 | Public surface, by length and chunked, with no token and a valid one, on a body route and a route without a body | `::test_public_over_the_cap_is_413` (path × how × token), `::test_a_valid_token_under_the_cap_reaches_the_dependency` (the same token under the cap: 503 from the closed database) |
| 1 | The 413's shape and headers | `::test_the_413_is_the_apis_answer` |
| 1 | Admin surface 64 KiB, no token and a valid admin token; at the cap → the route's own answer | `::test_admin_over_the_cap_is_413`, `::test_admin_at_the_cap_reaches_the_route` |
| 1 | `all` takes each path's number; a guard's 404 comes first; the middleware's place and settings | `::test_all_takes_each_paths_number`, `::test_a_path_a_guard_refuses_stays_404`, `::test_the_cap_sits_inside_the_guards` |
| 1 | A real uvicorn (h11, httptools): the 413 before any body byte is sent, the socket closed; a chunked body cut at the cap | `tests/integration/test_b28b_body_cap_socket.py::test_length_over_the_cap_is_answered_before_the_body`, `::test_a_chunked_body_is_cut_at_the_cap` |
| 2 | The webhook keeps its own rule | `::test_the_webhook_is_left_to_its_own_rule`, `::test_the_webhook_route_keeps_its_answer` + the webhook's files green: `tests/unit` webhook tests, `tests/integration/test_payment_webhook.py`, `test_b09_review_webhooks.py`, `test_b09d_storage.py`, `test_b09d_socket.py` |
| 3 | Settings and their bounds | `::test_the_caps_default_to_the_contracts_numbers`, `::test_staging_and_production_take_only_the_contracts_numbers`, `::test_dev_and_test_take_others_within_bounds` |
| 3 | The contract and the app agree | `tests/contract` (drift, version; `test_b17_v2_contract.py` keeps 0.13.40's sentence), `tests/contract/test_b28b_contract.py` (the paragraph's numbers are the settings'), `tests/unit/test_api_surface.py` (contract version), `make check` |
| 3 | The runbook row is corrected | review (docs) |

## Files
- `app/entrypoints/api.py`: `BodyCap` (its `cap_of` per path), `OWN_BODY_CAP`, `_framing`, `_read_up_to`,
  `_replayed`, `_too_large`, wired in `create_app`.
- `app/shared/config.py`: the two settings and the staging/production guard.
- `contracts/openapi.yaml` (0.13.42, the ingress paragraph), `contracts/CHANGELOG.md`.
- `docs/runbooks/render-staging.md`: the "What is different from production" row.
- `tools/selection.py`: the `api.py` comment names `BodyCap` (the file is already on the HTTP stack).
- `tests/unit/test_b28b_body_cap.py` (new), `tests/integration/test_b28b_body_cap_socket.py` (new, slow: a
  real uvicorn, no database), `tests/contract/test_b28b_contract.py` (new), `tests/meta/timed_in_verify.py`
  (the socket test's guard and bounds).
- No migration, no golden, no flag, no money path, no lock, no dependency. One clock read in app code:
  `time.monotonic` for the refusal log's once-a-minute throttle (D5). It is never a deadline and not auction
  logic (rule 2).

## Backlog rows
Taken: none. B28a §6 item 4 is this task. Left: `REFRESH_RETRY_WINDOW_S`, because the env table isn't touched. Also
left: B12a (the stall meter), B12b (`/docs` off, CF-Connecting-IP, CORS on the ingress's answers), the encoded-path
400, and the socket cap.

## Gates (the owner's standing word, 27 Nov 2026)
- Run here: `make check`, the task's two files, and by file `tests/unit/test_api_surface.py`,
  `test_api_headers.py`, `test_json_body.py`, the webhook's unit and slow files above, `tests/contract`, and
  `tests/meta/test_b13_gate.py`.
- Owed (BACKLOG §3): `make gate`, and `make perf AB=main`. `api.py` is the HTTP stack, and every bid now passes one
  more ASGI layer: a path fold and a scan of its headers, then the request untouched. `make verify` runs only at the
  owner's word.
- Review: security-privacy and contract-keeper.

## Doc conflicts (listed, not silently resolved)
1. The contract says the ingress's own answers carry no `X-Request-ID`, and since 0.13.40 that staging has none
   of them. The API's 413 carries `X-Request-ID` and `X-Server-Time`. The patch says so (spec scope 3 asks for it).
2. The webhook: the contract (its operation) and criterion 2 keep the API's 400 over 8 KiB. A general 16 KiB cap
   would turn a webhook body over 16 KiB into 413 on staging, so the webhook path is excluded (D1, D3).
3. `render-staging.md` says "No request-body limit". Corrected here (in scope).
4. (Found during the work: B33's session relayed the project lead's note.) The contract's 64 KiB admin cap is
   production's nginx limit since B12. `AdminProductCreate`'s maxima (B29) can exceed it. Measured on valid bodies,
   every field at its maximum, compact JSON:
   - all-ASCII text with 12 image URLs of 2,048 characters: 39,459 bytes;
   - Amharic as raw UTF-8 (what `JSON.stringify`, Postman and httpx send): 68,179 bytes with those URLs, 44,803
     with 100-character URLs;
   - Amharic `\u`-escaped: 87,883 bytes even with short URLs.

   B33's kit items add about 4–6 KB. This predates B28b, and B28b doesn't resolve it silently. It keeps the
   contract's number (the spec's rule) and leaves it as a follow-up for the lead and the owner: raise the admin cap
   in nginx, the contract and `ADMIN_MAX_BODY_BYTES` (128 KiB covers every raw-UTF-8 worst case, items included),
   or have the contract say a product body must fit the admin cap. A realistic product body is a few KB.
   **Decided (the owner, 5 Dec 2026, "decide the best", after the report):** 128 KiB on the admin surface, in nginx's
   admin template, the contract (0.13.42) and `ADMIN_MAX_BODY_BYTES`. Under 64 KiB the API refused valid product
   bodies, and a contract note wouldn't have fixed that. The security re-read was fine with it. 4-byte text at every
   maximum is 83 KB in raw UTF-8, B33's items add about 6 KB, and 128 KiB holds both
   (`test_a_product_at_every_maximum_fits_the_admin_cap`). The public cap stays at 16 KiB.

## Risks
- Keep-alive: a refusal leaves the body unread. `Connection: close` on every 413 (S2-14), proven on a real uvicorn.
- Perf: one more layer per bid. Measured by the owed `make perf AB=main`. The cost is a path fold and a header
  scan.
- A body without a framing length waits to be read whole (≤ the cap) before routing. A client that dribbles one
  holds its request as long as it would have held a body route's read before. No route streams a request body but
  the webhook, which is excluded.

## Owner decisions
None (the contract's numbers). Coordination: the version order with B33 (D7).
