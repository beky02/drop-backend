# B36 report: rich prize content for the new drop and kit pages

Branch `task/B36`, chain mode (`/task B36 auto` from /pm), 7 Dec 2026. Contract **0.13.45** (patch, additive),
migration **0028_product_content**. Not merged, not pushed.

## 1. What changed
- **Contract 0.13.45** (`contracts/openapi.yaml`, `contracts/CHANGELOG.md`), as drop-frontend's request 027 (shapes
  unchanged, the differences in §4):
  - `Product` (the drop page) gains `description`, `keyFacts` (`KeyFact`), `highlights` (`Highlight`, PRODUCT only),
    `businessIdeas` (KIT only) and `imagesSmall`. All five are required (always sent).
  - `specs` keys come in the admin's order.
  - `KitItem` gains `note`, `valueSantim` (the row's total) and `imageSmall`.
  - `DropDetail.joinedLastHour` is required. No joiner initials or avatars are sent.
  - `AdminProductCreate` takes the new members, with the 422 rules. `AdminProduct` carries them.
  - The CHANGELOG has a "for drop-frontend at sync" note: strict validators, required members, and shipping F90b only once staging runs 0.13.45.
- **Migration 0028** (`migrations/versions/0028_product_content.py`), between drops as 0025 (`lock_timeout` 2 s,
  55006 while a drop is LIVE or PAUSED, checked unlocked and then under the lock). It adds:
  - columns `description`, `key_facts`, `highlights`, `business_ideas`, `images_small` and `spec_order`, with constant defaults (no table rewrite, which a test checks);
  - a CHECK per column, a wider `products_items_valid`, `products_item_values_all_or_none`, `products_item_values_sum` and `products_item_images_valid`;
  - four IMMUTABLE `public.` helpers, created before the lock.

  The downgrade refuses (23514) while any product holds B36 content.
- **Code:**
  - `modules/drops`:
    - `products.py`: the content types, `ordered_specs`, the host check for the new pictures, the insert, and `specs_in_admin_order` for replays;
    - `repo.py`: `_ONE_COLS` only on the detail reads (`content=True`), plus `spec_order`;
    - `service.py`, `schemas.py`, `router.py`: `detail_counts`, with `now` read first.
  - `modules/registrations`: `detail_counts`, which returns `registeredCount` and `joinedLastHour` from one statement.
  - `modules/admin`:
    - `schemas.py`: the inputs and their rules (`few_breaks`, `shows_a_word` on every new text, all-or-none values with their sum, `imagesSmall` length and first entry, kind-only fields);
    - `products_router.py`: hash, audit counts, `stored_answer`, a replay's specs order;
    - `router.py`: `stored_drop_answer`, a replay's specs order.
- **Seeds:** `tools/seed.py` gives the seed phone and TV their content, specs in order, and both small images.
- **Docs:** the TDD products line; the drops, admin and registrations READMEs.

## 2. Criteria ↔ evidence
| Spec criterion | Evidence |
|---|---|
| Each new field round-trips: admin create → `GET /drops`, `GET /drops/{id}`, the lists' product block (winners: no product block exists, plan §0) | `test_b36_prize_content.py::test_product_content_round_trips` (admin create's answer, the detail by id and by code, the cards carrying none of it, the admin catalogue), `::test_kit_content_round_trips` (the detail, the list cards' items with and without `kind=kit`, "Total value"), `::test_a_product_made_before_0028_reads_empty_in_jsonb_order` |
| Each rule has a 422 test: lengths, counts, kind-only fields, the all-or-none values and their sum, image hosts | `test_b36_product_content_schema.py::test_product_rules`, `::test_kit_rules`, `::test_item_values_all_or_none_adding_up`, `::test_images_small_needs_image_small`, `::test_a_bad_reference_price_is_its_own_422`, `::test_the_new_pictures_obey_the_host_list`; over HTTP `test_b36_prize_content.py::test_rules_answer_422_naming_the_field`, `::test_new_images_obey_the_host_list`; in the database `test_b36_migration.py::test_accepted`, `::test_refused` |
| `joinedLastHour`: the last 60 minutes by the DB clock, at the window's edge; on the shared answer with B31's cache headers, no personal data | `test_b36_prize_content.py::test_joined_last_hour_window_edges` (a fixed `now`: both edges, ACTIVE only, this drop only), `::test_joined_last_hour_on_the_shared_answer` (`s-maxage=5`, no handle, id or phone) |
| Spec order (scope 10); `imagesSmall` (scope 11) | `::test_product_content_round_trips`, `::test_replays_keep_the_specs_order`; unit `::test_specs_keep_the_order_sent`, `::test_content_and_specs_read_back` |
| Contract 0.13.45 with the CHANGELOG; `make openapi` clean | `make openapi`: `contract drift: OK`; `test_b36_responses_match_contract.py`; `tests/contract` (fast) green |
| Idempotency across the deploy | `::test_old_bodies_hash_as_before`, `::test_old_bodies_keep_their_digest` (0.13.44 digests computed with main's code and pinned), `::test_a_stored_answer_from_before_reads_as_0_13_45`, `::test_a_stored_drop_answer_from_before_has_joined_last_hour`, `test_b36_prize_content.py::test_audit_counts_only_and_a_retry_replays` |
| Migration | `test_b36_migration.py`: the CHECKs, the helpers in `public`, the comments, the refusal while a drop runs (LIVE, PAUSED), existing rows read empty with no rewrite, the downgrade refusing content and then going, up again |
| Tests related to the task plus `make check` | §3 |

## 3. Runs
These runs were made on battery (25 %, load 1.6–4.7), so none of them is a timing claim. Commit SHAs are after the rebase onto main `bb6aafd` (BACKLOG and render.yaml only).
- **Slow tests related to the task**, on the review fixes (`0a6e1e0`, `60099c0` before the rebase): **754 passed, 0 failed** in 5 min 16 s (`build/b36-review-fixes.log`). The run covered:
  - every B36 test file (unit, integration, migration, contract);
  - the contract response tests for B05, B19a, B29, B31 and B33;
  - `test_admin_products_api`, `test_admin_drops_api`, `test_drops_api`, `test_b33_home_additions`;
  - `test_migrations`, `test_db_roles`, `test_b27b_dev_data`, `test_invariants`;
  - `test_b31_shared_reads`, `test_b31a_drop_changes`, `test_my_drops_api`, `test_share_page`, `test_render_predeploy`, `test_b19_migration`, `test_join_api`.

  The first run of that set, before the review (`c4d41fa`), had 7 failures, all expectations of the old shape (kit items without the new members, the audit counts, 0028's columns). They were fixed in `f0ab1a1`.
- **`make check`** on `0a6e1e0`: ruff and format clean; **5427 passed, 1 skipped**; import-linter 6 contracts kept. mypy (strict) is clean on the 22 Python files changed against main.
- **`make openapi`**: `contract drift: OK`.
- After the rebase, `test_render_predeploy` and the render unit tests were re-run green against main's new `render.yaml`.

**Not run (owed, the standing rule of 27 Nov, BACKLOG §3):**
- `make gate`: its dry run picks nearly every slow test, because `products` is a table many tests name.
- `make perf AB=main`: 0028 is on `products`, a `BID_TABLES` table (B13d: every perf test), and `GET /drops/{id}` now runs `detail_counts` instead of `counts`.
- The full `make verify`.

## 4. Deviations and choices
- **One task, not split** (the lead offered B36a/B36b; one sync for drop-frontend).
- **Differences from request 027.** Every one is additive and safe for clients:
  - `KitItem.note` has `minLength: 1`;
  - `valueSantim` is bounded 0 – 1e9;
  - an item's `imageSmall` is a `ProductImageUrl` under the host list;
  - `imagesSmall` has `maxItems: 10`, and a non-empty list needs `imageSmall` as its first entry (027's statement, now enforced);
  - `joinedLastHour` is required and counts ACTIVE registrations only;
  - the new texts need a letter or a digit, like a name;
  - `Product`'s five new members are required.
- **The seed has no kit.** Dev shows the product page's blocks (phone, TV) but not the kit page's (notes, values, business ideas). Adding a kit drop changes the seed summary and the tests that read it, so it is a follow-up (BACKLOG). /pm's staging products after the merge include the kits.
- **The plan's names vs the build:**
  - the migration file is `0028_product_content.py`;
  - the count is `registrations.detail_counts`;
  - `tools/seed_drop.py` was not changed: it inserts no product content, and the defaults suffice.
- **Same content, other spec order, same key:** the request is the same (the hash sorts keys), and the first answer replays (plan D7).

## 5. Review findings
The reviews ran on `c4d41fa` (now `f0ab1a1`) with `contract-keeper` (0 BLOCKER, 0 MAJOR, 4 MINOR, 9 NIT), `security-privacy` (0, 0, 1 MINOR, 3 NIT) and `concurrency-clock` (0, 0, 2 MINOR, 3 NIT). The fixes are in `0a6e1e0` and were not re-read. No BLOCKER or MAJOR is open.

**Fixed:**
- *security M1 / contract NIT 3:* blank-looking texts (a Hangul filler, a braille blank) passed as a key fact or an idea. `shows_a_word` now runs on every new text, with tests.
- *security N2:* the helpers are created and dropped as `public.…`, tested.
- *security N3 / concurrency MINOR 2:* `registeredCount` and `joinedLastHour` come from one statement (`detail_counts`), and `now` is read first.
- *concurrency MINOR 1:* the content columns are read only where they are sent: the detail by id and by code, and admin create's answer. They were also on `/me`, the share page, publish and the admin rows.
- *concurrency NIT 1:* the helpers are created before the lock.
- *concurrency NIT 3:* a test checks that the table's filenode is unchanged across the upgrade (no rewrite).
- *contract MINOR 1:* a `POST /admin/drops` answer stored before 0.13.45 replays with `joinedLastHour` 0.
- *contract MINOR 2:* a replay of `POST /admin/products` or `POST /admin/drops` put `specs` back in jsonb order, because the stored answer is jsonb. It now re-reads the product's `spec_order`, tested on both routes.
- *contract MINOR 3:* a non-empty `imagesSmall` needs `imageSmall`. This is enforced in the schema (422 at `[body, imagesSmall]`) and in 0028's CHECK.
- *contract MINOR 4:* the CHANGELOG has the drop-frontend note.
- *contract NIT 1:* `Product`'s new members are `required`.
- *contract NIT 2:* `joinedLastHour` hides on `registeredCount` below `minPlayersToShow`, and `display.launchMode` now names it.
- *contract NIT 4:* the sum rule is also a CHECK (`products_item_values_sum`).
- *contract NIT 6:* `AdminProductCreate`'s own description now names the content.
- *contract NIT 7:* the plan lists every difference from 027.
- *contract NIT 9:* the 0.13.44 digests are pinned.

**Left (BACKLOG):**
- *security N1:* a phone number split across fields (a key fact's value and label) passes each field's digit-run rule. This holds for every product text since B29, so it is a catalogue-wide rule for one future task.
- *concurrency NIT 2:* the perf fixture's products carry no B36 content. Add it when the owed perf runs.
- *contract NIT 5:* list cards carry the items' new members. This was the deliberate choice in plan D5; a smaller `KitItemSummary` would be a later contract change.
- *contract NIT 8:* the seed kit (§4).

## 6. Owed and next steps
- **Owed:** `make gate`, `make perf AB=main` and the full `make verify`, on AC power (BACKLOG §3).
- **Deploy order on staging:** migrate first (0028, between drops), then the code. To undo: the code first, then the downgrade (which refuses while content exists).
- **After the merge and the deploy:** /pm adds the staging products with the new fields through `POST /admin/products` (the four kits and the plain prizes, with sample text from the owner's boards). drop-frontend syncs 0.13.45 for F90b.
