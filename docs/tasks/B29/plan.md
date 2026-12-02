# B29 plan — admin products: create and list on the admin surface

**auto-approved** (2 Dec 2026): the owner's standing approval (27 Nov 2026) takes the recommended answers below;
none moves money, changes a golden file, breaks the contract or removes a protection (D2 adds one).

## 1. Decisions (recommended, taken)
- **D1 — editing: A, create and list only.** No PATCH, no delete: a wrong product is replaced by a new one. A
  product's name therefore never changes through the API, so the ledger's live `productName` (B24 ledger-money
  NIT 4) can't be rewritten by it; the freeze rule stays with whichever task adds an update route (BACKLOG row
  kept for that part).
- **D2 — image hosts: B, a `PRODUCT_IMAGE_HOSTS` allowlist** (comma-separated host names, exact, case-folded;
  at most 20). Set: every image URL's host (`images`, `imageSmall`, `imageMedium`) must be listed (422,
  `errors[].type` `product.image_host`). Empty: any host that passes the URL pattern (dev, test, staging until
  a CDN is chosen). **Required in production** (Settings refuse to start without it). The lead recommended A
  (no allowlist yet); B19a security NIT 2 asked for an allowlist "before any admin product route", and B costs
  one setting and one check, so B is taken: it adds a protection and costs staging nothing.
- **D3 — bounds:** `name` 1–120; `specs` ≤ 30 entries, keys 1–60, values 1–300; `warranty` 1–500,
  `deliveryTerms` 1–2000, `referenceSource` / `retailerReference` 1–500 (0003's CHECKs and the same for the
  retailer reference); `costSantim` / `referencePriceSantim` 0..1,000,000,000 (ETB 10 M); `stock` 0..1,000,000,
  default 1; `images` 1–10. No leading or trailing blanks. Public texts (name, spec keys and values, warranty,
  delivery terms, reference source, retailer reference) go through `public_text_problem` (no phone numbers,
  long digit runs, emails, links, control characters): they are shown to every user.
- **D4 — list:** roles ADMIN, OPS, FINANCE, COMPLIANCE (as `GET /admin/drops`), newest first, capped at the 500
  newest (a bound, not paging), each with `dropCount`.
- **deliveryTerms stays optional** (the lead's question): the contract's `Product.deliveryTerms` is optional and
  non-nullable, and `to_json` leaves it out when null (as for seed products). No change to the public schema.
- **Audit row** `product.created` (entity `product`): the id, category, condition, `costSantim`,
  `referencePriceSantim`, `stock`, `imageCount`. No free text, not even the name (the lead's rule: `audit.write`
  refuses anything its redaction would change, and the log is permanent).
- `reference_evidence` (NOT NULL jsonb, not in the contract) is written `{}`, as `tools/staging_drops.py` does.

## 2. Docs that disagree (listed, not resolved silently)
- TDD §7.3 lists `/admin/v1/products` CRUD; the contract's admin prefix is `/v1/admin` (every admin route) and
  B29 builds create + list only (D1). The contract wins for the path; the TDD's CRUD is future scope. No TDD edit.
- `Product.images` has no https pattern in the contract and 0003's CHECK allows http(s); B29's create accepts
  https only (0015's `HTTPS_URL`, as `imageSmall` / `imageMedium`). Stricter input on a new route, not a conflict
  with any existing response.

## 3. Criteria → tests
| # | Criterion | Test(s) |
|---|---|---|
| 1 | create 201 `AdminProduct`; same key + body replays; same key + other body 422; ADMIN/OPS pass, others 403, no token 401 | `tests/integration/test_admin_products_api.py::test_create_201_audited_and_listed`, `::test_replay_and_key_reuse`, `::test_roles` |
| 2 | each validation rule refuses (schema), the API refuses before the DB | `tests/unit/test_admin_product_schema.py` (every rule), integration `::test_invalid_bodies_store_nothing`, `::test_image_host_allowlist` |
| 3 | list newest first with cost and stock, `dropCount` | `::test_list_newest_first_with_drop_count`, `::test_list_roles` |
| 4 | public process 404 on both paths, admin process answers | `tests/unit/test_api_surface.py` (`/v1/admin/products` in `ADMIN_SPELLINGS`, admin-surface case) |
| 5 | one `product.created` audit row, no free text; write routes gated | `::test_create_201_audited_and_listed`; `tests/meta/test_write_routes_gated.py` (unchanged, must pass) |
| 6 | a product made by the route makes and publishes a drop | `::test_product_from_the_route_makes_a_drop` |
| 7 | contract drift clean, CHANGELOG 0.13.33, responses match the contract | `make openapi`; `tests/contract/test_b29_responses_match_contract.py` |
| D2 | `PRODUCT_IMAGE_HOSTS` parsed, required in production | `tests/unit/test_admin_product_schema.py::test_image_hosts_setting*` |

## 4. Files
- `contracts/openapi.yaml` (0.13.33): `/admin/products` post + get; `AdminProductCreate`, `ProductImageUrl`,
  `AdminProduct`; `/admin/drops` post's "no admin route yet" corrected. `contracts/CHANGELOG.md`.
- `app/modules/drops/repo.py` (insert, read back, list with drop counts), `service.py` (`ProductSpec`,
  `AdminProductView`, `create_product`, `list_products`, `check_image_hosts`), `interface.py`, `README.md`.
- `app/modules/admin/products_router.py` (new; included by `router.py`, so `app/entrypoints/api.py`, a perf
  path, is untouched), `schemas.py` (`AdminProductCreateIn`, `AdminProductOut`), `README.md`.
- `app/shared/config.py`: `product_image_hosts` + `image_host_allowlist` property + the production guard.
- Tests above; `tests/unit/test_shared_basics.py::_production_keys` sets the new production setting.
- `docs/runbooks/render-staging.md` "From Postman"; `docs/postman/drop-staging-admin.postman_collection.json`
  (no token or key in it); `tools/staging_drops.py` docstring (the route exists now).

No migration (`drop_app` has SELECT, INSERT, UPDATE on `products` since 0001's `APP_RW`); no golden, no
`ErrorCode`, no flag, no money, no lock on a drop, no clock deadline (`created_at` keeps its `now()` default: not
an auction time). New dependencies: none.

## 5. Gates and panel
- At the owner's word (2 Dec 2026): `make check` + the task's test files (unit, integration, contract).
  `make gate` owed (a §3 row at close). No perf path touched (`api.py` untouched), so no `make perf`.
- Review panel: security-privacy (admin write, surface 404, roles, URL/host checks, audit content),
  contract-keeper (two operations, three schemas, CHANGELOG).

## 6. Risks
- Free text shown publicly: bounded and checked with `public_text_problem` (D3); kept out of the audit row.
- A production deploy without `PRODUCT_IMAGE_HOSTS` refuses to start: intended (D2), named in the CHANGELOG
  and the runbook.
- Backlog rows: BACKLOG §4 "An admin product route…" (route + allowlist done; the name freeze stays with an
  update route; `code` on `AdminDropRow` stays for V14).
