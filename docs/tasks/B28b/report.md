# B28b report — a request-body cap in the app (Render staging)

Branch `task/B28b`, cut from main `f140824` (contract 0.13.40, migration head 0024), in worktree
`task-b28b-78d2aa`. /pm started it (`/task B28b auto`, chain mode) on the owner's "Yes, start both" (5 Dec 2026,
with B33 alongside). It closes the staging MAJOR from B28a's security re-review. Summary:
- **The API refuses a body over the contract's numbers itself:** 413 `VALIDATION` over 16 KiB, or over 128 KiB on
  the admin paths (64 KiB until the owner's word of 5 Dec 2026, §6 item 1), before routing, so before any token,
  consent or Idempotency-Key check. It refuses by
  `Content-Length` at once, or, for a body without one, as soon as its bytes pass the cap. The webhook keeps its own
  8 KiB rule.
- **Contract 0.13.42** (patch, descriptions only, after B33's 0.13.41). No request answered.
- **No migration** (head 0024), no golden file, `ErrorCode`, flag, WS event, dependency or money path. **Perf path:
  yes** (`app/entrypoints/api.py`, the HTTP stack): `make perf AB=main` is owed under the owner's standing word.
- Not pushed, not merged. Render untouched; `.env` not read.

## 1. What changed

- **`app/entrypoints/api.py` — `BodyCap`** (plan D1–D5), one pure ASGI middleware. It sits inside `RawPathGuard` and
  `SurfaceGuard`, and outside `SharedReadCache` and the routes. CORS, `ResponseHeadersMiddleware` and
  `RequestIdMiddleware` stay outside it.
  - **The cap by path** (`cap_of`). The admin paths (`_is_admin` on the route path, as `SurfaceGuard` folds it) take
    `ADMIN_MAX_BODY_BYTES`. `OWN_BODY_CAP` takes none: `/v1/webhooks/telebirr/payment`, exact, since the guards
    already made the path plain. Every other path takes `PUBLIC_MAX_BODY_BYTES`. So a public process applies 16 KiB,
    an admin process 128 KiB to its admin paths, and `all` (dev, test) each path's own number, as the two ingresses do.
  - **A `Content-Length` over the cap:** 413 at once. The app isn't called and no byte of the body is read.
  - **A `Content-Length` within it that frames the body** (`_framing`: only one, all digits, no
    `Transfer-Encoding`): the request goes on untouched. uvicorn frames the body by that length (h11 and httptools
    alike). Bids take this path, so a bid pays only a path fold and a scan of its headers.
  - **Anything else** (chunked, or no `Content-Length`): the body is read first (`_read_up_to`), to its end or to the
    first message that takes it past the cap. Past the cap → 413, and nothing past that message is read. Read whole,
    the messages go to the app as they came (`_replayed`), then the server's own `receive` takes over. A route that
    never reads its body (`POST /live/ticket`, a 404 path) gets the same 413 as one that does.
  - **The answer** (`_too_large`): `ProblemError(VALIDATION, 413, "the request body is over <cap> bytes")` as
    problem+json, plus `Connection: close`, so uvicorn closes instead of draining the rest (S2-14). No body byte is
    quoted. The outer middlewares add `no-store`, `X-Server-Time`, `X-Request-ID` and CORS, like any API answer.
- **After the security review (plan D8, D5):**
  - The guards' 404 (`_refuse`) and a CORS preflight (`GuardedCORSMiddleware.preflight_response`) answer outside
    `BodyCap`, without reading a body. They now carry `Connection: close` when the request declared one
    (`_declares_body`: a `Transfer-Encoding`, or a `Content-Length` other than 0). Without it, uvicorn kept reading
    and dropping a never-ending body on a kept connection.
  - The webhook is exempt for `POST` only, so another method on its path is capped instead of leaving its 405's
    body unread.
  - `BodyCap.refused` logs `body_cap.refused` (the count and the cap; no address, path or query) at most once a
    minute per process, through an injected monotonic clock. Deployed processes run with `--no-access-log`.
- **`app/shared/config.py`:** `PUBLIC_MAX_BODY_BYTES` (16,384) and `ADMIN_MAX_BODY_BYTES` (131,072; 65,536 before §6 item 1) as module
  constants and settings, `Field(ge=1024, le=1 MiB)`. `_body_cap_guard` (D6, last in the guards) checks them in every
  deployment but dev and test (fail closed): each must be exactly the contract's number. Lower would refuse what
  the contract and nginx accept; higher would miss staging's 413, and leave production's second line looser than its
  first. Render's defaults stand, so `render.yaml` and the runbook's environment table are unchanged.
- **Contract 0.13.42** (`contracts/openapi.yaml`, descriptions only; after both reviews):
  - **"Body size"**, a new info bullet after the ingress paragraph. The API caps request bodies itself at the same
    numbers wherever it runs: 413 before the token, the Idempotency-Key or the body is checked (nothing changed),
    on any path its guards pass, served or not; a CORS preflight is answered as a preflight.
  - The connection closes after the 413, and after the guards' 404s and a preflight that leave a body unread. A
    proxy in front may keep the client's open, and a client still sending may see a reset (a lost answer).
  - In production the ingress answers first; on staging the API's is the only problem+json 413. Unlike the
    ingress's, it carries a `detail`, `X-Request-ID`, `X-Server-Time` and CORS. The webhook keeps its own rule.
  - Conventions' "Request bodies are exact" points to Body size.
  - The webhook operation: its ingress sentence says "in production", the API's 16 KiB cap doesn't apply to it,
    and a case-variant path or another method gets the 413 first.
  - The 0.13.40 sentence that `test_b17_v2_contract.py` pins stands verbatim.
  - `contracts/CHANGELOG.md` has the 0.13.42 entry (frontend: nothing to build; sync: types unchanged).
- **`docs/runbooks/render-staging.md`**, "What is different from production": "No request-body limit …" now says
  the API caps bodies itself (the numbers, the two services, the webhook's 8 KiB, the settings).
- **`tools/selection.py`:** the `api.py` comment on the HTTP stack names `BodyCap`. The file was already a perf path.
- **Tests:** two new, one helper and two older ones adjusted:
  - `tests/unit/test_b28b_body_cap.py` is new (53 tests). It drives `BodyCap` alone over a counting `receive`, then
    through `create_app` with no database, and checks the settings.
  - `tests/integration/test_b28b_body_cap_socket.py` is new, slow, a real uvicorn h11 and httptools with no database
    (12 tests). `tests/contract/test_b28b_contract.py` is new (3 tests).
  - `tests/meta/timed_in_verify.py` lists the socket test's guard and bounds.
  - `tests/_bodies.py`: the "too deep" body is now 60,000 bytes, plus a `too_large()` answer.
  - `tests/contract/test_b09j_bodies.py` and `test_b09h_statements.py` are adjusted (§5, deviation 2).

## 2. Criteria ↔ evidence

| AC | Evidence |
|---|---|
| 1. Over the cap → 413 `VALIDATION`, public and admin, by `Content-Length` and chunked, with no token and a valid one, without reading past the cap; at the cap accepted | **`BodyCap` alone** (`tests/unit/test_b28b_body_cap.py`, a `receive` that counts what was taken): `test_content_length_over_the_cap_is_413_at_once` (public 16,385 and 2 MiB, admin 131,073, a 404 path: the app not called, **0 messages taken**); `test_a_streamed_body_stops_at_the_first_chunk_past_the_cap` (1 KiB chunks: **17 taken** for public, **129** for admin, the app never called); `test_a_length_that_frames_nothing_is_counted` (length + `Transfer-Encoding`, two lengths, `+10`, `-1`: counted, 17 taken); `test_at_the_cap_a_streamed_body_is_read_whole` (exactly 16 / 128 KiB: read whole, then the server's own `receive`); `test_a_framed_body_within_the_cap_goes_through_untouched` (the app gets the server's own `receive`); `test_a_disconnect_mid_body_reaches_the_app_as_it_came`. **Through `create_app`:** `test_public_over_the_cap_is_413` (8 cases: `/support/cases` (body) and `/live/ticket` (no body) × length / chunked × no token / a valid user token); `test_a_valid_token_under_the_cap_reaches_the_dependency` (the same token, a body at the cap: 503 from the closed database, so the 413 came before the session check); `test_the_413_is_the_apis_answer` (the exact body, problem+json, `no-store`, `X-Server-Time`, `X-Request-ID`, CORS, `Connection: close`); `test_public_at_the_cap_reaches_the_route` (16,384 → 401); `test_admin_over_the_cap_is_413` (4: length / chunked × no token / a valid admin token); `test_admin_at_the_cap_reaches_the_route` (131,072 + token → 422; 16,385 on an admin path → 401); `test_all_takes_each_paths_number`; `test_a_path_a_guard_refuses_stays_404`; `test_the_cap_sits_inside_the_guards` (the order, the settings reach it). **A real uvicorn** (`tests/integration/test_b28b_body_cap_socket.py`, h11 and httptools): `test_length_over_the_cap_is_answered_before_the_body` (2 MiB declared, no body byte sent: 413, `no-store`, `Connection: close`, the socket closed within 1 s while a byte comes every 50 ms); `test_a_chunked_body_is_cut_at_the_cap` (a KiB chunk every 5 ms without end: 413 after more than 16 chunks, closed within 1 s while they keep coming) |
| 1 (review m1, m3). No answer leaves a body unread on a kept connection; refusals are said | `test_a_refusal_outside_the_cap_closes_when_a_body_was_sent` (surface and spelling 404s, length and chunked: `Connection: close`; a body-less 404 without it), `test_a_preflight_closes_when_a_body_was_sent`, `test_another_method_on_the_webhook_path_is_capped` (GET, PUT, DELETE, PATCH: 413, 17 messages taken), `test_refusals_are_said_at_most_once_a_minute` (refusals at 0, 10, 30, 61, 62 s: two lines, `refused` 1 and 3, the cap only); the socket file's `test_an_answer_outside_the_cap_closes_on_a_body` (h11 and httptools: surface 404, spelling 404, preflight 200, webhook GET 413; each closed within 1 s while chunks keep coming) |
| 2. The webhook's 8 KiB rule unchanged | `test_the_webhook_is_left_to_its_own_rule` (`OWN_BODY_CAP` is the webhook alone; 20 KiB, framed or chunked, goes to the app untouched), `test_the_webhook_route_keeps_its_answer` (20 KiB through the app: not 413). The webhook's files, slow, by file: `test_payment_webhook.py`, `test_b09_review_webhooks.py`, `test_b09d_storage.py`, `test_b09d_webhooks.py`, `test_b09d_socket.py` (the 400 and the close on a cut body, h11 and httptools), with the B28b socket file: **87 passed** on `52d99d7`; on the final tree in the 461 of §3a |
| 3. The contract and the app agree; the runbook row corrected | `make openapi`: **contract drift OK** (operations not implemented 0; marks B21h 1, B23f 1); `tests/contract/test_b28b_contract.py` (the paragraph's numbers are `PUBLIC_MAX_BODY_BYTES` / `ADMIN_MAX_BODY_BYTES`, the ingress's own sentence kept, how the API's 413 differs, the webhook's 400 kept, the CHANGELOG entry); `test_b17_v2_contract.py` (0.13.40's sentence) and every contract file: green; `tests/unit/test_api_surface.py` (the app's version is the contract's 0.13.42): green. Settings: `test_the_caps_default_to_the_contracts_numbers`, `test_staging_and_production_take_only_the_contracts_numbers` (half, +1 and 1 MiB refused, with the setting's name and the number), `test_dev_and_test_take_others_within_bounds`. The runbook row: read (§1) |

## 3. Runs

On AC power (charging), load 4–5, 15 GiB free (97 % used: the disk is close to full; see §6).
- **`make check`** on `07c23c9` (before the test adjustments): green (ruff, format, mypy on changed files,
  unit + golden + contract fast tests, import-linter 6 contracts kept). **On the final tree:** see §3a.
- **The task's files and their neighbours, slow included, by file** on `07c23c9` + the adjustments
  (`test_b28b_body_cap.py`, `test_api_surface.py`, `test_api_headers.py`, `test_json_body.py`, `test_selection.py`,
  `test_shared_basics.py`, `test_client_config.py`, `test_b25e_start_lead.py`, all of `tests/contract`,
  `tests/meta/test_b13_gate.py`, `test_b28b_body_cap_socket.py`): **1,230 passed, 1 skipped**. The first run of
  that selection found the two "too deep" cases (§5, deviation 2); after the fix, `test_json_body.py` +
  `test_b09j_bodies.py` + `test_b09h_statements.py`: **152 passed**.
- **The webhook's slow files** (criterion 2) + the B28b socket file: **87 passed**.
- **Timing (B13a):** the socket test's waits measured with `DROP_MEASURE_DEADLINES=1`, 3 runs. uvicorn's start was
  at most 30.5 ms of 5 s, the 413 at most 90 ms of 5 s, and the close at most 0.1 ms of 1 s. Listed in
  `timed_in_verify.py` (margins 164× and 56×); `python -m tools.timing_scan` and `tests/meta/test_b13_gate.py` green.
  The seen numbers are from this Mac at load 4–5, not a loaded `make verify` (owed with it).
- **Not run (owed, BACKLOG §3, the owner's standing word of 27 Nov 2026):** `make gate`, and **`make perf AB=main`**,
  which is required: `api.py` is the HTTP stack, and every bid now passes `BodyCap`. It adds a path fold and a header
  scan, then the request untouched; a body without a framing length is read first. Also the ingress tests
  (`tests/ingress`, Docker nginx): unchanged, and their 15,000-byte "fits" body is under the API's cap too.
  `make verify` only at the owner's word. Load / chaos: none.

### 3a. Final tree (`91201e4`)
- `make check` on `52d99d7` (the adjustments, before the reviews): green, 5,147 passed, 1 skipped. On `0ea8f7a`
  (the security fixes) it was **red**: `tests/contract/test_b09j_bodies.py::test_convention_says_it`. The Conventions
  pointer had split a sentence that test pins, and the contract-keeper's re-read flagged it as a BLOCKER. Fixed in
  `91201e4`. **On the final tree: green, 5,155 passed, 1 skipped**, 3,122 deselected (slow), 1 min 28 s; ruff,
  format, mypy (changed files), import-linter 6 contracts kept.
- **Slow and neighbours on the final tree, by file:** the webhook's five slow files, the B28b socket file,
  `test_b09j_bodies.py`, `test_b09h_statements.py`, `test_b28b_body_cap.py`, `test_api_headers.py`,
  `test_api_surface.py`: **461 passed**. Fast `tests/contract`: 338 passed, 1 skipped.
- `make openapi`: contract drift OK (marks B21h 1, B23f 1). `tests/meta/test_b13_gate.py` after the timing-list
  update: 59 passed; `python -m tools.timing_scan`: nothing unlisted.
- The two B28b files, 5 repeats on `52d99d7`: 49 passed each run, 4.7–5.2 s. The new socket test's waits, 3 runs
  with `DROP_MEASURE_DEADLINES=1`: uvicorn's start at most 42.9 ms, the answer at most 127 ms of 5 s, and the close
  at most 1.1 ms of 1 s. The timing list holds these numbers.

## 4. Reviews

Both read-only, after `make check`, and each re-read its own fixes. concurrency-clock and ledger-money weren't on
the panel: no lock, clock decision or money path. **No BLOCKER or MAJOR is open.**

**contract-keeper**, on `52d99d7`: 0 BLOCKER, 0 MAJOR, 2 MINOR, 5 NIT. It confirmed every claim of the new sentence
against `BodyCap` with an in-process probe, and confirmed a patch, not breaking. It advised against declaring 413 on
the ~95 operations: that would change generated types and drop-frontend's sync. Fixed in `4d433f8`:
- M1: a webhook path in another case got 413, not the promised 404. Body size now says the 413 comes first on any
  path the guards pass, served or not.
- M2: Body size is its own bullet, so "This whole paragraph is production's" stays true.
- N3: `Connection: close` is hop-by-hop; "the only problem+json 413".
- N4: the webhook rule is exact (400, or 429 over its rate limit).
- N5: Conventions points to Body size.
- N6: the sync line.
- N7: the webhook operation's ingress sentence says "in production".

The re-read on `0ea8f7a` raised a **BLOCKER**: N5's placement broke `test_convention_says_it`. Fixed in `91201e4`,
where the pointer is its own sentence and both pinned strings are intact. It left two NITs, also fixed in `91201e4`:
- the close sentence names only the guards' 404s and a preflight;
- the webhook's spelling rule says a body over 16 KiB gets the 413 first on a path that differs only in case
  after `/v1/webhooks/`, and with another method on that path.

**security-privacy**, on `52d99d7` + `4d433f8`, with real-uvicorn probes on h11 and httptools: 0 BLOCKER, 0 MAJOR,
4 MINOR, 5 NIT. It found no way for an unauthenticated client to reach a dependency with an over-cap body, or to make
the API hold more than about one cap. It checked:
- framing: two lengths, length + `Transfer-Encoding`, `TE: Chunked`, padded and comma lengths, HTTP/1.0,
  `Expect: 100-continue` (the 413 goes with no `100 Continue`);
- paths: root path, the webhook exemption reachable only by its plain spelling, each surface's cap;
- the 413 (the cap only, no body byte) and the settings guard.

The findings:
- **m1, fixed in `0ea8f7a`:** answers given outside `BodyCap` (the guards' 404, a preflight, the webhook path's
  405) left a never-ending body for uvicorn to read and drop on a kept connection: about 26 MiB in 2 s, a core
  busy. Now `Connection: close` when a body was declared, the webhook exempt for POST only, and tests in both files.
  Re-read: closed on both parsers.
- **m2, deferred (§6):** the pre-read has no deadline. A chunked head with no chunk holds the request, now on routes
  without a body too. That's no new capability: a body route with `Content-Length: 100` and no bytes was already held
  forever. It belongs with nginx's read timeout, which staging lacks. The reviewer accepted the reason.
- **m3, fixed in `0ea8f7a`:** refusals left no record on deployed processes (`--no-access-log`), so plan D5's "the
  access line records it" was wrong. Now `body_cap.refused`, once a minute.
- **m4, deferred (§6):** the admin cap vs `AdminProductCreate`. Plan doc conflict 4, first raised by B33's session
  relaying the project lead.
- **NITs, fixed:** the `_framing` and `_read_up_to` docstrings (uvicorn doesn't refuse every odd spelling; the
  crossing message can be 256 KiB with uvloop), and the reset race (the contract now says a client still sending may
  see a reset: a lost answer).
- **NITs, kept:** GETs go through one extra `receive`, kept fail-closed and measured by the owed perf run. The
  dev/test admin cap may be below the public one, which is harmless.
- **Re-read on `0ea8f7a`:** m1 and m3 closed, m2 and m4 deferral reasons accepted, no new BLOCKER or MAJOR. Three new
  NITs, all fixed in `91201e4`: the close wording, a comment on the burst's tail (said with the next refusal), and
  the plan's "no clock read in app code" line (the throttle's monotonic read is noted, not a deadline).

## 5. Deviations

1. **The streamed case reads first, then routes, instead of counting inside the app's `receive`.** The plan's first
   draft counted bytes as the app read them, and swapped the app's answer for the 413. Writing the tests showed the
   gap: a route that never reads its body (`POST /live/ticket`, a 404) ignored a chunked body over the cap and ran
   its dependencies. Reading a body without a framing length up to the cap before routing gives every route the same
   413 before any dependency. It needs no exception through FastAPI's body read and no answer swap, and costs a framed
   body (every bid) nothing. Plan D4 records it.
2. **Two older slow contract tests change.** Both sent a JSON body nested 100,000 deep (200,000 bytes) and expected
   the reader's 422 (B09h R-11, B09j criterion 1). Over every cap, it now gets the cap's 413, still before the session
   and with no order made. The reader refuses at about 10,000 levels on Python 3.12 (19,996 bytes). 16 KiB holds
   8,191 levels, all readable, so no too-deep body fits under the public cap.
   - `tests/_bodies.py`: "too deep" is now 60,000 bytes. That fits the admin cap and is still three times deeper
     than the reader takes. `test_json_body.py` still proves the reader's refusal.
   - `test_b09j_bodies.py::test_unreadable_body` expects the cap's 413 where the body is over the path's cap, else
     the 422. For "too deep" that means 413 on the public operations and 422 on the admin ones, and the test asserts
     both are reached.
   - `test_b09h_statements.py`: "nested too deep" leaves the R-11 list for its own test,
     `test_a_body_nested_too_deep_is_over_the_cap` (413, before the session, no order made).
3. **Closing after any answer that leaves a body unread, and the refusal log** (plan D8, D5), came from the
   security review: neither was in the spec. Both are small and stay in `api.py`.
4. **The contract test pins the version line's sentence (0.13.42).** If B28b reaches main before B33 and /pm
   renumbers it to 0.13.41, `tests/contract/test_b28b_contract.py` and the CHANGELOG heading move with it.

## 6. Follow-ups

1. **Decided after the report: the admin cap is 128 KiB.** The owner's word of 5 Dec 2026 was "decide the best". The
   change landed in `45f6fee`, with line lengths fixed in `62b3937` and `07311ba`. What changed:
   - `ADMIN_MAX_BODY_BYTES` is 131,072, which `_body_cap_guard` requires exactly outside dev and test.
   - nginx's admin template (`client_max_body_size 128k`) and `infra/deploy/nginx/README.md`.
   - The contract: the ingress paragraph's "128 KiB on the admin ingress", Body size, and the CHANGELOG bullet
     "The admin limit, 64 KiB → 128 KiB". It takes more, never less: production's admin ingress accepts larger
     bodies, nothing it accepted is refused.
   - The runbook row.
   - Tests:
     - `test_a_product_at_every_maximum_fits_the_admin_cap`: ASCII, Amharic and 4-byte text at every maximum, pretty
       JSON, plus B33's 12 kit items, all fit; 64 KiB refused the two non-ASCII cases.
     - The ingress test's admin limit: 132,000 bytes → nginx 413.
     - The contract test's numbers.

   Runs: `make check` on `07311ba` green, 5,158 passed, 1 skipped. `test_b09j_bodies.py`, `test_b09h_statements.py`
   and the socket file: 121 passed.

   The ingress body tests (`test_body_over_the_limit_is_413_at_the_edge`, `test_webhook_path_is_closed_and_capped`,
   and `test_admin_body_limit`'s 413) pass against the real nginx. The new "fits" line of `test_admin_body_limit`
   (100,000 bytes reaches the admin API, 401) can't pass on this Mac now. The rig's admin allowlist answers 403 to
   the test process, and `test_admin_ingress_serves_admin_only` fails the same way with main's 64k template. That
   predates B28b: the rig's host-address detection, Docker Desktop; §7 adds a row. nginx checks size before the
   allowlist, so the 413 lines run.

   Security re-read on `45f6fee`: fine, no BLOCKER or MAJOR. A 128 KiB parse peaks at about 3 MiB, freed at once,
   since the admin token check doesn't await. The row below is the measurement that led here:
   **The admin cap vs `AdminProductCreate`** (security m4; plan doc conflict 4). The maxima B29 set can exceed the
   64 KiB that production's nginx and the contract give the admin surface, and staging now refuses those bodies too.
   Measured on valid bodies, every field at its maximum:
   - all-ASCII: 39,459 bytes (fits);
   - Amharic as raw UTF-8 with 12 image URLs of 2,048 characters: 68,179 bytes;
   - Amharic raw UTF-8 with 100-character URLs: 44,803 bytes (fits);
   - Amharic `\u`-escaped: 87,883 bytes;
   - B33's kit items add 4–6 KB.

   The choice was between raising the admin cap (128 KiB covers every raw-UTF-8 worst case, items included) and a
   contract note that a product body must fit. Decided: 128 KiB (item 1 above).
2. **A read deadline for request bodies** (security m2), framed or not: nginx's `client_body_timeout`, which staging
   lacks. B28b's pre-read waits as FastAPI's own body read always has. Its own row, or with B12a. Since the admin
   cap rose, a stalled body can hold up to 128 KiB per connection on the admin service, still bounded by the
   connection count (security re-read).
3. **`make perf AB=main`** (required, `api.py` is a perf path). It should also show the cost of the one extra
   `receive` per GET; if it shows a cost, pass requests with neither `Content-Length` nor `Transfer-Encoding`
   straight through (RFC 9112 §6.3: they have no body). **`make gate`** is owed too, both under the owner's word of
   27 Nov 2026.
4. **The timing list's B28b numbers** were seen at load 4–5, not under a loaded `make verify`: re-measure with it
   (`DROP_MEASURE_DEADLINES=1`).
5. **On staging, once deployed** (optional): a 17 KiB body to `drop-staging-api` gets 413 through Render and
   Cloudflare, not a 502 from the reset race. `curl` with `--data-binary @file` is enough.

## 7. The lead's close (project-lead, 5 Dec 2026; held as text, /pm applies it at the merge)

B33 runs in parallel and /pm applies board changes at the merge, so nothing below is applied on this branch.
`BACKLOG.md`, `README.md` and the spec are as on main `f140824`; match each edit by its text, not only its line.

```
BACKLOG: +8 rows (§1 B28b; §2 the 0.13.42 sync; §3 B28b's gate, perf, timed entries, staging check; §4 B12b the body
  read deadline, No task yet the ingress rig's admin allowlist (the admin cap row became the owner's decision)), 0 ticked (no row named this work), 3 removed (B30a's
  ticked row with its ### heading, §2's two ticked B30a rows, all marked "remove at the next close"), 1 changed
  (### B12a "The API's own timing"), §1 row: yes, §3: make gate + make perf AB=main + the timed entries' re-measure
  → before the demo; the 17 KiB staging check (optional) → the next redeploy
NEW TASKS: none. m2 is a MINOR and folds into B12b; m4 was decided (128 KiB) and landed on this branch.
```

**Spec Done line.** Add a new line to `docs/tasks/B28b/spec.md`, after the Status paragraph and before
`**Depends on:**`:

> Done: merged into main `<merge>` (<date>). The API caps request bodies itself wherever it runs. `BodyCap`
> (`app/entrypoints/api.py`, inside the guards, before routing) answers 413 `VALIDATION` over 16 KiB, or over 128 KiB
> on the admin paths (the owner's word of 5 Dec 2026; nginx's admin template too). It refuses by `Content-Length` at once, or as soon as a body without one passes the cap, before
> any token, consent or Idempotency-Key check, and then closes the connection. The webhook keeps its 8 KiB rule (POST
> only). The settings `PUBLIC_MAX_BODY_BYTES` / `ADMIN_MAX_BODY_BYTES` must be exactly the contract's numbers outside
> dev and test. Contract 0.13.42 (descriptions only), render-staging.md corrected, no migration. `make gate` and
> `make perf AB=main` are owed (BACKLOG §3).

**The contract version at the merge.** B28b took 0.13.42, after B33's 0.13.41.
- **If B33 merges first:** B28b keeps 0.13.42. Rebase it and resolve `info.version` and the CHANGELOG, with B28b's
  entry above B33's.
- **If B28b merges first:** either hold it until B33 is in, or renumber it to 0.13.41 and give B33 0.13.42.
  Renumbering touches openapi `info.version`, the "Body size (0.13.42)" bullet, the CHANGELOG heading,
  `tests/contract/test_b28b_contract.py`, the §2 row below and the Done line.

### BACKLOG.md

**§1.** Add as the last row of §1, after the row ending "NIT 9 (§4 B12b)" (line 641), before `## 2.`:
```
- [ ] **B28b** — reviews on `52d99d7` (security-privacy on `52d99d7` + `4d433f8`): contract-keeper 0 BLOCKER, 0 MAJOR,
  2 MINOR, 5 NIT; security-privacy 0, 0, 4 MINOR, 5 NIT. Fixes `4d433f8` and `0ea8f7a`, each re-read by its reviewer
  on `0ea8f7a` (contract-keeper: 1 BLOCKER, the Conventions pointer broke `test_convention_says_it`, and 2 NIT;
  security-privacy: m1 and m3 closed, 3 NIT). Not re-read: `91201e4` (that BLOCKER's fix, proven by
  `test_convention_says_it` green, and the five NITs). `make check` on `91201e4` 5,155 passed, 1 skipped; slow and
  neighbours by file 461 passed. Merged `<merge>`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR
  open. Left: security-privacy m2 (§4 B12b); m4 decided by the owner (128 KiB admin cap, `45f6fee`, security re-read
  fine)
```

**§2.**
- Remove two rows:
  - lines 657–681, `- [x] drop-frontend: the live client's socket log …`, which ends "remove at the next close)";
  - lines 682–693, `- [x] drop-frontend (their call; /pm relays B30a report §5 item 3 …`, which ends "remove at the next
    close".
- Add a row after the 0.13.40 sync row (it starts at line 1135 and ends "before V14's plan"), before
  `- [ ] drop-frontend's F12e`:
```
- [ ] drop-frontend syncs contract 0.13.42 (B28b, merged `<merge>`, after B33's 0.13.41; 0.13.41 if B28b lands
  first; a patch, descriptions only; no request answered). **Mini-app:** nothing to build. The API caps request
  bodies itself wherever it runs (16 KiB; 128 KiB on admin paths; the webhook keeps its 8 KiB 400): 413 `VALIDATION`
  before the token, the Idempotency-Key or the body is checked, with `detail`, `X-Request-ID`, `X-Server-Time` and
  CORS (the ingress's 413 has none), then the connection closes; a client still sending may see a reset (a lost
  answer). On staging this replaces 0.13.40's "no 16 KiB 413" (row above). **Admin (V14):** 128 KiB on the admin
  surface, production's admin ingress included (was 64 KiB): send product bodies as UTF-8 JSON and any product within
  `AdminProductCreate`'s limits fits. **Types and marks:** unchanged (B21h 1, B23f 1). **Deploy:** none on
  their side. /pm tells their PM at the merge — CHANGELOG 0.13.42, B28b report §1 — before V14's plan
```

**§3.** Add four rows after the B25e perf row (lines 1878–1884, ending "B25e report §3 — before the demo"), before
`- [ ] **B28, the owner's first staging deploy**` (line 1885):
```
- [ ] **B28b** (merged `<merge>`): `make gate` owed at the owner's word (27 Nov 2026); no DRY=1 recorded (assumed wide:
  `app/shared/config.py` reaches most of the app, as B25e's did). Ran instead: `make check` on `91201e4` 5,155 passed,
  1 skipped; 461 slow and neighbour tests by file (the webhook's five slow files, the B28b socket file,
  `test_b09j_bodies.py`, `test_b09h_statements.py`); `make openapi` drift OK. Command: `make gate
  DIFF=<merge>^1..<merge>`, or extend the quiet slot's range to main's head (EXTRA= the 7 fixture files). AC power,
  `make dev` stopped, alone — B28b report §3, §6 item 3 — before the demo
- [ ] **B28b** (merged `<merge>`): `make perf AB=main` **required, owed**. Perf path: `app/entrypoints/api.py` (`BodyCap`,
  a layer every request passes: a path fold and a header scan, then a framed body untouched; a request with neither
  `Content-Length` nor `Transfer-Encoding`, every GET, takes one extra `receive` before routing). Quote the bid's
  HTTP p95 (`test_bid_http_p95_reported`); if GETs show a cost, pass requests with neither header straight through
  (RFC 9112 §6.3; security-privacy NIT, kept). **Reusing the A/B:** the quiet slot's `make perf AB=788b43c` on main
  after `<merge>` reaches it; neutral closes this row, otherwise `make perf AB=<merge>^1`. AC power, `make dev`
  stopped, alone, after the gate — B28b report §3, §6 item 3 — before the demo
- [ ] **B28b's timed entries** (`tests/meta/timed_in_verify.py` for `tests/integration/test_b28b_body_cap_socket.py`):
  the worst seen (uvicorn's start 42.9 ms, the 413 127 ms of 5 s, the close 1.1 ms of 1 s) are this Mac's at load
  4–5, not a loaded `make verify`: re-measure with `DROP_MEASURE_DEADLINES=1 make verify`, then `python -m
  tools.timing_scan --measured` — B28b report §3a, §6 item 4 — with the next full `make verify` (the owner's word),
  before the demo
- [ ] **B28b on staging, after its deploy** (optional): a 17 KiB body to `drop-staging-api` (`curl --data-binary
  @file`) answers the API's 413 problem+json through Render and Cloudflare, not a 502 from the reset race — B28b
  report §6 item 5 — at the next redeploy, before a demo with anyone outside the team
```

**§4.**
- **Remove** `### B30a (done: …)` and its ticked row (lines 2119–2125). Its heading says to remove them at the next
  close.
- **Change** the last row of `### B12a`, "The API's own timing" (lines 2175–2181). Replace its tail "(then B28b's plan
  gate may take it: the same `api.py` middleware stack)" with "(the same `api.py` middleware stack as B28b's
  `BodyCap`)". B28b didn't take that work.
- **Add under `### B12b`**, after the `/docs and /openapi.json off outside dev` row (lines 2234–2236) and before the
  Redis ACLs row (line 2237). B12b rather than B12a: B12b is the security-hardening task and already holds the other
  two `api.py` rows, while B12a is metrics.
```
- [ ] A read deadline for request bodies, framed or not (production's nginx has `client_body_timeout`; staging has
  none): a head with `Content-Length` and no bytes, or since B28b a chunked head with no chunk (now on routes without
  a body too), holds its request as long as the client likes; FastAPI's own read never had a deadline. A setting,
  the plan picks where (`BodyCap`'s pre-read, the framed path's `receive`, or the server); `api.py` is a perf path —
  B28b security-privacy m2 (deferred, reason accepted; since the admin cap rose, up to 128 KiB held per stalled
  connection on the admin service), report §6 item 2 — with the two rows above (same file), before the pilot
  (assumed); sooner if staging's API is seen held by slow clients
```
- **No `### No task yet` row for the admin cap:** the owner decided it on 5 Dec 2026 ("decide the best" → 128 KiB,
  landed on this branch, report §6 item 1). Add instead, under `### No task yet` after the "`AdminProductCreate`'s
  text fields carry no `pattern`" row (lines 2677–2678):
```
- [ ] The ingress rig's admin allowlist refuses the test process on this Mac (found in B28b, 5 Dec 2026; predates it):
  `tests/ingress/test_ingress.py::test_admin_ingress_serves_admin_only` and `test_admin_body_limit`'s "fits" line get
  nginx's 403 `FORBIDDEN` from the admin listener, with main's template as well as B28b's (conftest writes
  `allow <host_address>` from the probe's peer; Docker Desktop's address for a host connection seems to differ from
  the probe's now). The size checks still run (nginx refuses size before the allowlist). Fix the rig's address
  detection (or allow the Docker host network in the rendered `admin_sources.conf` for tests only) — B28b report §6
  item 1 — before the next `tests/ingress` run counts as green
```

### README.md: replace the whole "## Next up" section with this

```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 5 Dec 2026, main `<merge>` (contract 0.13.42, or 0.13.41 if B28b lands before B33; migration head 0024).

- **In flight:** [B33](B33/spec.md) — implementing in its own worktree (contract 0.13.41, migration 0025).
- **Next:** [B34](B34/spec.md) part a (`B34a`, proposed) — polls: module, migration, admin create/open/close, shared
  `GET /polls/current` (M, ~2 h + gates). Your V3 order; starts once B33 merges (same migration head and version).
- **Then:** B34 part b (`B34b`) — the vote and `Me.openPollChoice` (M, ~1.5 h); [B35](B35/spec.md) — Telegram
  sign-in (L, split at its plan gate); [B32](B32/spec.md) on your go; [B21j](B21j/spec.md) after your D1.
- **Alongside, own session:** [B12i](B12i/spec.md) criterion 1 — the placement's order checks (S–M, ~1–1.5 h): no
  migration, contract or perf path, no file B33 touches. Its `make gate` after B33's.
- **Your asks:** (1) Your go for B32. (2) B21j's D1. (3) Staging: the gateway's Health Check Path `/livez`?; B25e's
  deploy steps; the 4 Dec redeploy's checks; at the next redeploy, a 17 KiB body gets 413 (optional). (4) A quiet
  slot for the owed gates and perf, now with B28b's (after B33's runs, so the numbers are clean).
- **Owed before launch:** §3 — demo: the owed gates (B21d…B31a, B25d–e, B26c, B27c, B12c–d, B16g, B28a, B28b) and
  perf (B20b…B31a, B25d–e, B28b), the timed entries (B25, B30, B28b), full verify, rule 2/11, PRD; staging: the smoke
  checklist, the day-30 Postgres, 0017, 0020–0024; paid production: B20e, KYC; pilot: B18 A/B, B21a knee; launch: B12.
- **Waiting on others:** drop-frontend: their sync of 0.13.39, 0.13.40 and 0.13.42 (nothing to build), their 024 →
  `in-contract`, F75's merge. AfroMessage's sender name → production SMS. The media host → B23f.
```

### Picks

```
OPEN: B28b finished. /pm merges it (mind the version order above). B33 is in progress in its worktree; resume it there.
NEXT: B34a — polls: the module, the migration (three tables, `poll_votes` insert-only), admin create/open/close
  (audited), the shared `GET /polls/current`; criteria 1, 4, 5's insert-only half, 6 · M (~2 h + gates; one migration,
  a new module, 1 public + 3–4 admin operations; perf owed if mounting touches api.py, assumed it does) · why: rule 3,
  your V3 order (B28b + B33, then B34, B35, B32). B34's spec is M–L (~3–4 h), so it is split · start: /task B34 once
  B33 is merged. B34 can't run beside B33: the same Alembic head (after 0025) and the same contract version.
THEN: 1. B34b — the vote (one per player, Idempotency-Key, 409/410 by the database clock), consent, `Me.openPollChoice`;
  criteria 2, 3, 5's privacy half, 6; M (~1.5 h), no migration  2. B35 — Telegram sign-in (L, split at its plan gate;
  you create the bot)
ALONGSIDE: B12i criterion 1 — can start now in B28b's freed slot. One file (`service.py`, 943 lines), no migration,
  contract or perf path. B33's diff touches no file under `invariants` or `bids` (checked by name). Its make gate
  waits until B33's gates are done.
ASKS FOR THE OWNER (the admin body cap is decided: 128 KiB, the owner's "decide the best" of 5 Dec 2026):
- The quiet slot (AC power, alone) for the owed gates and perf, now including B28b's `make perf AB=main` → closes
  B28b's §3 rows
- At the next redeploy (optional): a 17 KiB body to drop-staging-api gets 413, not a 502 → closes the staging row
- Still open: your go for B32; B21j's D1; the gateway's Health Check Path
DRIFT:
- README's Next up names B28b (finished) and main `9fa69b2` → fixed by the replacement above.
- README ("0025 kept for B12e") and BACKLOG `### B12e (… migration 0025)` (line 2296), and B12e's spec, all hold 0025
  for B12e, but task/B33 adds `migrations/versions/0025_product_kinds.py` → at B33's close, B12e takes the next free
  revision.
- BACKLOG's B30a leftovers (### B30a heading and its ticked row, §2's two ticked rows) were all marked "remove at the
  next close" → removed in this close.
- B28b's spec Status still says "Not approved yet" → the Done line above.
- §2's 0.13.40 row says staging has no 16 KiB 413 → the new 0.13.42 row says that changed. The old row stays as it is.
- `make board` run from this worktree says "drop-frontend not found (set DROP_FRONTEND_DIR)" → run it from the main
  checkout, or set that variable. No doc to fix.
```
