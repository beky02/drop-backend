# B36 plan — rich prize content (contract 0.13.45)

**auto-approved** (`/task B36 auto`, started by /pm on 7 Dec 2026; the owner's standing approval of 27 Nov:
recommended answers are taken, asks only for money, golden files, breaking contract, removed protections, long runs).
None of those arise here: no money moves, no golden CSV changes, the contract change is additive (patch), no
protection is removed, and the only runs are the task's tests plus `make check`.

## 0. Sources and how they agree
- `docs/tasks/B36/spec.md` (scopes 1–11) and drop-frontend's request 027 (`../drop-frontend/docs/contract-requests/027-rich-prize-content.md`,
  status accepted). **No conflict** between them; 027 adds detail the spec leaves open, taken as written:
  - `keyFacts[].value` / `label`, `highlights[].title` / `line` and each `businessIdeas` string have `minLength: 1`.
  - `KitItem.note` / `valueSantim` / `imageSmall` are optional members (not in `required`: `KitItem` is also the
    input); the server always sends them (null). *After review (contract-keeper NIT 1, B33's precedent):* the five
    `Product` additions are `required`, as `AdminProduct`'s (D6).
  - `imagesSmall`'s first entry equals `imageSmall` (027: a statement; the spec: "when both are given"): *after
    review (contract-keeper MINOR 3)* a non-empty `imagesSmall` needs `imageSmall`, so 027's statement holds for
    every product (D1).
- The owner's answers of 7 Dec: one language (no `{en, am}`), B36 before B35, the help card reads
  `config.support.chatUrl` (no code). Out of scope as the spec says: pairs, item icon enum, editing products,
  the reminder bell.
- Winners (`Winner`) carry no product block with items or the new texts (`kind` points at the drop): nothing to add
  there. The spec's "the winners where they show the product" is satisfied by the drop reads (`GET /drops?status=results`
  lists the won drops with their items).

**From project-lead's scope (7 Dec), taken:**
- **One task, not split** (recommended: request 027 expects one 0.13.45 sync; the lead offered B36a content / B36b
  `joinedLastHour` as 0.13.45 + 0.13.46, which would cost drop-frontend a second sync). Size: the lead reads it as L
  (~3–4 h), above the spec's S–M.
- Scope 8's storage gains `images_small` and `spec_order` (scopes 10, 11), helpers for the CHECKs (no subquery in a
  CHECK), and `products_items_valid` rewritten (0025's jsonpath allows exactly `{qty, name}`).
- Perf is owed for the `products` migration (`BID_TABLES`) and the registrations read, not only for an index.
- The content columns go only on the reads that send them (`repo._ONE_COLS`, `content=True`: the drop detail by id
  and by code, admin create's answer), not on the lists (cards), `/me`, the share page, publish or the admin drop
  rows (narrowed after review: concurrency MINOR 1).
- `stored_answer` fills the new members in for an answer stored before 0.13.45 (B33's precedent).
- `tools/staging_drops.py` inserts products too (defaults suffice: it adds plain test prizes); the TDD's products
  line (§4) gains B36's columns. BACKLOG's TDD §0 "ETB 168" row is left (not in this task's TDD lines; listed in the
  report). The `AdminProductCreate` text `pattern` NIT stays with F11.
- 027's differences, taken (every one listed, contract-keeper NIT 7): item `imageSmall` on input is a
  `ProductImageUrl` (ASCII pattern, 2048, host list); `valueSantim` bounded 0 – 1 000 000 000; `KitItem.note` has
  `minLength: 1`; `Product.imagesSmall` has `maxItems: 10` (as `images`); `joinedLastHour` is required and counts
  ACTIVE registrations only (as `registeredCount`); a non-empty `imagesSmall` needs `imageSmall` (D1); the new
  texts need a letter or a digit, like a name (security M1). Integer-like spec keys reorder in a JavaScript object:
  a frontend note in the CHANGELOG.

## 1. Decisions (recommended answers, taken)
- **D1 `imagesSmall`.** `[]` or exactly `len(images)` entries, each a `ProductImageUrl` under `PRODUCT_IMAGE_HOSTS`;
  a non-empty list needs `imageSmall` and `imagesSmall[0] == imageSmall` (else 422 at `[body, imagesSmall]`; after
  review, contract-keeper MINOR 3: first written as "when both are given"). No fill-in of `imageSmall` from it (the
  server never invents a field). 0028's `products_images_small_valid` holds the same.
- **D2 `joinedLastHour`.** ACTIVE registrations of the drop with `registered_at` in `(now − 60 min, now]`, `now` the
  read's database clock (`db_now_ms`, the one `joinOpen` uses; read first, then the count, in the same REPEATABLE
  READ snapshot). Explicit `now` makes the edge testable without a timed test (B13a). REFUNDED (cancelled drop) rows
  don't count, as `registeredCount`. A DRAFT on the admin answer: 0. The count uses the primary key
  `(drop_id, user_id)` prefix as `registeredCount` does: **no new index** (so B13d's perf rule for a new index on a
  bid table doesn't arise; the migration's `products` change does, below).
- **D3 spec order.** `products.spec_order text[]` NULL. NULL = a product made before 0.13.45: today's (jsonb) order.
  Non-null: exactly the keys of `specs`, each once (CHECK: same count, mutual containment of the key arrays).
  Every read (`GET /drops/{id}`, by code, admin create/list, admin drop detail) emits `specs` in that order.
- **D4 database CHECKs** mirror the shapes (types, counts, lengths, kind-only fields, no control characters, item
  keys, all-or-none `valueSantim`, `imagesSmall` length and URL pattern). The **sum** rule: first the admin schema's
  only; *after review (contract-keeper NIT 4)* also `products_item_values_sum`, through an IMMUTABLE helper
  (`kit_item_value_sum`) as the image and spec-key checks do, so a direct insert can't break "Total value". Text
  rules (personal data, links) stay the admin schema's, as for every product text (B29).
- **D5 where the fields show.** `Product` (the detail) gains `description`, `keyFacts`, `highlights`,
  `businessIdeas`, `imagesSmall`; `KitItem` gains `note`, `valueSantim`, `imageSmall` everywhere a `KitItem` is sent
  (the list cards' `product.items`, the detail, `AdminProduct`). `DropSummary.product` gains nothing else (027).
  `AdminProduct` gains all five product fields, required (every member sent, as today).
- **D6 always sent.** `description` null, the arrays `[]`, the item fields null: one shape for the app to read.
- **D7 idempotency.** `hashed_body` leaves the new fields out while at their defaults (null / `[]`, and an item's
  three null keys), so a body sent before 0.13.45 hashes as before and a retry across the deploy still replays
  (B33's rule). The hash sorts keys (`request_hash`), so the same key with the same content in another spec order
  is the same request (replays the first): content identity, accepted. *After review (contract-keeper MINORs 1,
  2):* a replay re-reads the product's `spec_order` and serves `specs` in it (the stored jsonb keeps no key order),
  on `POST /admin/products` and `POST /admin/drops`; a `POST /admin/drops` answer stored before 0.13.45 gains
  `joinedLastHour` 0.
- **D8 text rules.** `description`: `public_text` (no personal data, links, control characters) plus at most 3
  `\n` (no `\r`, U+2028/9), ≤ 600. `keyFacts` / `highlights` / `businessIdeas` / item `note`: `public_text` and one
  line. `valueSantim`: 0 – 1 000 000 000 (the product price bound); `referencePriceSantim` null with valued items →
  422 (the sum can't match).
- **D9 audit.** `product.created` gains `keyFactCount`, `highlightCount`, `businessIdeaCount`, `valuedItemCount`
  and `smallImageCount`: counts only, no text.
- **D10 migration 0028** between drops, as 0025: `lock_timeout` 2 s, 55006 while a drop is LIVE or PAUSED (checked
  unlocked, then under ACCESS EXCLUSIVE), one `ALTER TABLE` (columns with constant defaults: no rewrite; the CHECKs
  scan hundreds of rows). Downgrade refuses (23514) while a product uses any new field (items with the new keys
  included), else drops them and restores 0025's items CHECK. `products` is in `BID_TABLES` (B13d): perf owed.

## 2. Acceptance → tests
| Criterion | Test(s) |
|---|---|
| Each new field round-trips admin create → `GET /drops/{id}`, by code, the list's product block, admin list | `tests/integration/test_b36_prize_content.py::test_product_content_round_trips`, `::test_kit_content_round_trips`, `::test_list_card_items_carry_the_new_fields`, `::test_admin_list_carries_the_fields` |
| 422: lengths, counts, line breaks, text rules | `tests/unit/test_b36_product_content_schema.py` (parametrised: `test_description_*`, `test_key_facts_*`, `test_highlights_*`, `test_business_ideas_*`, `test_item_note_*`) |
| 422: kind-only fields (highlights on KIT, ideas on PRODUCT) | `tests/unit/test_b36_product_content_schema.py::test_kind_only_fields` |
| 422: all-or-none values, sum = reference price, null reference | `tests/unit/test_b36_product_content_schema.py::test_item_values_*`; `tests/integration/test_b36_prize_content.py::test_value_rules_answer_422_at_items` |
| 422: image hosts for `imagesSmall` and item `imageSmall`; `imagesSmall` length and first entry | `tests/unit/test_b36_product_content_schema.py::test_images_small_*`; `tests/integration/test_b36_prize_content.py::test_new_images_obey_the_host_list` |
| `joinedLastHour`: last 60 min by the DB clock, at the window's edge, ACTIVE only | `tests/integration/test_b36_prize_content.py::test_joined_last_hour_window_edges`, `::test_joined_last_hour_on_the_shared_answer` (B31 cache headers, no personal data) |
| Spec order kept; legacy products keep today's order | `tests/integration/test_b36_prize_content.py::test_specs_keep_the_admin_order`, `::test_legacy_product_keeps_jsonb_order` |
| Migration 0028 CHECKs, upgrade/downgrade, refusal | `tests/integration/test_b36_migration.py` |
| Audit counts only | `tests/integration/test_b36_prize_content.py::test_audit_counts_only` |
| Idempotency: old bodies hash as before | `tests/unit/test_b36_product_content_schema.py::test_hash_unchanged_for_old_bodies` |
| Responses match the contract | `tests/contract/test_b36_responses_match_contract.py` |
| Contract 0.13.45 + CHANGELOG, `make openapi` clean | `make openapi`, `make check` |
| Seeds fill the fields | `tests/integration` seed tests already run `tools/seed*.py` (checked in the run) |

## 3. Files
- **Contract:** `contracts/openapi.yaml` (0.13.45: `Product`, `KitItem`, `DropDetail.joinedLastHour`,
  `AdminProductCreate`, `AdminProduct`, `POST /admin/products` text, the `specs` order sentence),
  `contracts/CHANGELOG.md`.
- **Migration:** `migrations/versions/0028_prize_content.py`.
- **Code:** `app/modules/drops/products.py` (KitItem, ProductSpec, CatalogueProduct, host check, insert, specs
  order), `repo.py` (columns, insert), `service.py` (ProductView), `schemas.py` (KitItemOut, ProductOut,
  DropDetailOut.joined_last_hour), `router.py` (the count), `interface.py`; `app/modules/registrations`
  (`joined_since`: repo + service + interface); `app/modules/admin/schemas.py` (inputs, rules, `AdminProductOut`),
  `products_router.py` (hash, audit), `router.py` (admin detail: 0).
- **Seeds:** `tools/seed.py`, `tools/seed_drop.py`.
- **Tests:** as in §2; existing B29/B33 tests updated only where the response gains members.

## 4. Gates, review panel
- Tests: the new and touched unit/contract/integration tests + `make check`. **Owed** (standing rule of 27 Nov,
  BACKLOG §3): `make gate`, and `make perf AB=main` (the migration is on `products`, a `BID_TABLES` table; the
  registrations module gains a read used by `GET /drops/{id}`).
- Review panel: `contract-keeper` (additive shapes, 027 match), `security-privacy` (new public texts, image hosts,
  no joiner data on the shared answer). No money, lock or clock-in-a-transaction change: `ledger-money` and
  `concurrency-clock` not needed beyond the migration's between-drops pattern (copied from 0025).

## 5. Risks
- `KitItem` is `additionalProperties: false` in the contract; strict clients on 0.13.44 would see unknown members.
  drop-frontend asked for them (027) and syncs at 0.13.45; the admin client is paused.
- The migration takes ACCESS EXCLUSIVE on `products` for milliseconds: between drops only (refuses otherwise).
- Deploy order: migrate, then the code (the code selects the new columns).
