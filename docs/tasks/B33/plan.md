# B33 plan — the V3 Home's small additions: the winner receipt, business kits, launch mode, a drop's max spend

**auto-approved** (`/task B33 auto`, started by /pm on the owner's "Yes, start both", 5 Dec 2026; standing approval of
27 Nov 2026: the recommended answers are taken. No money moves, the contract change is additive and no protection is
removed.)

Branch `task/B33`, from main `f140824`. Contract **0.13.41** (/pm's assignment; B28b takes 0.13.42 if it changes the
contract). Migration **0025** (§3). Scope brief: the project lead, 5 Dec 2026 (READY TO PLAN: yes).

## 1. Acceptance criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| 1 | `GET /winners` rows carry `registeredCount` and `entryFeeSantim`; entry + the winner's bid fees = `winnerSpentSantim`; an anonymous page is still shared under B31's rules | `tests/integration/test_b33_home_additions.py::test_winner_receipt_adds_up`, `::test_winner_registered_count_is_the_drops`, `::test_winners_page_is_still_shared`; `tests/contract/test_b33_responses_match_contract.py::test_b33_bodies_match_contract` |
| 2a | A kit made through `POST /admin/products` (2+ items) shows `kind` and `items` on `GET /drops/{id}`, `GET /drops/by-code/{code}`, `GET /drops?status=upcoming&kind=kit`, and `kind` on its winner row | `test_b33_home_additions.py::test_kit_shows_everywhere`, `::test_kit_winner_row_says_kit` |
| 2b | `kind=product` leaves it out; no `kind` includes it | `test_b33_home_additions.py::test_kind_filter` |
| 2c | A `PRODUCT` with items and a `KIT` with 1 item are 422 (and the other bounds) | `tests/unit/test_admin_product_schema.py::test_kit_rules` (parametrized: 1 item, 13 items, qty 0 / 100 / 1.5, a PRODUCT with items, extra keys, a name with a phone number / a line break / blanks), `::test_kind_defaults_to_product`, `::test_new_categories`; `tests/integration/test_admin_products_api.py::test_create_kit` (201, audit `kind` + `itemCount`, no text), `::test_kit_422s` |
| 2d | Old products read as `PRODUCT` with `[]` | `test_b33_home_additions.py::test_old_products_read_as_products`; `tests/integration/test_b33_migration.py::test_existing_rows_become_products` (the migration DB, a row written at 0024) |
| 2e | A cursor reused across `kind` values is 422 | `test_b33_home_additions.py::test_cursor_is_tied_to_its_kind` (kind→other kind, kind→none, none→kind: 422; a cursor without `k` still pages with no `kind`); `tests/unit/test_drop_cursor.py` (pure encode/decode) |
| 2f | The database holds the rules | `test_b33_migration.py::test_kind_and_items_checks` (bad kind, PRODUCT with items, KIT with 1 / 13 items, a non-array, bad elements), `::test_new_categories_accepted`, `::test_downgrade_and_upgrade` |
| 2g | `kind` is part of the shared answer's key | `tests/unit/test_shared_reads.py` (the `GET /drops` row's params include `kind`; `?status=upcoming&kind=kit` and `?status=upcoming` are two keys) |
| 3 | `GET /config` carries `display.launchMode` and `display.minPlayersToShow` from the settings, defaults false and 50 | `tests/unit/test_client_config.py::test_display_defaults`, `::test_display_from_settings`, `::test_settings_refuse_bad_values` (a negative threshold); `tests/integration/test_config_api.py` (the served body) |
| 4 | `DropSummary.maxSpendSantim` = `core.fees.max_spend` for the drop; on a drop with a custom entry fee and ladder it equals the cap the limits enforce | `test_b33_home_additions.py::test_max_spend_on_lists_and_detail` (default and custom terms), `::test_max_spend_is_the_enforced_cap` (a LIVE drop, entry ETB 7, ladder 1/1.50/2.50: a player joins through the API and bids until NO_BIDS_LEFT; `GET /drops/{id}/me` `spentSantim` = the list's and the detail's `maxSpendSantim`) |
| 5 | Contract drift, the WS schema check (no WS change) and `make golden` pass (no golden change) | `make check` (route drift, `test_contract_valid.py`, the WS schema tests), `make openapi`, `make golden` |

## 2. What changes

### Contract (first; one additive version, 0.13.41)
- `ProductCategory`: + `GAMING`, `BARBER`, `CAFE`, `JUICE`, `TAILORING` (the design's kits: game zone, barber,
  coffee stand, juice bar, tailoring). Any product may use them. The description no longer says "the product's kind"
  (it clashes with `Product.kind`): "the picture and filter group"; an app shows OTHER's picture for a value it
  doesn't know. AIRTIME stays reserved.
- New `ProductKind` (`PRODUCT` | `KIT`) and `KitItem` (`qty` 1–99, `name` 1–120; additionalProperties false).
- `Product` and `DropSummary.product`: + `kind` and `items` (required; `[]` for a product, 2–12 for a kit, in the
  admin's order). `referencePriceSantim`: for a kit, the whole kit's value.
- `DropSummary`: + `maxSpendSantim` (required, `minimum: 0`, entry + sum of the ladder, what the server caps a player
  at). `DropDetail` keeps it (now through `DropSummary`).
- `Winner`: + `registeredCount` (the drop's ACTIVE registrations, as `DropSummary.registeredCount`), `entryFeeSantim`
  (the winner's paid entry: the drop's entry fee; entry + the bid fees = `winnerSpentSantim`) and `kind`.
- `GET /drops`: + optional `kind` (`product` | `kit`). No `kind` = every drop, as today. The cursor is tied to its
  `status` and, when given, its `kind` (422 otherwise). The 422 text and the `Cache-Control` rule's key name `kind`.
- `Config`: + `display` {`launchMode`, `minPlayersToShow` ≥ 0} (required): settings, not flags; the server sends
  every count anyway.
- `AdminProductCreate`: + `kind` (default `PRODUCT`) and `items` (default `[]`, at most 12; a KIT needs 2–12, a
  PRODUCT none → 422 `errors[].loc` `[body, items]`); names follow the product name's rules. `AdminProduct`: + `kind`,
  `items`. `POST /admin/products`: the audit line gains `kind` and `itemCount`, still no text.
- Left alone: `MyDropRow.product`, `AdminDropRow` (no product object), the WS schema (no product; its snapshot already
  carries `maxSpendSantim`).
- **Added after the plan gate (recorded here, contract-keeper NIT 4):**
  - the "Server time and CORS" rule lets a shared read's answer give the clock offset (`ca44630`, descriptions
    only: drop-frontend's ask through /pm, 5 Dec 2026); `GET /config` stays excluded; the Cache-Control rule no
    longer names a cache in front of the API (none stands there; staging's Cloudflare answers `DYNAMIC`);
  - the admin product text rules tightened (security review MINOR 1, NIT 1: bare-domain links, contact handles,
    `javascript:`, combining-mark runs, a name needs a letter or a digit), and `KitItem.name` is plain text;
  - a Deploy order line (contract-keeper MAJOR 1); an admin replay stored by 0.13.40 answers as 0.13.41's
    `AdminProduct` (MINOR 1); `minimum: 0` on `DropSummary`'s counts and fees, `maximum` on `minPlayersToShow`.
- `info.version` 0.13.41; `CHANGELOG` (what the mini-app sees: new fields and a filter, nothing changes for a client
  that ignores them, new category values with OTHER's picture as the fallback); README's contract line.

### Migration `0025_product_kinds` (down_revision `0024_refund_needs_cancel`)
- `products.kind text NOT NULL DEFAULT 'PRODUCT'` + `products_kind_valid CHECK (kind IN ('PRODUCT','KIT'))`.
- `products.items jsonb NOT NULL DEFAULT '[]'` + `products_items_valid`: a `CASE` (its order is guaranteed, so
  `jsonb_array_length` never sees a non-array): not an array → false; PRODUCT → exactly `[]`; KIT → 2–12 elements,
  each an object with a whole-number `qty` 1–99 and a string `name` (`jsonb_path_exists`, as 0003's
  `products_specs_flat_strings`). The app's schema adds the exact keys and the name's text rules (as for every product
  text: "the admin schema checks shapes, bounds and public text").
- `products_category_valid` dropped and added again with the five new values (old ones kept).
- Constant defaults change the catalogue only (no rewrite). The migration is one transaction, so its first ALTER's
  ACCESS EXCLUSIVE lock is held to the commit whatever the order (`NOT VALID` / `VALIDATE` would buy nothing here):
  the CHECKs scan `products` once, a catalogue of hundreds of rows, in milliseconds. `SET LOCAL lock_timeout =
  '2s'`: behind a long transaction the deploy fails fast (retry on 55P03) rather than queue readers.
- Grants: table-level on `products` (0001), so nothing to add (`test_db_roles.py` runs).
- Downgrade: refused while a KIT row or a new category exists (data would be lost or fail the old CHECK; 23514 with
  a message); otherwise drops the columns and restores 0015's CHECK.

### App
- `app/modules/drops/products.py`: `KIT_MIN_ITEMS = 2`, `KIT_MAX_ITEMS = 12`, `ITEM_QTY_MAX = 99`, `CATEGORIES`;
  `KitItem`; `ProductSpec` / `CatalogueProduct` gain `kind` and `items`; the insert writes them (`CAST(:items AS
  jsonb)`), the reads return them.
- `app/modules/drops/repo.py`: `_COLS` + `p.kind`, `p.items`; `_LIST` gains the `kind` variants (8 fixed statements:
  order × cursor × kind; `AND p.kind = :kind`); `_PRODUCT_COLS` and `_INSERT_PRODUCT` gain the two columns.
- `app/modules/drops/service.py`: `ProductView.kind` / `items`; `list_public(..., kind)`; the cursor carries `k` only
  when a `kind` is given, and decode checks `data.get("k") == kind` (a cursor issued before the deploy has no `k`, so
  it keeps paging with no `kind`).
- `app/modules/drops/schemas.py`: `ProductSummaryOut.kind` / `items`, `DropSummaryOut.max_spend_santim` (moved up from
  the detail); `KitItemOut`.
- `app/modules/drops/router.py`: `kind: Literal["product", "kit"] | None` query.
- `app/modules/admin/schemas.py`: `AdminProductCreateIn.kind` / `items` (`KitItemIn`: `qty` 1–99 strict int, `name`
  = the product `Name` type), a model validator for the kind ↔ count rule (422 at `[body, items]`), the new
  categories (from `products.CATEGORIES`, one list); `AdminProductOut.kind` / `items`.
- `app/modules/admin/products_router.py`: the audit line + `kind`, `itemCount`.
- `app/modules/public_log/repo.py`: `_WINNERS_HEAD` + `p.kind`; `service.py`: `_winner_item` + `kind`,
  `entryFeeSantim` (`r.entry_fee_santim`), `registeredCount` from `registrations.interface.counts` for the page's
  drops (one batched `ANY(:ids)` query, in the same REPEATABLE READ snapshot).
- `app/modules/client_config/service.py`: `display`; `app/shared/config.py`: `launch_mode: bool = False`,
  `min_players_to_show: int = Field(default=50, ge=0, le=1_000_000)`; `.env.example` documents `LAUNCH_MODE` and
  `MIN_PLAYERS_TO_SHOW`.
- `app/shared/shared_reads.py`: `GET /drops`' `params` + `"kind"` (data only).
- READMEs of `drops`, `admin`, `public_log`, `client_config`; TDD l.440 (the products columns).

### Tests
New: `tests/integration/test_b33_home_additions.py`, `tests/integration/test_b33_migration.py`,
`tests/contract/test_b33_responses_match_contract.py`, `tests/unit/test_drop_cursor.py`. Changed:
`tests/_drops.py` (`insert_product(kind=, items=)`), `test_admin_product_schema.py`, `test_admin_products_api.py`,
`test_client_config.py`, `test_config_api.py`, `test_shared_reads.py`, and any exact-body test the new members break
(`test_drops_api.py`, B23a's and B19a's/B29's contract files, as found).

## 3. Decisions taken (recommended answers, standing approval)
- **D1 migration 0025, not 0026.** One linear chain: a 0026 on 0024 would leave B12e (not started, no code) either a
  second head or a chain that runs 0024 → 0026 → 0025. B12e renumbers to 0026 when it starts; that's text only (its
  spec, BACKLOG §4's heading and row, the board line) and /pm's board fix at the merge.
- **D2 jsonb `items`, not a table.** Items are always read with their product and never queried apart; the list,
  detail and winners reads stay one query each; products are add-only; no new grants.
- **D3 categories:** GAMING, BARBER, CAFE, JUICE, TAILORING.
- **D4 bounds:** 2–12 items, qty 1–99 (whole), a name as a product name (1–120, one line, no personal data, links or
  control characters, no blanks at either end). Duplicate names are allowed.
- **D5 launch mode in settings** (`LAUNCH_MODE`, `MIN_PLAYERS_TO_SHOW`), per environment, no row and no admin switch
  (the admin UI waits on the owner).
- **D6 the cursor's `k`** only when a `kind` is given (old cursors keep working; a cursor from another filter is 422).
- **D7 no new index** for a filtered page: the same `drops_status_start_at_idx (status, start_at)` as the unfiltered
  page, with `products` joined by its key and `p.kind` tested on the joined row. live and upcoming hold a handful of
  drops; results grows, and a `kind=kit` results page on many product drops reads past them (a follow-up if it ever
  matters: `kind` on `drops` would need a trigger, products being add-only it could be copied at create).
- **D8 `AdminProduct` gains `kind` and `items`** (the admin answer a kit is made with; additionalProperties false, so
  it must). `MyDropRow` is left alone (not in the confirmed shapes).

## 4. Backlog rows taken
- **The settings tests' shared helper module** (B25e concurrency-clock NIT 6): `tests/_settings.py` takes
  `_deploy_as`, `_production_env` and their helpers from `test_shared_basics.py`; the six test files that import them
  across test modules import it instead. Tests only, its own commit.
- Left: B29 security NIT 7 (bare-domain links): no rule yet that keeps "2.5L", "v1.2", "Wi-Fi 6"; the /winners and
  trigram indexes (B12e); the `drops.product_id` index (B29 NIT 9).

## 5. Gates and review panel
- `make check`; the task's own tests; the slow files it touches, by file: `test_admin_products_api.py`,
  `test_drops_api.py`, `test_b23a_winners_api.py`, `test_config_api.py`, `test_b31_shared_reads.py`,
  `test_db_roles.py`, `test_migrations.py`, the new B33 files, the B19a / B23a / B29 contract files, `test_join_live.py`
  (the cap); `make openapi`, `make golden`.
- **Not run (owner's standing word, 27 Nov 2026): `make gate`, `make perf`, `make verify`.** Owed in BACKLOG §3:
  "B33: `make gate` + every perf test (B13d: 0025 alters `products`, in `BID_TABLES`)", which can share B12e's
  every-perf-test run.
- Perf paths: no changed file is on one (`PERF_PATHS` / `HTTP_STACK`): registrations is only imported through its
  interface (`counts`, already there); `live/snapshot.py`, `api.py` untouched. `app/shared/shared_reads.py` is one of
  `api.py`'s middlewares (CLAUDE.md) but not in the tool's `HTTP_STACK`; the change is one name in a constant set,
  read only for a GET (a bid's POST leaves at the method test), so no perf for the file. The migration's B13d rule is
  §5's owed row.
- Reviews: **contract-keeper** (required), **security-privacy** (item text, the shared key, nothing personal on
  `Winner`, the text-free audit line), **ledger-money** (`maxSpendSantim` = the enforced cap; `entryFeeSantim` + the
  bid fees = `gross_spend`), **concurrency-clock** (the migration only: ACCESS EXCLUSIVE moments on a `BID_TABLES`
  table the gateway's timed `_LIVE_VIEW` joins).

## 6. Doc conflicts (listed, not picked: each has its rule or the owner's word)
1. **The spec says `products` isn't a table the bid transaction uses, so B13d is out.** `tools/selection.py`
   `BID_TABLES` holds `products` (B13d D2, the owner's rule of 26 Nov 2026): the gateway's `_LIVE_VIEW` joins it.
   The bid's `_LOCK_BID` and the close don't read it. Taken: the code's rule; the run is owed (§5), as every gate is
   for now.
2. **TDD §0 row 1 ("max cost per drop = entry + 10 bids = ETB 168") and l.760 ("spent ETB x / 168")** vs the V3 plan
   and spec scope 4 (each drop has its own figure; admin sets the terms). TDD l.201 already treats 168 as the default
   under the ≤ ETB 200 guardrail. The owner's call (V3 plan, 5 Dec 2026: "Keep it, default terms"; cards show each
   drop's `maxSpendSantim`) settles it; the TDD's wording is left for the TDD's next edit (a follow-up line).
3. **"0025 is held for B12e"** vs one linear chain once B33 merges first: D1.

## 7. Risks
- **The deploy's lock:** the migration holds `products` ACCESS EXCLUSIVE for its milliseconds; the gateway's
  snapshot reads, the drop reads, `/winners` and publish queue behind it for those moments, bids and the close don't.
  Apply between drops (the migration's docstring says so), `lock_timeout` 2 s.
- **Enum widening** reaches strict decoders of `MyDropRow` and admin answers too; drop-frontend agreed to fall back to
  OTHER's picture. If contract-keeper calls it breaking, that goes to the owner.
- **Entry fee:** a published drop's entry fee can't change (0003 `drops_terms_frozen`) and a registration's must equal
  the drop's when linked (0003 `registrations_write_guard`); an unlinked one stays 0 (the `entry_paid` CHECK) and
  the invariant `entry_fee_wrong` reports the rest (money review NIT 6), so the winner's `entryFeeSantim` is the
  drop's. In that broken state the receipt would show 0, and entry + bids = total would still hold.
- **B28b's admin body cap (64 KiB):** `items` adds at most ~6 KB to the worst `AdminProductCreate` (12 × 120 chars,
  4-byte characters); B28b's session is told.
- **Shared files with B28b:** `contracts/openapi.yaml` (other sections), `CHANGELOG.md`, README's Next up. Whoever
  merges second rebases the version line and the CHANGELOG heading.
