# B19a plan — drop codes and the catalogue

**Status:** approved at the plan gate by the owner (27 Nov 2026), every recommendation in §6:
- **D1:** split: B19a here, B19b later (its own spec).
- **D2 / D3:** `make gate` in place of the spec's `make verify`, with B13d D2's cost accepted for 0015 (nearly every
  slow test and every perf test, ~55–60 min, on AC power, alone; "Yes, run it").
- **D4:** alongside B16d, contract chained (B16d 0.13.6 first, 0.13.7 here), as /pm set it up.
- **D5:** products seed-only; an admin product route only as its own task if V14 needs it.
- **D6–D8:** `category` NOT NULL DEFAULT `OTHER` and required; AIRTIME kept; request 012's sizes in the text.

Started by /pm in parallel mode beside B16d (27 Nov 2026): branch `task/B19a` (first cut as `task/B19`) in the
worktree `.claude/worktrees/b19-16ec44`, cut from `main` at `12a1bd2` (contract 0.13.5,
migration head 0014). B16d (main checkout, contract 0.13.6) merges first; this branch writes **0.13.7** and
migration **0015**. Scope brief: the project-lead, mode `scope B19` (27 Nov 2026): READY TO PLAN yes for B19a
(criteria written here; the products question answered at the gate), B19 as a whole L (~3.5 h + gates), the split
confirmed at the line below.

## 1. Split (the owner's call, D1)

The spec is size L. /pm's pick and the lead propose:

| Part | What | Size |
|---|---|---|
| **B19a (this plan)** | `drops.code` (`DR-` + 5 Crockford base32, unique, never changed, existing rows backfilled), `GET /drops/by-code/{code}` (case-insensitive, with or without `DR-`) joining the anonymous cacheable reads, the anonymous drop reads' errors `no-store`, share links as `/drop?code=`, `Product.category` / `imageSmall` / `imageMedium`, `referencePriceSantim` and `category` on `DropSummary.product`, the DropStatus → V2 text; migration 0015 holds every new column | M, ~2 h + gates |
| **B19b (new spec, later)** | `DropResult`: `code`, `endedAt` (request 017), `winningBid`, `bidderCount`, `winnerBidsUsed`, `winnerSpentSantim`, `winnerPhoneMask`; the bid log's `order=asc\|desc` and `beforeSeq` (mixing → 422) | S–M, ~1.5 h + a short gate |

**Recommendation: split.** B19a carries the migration on `drops`, a bid-transaction table, so its gate reaches
nearly every slow test and every perf test (§5). B19b needs no migration: `endedAt` is `closed_at`, or the time of
the `drop.cancelled` audit row for a cancelled drop that had started, which is what `public_log`'s daily roots read
already (`app/modules/public_log/repo.py:65`). So B19b changes only `modules/public_log` (not a perf path) and gets
a short gate. B20 (join while live), B24 (`dropCode`) and B25 need only B19a; B23 (winners) needs B19b. One task
would be one ~60 min gate; the split is that gate plus a ~15 min one, and a smaller review each.

If the owner takes one task instead, §3.6 (B19b) joins this plan and the gate is the same ~60 min.

## 2. Acceptance criteria → tests

The spec lists scope, not numbered criteria. These are B19a's, written from the spec, joint plan A3, the contract's
0.13.0 text for these shapes (B17) and BACKLOG §4 "### B19":

| Criterion | Tests |
|---|---|
| 1. **Every drop has a code.** `drops.code` is `DR-` + 5 characters of Crockford base32 (`0-9A-HJKMNP-TV-Z`), unique, NOT NULL, given by the database on insert (a default that skips a code in use), never changed after insert (DRAFT included). Migration 0015 gives every existing drop one. | `tests/integration/test_b19_migration.py`: `test_insert_gets_a_code` (20 DRAFTs, pattern, distinct), `test_codes_are_unique` (`drops_code_uq`), `test_code_never_changes[DRAFT, SCHEDULED]` (23514; writing the same code back is no change), `test_code_pattern_enforced` (5 bad codes → `drops_code_valid`), `test_drop_code_is_hardened` (search_path pinned, owner the migrator, `drop_app` executes `drop_code()` only), `test_the_bid_update_never_fires_the_code_guard` (`BEFORE UPDATE OF code … WHEN`), `test_upgrade_backfills_every_drop` (900 drops at 0014 → 900 distinct codes), `test_downgrade_drops_the_columns` (and up again); `tests/unit/core/test_drop_codes.py`: `test_alphabet_is_crockford_base32`, `test_pattern_is_the_contracts_and_the_migrations` (the SQL's alphabet and pattern); `tests/integration/test_migrations.py` (the new columns) |
| 2. **`GET /drops/by-code/{code}`** answers as `GET /drops/{dropId}` (same body, the token optional, `isRegistered` with one). It reads the code case-insensitively, with or without `DR-` (and `DR` + 5 without the dash), with Crockford's look-alikes read as such (O → 0, I and L → 1). A DRAFT drop, an unknown code, or a string that isn't a code → 404 `NOT_FOUND`. | `tests/unit/core/test_drop_codes.py`: `test_parse_accepts_every_spelling`, `test_parse_reads_look_alikes`, `test_parse_refuses_non_codes` (U, punctuation, spaces, 4/6 characters, full-width, `ß`/`ı`, over 12), `test_a_word_of_five_crockford_letters_is_a_code`, the properties `test_parse_of_any_spelling_is_the_code` and `test_parse_answers_a_code_or_none`; `tests/integration/test_drops_api.py`: `test_by_code_equals_by_id`, `test_by_code_spellings`, `test_by_code_with_token_carries_is_registered`, `test_by_code_draft_and_unknown_are_404`, `test_by_code_hides_a_product_with_no_image`, `test_by_code_non_code_is_404` (8 non-codes, the input never echoed), `test_by_code_bad_token_is_401` |
| 3. **Caching.** The anonymous by-code read joins the anonymous drop reads (no `Cache-Control`, `Vary: Authorization, Origin`); every error of those reads (404, 422, 401, 403) is `no-store`; with a token, `no-store` as before. | `tests/unit/test_api_headers.py`: `test_by_code_is_a_public_read`, `test_public_read_errors_are_no_store` (201, 304, 401, 403, 404, 422, 429, 500, 503 on the three reads), `test_other_drop_paths_are_never_cached`, `test_a_write_to_a_drop_path_is_never_cached`, `test_cacheable_answers_vary_on_origin` (a 503 drop read is `no-store`); `tests/integration/test_drops_api.py::test_cache_headers` (changed: anonymous 404s and 422s are `no-store`; by-code's anonymous 200 isn't, with a token it is) |
| 4. **Codes on the wire.** `DropSummary.code` (and so `DropDetail.code`, `GET /drops`, `GET /drops/{id}`, the admin create's 201) is the drop's code. | `test_drops_api.py`: `test_list_and_detail_carry_the_code`, `test_detail_fields` (the DRAFT's code = the published drop's); `tests/integration/test_admin_drops_api.py::test_create_answers_the_code` (the 201 and its replay, then by-code after publish); `tests/contract/test_b19a_responses_match_contract.py` |
| 5. **The catalogue fields.** `products.category` (PHONE \| TV \| APPLIANCE \| AIRTIME \| OTHER, NOT NULL, `OTHER` for existing rows), `image_small` and `image_medium` (nullable, `https://` URLs up to 2,048 characters). `Product` and `DropSummary.product` carry `category` always and `imageSmall` / `imageMedium` when set (omitted when not: the client shows `image`); `DropSummary.product` also carries `referencePriceSantim` (nullable). | `test_b19_migration.py`: `test_category_defaults_to_other_and_is_checked`, `test_image_sizes_must_be_https` (http, empty host, a space, ftp, 2,050 characters), `test_image_sizes_take_https_urls` (2,048); `test_drops_api.py`: `test_catalogue_fields_in_list_and_detail`, `test_image_sizes_omitted_when_absent`, `test_reference_price_null_on_the_summary`, `test_detail_fields`; `test_b19a_responses_match_contract.py` (both sizes https, the bodies valid) |
| 6. **Links use `/drop?code=`.** `GET /drops/{id}/share`'s `url` is `SHARE_URL_TEMPLATE` with `{code}` replaced; a template without exactly one `{code}` (an old `{drop_id}` one included) is refused at start-up. | `tests/unit/test_shared_basics.py::test_admin_and_share_settings_guards` (no `{code}`, two, `javascript:`, an old `{drop_id}` template, `{drop_id}` beside `{code}`) and the staging/production template tests; `test_drops_api.py::test_share_url_and_locale_text` (`/drop?code=<code>`); `test_b19a_responses_match_contract.py` (the share body) |
| 7. **The contract (0.13.7, patch).** The B19a marks are gone; `code`, `product.category` and `product.referencePriceSantim` are required on `DropSummary`, `category` on `Product`; the share operation's B19 `x-pending` is gone; the B19b marks are retagged `B19b` (if D1 splits). No drift. CHANGELOG 0.13.7 names the fallbacks retired. | `tests/contract/test_b17_v2_contract.py` (C13, C17 → `here`; C29's and C31's rows → `B19b`; `test_no_b19_mark_left`; `test_changelog_lists_every_mark`); `tests/contract/test_routes_match_contract.py` (by-code no longer xfails); `test_b05_responses_match_contract.py` and `test_b19a_responses_match_contract.py` (bodies against the required fields); `uv run python -m tools.contract_drift` OK |
| 8. **Seed and tools.** `make seed`'s products carry a category and both image sizes; the dev seed prints each drop's code. `tests/_drops.py::insert_product` takes the new fields. | `test_b19_migration.py::test_seed_products_carry_the_catalogue` (PHONE and TV, both sizes, `SeedSummary.codes` = the drops' codes) |
| 9. **Route order.** `/drops/by-code/{code}` is matched before every `/drops/{dropId}/…` route: `SHARE` and `RESULT`-like segments are codes or 404s there, never a 422 on `dropId`. | `test_drops_api.py::test_by_code_route_wins_over_drop_id_routes` (`share`, `bids`, `result`, `me`, `registrations` → 404 `NOT_FOUND`; a drop inserted with `DR-SHARE` → 200 at `/drops/by-code/share`) |
| 10. **Fold (BACKLOG §4): the contract version reader leaves `api.py`.** `read_contract_version` / `contract_version` move to `app/shared/contract_version.py` (not a perf path), so a change to the reader alone no longer runs the HTTP perf tests. | `tests/unit/test_contract_version.py` (imports from `app.shared.contract_version`; `create_app().version` is still the contract's) |

## 3. Design

### 3.1 Contract 0.13.7 (contract first; contract-keeper confirms it is a patch)

- `GET /drops/by-code/{code}`: `x-implemented` / `x-task` off. Its text says which spellings are read (adds `DR` +
  5 without the dash) and that anything else is 404, the path's `minLength`/`maxLength` notwithstanding (no 422:
  the contract lists none, and "it isn't a code" is 404 there).
- `DropSummary`: `code` built and required. `DropSummary.product`: `imageSmall`, `imageMedium`, `category`,
  `referencePriceSantim` built; `category` and `referencePriceSantim` required (always sent; the second nullable).
- `Product`: `imageSmall`, `imageMedium`, `category` built; `category` required. Their descriptions get request
  012's sizes: small 160 px wide, medium 720 px wide, WebP, given by the admin (the server doesn't resize).
- `ProductCategory`: marks off.
- `GET /drops/{dropId}/share`: the B19 `x-pending` off; "Until B23 the deep link's format is a server setting
  (`<webHost>/drop?code=<code>`)".
- The `Cache-Control` rule (`info.description`): the anonymous drop reads are cacheable on success only; their
  errors are `no-store`.
- DropStatus → V2 words: already in `DropStatus.description` since 0.13.0 (B17). Checked against A3; nothing to add
  unless contract-keeper finds a gap.
- B19b's marks (`order`, `beforeSeq`, the seven `DropResult` fields) retagged `x-task: B19b`, if D1 splits.
- CHANGELOG 0.13.7 (after B16d's 0.13.6): per client, "Retires" (the client's fallbacks: no `code`, `image` for
  every size, no category), the marks removed, no golden CSV changed.

### 3.2 Migration 0015 (`0015_drop_codes_catalogue`, on `0014_phone_login`)

One migration, every new column (/pm rule 5: renumbered 0016 if B16d needs a migration first).

- `drop_code()`: plpgsql, VOLATILE, `SET search_path = pg_catalog, pg_temp`. Five Crockford characters from 25
  random bits of `gen_random_uuid()` (CSPRNG, PG 13+; no extension), `DR-` in front, looping while the code is
  in use. A code isn't a secret (drop pages are public), but it must not be guessable from creation order, so
  not a sequence. Two concurrent inserts drawing the same unused code (odds ~1 in 33 million per pair) → the
  unique index refuses one; the admin create retries with the same Idempotency-Key.
- `drops.code text`: backfilled row by row with `drop_code()` (the loop skips codes already given), then NOT NULL,
  DEFAULT `drop_code()`, CHECK `code ~ '^DR-[0-9A-HJKMNP-TV-Z]{5}$'`, UNIQUE index `drops_code_uq`.
- `drops_code_frozen`: `BEFORE UPDATE OF code ... WHEN (NEW.code IS DISTINCT FROM OLD.code)` → `check_violation`,
  at any status (the contract: "never changed"). `UPDATE OF code` means the bid's and the engine's updates, which
  never set `code`, never fire it: no cost on the bid path.
- `products.category text NOT NULL DEFAULT 'OTHER'` with CHECK in the five values; `products.image_small` and
  `image_medium text` with CHECK `~ '^https://\S+$' AND length(…) <= 2048` (the contract's `^https://`; `images`
  keeps 0003's http(s)).
- Grants: `drop_app` and the migrator execute `drop_code()` (the default runs as the inserting role); `PUBLIC`
  revoked as with the other functions.
- Downgrade drops all of it.

### 3.3 Code: `app/core/drop_codes.py` (pure) and `modules/drops`

- `app/core/drop_codes.py`: `ALPHABET`, `PATTERN`, `parse(raw) -> str | None` (upper-case; `DR-` or `DR` + 5
  stripped; O → 0, I/L → 1; exactly 5 alphabet characters; anything else or longer than 12 → None). Tests first,
  100 % coverage, a Hypothesis property.
- `repo`: `_COLS` adds `d.code, p.category, p.image_small, p.image_medium`; `_GET_PUBLIC_BY_CODE` (`WHERE d.code =
  :code AND {_PUBLIC}`: the unique index).
- `service`: `DropView.code`, `ProductView.category / image_small / image_medium`; `get_public_by_code(conn, raw)`
  → 404 `NOT_FOUND` when `parse` is None or no published drop has it; `share` replaces `{code}`.
- `schemas`: the new fields; `to_json` leaves out `imageSmall` / `imageMedium` when null (as `deliveryTerms`).
- `router`: `GET /drops/by-code/{code}` declared **before** `/drops/{dropId}` (so `/drops/by-code/…` never reaches
  the UUID route), the same snapshot read and body as `get_drop` (one helper for both).
- `app/shared/config.py`: `share_url_template` default `http://localhost:3000/drop?code={code}`, the check "exactly
  one `{code}`"; `.env.example` changed. A deployment still setting `{drop_id}` refuses to start (fails closed;
  staging's setting must change with this merge: in the report).
- `app/entrypoints/api.py` (mine alone): `_PUBLIC_DROP_READ` also matches `/v1/drops/by-code/[^/]+`, and
  `_cache_headers` gives a public read `no-store` unless its status is 200 (B18 follow-up: a 404 is
  heuristically cacheable).
- `tools/seed.py`: categories and both image sizes on the seed products; the summary prints the codes.

### 3.4 Admin create (D5: a doc conflict)

The spec and joint plan §5 say "admin create takes them"; the contract (0.13.5 `AdminDropCreate`) takes only
`productId`, and the 0.13.0 CHANGELOG says products have no admin route (seed only) and "B19 adds one in an
additive patch if the console needs the image sizes and category before then". The BACKLOG §4 row asks
drop-frontend whether V14 needs that route; asked 27 Nov 2026 (its PM session), answer pending. Plan: admin create
keeps `productId` (its 201 carries the code and the product's new fields); a product route only if drop-frontend's
answer needs it in B19a (then `POST /admin/products`, ~45 min more, its own contract lines) — the owner's call.

### 3.5 Locking, clock, flags, money

None. No lock order changes (the by-code read is an unlocked snapshot read like `GET /drops/{id}`), no clock read,
no flag, no money path. The migration's new column on `drops` is never written by the bid transaction, and its
trigger never fires there; the bid's UPDATE (never HOT: it changes `deadline_at`) adds one entry to
`drops_code_uq` and checks `drops_code_valid` (concurrency review MINOR 2), measured by `make perf AB=main`.

### 3.6 B19b (only if D1 keeps one task)

`DropResult` fields from `public_log.result` (`bidderCount` = distinct bidders, the winner's registration for bids
used and spend, `users.interface` for the opt-in mask, `endedAt` as above) and the bid log's `order` / `beforeSeq`
(`SELECT … AND seq < :before ORDER BY seq DESC`; `afterSeq` with `desc`, or `beforeSeq` without it → 422).

## 4. Files

- `contracts/openapi.yaml`, `contracts/CHANGELOG.md` (shared with B16d: told before editing)
- `migrations/versions/0015_drop_codes_catalogue.py` (new)
- `app/core/drop_codes.py` (new); `app/modules/drops/{repo,service,schemas,router}.py`, `README.md`
- `app/entrypoints/api.py`; `app/shared/contract_version.py` (new, criterion 10); `app/shared/config.py`;
  `.env.example`; `tools/seed.py`; `tests/_drops.py`
- Tests: `tests/unit/core/test_drop_codes.py`, `tests/integration/test_b19_migration.py`,
  `tests/contract/test_b19_responses_match_contract.py` (new); `tests/integration/test_drops_api.py`,
  `tests/unit/test_api_headers.py`, `tests/unit/test_shared_basics.py`, `tests/contract/test_b17_v2_contract.py`,
  `tests/integration/test_admin_drops_api.py` (changed; `test_b17_v2_contract.py` is B16d's too: told first)
- Docs: `docs/tdd.md` §3 (the data model: `drops.code`, the product fields), `app/modules/admin/README.md` only if
  §3.4 adds a route. No PRD change.
- Not touched: `app/modules/drops/interface.py` (unless a caller outside the module needs the code: none in B19a),
  `tests/_api.py`, the board files (B16d keeps them: rows in the report).

## 5. Gates

- `make gate` (D3: in place of the spec's `make verify`, BACKLOG §4 row). `DRY=1` first to quote the selection.
  Expected: static + fast ~5 min; **nearly every slow test** (~30 min: 0015 is on `drops` and `products`, B13d D2);
  **`make perf AB=main` on all 18 perf tests** (~15–20 min plus settle: `drops` is a bid-transaction table and
  `api.py` changes). ~55–60 min in all, over the owner's ~15 min line: D2 asks first. On AC power, alone on the
  machine (B16d told "starting" / "ended").
- Reviewers (the lead's panel): **contract-keeper** (the patch, the marks, the required fields, the caching text,
  request 012), **security-privacy** (an anonymous cacheable read that takes free text, a DRAFT's code 404 like an
  unknown one, https-only admin URLs, the share link's checks), **concurrency-clock** (the migration on `drops`, a
  bid-transaction table: the trigger adds nothing to the bid's UPDATE, the backfill, the perf numbers). Before or
  after the gate, never alongside it.
- BACKLOG rows taken: §4 B19 012 (the image sizes); §4 B19 by-code joins `_PUBLIC_DROP_READ` and the drop reads'
  errors `no-store`; §4 "five specs' Gates say `make verify`" (B19's, D3); §4 `contract_version()` out of `api.py`
  (criterion 10); §3 B13d D2's cost (D2). Left: §4 B19 017 `endedAt` (B19b); §4 B19 the admin product route (D5;
  B19c if needed); §3 B13b "widen the perf paths to the bid transaction's code" (due before B19b, which changes
  `modules/drops` and `public_log` with no perf path; B19a runs every perf test anyway); §4 `ApiRig` method-level
  reach (moot: 0015 reaches nearly every slow test whatever `tests/_api.py` does).

## 6. Decisions for the owner

- **D1 — split.** B19a now (this plan), B19b as a new spec later. *Recommended.* Or one task (§3.6 joins).
- **D2 — B13d D2's cost.** Accept, for 0015, every perf test and nearly every slow test (~55–60 min on AC
  power), *recommended*; or narrow `BID_TABLES` first (its own task, before B19's gate).
- **D3 — the gate.** Read the spec's `make verify` as `make gate`. *Recommended* (CLAUDE.md, B13b).
- **D4 — parallel.** Run alongside B16d with the contract chained (0.13.6 B16d, 0.13.7 here; B16d merges first).
  *Recommended*, as /pm set it up.
- **D5 — admin create.** Keep `productId` only (products from the seed and SQL); if drop-frontend's V14 needs a
  product route, it is its own task, B19c (the lead: not inside B19a). *Recommended.* drop-frontend asked 27 Nov.
- **D6 — `products.category`.** NOT NULL DEFAULT `OTHER` (existing rows `OTHER`), required in 0.13.7.
  *Recommended.* Or nullable and optional.
- **D7 — AIRTIME.** Kept in the enum and the CHECK (0.13.0 has it; nothing creates a product while products are
  seed-only), though the starter drop's airtime prize is parked. *Recommended.* Or refused until it returns.
- **D8 — image sizes in the text.** Write request 012's sizes into `imageSmall` / `imageMedium`'s descriptions
  (160 px and 720 px wide, WebP, as the admin gives them; the server can't check). *Recommended.* Or leave sizes
  unstated.

## 7. Doc conflicts (listed, not resolved)

1. Spec / joint plan §5 "admin create takes them" vs contract 0.13.5 (`AdminDropCreate` has `productId` only;
   products are seed-only, a route added "if the console needs" it): §3.4, D5.
2. Spec Gates `make verify` vs CLAUDE.md "every task's gate is `make gate`": D3.
3. The by-code path parameter has `minLength: 5`, `maxLength: 12`, and its 404 covers "it isn't a code": read as
   404 for every non-code (no 422), the text said so in 0.13.7 (contract-keeper to confirm).
4. Caching: the contract (`info.description`) exempts every anonymous drop-read answer, errors included, vs the
   B18 follow-up (errors `no-store`): the text becomes "their successful answers" in 0.13.7.
5. AIRTIME is in `ProductCategory` (0.13.0) while the starter drop's airtime prize is parked (README): D7.
6. Request 012 proposes 160 px / 720 px WebP; the contract's descriptions give no size: D8. `products.images` takes
   http(s) (0003) while the sizes are https only, so the server never copies `image` into `imageSmall`.
7. A3 says "POSTPONED and CLOSED are never produced" vs `DropStatus`, where POSTPONED is final until B25 (an
   `x-pending`): they agree once B25 lands; B19a keeps the contract's text.
8. Joint plan §5 sizes B19 as M; the lead sizes it L and splits it (D1).
9. TDD and PRD have no drop code: §3's data model gets `drops.code` and the product fields (TDD only).
10. (B19b's) Request 017 asks `endedAt` required and nullable vs CHANGELOG 0.13.0 "optional until built": B19b's
    plan.

## 8. Risks

- `SHARE_URL_TEMPLATE`'s placeholder changes: a deployment with the old `{drop_id}` value refuses to start until it
  is changed (fails closed). Staging's setting changes with the merge (report, Follow-ups).
- The backfill loops once per existing drop: dev and staging hold at most hundreds; no production data yet.
- Route order: `/drops/by-code/{code}` must stay before every `/drops/{dropId}/…` route (`drops_router` is
  included before `registrations`, `bids` and `public_log`); a test asks `/drops/by-code/result` → 404, not 422.
