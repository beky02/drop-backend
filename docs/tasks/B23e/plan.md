# B23e plan — the share page (`https://<shareHost>/d/{code}`)

**auto-approved** (`/task B23e auto`, started by /pm in parallel mode beside B20a). The D-answers below are the
recommended ones, taken under **the owner's standing approval (27 Nov 2026)**: "Yeah lets accept there
recommendations". None is money, a golden file, a breaking contract change or a removed protection, and every doc
conflict below has a recommendation.

Branch `task/B23e` from `main` `363ad2a` (contract 0.13.12, migration head 0016). Contract **0.13.14**: B20a takes
0.13.13 and merges first; the CHANGELOG heading stays "0.13.x (B23e)" until then.

## 1. What it does
A share link that previews well in messengers and opens the app (spec Goal; O25: no sharer, O8: English).

- `GET https://<shareHost>/d/<code>` reaches a new share-host `server` in the public ingress, which hands it to the
  API's `GET /v1/share/{code}` (`app/modules/public_log`, a router `api.py` already includes).
- **A link-preview crawler** (known by its `User-Agent`) gets **200** `text/html`: Open Graph and Twitter tags built
  from the drop's state (product, image, start in Addis, entry fee), English, no sharer and no user data, and a
  plain "Open in DROP" link.
- **Everyone else** gets **302** to `https://<webHost>/drop?code=<canonical code>` and a tiny HTML body with the
  same link. The redirect needs only the code, so a viral link's clicks never read the database.
- A path that isn't a code is **404** HTML. For a crawler, an unknown or DRAFT code is also 404 HTML.
- At the share host, 200 and 302 are `Cache-Control: public, max-age=60`, and everything else is `no-store`. Every
  answer from the route says `Vary: User-Agent`.
- `GET /drops/{dropId}/share`'s `url` becomes `https://<SHARE_HOST>/d/<code>` (`pattern: ^https://`), through
  `SHARE_URL_TEMPLATE`'s new default and check; `Config.links.shareHost`'s `x-pending` goes.

## 2. Acceptance criteria → tests
The spec has no criteria; these are the project-lead's eight (scope brief), adjusted to the D-answers.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | A crawler's `GET /d/DR-XXXXX` through the share host: 200 `text/html; charset=utf-8`, with `og:title`, `og:description`, `og:image` (https only), `og:url` (= the share url), `og:site_name`, `twitter:card`, `<html lang="en">`, `noindex`. No sharer, no handle, no user data. The body is the same with or without `Authorization` or a cookie. | `tests/integration/test_share_page.py::test_a_crawler_gets_the_preview_page`, `::test_the_page_is_the_same_for_everyone`; `tests/ingress/test_ingress.py::test_the_share_host_serves_the_page` |
| 2 | Anyone else gets 302 to `https://<WEB_HOST>/drop?code=<canonical>`, built only from `WEB_HOST` and `core.drop_codes.parse`'s canonical code (no open redirect; any spelling `parse` reads goes to the canonical one), with no database read. | `test_share_page.py::test_a_person_is_sent_to_the_app`, `::test_the_redirect_reads_no_database`, `::test_any_spelling_redirects_to_the_canonical_code`; `test_ingress.py::test_the_share_host_serves_the_page` |
| 3 | Admin text and URLs are escaped: a product named `<script>"'&` renders inert in text and in attributes. A non-https image is left out. | `tests/unit/test_share_page.py::test_admin_text_is_escaped`, `::test_only_an_https_image_is_shown` |
| 4 | At the share host, 200 and 302 are `public, max-age=60`; a 404 (edge or API) and any other answer are `no-store`. The API itself stays `no-store` (its default: see D2). Every answer says `Vary: User-Agent`. | `test_ingress.py::test_the_share_page_is_cached_60_s_and_its_404_never`; `test_share_page.py::test_the_api_answers_vary_on_user_agent` |
| 5 | A path that isn't code-shaped is 404 at the edge and logged as `/d/-` (B19a's rule). At the API, a non-code is 404 HTML without a database read. For a crawler, an unknown or DRAFT code is 404 HTML. | `test_ingress.py::test_the_share_host_logs_only_code_shaped_paths`, `::test_the_share_host_serves_nothing_else`; `test_share_page.py::test_not_a_code_is_404`, `::test_an_unknown_or_draft_code_is_404_for_a_crawler` |
| 6 | The share host serves `/d/<code>` only: `/v1/*`, `/`, `/d/` and `/d/<code>/x` are 404 there. The API host doesn't serve `/d/` or `/v1/share/`. | `test_ingress.py::test_the_share_host_serves_nothing_else`, `::test_everything_else_is_404_at_the_edge` (two new paths) |
| 7 | `GET /drops/{dropId}/share`'s `url` is `https://<SHARE_HOST>/d/<code>` and matches `^https://`. Staging and production refuse any other template (`SHARE_URL_TEMPLATE must be https://<SHARE_HOST>/d/{code}`). | `tests/integration/test_drops_api.py::test_share_url_and_locale_text`, `tests/contract/test_b19a_responses_match_contract.py`, `tests/unit/test_shared_basics.py` (the staging walk, the guards table), `tests/unit/test_client_config.py` |
| 8 | Contract 0.13.14: the new operation, the pattern, two `x-pending` marks gone, the CHANGELOG entry (deploy rows, frontend note). Drift OK. C36 updated. | `make check` (drift, contract tests), `tests/contract/test_b23e_responses_match_contract.py`, `tests/contract/test_b17_v2_contract.py` (C36, `test_no_b23e_mark_left`) |
| 9 | Folded (B16b row, B16c security-privacy MINOR 3): the public ingress lets the phone login's paths through (`/v1/auth/otp/request`, `/v1/auth/otp/verify`, `/v1/auth/signup`, `/v1/auth/logout`, `/v1/handles/check`, `/v1/handles/suggest`), exact paths only. | `test_ingress.py::test_public_prefixes_reach_the_api` (new rows), `::test_everything_else_is_404_at_the_edge` (`/v1/auth/otp`, `/v1/handles`, `/v1/handles/x`) |
| 10 | Crawler detection: the listed preview agents are recognised, and ordinary browsers (Android Chrome, iOS Safari, Telegram's and Facebook's in-app browsers, a Cubot phone) are not. | `tests/unit/test_share_page.py::test_preview_agents`, `::test_browsers_are_people` |

## 3. Decisions (the owner's standing approval, 27 Nov 2026)

- **D1, how the page sends people on → crawler split (B).**
  - Link-preview crawlers follow a 302 and read the target's tags, so a plain 302 for everyone shows the app's generic
    preview. A `<meta refresh>` page (the lead's A) has the same risk: Facebook's crawler follows meta refresh.
  - So known preview agents (one case-insensitive list in `public_log/share_page.py`) get the 200 page; everyone else
    gets the 302 that A7 and the contract describe.
  - A misread person sees the page and its link (one tap). A misread crawler shows the generic preview.
  - Neither page carries a script.
  - Cost: the list needs upkeep, and `Vary: User-Agent` is needed.
- **D2, where the route lives → `public_log`, `GET /v1/share/{code}`, as a contract operation (A).**
  - `api.py` stays untouched, so no perf.
  - The share host's ingress rewrites `/d/<code>` to it and sets the 60 s cache on 200 and 302.
  - Cost: two layers. The API answers `no-store` (its fail-closed default), and the ingress makes the share host's
    200/302 cacheable. Another load balancer must copy the rule (the nginx README's check list says so).
  - In dev without nginx, the page is `http://localhost:8000/v1/share/<code>`.
- **D3, the pattern in dev and test → the default becomes `https://localhost:3000/d/{code}` (B).**
  - This matches `SHARE_HOST`'s default and what the frontend builds from `links.shareHost`. Every environment's
    default now passes `^https://`.
  - Staging and production require exactly `https://<SHARE_HOST>/d/{code}`. This replaces "must link to WEB_HOST":
    share links are on the share host now. No protection is removed: it is still set explicitly and https.
  - Dev and test keep B19a's looser rule (http(s), exactly one `{code}`).
- **D4, unknown, DRAFT or malformed codes → 404 HTML, `no-store`.**
  - The page has a generic title and a link to `https://<webHost>/`.
  - A person with a code-shaped path is redirected without a lookup; the app shows its own "not found", and nothing
    leaks that by-code doesn't already show.
- **D5, copy by state** (a draft for M6's copy review, English, O8):
  - SCHEDULED: "Goes live dd/mm HH:MM (Addis time). Entry ETB 10. The last bidder wins it." (`free` at 0, as the share text)
  - LIVE, PAUSED: "Live now. Entry …. The last bidder wins it."
  - AWARDED, FULFILLED, FORFEITED, NO_WINNER: "This drop has ended." (no winner name)
  - CANCELLED: "This drop was cancelled."
  - POSTPONED (old drops): "This drop was postponed."
  - Title: "<product> on DROP".
  - Image: `imageMedium`, else the main image; https only (WebP at 720 px; the staging check below confirms the
    messengers show it).
- **D6, the share host's own ingress `server`.**
  - It is selected by `server_name ${DROP_SHARE_HOST}`; the API host's server stays the listener's default.
  - It has its own TLS snippet (`drop/tls_share.conf`, empty in the tests), the same refusals (encoded separators,
    `//`, dot segments), deny by default, and GET and HEAD only.
  - It has its own per-address limit (`DROP_SHARE_READS_RATE` / `_BURST`; README: generous, since crawlers come from
    few addresses and carrier NAT shares one).
  - The query is dropped on the way in (`?fbclid=…`). Logs show the path only, `/d/-` when it isn't code-shaped.
- **D7, crawler reads are capped.**
  - Their own per-process in-flight cap, `PUBLIC_LOG_MAX_IN_FLIGHT` in size, made on the first read as `/winners`'
    is (503 over it).
  - No statement time limit: the read is one lookup on the unique `drops.code`.
- **D8, the drop is read through `drops.interface`** (/pm's rule): one new re-export, `get_public_by_code` (B20a
  told first). The page uses only the fields it shows.
- **D9, response headers set by the route:**
  - `Content-Security-Policy: default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`
  - `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`
  - `Vary: User-Agent`
- **D10, folding B16b's allowlist row** (the lead's pick: the same file and tests, ~15 min).

## 4. Doc conflicts (listed, each with the answer taken above)
1. **The contract's `url` `pattern: ^https://` (013, A7, the spec) vs dev's `http://localhost:3000` defaults**
   (`config.py:145`, `:198`). → D3: the default becomes https. The description keeps "a development server may be
   set to http".
2. **"302 to the app" (A7, the contract, the spec's Scope) vs "previews well in messengers" (the spec's Goal, O25).**
   → D1: a 302 for people, the 200 page for crawlers. The contract's wording says so.
3. **"It isn't an API operation (not under `/v1`)" (contract, `/drops/{dropId}/share`) vs placing it with no perf.**
   → D2: a `/v1` contract operation, reached through the share host. The description changes.
4. **"Cached 60 s" vs the API's `no-store` on every path it doesn't list** (`api.py:88–121`). → D2: the share host's
   ingress sets it. The nginx README lists it for any other load balancer.
5. **`SHARE_URL_TEMPLATE` "must link to WEB_HOST" (`config.py:571`) vs share links on `SHARE_HOST` (A7).** → D3.

## 5. Files
- **Contract first** (`contracts/openapi.yaml`, `contracts/CHANGELOG.md`):
  - new `GET /share/{code}` (tag `share`, `security: []`): 200 `text/html`, 302 (`Location`), 404 `text/html`, 503
    problem+json;
  - `/drops/{dropId}/share`: `url` gains `pattern: ^https://` and 013's description; the "Until B23e" sentence and the
    B23e `x-pending` go;
  - `Config.links.shareHost`: its `x-pending` goes and the description changes;
  - `info.version` → 0.13.14 (after B20a);
  - CHANGELOG "0.13.x (B23e)".
- **Code:**
  - `app/modules/public_log/share_page.py` (new, pure): preview agents, copy, render, the 404 page;
  - `public_log/router.py`: the route and its cap;
  - `public_log/service.py`: the read through `drops.interface`;
  - `public_log/README.md`;
  - `app/modules/drops/interface.py`: one re-export;
  - `app/shared/config.py`: the default and the check.
- **Ingress:**
  - `infra/deploy/nginx/templates/drop-public.conf.template`: the share server, its maps and its zone, plus D10's six
    paths;
  - `infra/deploy/nginx/drop/tls_share.conf` (new);
  - `infra/deploy/nginx/README.md`;
  - `tests/ingress/conftest.py` (`DROP_SHARE_HOST`, `DROP_SHARE_READS_*`, a `share` helper);
  - `tests/ingress/test_ingress.py`.
- **Tests:**
  - new: `tests/unit/test_share_page.py`, `tests/integration/test_share_page.py` (slow),
    `tests/contract/test_b23e_responses_match_contract.py` (slow);
  - changed: `tests/unit/test_shared_basics.py`, `tests/unit/test_client_config.py`,
    `tests/integration/test_drops_api.py` (one line), `tests/contract/test_b19a_responses_match_contract.py` (one
    line), `tests/contract/test_b17_v2_contract.py` (C36).
- **No migration, no WS change, no `ErrorCode`, no golden file, no new dependency.**

## 6. Backlog rows taken (the lead's)
- §4 B23e: "013: the https share page" (the pattern and its description; 013 → in-contract).
- §4 B23e: "`Config.links.shareHost`'s `x-pending` removed when the share page is served" (B18 contract-keeper).
- §4 B16b: "The public ingress allowlist lists none of the phone login's paths" (B16c security-privacy MINOR 3), as
  D10.

## 7. Gates and reviews
- The owner (27 Nov 2026): no `make gate` / `make perf` / `make verify` for now.
- **Run here:** `make check`, the new test files, `tests/ingress`, and the changed slow files' share tests. Slow runs
  go one at a time with B20a: "starting X now", then wait for its go.
- **Owed** (BACKLOG §3, at close): `make gate` on `task/B23e`. No perf: `api.py`, the bid path, the engine, the
  gateway and the webhook are untouched.
- **Reviewers:** security-privacy (a public, unauthenticated, cacheable HTML page: escaping, redirect, CSP, the
  crawler split, the new ingress server, its limit and log masking, the folded allowlist) and contract-keeper.
  ledger-money and concurrency-clock aren't needed: no money, lock or clock.

## 8. Risks
- **Crawler list.** It is an assumption (WhatsApp, Telegram, Facebook, X, LinkedIn, Slack, Discord, Skype/Teams,
  Viber, VK, Pinterest, Reddit, Snapchat, Mastodon, Embedly/Iframely, the search engines). A §3 row: check the
  previews by hand on staging at M6's copy review (WhatsApp, Telegram, Facebook Messenger), WebP included.
- **Two layers for one cache rule** (D2). The ingress test checks the edge's headers.
- **Deploy.** Staging's `SHARE_URL_TEMPLATE` must become `https://<share host>/d/{code}` or the API won't start. It
  also needs the share host's DNS and TLS and `DROP_SHARE_HOST` on the ingress. This is a §3 row for the runbook
  review, superseding B19a's `…/drop?code={code}` row.
- **Merge.** B20a edits `openapi.yaml`, the CHANGELOG head, `test_b17_v2_contract.py` and `test_drops_api.py`
  (different hunks). Take `main` after B20a's merge, then set 0.13.14.
- **Left for after B20a merges:** `drops/README.md:12` (the share row), `drops.service.share`'s docstring
  ("`/drop?code=`"), the TDD note (NITs, for /pm's follow-up list).
