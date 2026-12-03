# B29 — Admin products: create and list on the admin surface

**Status:** proposed 2 Dec 2026 by the owner (via the session that started it): add catalogue products, then
create drops, from Postman against the Render staging through the SSH tunnel to the worker's admin surface
(`API_SURFACE=admin`, `127.0.0.1:8002`). Scoped by the project-lead (2 Dec 2026). Not approved yet: its plan gate
takes the recommended answers (the owner's standing approval, 27 Nov 2026) unless the owner says otherwise.
Done: merged into main `cbdc5a9` (3 Dec 2026): `POST`/`GET /v1/admin/products` on the admin surface, the
`PRODUCT_IMAGE_HOSTS` allowlist (required in production), the runbook's From Postman and a Postman collection;
contract 0.13.33, no migration. make gate owed (BACKLOG §3).
**Depends on:** none (B19a's catalogue columns, 0015; B28's admin surface on Render).
**Blocks:** the owner adding staging products without the worker's Shell (`tools/staging_drops.py product`);
drop-frontend's V14 console's product screen (F11), later.
**Read first:** CLAUDE.md, `contracts/openapi.yaml` (`Product`, `ProductCategory`, `POST /admin/drops`, the admin
endpoints rule), `migrations/versions/0001_initial.py` (`products`, `drop_app`'s grants), 0003 and 0015 (the
`products` CHECKs), `app/modules/drops/README.md` (it owns `products`), `app/modules/admin/router.py`
(`create_drop`: idempotency, audit last), `app/shared/idempotency.py`, `tools/staging_drops.py`,
`docs/runbooks/render-staging.md`, BACKLOG §4's "An admin product route" row (B19a security NIT 2, B24
ledger-money NIT 4, B19a contract-keeper NIT 6).

## Goal
An admin with role ADMIN or OPS creates a catalogue product over the admin API, and lists the catalogue, so a
drop can be created for it with `POST /admin/drops`. Admin surface only: the public address keeps its 404 on every
`/v1/admin/*` path (ADR-017).

## Scope
1. **Contract first (patch, 0.13.33):** `POST /admin/products` (Idempotency-Key required, 201 `AdminProduct`, a
   replay returns the stored response; 401, 403, 422 `VALIDATION`, 503 `KeyBusy`) and `GET /admin/products`
   (newest first). New schemas `AdminProductCreate` (the `Product` fields an admin sets, plus `costSantim` and
   `stock`) and `AdminProduct` (`Product` + `costSantim`, `stock`, `createdAt`). No new `ErrorCode`, no golden
   change. `POST /admin/drops`' "which has no admin route yet" text is corrected. CHANGELOG entry.
2. **Validation (API, before the database's CHECKs):** money integer santim ≥ 0 (`costSantim` required,
   `referencePriceSantim` nullable); `images` 1–10 https URLs (ASCII, a host, ≤ 2,048 characters, as 0015's
   `HTTPS_URL`); `imageSmall` / `imageMedium` the same, optional; `specs` a flat string map; `condition` and
   `category` the contract's enums; text lengths as 0003's CHECKs, `name` bounded (D3); `stock` ≥ 0. An unknown
   field is refused (422).
3. **Write path:** `modules/drops` (it owns `products`) gains the insert and the list behind its `interface.py`;
   the routes go in the existing admin router (no change to `app/entrypoints/api.py`, a perf path). One
   transaction: key lock → replay → insert → store → audit row last (`product.created`: ids, enums, santim and
   counts only, no free text). No drop row is taken, no clock deadline, no money moves, no flag.
4. **Grants:** none needed: `drop_app` has SELECT, INSERT, UPDATE on `products` since 0001 (`APP_RW`). No migration.
5. **Docs:** `app/modules/drops/README.md`, `app/modules/admin/README.md` (route and roles table),
   `docs/runbooks/render-staging.md` "From Postman" (tunnel, admin token, create a product, then a drop, then
   publish), optionally a Postman collection under `docs/` with no keys or tokens in it.

## Criteria
1. `POST /v1/admin/products` creates the row and returns 201 `AdminProduct`; the same key and body replay the
   stored 201; the same key with another body is 422; ADMIN and OPS pass, other roles 403, no token 401
   (integration test).
2. Each validation rule in scope 2 has a refusing case (unit test on the schema; one integration case per CHECK
   family proves the API refuses before the database).
3. `GET /v1/admin/products` lists newest first with `costSantim` and `stock` (integration test).
4. On a `public` process both paths answer 404; on an `admin` process they answer (`tests/unit/test_api_surface.py`).
5. The create writes one `product.created` audit row with no free text (integration test);
   `tests/meta/test_write_routes_gated.py` passes (admin roles checked).
6. A product made by the route can be used by `POST /admin/drops` and published (integration test).
7. Contract drift clean (`make openapi`), CHANGELOG 0.13.33, the runbook's Postman section.

## Open decisions (the plan gate)
- **D1 — editing:** A = create and list only (a wrong product is replaced by a new one; the name-freeze question,
  B24 ledger-money NIT 4, stays with a later update route) · B = also `PATCH`, with the name frozen once a drop uses
  it. Recommended: A.
- **D2 — image hosts:** A = https, ASCII, a host, length bound; no host allowlist now (admin-only loopback surface;
  the CDN isn't chosen, BACKLOG §2's media row) · B = a `PRODUCT_IMAGE_HOSTS` allowlist setting. Recommended: A;
  the allowlist row stays in BACKLOG for launch.
- **D3 — bounds:** `name` 1–120 characters; `specs` ≤ 30 keys, keys 1–60, values 1–300. Recommended as written.
- **D4 — list:** roles ADMIN, OPS, FINANCE, COMPLIANCE (as `GET /admin/drops`), all rows newest first, no paging
  (the catalogue is small) · or a `limit`. Recommended: no paging, as `GET /admin/drops`.
