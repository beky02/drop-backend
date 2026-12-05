# B28b — plan: a request-body cap in the app (Render staging)

**auto-approved** (chain mode, `/task B28b auto`; the owner's "Yes, start both", 5 Dec 2026; standing approval
of 27 Nov 2026: the recommended answers below). Branch `task/B28b` from main `f140824`.

## What
One ASGI middleware, `BodyCap`, in `app/entrypoints/api.py` next to the other guards. It refuses a request body
over the contract's numbers with 413 `VALIDATION` before routing, so before any dependency (token, consent,
Idempotency-Key):
- 16 KiB (16,384 bytes) on every path but the admin ones and the webhook, 64 KiB (65,536) on `/v1/admin…`. The
  webhook (`/v1/webhooks/telebirr/payment`) is left to its own rule (8 KiB, 400, rate-limited, evidence kept).
- `Content-Length` over the cap: 413 at once. The app isn't called and no byte of the body is read.
  `Connection: close`, so uvicorn doesn't drain the rest.
- Otherwise (chunked, or no `Content-Length`): every `http.request` message is counted, and the first one past the cap
  ends the read. The middleware sends its own 413 (`Connection: close`) in place of whatever the app answers.
  At most one message past the cap is read, the one that crossed it.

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
- **D4, the streamed overflow.** Before the answer starts, the counting `receive` raises `BodyTooLarge`. That's a
  Starlette `HTTPException` 413, which FastAPI's body read re-raises instead of turning into its own 400. The
  middleware drops what the app then sends and sends its own 413, so the answer doesn't depend on the route's error
  handling. After the answer has started, the read ends as `http.disconnect`. No route streams today, but
  Starlette's streaming responses listen on `receive` under uvicorn's ASGI 2.3.
- **D5, the answer:** `ProblemError(VALIDATION, 413, "the request body is over <cap> bytes", close=True)` as
  problem+json. It quotes no body byte (review F4's rule). Same `type`, `title`, `status` and `code` as nginx's
  (`problems.conf`), plus `detail`, `X-Request-ID`, `X-Server-Time`, CORS, and `Connection: close`. No log
  line: uvicorn's access line records the 413, and a refusal holds nothing worth an alert.
- **D6, settings:** `PUBLIC_MAX_BODY_BYTES` (16,384) and `ADMIN_MAX_BODY_BYTES` (65,536), `Field(ge=1024,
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
| 1 | Over the cap by `Content-Length` → 413 at once, nothing read, app not called | `tests/unit/test_b28b_body_cap.py::test_content_length_over_the_cap_is_413_at_once` |
| 1 | Chunked: stops at the first message past the cap, never reads further | `::test_a_streamed_body_stops_at_the_first_chunk_past_the_cap` |
| 1 | At the cap → accepted, read whole | `::test_at_the_cap_the_body_is_read_whole` (harness), `::test_public_at_the_cap_reaches_the_route` |
| 1 | Public surface, no token and a valid one, by length and chunked; the 413's shape and headers | `::test_public_over_the_cap_is_413` (parametrized: length/chunked × no token/valid token; a valid token under the cap reaches the closed database: 503) |
| 1 | Admin surface 64 KiB, no token and a valid admin token; at the cap → the route's own answer | `::test_admin_over_the_cap_is_413`, `::test_admin_at_the_cap_reaches_the_route` |
| 1 | `all` takes each path's number; a route without a body parameter is refused too | `::test_all_surface_takes_each_paths_number`, `::test_a_route_without_a_body_is_refused_by_length` |
| 1 | The 413 doesn't depend on the route's error handling; after the answer started, a disconnect | `::test_the_413_replaces_what_the_app_answers`, `::test_past_the_cap_after_the_answer_started_is_a_disconnect` |
| 1 | A real uvicorn (h11, httptools): the 413 before any body byte is sent, the socket closed; a chunked body cut at the cap | `tests/integration/test_b28b_body_cap_socket.py::test_length_over_the_cap_is_answered_before_the_body`, `::test_a_chunked_body_is_cut_at_the_cap` |
| 2 | The webhook keeps its own rule | `::test_the_webhook_is_left_to_its_own_rule` + the webhook's files green: `tests/unit` webhook tests, `tests/integration/test_payment_webhook.py`, `test_b09_review_webhooks.py`, `test_b09d_storage.py`, `test_b09d_socket.py` |
| 3 | Settings and their bounds | `tests/unit/test_b28b_body_cap.py::test_body_caps_settings` |
| 3 | The contract and the app agree | `tests/contract` (drift, version), `tests/unit/test_api_surface.py` (contract version), `make check` |
| 3 | The runbook row is corrected | review (docs) |

## Files
- `app/entrypoints/api.py`: `BodyTooLarge`, `BodyCap`, `body_cap_of` (the cap per path), wired in `create_app`.
- `app/shared/config.py`: the two settings and the staging/production guard.
- `contracts/openapi.yaml` (0.13.42, the ingress paragraph), `contracts/CHANGELOG.md`.
- `docs/runbooks/render-staging.md`: the "What is different from production" row.
- `tools/selection.py`: the `api.py` comment names `BodyCap` (the file is already on the HTTP stack).
- `tests/unit/test_b28b_body_cap.py` (new), `tests/integration/test_b28b_body_cap_socket.py` (new, slow: a
  real uvicorn, no database), `tests/meta/timed_in_verify.py` (the socket test's guards and bound).
- No migration, no golden, no flag, no money path, no lock, no clock read in app code. No dependency.

## Backlog rows
Taken: none. B28a §6 item 4 is this task. Left: `REFRESH_RETRY_WINDOW_S`, because the env table isn't touched. Also
left: B12a (the stall meter), B12b (`/docs` off, CF-Connecting-IP, CORS on the ingress's answers), the encoded-path
400, and the socket cap.

## Gates (the owner's standing word, 27 Nov 2026)
- Run here: `make check`, the task's two files, and by file `tests/unit/test_api_surface.py`,
  `test_api_headers.py`, `test_json_body.py`, the webhook's unit and slow files above, `tests/contract`, and
  `tests/meta/test_b13_gate.py`.
- Owed (BACKLOG §3): `make gate`, and `make perf AB=main`. `api.py` is the HTTP stack, and every bid now passes one
  more ASGI layer: a header scan, a counting `receive`, and a `send` that checks one flag. `make verify` runs only
  at the owner's word.
- Review: security-privacy and contract-keeper.

## Doc conflicts (listed, not silently resolved)
1. The contract says the ingress's own answers carry no `X-Request-ID`, and since 0.13.40 that staging has none
   of them. The API's 413 carries `X-Request-ID` and `X-Server-Time`. The patch says so (spec scope 3 asks for it).
2. The webhook: the contract (its operation) and criterion 2 keep the API's 400 over 8 KiB. A general 16 KiB cap
   would turn a webhook body over 16 KiB into 413 on staging, so the webhook path is excluded (D1, D3).
3. `render-staging.md` says "No request-body limit". Corrected here (in scope).

## Risks
- Keep-alive: a refusal leaves the body unread. `Connection: close` on every 413 (S2-14), proven on a real uvicorn.
- Perf: one more layer per bid. Measured by the owed `make perf AB=main`. The cost is a header scan and two
  closures.
- A future streaming route: handled (D4), but no route streams today.

## Owner decisions
None (the contract's numbers). Coordination: the version order with B33 (D7).
