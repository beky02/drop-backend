# B23e report — the share page (`https://<shareHost>/d/{code}`)

Branch `task/B23e` from main `363ad2a` (contract 0.13.12, migration head 0016), in worktree `b23e-0de943`, run in
parallel with B20a (a handshake for every slow run). `main` (`87f2b41`, B20a, 0.13.13) merged in at `6be5c5b`, so
B23e is **contract 0.13.14**. Plan auto-approved under **the owner's standing approval (27 Nov 2026)**; its §3
answers (D1–D10) are the recommended ones. Not pushed, not merged.

## 1. What changed

- **The share page, `GET|HEAD /v1/share/{code}`** (`app/modules/public_log`, a router `api.py` already includes,
  so `api.py` is untouched):
  - `share_page.py` (new, pure) holds the preview-agent list, the copy by state, the three pages (preview,
    redirect, not found), the image rule (`imageMedium`, else the main image, https only) and `HEADERS`. The CSP
    lets nothing load or run; the other headers are `nosniff`, `no-referrer` and `Vary: User-Agent`. Every value
    is HTML-escaped, and there is no script.
  - The router reads `code` with `core.drop_codes.parse`, and a non-code is 404 HTML with no database read.
    Anything but a link-preview crawler (by `User-Agent`) gets **302** to `https://<WEB_HOST>/drop?code=<canonical>`,
    also with no database read.
  - A crawler gets **200**: the drop is read through `drops.interface.get_public_by_code` (one new re-export), and
    an unknown or DRAFT code is 404 HTML. These reads have their own in-flight cap (`app.state.share_in_flight`,
    `SHARE_MAX_IN_FLIGHT` = 2, made on the first read: 503).
  - The app answers `no-store` as for every path it doesn't list.
- **The share host's ingress server** (`infra/deploy/nginx/templates/drop-public.conf.template`, new
  `drop/tls_share.conf`):
  - `server_name ${DROP_SHARE_HOST}` serves `GET`/`HEAD /d/<code>` only, rewritten to `/v1/share/<code>` with the
    query dropped. Anything else is 404, another method 403, and the API host's refusals apply.
  - The API's `Cache-Control` is hidden, then set to `public, max-age=60` on 200 and 302 only, `no-store`
    otherwise (a `$status` map); `headers.conf` is included again in the location.
  - It has its own per-address limit (`DROP_SHARE_READS_RATE` / `_BURST`). The access log shows the path only,
    and `/d/-` for a `/d/` path that isn't code-shaped. The `/d/` location logs errors at `emerg` only.
  - The API host's server routes neither `/d/` nor `/v1/share/`.
- **Folded (B16b row, B16c security-privacy MINOR 3):** the public allowlist now lets through the phone login's
  exact paths: `/v1/auth/otp/request`, `/verify`, `/v1/auth/signup`, `/logout`, `/v1/handles/check` (error log
  `emerg`: a typed `?handle=`) and `/v1/handles/suggest`.
- **`SHARE_URL_TEMPLATE`** (`app/shared/config.py`):
  - The default is `https://localhost:3000/d/{code}`, so every default passes `^https://`.
  - Staging and production require exactly `https://<SHARE_HOST>/d/{code}` (`share_url_template_for`). This
    replaces "must link to WEB_HOST". It is still set explicitly and https (B05's check kept).
  - Dev and test keep B19a's rule. `GET /drops/{dropId}/share`'s `url` is therefore the share page; `drops/*` code
    is unchanged.
- **Contract 0.13.14** (patch):
  - the new `/share/{code}` `get` and `head`;
  - `/drops/{dropId}/share`'s `url` takes `pattern: ^https://` and 013's description, and its description is
    rewritten;
  - `Config.links.shareHost`'s and the share 200's B23e marks are removed;
  - by-code's link sentence;
  - the CHANGELOG entry (frontend sync note, mock pattern, deploy order);
  - `test_b17_v2_contract.py`: C36 → `_here`, and `test_no_b23e_mark_left`.
  - No `ErrorCode`, WS, golden CSV or migration change.
- **Docs:**
  - `public_log/README.md`, `drops/README.md`'s share row and `share()`'s docstring (held for B20a, done after its
    merge);
  - `docs/tdd.md` §4 and §7.1 (a share-page row);
  - `infra/deploy/nginx/README.md` (variables, check 13, the allowlist list).

## 2. Criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| 1 | A crawler's page: 200 HTML, the OG and Twitter tags, `og:url` = the share link, English, `noindex`, no person's data, the same with or without a token or cookie | `tests/unit/test_share_page.py::test_a_crawler_page_has_the_preview_tags`, `::test_the_copy_follows_the_state` (10 states), `::test_nothing_about_a_person_is_on_the_page`; `tests/integration/test_share_page.py::test_a_crawler_gets_the_preview_page`, `::test_the_page_is_the_same_for_everyone` (no token, a session + cookie, a bad token: one body, no handle), `::test_the_copy_follows_the_drop_state` (LIVE, CANCELLED); `tests/ingress/test_ingress.py::test_the_share_host_serves_the_page` |
| 2 | Anyone else: 302 to `https://<WEB_HOST>/drop?code=<canonical>`, no database read | `test_share_page.py::test_a_person_is_sent_to_the_app` (a browser, no User-Agent), `::test_any_spelling_redirects_to_the_canonical_code` (4), `::test_the_redirect_reads_no_database` (`snapshot` replaced by a failure: the 302 and the 404 still answer, the crawler's read fails), `::test_head_is_answered_as_get`; unit `::test_the_app_url_is_the_web_host_and_the_code_only`; ingress `::test_the_share_host_serves_the_page` (4 spellings, a messenger's query, HEAD) |
| 3 | Admin text and URLs escaped; a non-https image left out | unit `::test_admin_text_is_escaped`, `::test_only_an_https_image_is_shown` (5), `::test_the_main_image_when_there_is_no_medium_one` |
| 4 | 200 and 302 `public, max-age=60` at the share host, a 404 `no-store`; the API `no-store`; `Vary: User-Agent`; the CSP | ingress `::test_the_share_page_is_cached_60_s_and_its_404_never` (the edge's 200 and 302, the API's 404, the edge's 404, the API reached around nginx); `test_share_page.py` (`_is_html` on every answer); unit `::test_headers_load_and_run_nothing` |
| 5 | A non-code 404 at the edge, logged `/d/-`; at the API a non-code is 404 with no read; a crawler's unknown or DRAFT code 404 | ingress `::test_the_share_host_logs_only_code_shaped_paths` (a phone-like path → `/d/-`, a query never logged), `::test_the_share_host_serves_nothing_else`; `test_share_page.py::test_not_a_code_is_404` (5 paths × crawler, person), `::test_an_unknown_or_draft_code_is_404_for_a_crawler` (the person's 302 for the same codes) |
| 6 | The share host serves `/d/<code>` only; the API host serves neither `/d/` nor `/v1/share/` | ingress `::test_the_share_host_serves_nothing_else` (12 paths), `::test_the_share_host_refuses_writes_and_odd_spellings` (POST 403; 5 refused spellings 400; an escaped digit decoded and sent on), `::test_everything_else_is_404_at_the_edge` (`/d/DR-7K2Q9`, `/v1/share/DR-7K2Q9`) |
| 7 | The share url is `https://<SHARE_HOST>/d/<code>`; staging and production refuse any other template | `tests/integration/test_drops_api.py::test_share_url_and_locale_text`, `tests/contract/test_b19a_responses_match_contract.py`; `tests/unit/test_shared_basics.py::test_deployed_share_links_are_the_share_page` (8 templates × 2 envs), `::test_the_default_share_link_is_the_share_page`, the staging walk; `tests/unit/test_client_config.py::test_production_refuses_placeholders` |
| 8 | Contract 0.13.14: the operation, the pattern, the marks gone, the CHANGELOG; drift OK | `tests/contract/test_b23e_responses_match_contract.py` (fast: HTML, public, the patterns; slow: every status's content type, the `Location` pattern, the 503 through `check()`), `test_b17_v2_contract.py` (C36, `::test_no_b23e_mark_left`), `test_routes_match_contract.py` (GET and HEAD), `test_contract_valid.py`; `python -m tools.contract_marks`: no B23e line |
| 9 | (folded) the phone login's paths pass the public ingress, exact paths only | ingress `::test_public_prefixes_reach_the_api` (6 new rows), `::test_everything_else_is_404_at_the_edge` (6 new paths), `::test_the_handle_check_and_share_locations_log_emerg_only` |
| 10 | The preview agents are recognised; browsers, in-app browsers and a Cubot phone are people | unit `::test_preview_agents` (22), `::test_browsers_are_people` (8), `::test_a_long_user_agent_is_read_only_so_far` |
| D7 | Crawler reads capped (503), a person's 302 takes no slot | `test_share_page.py::test_crawler_reads_are_capped`; the contract test's 503 |

**Runs** (AC power; load 1.8–5; no timing test among them):
- `make check` on `97251be`: green, 3,533 passed, 1 skipped, 5 xfailed. On `d42584f`, after the merge of
  `main`: green, 3,556 passed, 1 skipped, 5 xfailed; import-linter 6 kept; mypy clean. `bandit` on
  `public_log` and `config.py` and `tools.contract_drift` are clean.
- The slow API files on the merged code (`719add2`): `test_share_page.py`, `test_b23e_responses_match_contract.py`,
  `test_b19a_responses_match_contract.py`, `test_b05_responses_match_contract.py` and `test_drops_api.py`: 78 tests,
  77 passed. The 1 failure was a test fault: the app's handler answers the planted error with a 500 instead of
  raising it. It was fixed in `17539e6` and passed.
- `tests/ingress` (real nginx, three processes) on `17539e6`: 141 tests, 140 passed. The 1 failure was a test
  fault: `%39` is an escaped digit, not a separator, so nginx decodes it and the API gets the code. It was fixed in
  `d42584f`. On `d42584f` the whole module passed, 141 of 141, with its PII scan of every log at teardown clean.
- More of the slow files the diff reaches (the same router, config, the PII log scan), on `d42584f`:
  `test_public_log_api.py`, `test_b23a_winners_api.py`, `test_config_api.py`, `test_no_pii_in_logs.py`,
  `test_b23a_responses_match_contract.py`, `test_b18_responses_match_contract.py` and `test_b09e_schema.py`: 63
  tests, 62 passed. The 1 failure predates B23e: `tests/integration/test_config_api.py:43` still expects 4
  default phases, B26a made them 5 (Last call), and B23e's diff doesn't touch that file (follow-up 1).
- `make check` on `b7604d9` (after both reviews' fixes): green, 3,556 passed, 1 skipped, 5 xfailed; 6 contracts
  kept.
- After contract-keeper's fixes, on `e8f8f7a`: `test_b23e_responses_match_contract.py` (with HEAD) and
  `test_share_page.py`: 24 passed. Every fast contract test passes with `-W error::UserWarning` (no duplicate
  operation id).
- **Final, on `b7604d9` (after both reviews' fixes):** `test_share_page.py`, `test_b23e_responses_match_contract.py`
  and the whole `tests/ingress` module: **165 passed** (24 + 141), the ingress PII scan clean.
- Folded at /pm's word: `tests/integration/test_config_api.py:43` expected B26a's four default phases. It was
  broken on `main` since B26a's merge and never caught, because the gates are owed. It now pins the five, with
  Last call's 0:10 from 60 min (`bba890a`), and the file passed (9 of 9).

## 3. Reviews

| Reviewer | On | BLOCKER | MAJOR | MINOR | NIT | Fixed in |
|---|---|---|---|---|---|---|
| contract-keeper | `719add2` (read to `e8f8f7a`) | 0 | 2 | 5 | 8 | `e8f8f7a`: both MAJORs, all MINORs, NITs 1–5 and 7 |
| security-privacy | `e8f8f7a` | 0 | 0 | 2 | 7 | `b7604d9`: both MINORs, NITs 1, 2, 3, 5 |

ledger-money and concurrency-clock weren't run: no money moves, and nothing takes a lock or reads the clock. No
reviewer re-read the fixes; the files they changed ran on them (§2: 165 passed on `b7604d9`).

**Fixed (contract-keeper):**
- MAJOR 1: drop-frontend's `contract.test.ts` counts user-facing operations (41) and would find `GET /share/{code}`.
  The operation has a tag of its own, `share` (with a description), and the CHANGELOG tells the frontend to leave it
  out of that filter, with no mock handler.
- MAJOR 2: `.env.example` still held `http://localhost:3000/drop?code={code}`, and `make dev` copies it. It now holds
  the https share page, with its comments fixed. The contract says a development server's template is its own
  setting, and the CHANGELOG tells developers to edit an older `.env`. See §5 for why dev isn't forced to https.
- MINOR 1: the contract's general rules now name the share page: the error format's one exception, the cacheable
  answers, and the ingress limits.
- MINOR 2: "every HTML answer" carries the headers, not every answer (the 503 is problem+json).
- MINOR 3: the share host answers a path that isn't code-shaped itself, as problem+json; the API's own 404 is
  HTML.
- MINOR 4: a "Server and ingress" line in the CHANGELOG covers the share server and the phone login's paths.
- MINOR 5: the entry closes with **Contract requests answered:** 013 and **Marks removed** (B23e), as the other
  0.13.x entries do.
- NIT 1: GET and HEAD are separate routes, so their operation ids differ (FastAPI warned about the duplicate).
- NIT 2: the contract test sends HEAD (200, 302, 404, with no body).
- NIT 3: C36 points at `Config.links.shareHost`.
- NIT 4: by-code's summary reads "links into the app".
- NIT 5: the mock note says the frontend's mock already matches the pattern and should mirror `/d/`.
- NIT 7: the deploy order says what a link shared before step 2 gets.

**Fixed (security-privacy):**
- MINOR 1: the share host's log mask was case-sensitive (`/D/0977123456` would be logged in full) and left other
  paths as sent. Now any `/d/` path that isn't code-shaped is logged `/d/-` in any case, and anything else `/-`,
  refused spellings included. The test covers six such paths.
- MINOR 2: the crawler cap was `PUBLIC_LOG_MAX_IN_FLIGHT` (4), so anonymous public reads could hold 12 of the API's
  20 pool connections. It is now `SHARE_MAX_IN_FLIGHT = 2` (one indexed lookup each): the three public caps hold at
  most 10, half the pool.
- NIT 1: a template test pins the share location's `headers.conf` include (HSTS in production; empty in the
  tests).
- NIT 2: the README says the share server shares `DROP_PUBLIC_LISTEN`, so its socket options can't be repeated.
- NIT 3: the README says a cache in front must key on `User-Agent` for `/d/`, or not cache it.
- NIT 5: `proxy_hide_header X-Server-Time` keeps a stale clock reading out of cached answers (tested).

**Left:**
- contract-keeper NIT 6: `Vary`, the CSP and `Cache-Control` are described in prose, not declared as response
  headers (optional, as the reviewer said).
- contract-keeper NIT 8 is the close's board work (§ Board changes).
- security-privacy NIT 4: no `Vary: Origin`. Nothing fetches the page cross-origin, and the CORS middleware adds
  `Vary: Origin` itself where it answers an allowed origin.
- security-privacy NIT 6: people's 302s count against the share host's per-address zone. This is a tuning note:
  the README says keep it generous for carrier NAT, and limiting only crawler User-Agents at the edge would mean a
  second copy of the list.
- security-privacy NIT 7: the plan's §8 list named Pinterest and Snapchat. The build leaves them out on purpose:
  their in-app browsers carry those names, so people would get the preview page instead of the 302. The cost is a
  generic preview there.

## 4. Gates owed

At the owner's word (27 Nov 2026), no `make gate` / `make perf` / `make verify` ran.
- **`make gate`** on `task/B23e` against `main` (`d589157`).
  - `make gate DRY=1` on `d42584f` (after the merge of `87f2b41`): 25 changed paths, **88 of 154 slow files, 1,448
    of 2,458 slow tests**, "perf: no perf path changed".
  - The public_log router and service reach every file that calls `/v1/drops/{dropId}/bids` or `/result` (the bid
    and close concurrency files through `tests._bidders`). `config.py` and `drops/interface.py` reach the rest.
    `tests/ingress` is in the selection.
  - Of those, about 300 ran here (§2: the share, drops, B05, B19a, B23a, B18, B09e, public log, config, PII files
    and the whole ingress module).
- **No `make perf`:** no perf path changed. `api.py`, the middlewares, the bid path, the engine, the gateway and the
  webhook are untouched (plan D2: the cache rule is the share host's). `app/shared/config.py` is a startup
  validator, not a perf path.

## 5. Decisions taken (the owner's standing approval, 27 Nov 2026)

D1–D10 as in the plan §3, and the five doc conflicts of plan §4 answered as listed there. Two decisions changed in
review:
- **D3, from contract-keeper MAJOR 2:**
  - dev and test keep B19a's looser rule, and the contract now says so;
  - `.env.example` holds the share page, https;
  - a `.env` copied before 0.13.14 keeps the old http deep link until it is edited (the CHANGELOG tells
    developers).
  - Requiring https everywhere was set aside: an existing `.env` with the old value would stop `make dev` and any
    test that reads `.env`, and B23e can't read the owner's `.env` to check.
- **D2's tag:** the operation has a tag of its own, `share`, so a client's coverage of user-facing operations can
  leave it out (contract-keeper MAJOR 1). Plan §5 said `share`; the first build used `public`.

## 6. Deviations

- **`HEAD /share/{code}`** is a contract operation of its own. FastAPI answers 405 to HEAD on a GET route, some
  unfurlers ask with HEAD first, and the drift tool needs every `/v1` method in the contract. The GET and HEAD
  routes are separate, each with its own operation id.
- **People get the 302 without a database read** (plan D4's reading). An unknown or DRAFT code sends a person to
  the app, which shows its own "not found". For a crawler it is 404.
- **The contract's general rules changed:** errors are problem+json "but the share page's own 404"; the cacheable
  answers and the ingress limits name the share page.
- **Outside the planned files:** `.env.example`, `tests/integration/test_config_api.py` (/pm's fold), `docs/tdd.md`,
  `app/modules/drops/README.md` and `share()`'s docstring (after B20a's merge, as the brief allowed).

## 7. Follow-ups

1. **Check the previews by hand on staging** (plan §8), at M6's copy review: WhatsApp, Telegram and Facebook
   Messenger. Check that each shows the tags, the 720 px WebP image and the copy, and that a tap opens the app. The
   crawler list is an assumption until then.
2. **The share host's staging deploy** (runbook review), in this order:
   - DNS and TLS for the share host;
   - `DROP_SHARE_HOST` and `DROP_SHARE_READS_*` on the ingress;
   - then the API with `SHARE_URL_TEMPLATE=https://<share host>/d/{code}`, which replaces B19a's
     `…/drop?code={code}` row. Staging refuses to start otherwise.
3. **drop-frontend:** 013 → in-contract (synced at its 0.13.14 sync). Sync 0.13.14 as the CHANGELOG's frontend
   note says: the marks table; `contract.test.ts`' user-facing filter leaves out the `share` tag (count stays 41);
   the share mock mirrors `/d/`.
4. **Developers' `.env`:** a copy made before 0.13.14 keeps the old http deep link (dev accepts it). Edit the line or
   delete it. A later task could refuse http in dev too, once every `.env` is known to be updated.
5. **The share page in other languages** (O8: English by default): an Amharic preview would need the copy and a
   rule for choosing it (a crawler sends no user locale). For M6's copy review.

## Board changes for the merge

For /pm to apply at the merge. This session edits neither `docs/tasks/README.md` nor `BACKLOG.md`. These come from
the project-lead's close (read-only, 28 Nov 2026), with the reviews on `719add2` (contract-keeper) and `e8f8f7a`
(security-privacy) and the fixes `e8f8f7a` and `b7604d9`. Contract-keeper NIT 8 (the board's rows) is this section.
No new follow-up spec: nothing left is a MAJOR, or a money, locking, clock or security bug.

**BACKLOG §1, add:**
- [ ] **B23e** — reviews: contract-keeper on `719add2` (read to `e8f8f7a`) 0 BLOCKER, 2 MAJOR, 5 MINOR, 8 NIT;
  security-privacy on `e8f8f7a` 0, 0, 2 MINOR, 7 NIT; ledger-money and concurrency-clock not run (no money, lock or
  clock). Fixes `e8f8f7a` (contract MAJORs 1–2, MINORs 1–5, NITs 1–5 and 7) and `b7604d9` (security MINORs 1–2, NITs
  1–3 and 5); no reviewer re-read them. On `b7604d9`: `make check` 3,556 passed; `test_share_page.py`,
  `test_b23e_responses_match_contract.py` and `tests/ingress` 165 passed, the ingress PII scan clean; `make gate`
  owed (§3). No BLOCKER or MAJOR open. Left: contract NIT 6 (§4, no task yet); security NIT 6 (§4 B12b), NIT 7 (§3,
  the share previews row), NIT 4 (kept: nothing fetches the page cross-origin, and the CORS middleware adds
  `Vary: Origin` where it answers an allowed origin)

**BACKLOG §2, add** (after the 0.13.13 row):
- [ ] drop-frontend syncs contract 0.13.14 (B23e, merged `<B23e's merge>`; B21a's room takes 0.13.15): the generated
  marks table loses B23e's two entries (`GET /drops/{dropId}/share 200`, `Config.links.shareHost`);
  `packages/api/src/mocks/contract.test.ts`' user-facing filter leaves out the `share` tag (or `/share/`), so its
  count stays 41, and `GET /share/{code}` gets no mock handler (its 404 is HTML); the share mock's `url` becomes
  `https://drop.test/d/<code>` (it already matches `^https://`); links are still built as
  `https://<config.links.shareHost>/d/<code>` (F31). Request 013 → in-contract (its front matter still says
  `accepted`). Told by /pm, 28 Nov 2026 — B23e report §7.3, CHANGELOG 0.13.14 — at its next contract sync, before
  V6's share sheet relies on the page (assumed: the report names no point)

**BACKLOG §2, reword (the 0.13.13 row):** "(B20a, merged `87f2b41`; B23e's share page takes 0.13.14)" → "(B20a,
merged `87f2b41`; B23e's share page is 0.13.14, the row below)".

**BACKLOG §3, edits:**
- The owed `make gate` row:
  - "B16d, B19a, B27, B16e, B19b, B23a, B26a, B24 and B20a: `make gate`" → "B16d, B19a, B27, B16e, B19b, B23a, B26a,
    B24, B20a and B23e: `make gate`"; "for B20a, 27 and 28 Nov 2026" → "for B20a, 27 and 28 Nov 2026; for B23e, 27
    Nov 2026"; "all nine merge without it" → "all ten merge without it".
  - "`make gate DIFF=12a1bd2..87f2b41` (main before B16d's merge to B20a's merge `87f2b41`; B26a's, B24's and B20a's
    gates fall inside it;" → "`make gate DIFF=12a1bd2..<B23e's merge>` (main before B16d's merge to B23e's merge;
    B26a's, B24's, B20a's and B23e's gates fall inside it, and B21a's if it merges first;".
  - After "`make gate DIFF=363ad2a..87f2b41` if run on its own", insert: "; B23e's branch alone: 25 changed paths, 88
    of 154 slow files, 1,448 of 2,458 slow tests, 'perf: no perf path changed' (`make gate DRY=1` on `d42584f`, base
    `87f2b41`; `bba890a` and `e8f8f7a` then added `tests/integration/test_config_api.py` and `.env.example`, not
    re-counted): `make gate DIFF=<B23e's merge>^1..<B23e's merge>` if run on its own".
  - "B16d, B27, B16e, B19b, B23a and B24 need none" → "B16d, B27, B16e, B19b, B23a, B24 and B23e need none"; after
    B24's clause ("… and the contract tests' `check()`, "perf: no perf path changed";") insert "B23e: `public_log`'s
    share route, `app/shared/config.py`'s template check, one re-export in `drops/interface.py`, the ingress, "perf:
    no perf path changed", B13b MAJOR 3 kept (its row below);". Leave "B13b MAJOR 3 kept for both" as it is.
  - Ran instead: before "— B16d, B19a, B27, B16e, B19b, B23a, B26a, B24 and B20a reports", insert "; B23e's share,
    drops, B05 and B19a contract files (78; one test fault fixed in `17539e6`), `tests/ingress` 141 of 141 on
    `d42584f` (one test fault fixed there), seven more files it reaches (63; the one failure,
    `test_config_api.py:43`, B26a's, fixed in `bba890a`: 9 of 9), and on `b7604d9` the share and B23e contract files
    with `tests/ingress` 165 passed, `make check` 3,556 passed"; the list → "B16d, B19a, B27, B16e, B19b, B23a, B26a,
    B24, B20a and B23e reports".
- The B13b row (the owner's calls, MAJOR 3): after B24's "… quoted in its report §4)", append "; **kept** for B23e
  (assumed under the owner's standing approval, 27 Nov 2026: one re-export of the existing `get_public_by_code` in
  `app/modules/drops/interface.py` and a docstring in `drops/service.py`, nothing the bid transaction runs; B23e's
  report §4 says no perf path changed but doesn't quote MAJOR 3, so the owner confirms with the merge)".
- B12 criterion 3 (the runbook review): inside "(B18a's 0013, B19a's 0015, B26a's 0016: … then deploy the server)",
  before the closing parenthesis, add "; B23e's share host: its DNS and TLS and the ingress's share server first,
  then the API's template (the staging row below)".
- **Replace** the row "B19a, at its first staging deploy: `SHARE_URL_TEMPLATE` from `…/drop?id={drop_id}` to
  `…/drop?code={code}` …" with:
  - [ ] B19a and B23e, at the first staging deploy, in this order: the share host's DNS and TLS; the ingress's share
    server (`DROP_SHARE_HOST`, `DROP_SHARE_READS_RATE` / `_BURST`, `drop/tls_share.conf`:
    `infra/deploy/nginx/README.md`); then the API with `SHARE_URL_TEMPLATE=https://<share host>/d/{code}` (from
    `…/drop?id={drop_id}`; since 0.13.14 staging and production refuse any other template, B19a's
    `…/drop?code={code}` included; a link shared before the API step gets a `no-store` problem+json 404). 0015
    applied between drops (it refuses, 55006, while one is LIVE or PAUSED), with drop-frontend's 0.13.7 build (§2);
    in one deploy with B26a, 0015 and 0016 both between drops, then the server (the row below) — into
    `docs/runbooks/` with the owner's runbook review (B12 criterion 3) — B19a report Follow-ups 3, B23e report §7.2,
    CHANGELOG 0.13.14's deploy order — before B19a reaches staging
- **Add** (after it):
  - [ ] B23e: the share previews checked by hand on staging, with the page's copy (plan D5's draft: by state,
    English, O8): WhatsApp, Telegram and Facebook Messenger each show the tags, the 720 px WebP image and the copy,
    and a tap opens the app. The preview-agent list (`app/modules/public_log/share_page.py`) is an assumption until
    then; Pinterest and Snapchat are left out on purpose (their in-app browsers carry those names), so their
    previews are generic (security-privacy NIT 7) — B23e report §7.1, plan §8 — at M6's copy review (TDD M6), after
    the staging row above; before the pilot (assumed: the report names no milestone)

**BACKLOG §4:**
- **Remove `### B23e`** and its two rows (013's https share page; `Config.links.shareHost`'s `x-pending`): done by
  B23e (CHANGELOG 0.13.14, "Contract requests answered" and "Marks removed").
- **`### B16b`, remove** the row "The public ingress allowlist … lists none of the phone login's paths …": done by
  B23e (plan D10, criterion 9: the six exact paths, with `tests/ingress`; CHANGELOG 0.13.14's "Server and
  ingress").
- **`### B12b`, add:**
  - [ ] The share host's per-address zone (`DROP_SHARE_READS_RATE` / `_BURST`) counts people's 302s too, so a viral
    link behind one carrier-NAT address shares one bucket with the crawlers. Tune it with a load scenario for a
    shared link's rush, or limit only preview User-Agents at the edge (a second copy of `share_page.py`'s list) —
    B23e security-privacy NIT 6 (left; the nginx README says keep it generous) — B12b's rate-limit work, before the
    share host takes real traffic (assumed)
- **`### No task yet`, add:**
  - [ ] `GET|HEAD /share/{code}`'s `Vary`, `Content-Security-Policy` and `Cache-Control` are described in prose, not
    declared as response `headers` — B23e contract-keeper NIT 6 (left, optional) — the next task that changes
    `/share/{code}` in the contract
  - [ ] Dev and test accept an http `SHARE_URL_TEMPLATE` (B23e D3, contract-keeper MAJOR 2): a `.env` copied before
    0.13.14 keeps `http://localhost:3000/drop?code={code}`, so `make dev`'s share links skip the share page. Refuse
    http in dev too once every developer's `.env` is known to be updated (the tests aren't affected:
    `tests/_api.py` builds `Settings(_env_file=None)`) — B23e report §7.4 — the next task that changes
    `share_url_template_for` or the template's check
  - [ ] The share page in Amharic (and Afaan Oromo): the copy, and a rule for choosing it, since a crawler sends no
    user locale (O8: English by default) — B23e report §7.5 — the owner's call at M6's copy review (the §3 previews
    row)
- **`### No task yet`, the `tools/board.py` row** (seen at this close; the lead's): append "; run from a worktree,
  `make board` prints 'drop-frontend not found (set DROP_FRONTEND_DIR)', so it misses the contract requests there
  (assumed: it looks beside the working tree, not beside the main checkout that `git rev-parse --git-common-dir`
  names)".

**Spec (not this close's to edit):** `docs/tasks/B23e/spec.md`'s Status still says "proposed, not started". At the
merge: "auto-approved (`/task B23e auto`, the owner's standing approval, 27 Nov 2026); merged `<B23e's merge>`". The
board gives the state either way.

**At the merge (not a row):** main is `b6f3b76` (the Parked lines for B20, B23 and B26), which isn't merged into the
branch. It changes only the README, which the branch doesn't touch, so no conflict is expected. B23e is 0.13.14 and
merges before B21a (0.13.15). B21a's session then merges main and sets 0.13.15, with text conflicts expected in the
CHANGELOG's head, `openapi.yaml`'s `info.version` and `tests/contract/test_b17_v2_contract.py`.

**README "Next up"** (the project-lead's block; Parked unchanged):

```
Updated 28 Nov 2026, main `<B23e's merge>` (contract 0.13.14, migration head 0016). M1 left: B16b (the sender ID).
M2: B21a → B21b, B20b, B20c, B21c (B26b with V14). M3: B22 → B25; B23b–d.

- **In flight:** B21a — the players-only room, own worktree (`task/B21a`; 0.13.15 after B23e, no migration; perf
  required, owed at your word).
- **Next:** [B23d](B23d/spec.md) — the claim's typed name: 0017 on `prize_claims`, `Claim`'s four fields, the
  redaction key (M, ~2 h + gates, assumed). The one ready task that may run beside B21a: no bid path or engine.
- **Then:** B21b (bid log for players, `paused` 005) after B21a; [B20b](B20b/spec.md) (0018, perf; unblocks B22);
  [B20c](B20c/spec.md); B21c (020), one at a time on the bid path; [B23b](B23b/spec.md) after B26a's perf; [B23c](B23c/spec.md).
- **Alongside, own session:** none: B21a and B23d are the two sessions (they share only the contract chain, 0.13.15
  and 0.13.16 in merge order).
- **Your asks:** merge `task/B23e` (`make gate` owed, no perf); B26a's `make perf AB=cf43158` then B20a's
  `AB=363ad2a`, AC power, alone (B21a's A/B and B23b wait); `.env`'s old `SHARE_URL_TEMPLATE` line, if still there.
- **Owed before launch:** BACKLOG §3 — demo: `make gate DIFF=12a1bd2..<merge>`, B16's, B16–B20a perf (6 rows), a
  full `make verify`, rule 11; staging: B19a/B26a/B23e deploys; pilot: B18 A/B, B21 knee, share previews; launch: B12.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.14 (0.13.11 with F37, 0.13.13 with F14); V5 → B21's
  deploy; V14 → B26b, B25; AfroMessage sender ID → B16b; 021 → B22; 022 → B23c.
```

**Next (the project-lead's pick):** B23d — the claim's typed recipient name, in the second session beside B21a · M
(~2 h + gates, assumed: one migration, 0017 on `prize_claims` (0011's guard), one operation and `Claim`'s four
marked fields, `claims/service.py` at 598 lines, one redaction key). If its scope finds it L, split it: the name at
the claim (0017, `NAME_REQUIRED`, the redaction key) first, then editing it until DELIVERY_AGREED (`NAME_LOCKED`,
the re-POST, `confirmedAt`). Then B21b once B21a merges, then B20b and B20c (never beside a B21 part: the joint plan's
B26/B20/B21 rule), B21c, B23b after B26a's perf, B23c.

**Owner asks:** merge `task/B23e` (`make gate` owed, §3; no perf); confirm B13b MAJOR 3 "kept" for B23e (one
re-export in `drops/interface.py`, assumed under the standing approval); B26a's `make perf AB=cf43158` then B20a's
`AB=363ad2a`, on AC power, alone; edit or delete `.env`'s `SHARE_URL_TEMPLATE` line if it still holds the old http
deep link (CHANGELOG 0.13.14).
