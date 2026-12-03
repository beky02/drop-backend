# B29 report — admin products: create and list on the admin surface

Branch `task/B29` from main `8e62fa2` (contract 0.13.32, migration head 0023), in worktree `zealous-mayer-807edc`,
started by the Render staging session for the owner; finished 3 Dec 2026 for /pm ("Start both": B25a alongside).
Ready to merge at the report's commit; /pm merges, commits the board and tells drop-frontend. Contract **0.13.33**
(patch, not breaking); **no migration**, golden file, `ErrorCode` or flag. Plan auto-approved under **the owner's standing approval (27 Nov 2026)**.

## 1. What changed

- **`POST /v1/admin/products`** (`AdminProductCreate`) + Idempotency-Key, roles ADMIN and OPS, one admin → 201
  `AdminProduct` (`app/modules/admin/products_router.py`, included by `admin/router.py`, so `app/entrypoints/api.py`,
  a perf path, is unchanged). One transaction: `lock_key_nowait` → replay → image hosts → insert → read back →
  store → audit `product.created` last (category, condition, `costSantim`, `referencePriceSantim`, `stock`,
  `imageCount`; no text, not the name).
- **`GET /v1/admin/products`**, roles ADMIN, OPS, FINANCE, COMPLIANCE: the 500 newest, newest first, each with its
  `dropCount` and `createdAt`.
- **Validation** (`AdminProductCreateIn`, strict, exact): `name` 1–120; `specs` ≤ 30, keys 1–60, values 1–300;
  `condition` / `category` the contract's enums; `costSantim` / `referencePriceSantim` integers 0..1,000,000,000;
  `images` 1–10 and `imageSmall` / `imageMedium` as `ProductImageUrl` (0015's `HTTPS_URL`, ≤ 2,048); texts users
  see (name, specs, warranty, delivery terms, reference source, retailer reference) with no blanks at either end and
  no personal data, links or control characters (`public_text_problem`); `stock` 0..1,000,000, default 1. Every
  database CHECK family is refused by the API first (integration test).
- **One line** (security MINOR 1, contract-keeper MINOR 2): `name`, spec keys and values, `referenceSource` and
  `retailerReference` refuse `\n`, `\r`, U+2028 and U+2029 (a product name reaches notices, inbox rows, ledger
  labels and the share title); `warranty` and `deliveryTerms` keep their lines.
- **`PRODUCT_IMAGE_HOSTS`** (plan D2, B19a security NIT 2): exact host names, case-folded, at most 20; every image
  URL's authority must equal an entry (422 `product.image_host`, `errors[].loc` per field; a URL with a port or
  userinfo matches none: security MINOR 2); empty = any host; **required in production** (every process refuses to
  start there without it; `.env.example`). DROP-owned hosts only. Staging leaves it unset.
- **`modules/drops/products.py`** (it owns `products`): `create_product`, `list_products`, `check_image_hosts`;
  SQL in `repo.py`; exported through `interface.py`. `reference_evidence` is written `{}`.
- **Contract 0.13.33:** the two operations, `AdminProductCreate`, `ProductImageUrl`, `AdminProduct`; `POST
  /admin/drops`' "no admin route yet" corrected; CHANGELOG.
- **Docs:** `docs/runbooks/render-staging.md` "From Postman" (tunnel, token, collection, product → drop → publish)
  and a B29 line in "Every later deploy"; `docs/postman/drop-staging-admin.postman_collection.json` (no token or
  key; a test checks it against the contract); module READMEs; `tools/staging_drops.py`'s docstring.

- **Keyed-route checks:** the KeyBusy count (`tests/contract/test_b17_v2_contract.py`, 17 → 18) and an
  `admin-product` case in `tests/concurrency/test_key_in_progress.py` (a same-key repeat while the first holds the
  audit lock answers 503 at once).

## 2. Criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| 1 | create 201 `AdminProduct`; replay; key reuse 422; ADMIN/OPS pass, others 403, no token 401 | `tests/integration/test_admin_products_api.py` `test_create_201_audited_and_listed`, `test_replay_and_key_reuse`, `test_roles_that_create` ×2, `test_roles_that_may_not_create` ×3, `test_no_token_and_a_user_token`, `test_missing_key`: passed |
| 2 | every validation rule refuses; the API refuses before the database | `tests/unit/test_admin_product_schema.py` (78: `test_refused` per rule, bounds vs the contract, the 0015 pattern); integration `test_invalid_bodies_store_nothing` ×12 (each CHECK family, nothing stored), `test_image_host_allowlist`: passed |
| 3 | list newest first with cost, stock, `dropCount` | `test_list_newest_first_with_drop_count`, `test_list_roles`: passed |
| 4 | public process 404, admin process answers | `tests/unit/test_api_surface.py` (`/v1/admin/products`, `/v1/ADMIN/products` in `ADMIN_SPELLINGS`; the admin surface answers 401 for GET and POST): passed |
| 5 | one `product.created` row, no text; write routes gated | `test_create_201_audited_and_listed` asserts the exact `data`; `tests/meta/test_write_routes_gated.py` passed (in `make check`) |
| 6 | a product from the route makes and publishes a drop | `test_product_from_the_route_makes_a_drop`: passed (public `Product` has it; no cost or stock there) |
| 7 | drift clean, CHANGELOG 0.13.33, responses match | `python -m tools.contract_drift`: OK on `6b05d3f`; `tests/contract/test_b29_responses_match_contract.py` (31: every status vs its schema, the request schema and the code agree on 30 bodies): passed |
| D2 | `PRODUCT_IMAGE_HOSTS` parsed, required in production | `test_image_hosts_setting_*`, `test_production_requires_image_hosts`: passed |

## 3. Runs
- **`make check`** on `6b05d3f`: 4,677 passed, 1 skipped; ruff, mypy, import-linter (6 kept) clean. (4,668 on
  `2eeef23`, 4,675 on `be0b967`.)
- **The task's files** on `6b05d3f` (battery, so no timing judged; none is timed): unit 78, integration 25,
  contract 31 = 141 passed; `test_key_in_progress.py`'s `admin-product` case and `test_admin_drops_api.py`,
  `test_admin_auth.py`, `test_b05`/`test_b19a` contract files, `test_idempotency.py`, `test_no_pii_in_logs.py`,
  `test_drops_api.py`, `tests/meta` passed on `0184022`.
- **`make gate DRY=1`** on `0184022`: perf "no perf path changed" (`api.py` untouched); the slow selection is broad
  (the admin router and the drops repo reach most API tests through `tests._api`). **`make gate` owed** at the
  owner's word (no `make gate` / `make perf` / `make verify` for now): a §3 row.
- No migration, so no migration tests; no golden change (`make golden` in `make check`'s scope unchanged).

## 4. Reviews
- **security-privacy** on `0184022`: 0 BLOCKER, 0 MAJOR, 3 MINOR, 6 NIT. Fixed in `be0b967`: MINOR 1 (one line),
  MINOR 2 (exact authority, DROP-owned hosts only in the docs), MINOR 3 (Vault / secret variable, `TTL=900`,
  history, the collection test asserts an empty secret `adminToken`), NIT 5 (`.env.example`, every process in
  production), NIT 6 (the tunnel binds `127.0.0.1`), NIT 8 (drops README: products made before an allowlist aren't
  re-checked; in the report commit). Left: NIT 4 (a refused spec key echoed in the 422's `loc` — `app/shared/errors.py`, every route's
  422: §4), NIT 7 (bare-domain links get past `public_text_problem`: §4), NIT 9 (jsonb reorders spec keys; the
  list's count subquery has no `drops.product_id` index: bounded at 500, admin-only: §4).
- **contract-keeper** on `be0b967`: 0 BLOCKER, 0 MAJOR, 3 MINOR, 4 NIT. Fixed in `6b05d3f`: MINOR 1 (the audit
  description named the name), MINOR 2 (U+2028/2029), MINOR 3 (every bound compared: unit asserts + 10 contract
  cases), NIT 1 (`ProductImageUrl` says "exactly"), NIT 2 (products' roles in `info.description`), NIT 4 (CHANGELOG
  rewrapped). Left: NIT 3 (a `pattern` for the text rules so a schema-driven form catches them: §4, with V14).
- Neither reviewer re-read the fixes. No BLOCKER or MAJOR open. ledger-money and concurrency-clock not run (no
  money, no lock on a drop, no clock: the lead's panel).

## 5. Deviations from the plan
- D2 = B (the allowlist) against the lead's A, as plan §1 says; tightened by the review to an exact authority.
- One-line texts (review) beyond plan D3.
- The KeyBusy count test and the key-in-progress case weren't in the plan's file list.
- `.env.example` gained `PRODUCT_IMAGE_HOSTS` (review NIT 5).

## 6. Follow-ups
- §3: B29's `make gate` (no perf path).
- §4: security NIT 4 (redact a dict key in 422 `loc`), NIT 7 (bare-domain links in public text), NIT 9 (spec order;
  an index on `drops.product_id` if the catalogue grows); contract NIT 3 (text `pattern`s, with V14); the admin
  product row's rest: the name freeze with any future update route, `code` on `AdminDropRow` (V14).
- Deploy: the worker only (its admin API serves the route); `PRODUCT_IMAGE_HOSTS` unset on staging; set it before
  any production start. The runbook's "From Postman" is the owner's way in.

## 7. Board changes for the merge (for /pm's board commit)
- **README "Next up":** In flight: none (B29 merged). Next: B25a part 1 (in its own session, takes 0.13.34 after
  B29's merge). Drop B29 from "Your asks" (its gate took the recommended answers). Waiting on others: drop-frontend
  told of 0.13.33 (admin only; the mini-app unchanged). Header: contract 0.13.33, migration head 0023 (next 0024).
- **README Done line:** "B29 — admin products: `POST`/`GET /v1/admin/products` on the admin surface, the
  `PRODUCT_IMAGE_HOSTS` allowlist (required in production), the runbook's From Postman and a Postman collection;
  contract 0.13.33, no migration (merged `<sha>`)."
- **BACKLOG §1:** a B29 row: reviews on `0184022` (security-privacy 0/0/3 MINOR/6 NIT) and `be0b967`
  (contract-keeper 0/0/3/4); fixes `be0b967`, `6b05d3f`, not re-read; `make check` 4,677 passed on `6b05d3f`, the
  task's files 141; merged `<sha>`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open. Left: security
  NITs 4, 7, 9; contract NIT 3 (§4).
- **BACKLOG §1 B24 row** (line ~88): "NIT 4 (`productName` read live: §4, the admin product route row)" → "NIT 4
  (`productName` read live: no API renames a product since B29's create-only route; the freeze waits for an update
  route, §4)".
- **BACKLOG §3:** "B29 (merged `<sha>`): `make gate` owed at the owner's word; DRY=1 on `0184022`: no perf path."
- **BACKLOG §4 "An admin product route…" row** (line ~1931): close the route and the allowlist (B29); keep, as a new
  row: "Product updates, if wanted: freeze `name` once a drop uses it (the ledger reads it live, B24 money NIT 4);
  `code` on `AdminDropRow` (B19a contract NIT 6) — at drop-frontend's F11 scope (V14)".
- **BACKLOG §4 new rows:** B29 security NIT 4 (422 `loc` echoes a refused dict key: `app/shared/errors.py`, every
  route), NIT 7 (bare-domain links pass `public_text_problem`), NIT 9 (spec key order; `drops.product_id` index if
  the catalogue grows); contract NIT 3 (text `pattern`s in `AdminProductCreate`, with V14).
- **BACKLOG §2 / staging:** the staging rows that say products come from `tools/staging_drops.py`: add "or the admin
  API from Postman (B29, the runbook's From Postman)".
