# B33 report — the V3 Home's small additions: the winner receipt, business kits, launch mode, a drop's max spend

Branch `task/B33` from main `f140824` (contract 0.13.40, migration head 0024), in worktree `task-b33-a4bd40`,
started by /pm on the owner's "Yes, start both" (5 Dec 2026; B28b alongside in its own session). Ready to merge at
the report's commit; /pm merges, commits the board and tells drop-frontend. Contract **0.13.41** (patch, additive);
migration **0025** (`products.kind`, `products.items`); no golden file, `ErrorCode`, flag or WS change. Plan
auto-approved under the owner's standing approval (27 Nov 2026); the shapes are drop-frontend's confirmed ones.

## 1. What changed
- **Contract 0.13.41** (`9c0019c`): `ProductKind` (PRODUCT | KIT) and `KitItem` (`qty` 1–99, `name` 1–120);
  `Product` and `DropSummary.product` gain `kind` and `items` (required; `[]` for a product, 2–12 for a kit);
  `Winner` gains `kind`, `registeredCount` and `entryFeeSantim`; `DropSummary` gains `maxSpendSantim` (required,
  ≥ 0; `DropDetail` already had it); `GET /drops` takes `kind=product|kit` (the cursor tied to it, 422 across
  kinds); `ProductCategory` gains GAMING, BARBER, CAFE, JUICE, TAILORING (show OTHER's picture for an unknown one);
  `Config` gains `display` {`launchMode`, `minPlayersToShow`}; `AdminProductCreate` takes `kind` (default PRODUCT)
  and `items` (default `[]`); `AdminProduct` answers them; the `product.created` audit line names the kind and the
  item count. CHANGELOG says what the mini-app sees.
- **Migration 0025** (`0e9bf22`, down_revision 0024; B12e moves to 0026): `products.kind` text NOT NULL DEFAULT
  'PRODUCT' + `products_kind_valid`; `products.items` jsonb NOT NULL DEFAULT '[]' + `products_items_valid` (a
  `CASE`: an array; PRODUCT exactly `[]`; KIT 2–12 elements, each exactly `{qty, name}` with a whole qty 1–99 and a
  1–120-character name with no control or line-break character, by a strict jsonpath); `products_category_valid`
  widened. Between drops only (55006 while a drop is LIVE or PAUSED, checked unlocked first, then under the
  lock), `lock_timeout` 2 s, one ALTER, constant defaults (no rewrite); the docstring gives the deploy order. The
  downgrade refuses (23514) while a kit or a new-category product exists. Table-level grants cover the new
  columns.
- **Drops** (`app/modules/drops`): `products.py` holds the kit rules (`CATEGORIES`, `KIT_MIN_ITEMS`,
  `KIT_MAX_ITEMS`, `ITEM_QTY_MAX`, `KitItem`); `repo.py`'s `_COLS` reads `p.kind`, `p.items`; `_LIST` has eight
  fixed statements (order × cursor × kind); the product insert and catalogue reads carry the two columns;
  `service.py`'s `ProductView.kind` / `items`, the cursor's `k` (written only with a `kind`, checked equal on
  decode, so pre-B33 cursors keep paging); `schemas.py`'s `kind`, `items` and every summary's `maxSpendSantim`;
  `router.py`'s `kind` query.
- **Admin** (`app/modules/admin`): `AdminProductCreateIn.kind` / `items` (`KitItemIn`: strict int qty 1–99, the
  product `Name` type), `_kit_items` (422 at `[body, items]`, validated even when `items` is left out), the new
  categories from `products.CATEGORIES`; `AdminProductOut.kind` / `items`; the audit line's `kind`, `itemCount`.
  After the security review, every product text refuses bare-domain links, `t.me` / `wa.me` / `telegram.me`
  handles, `javascript:` and runs of combining marks, and a name needs a letter or a digit (B29's NIT 7 taken). A
  product body's key hash leaves out the new defaults, and a replay stored by 0.13.40 answers with `kind` and
  `items`, so an admin retry across the deploy replays as 0.13.41.
- **Winners** (`app/modules/public_log`): `_WINNERS_HEAD` reads `p.kind`; `_winner_item` sends `kind`,
  `entryFeeSantim` (the winner registration's, the drop's fee by 0003's guards) and `registeredCount`
  (`registrations.interface.counts`, one batched `ANY(:ids)` query in the same snapshot).
- **Config:** `LAUNCH_MODE` (false) and `MIN_PLAYERS_TO_SHOW` (50, 0–1,000,000) in `Settings`, `.env.example`;
  `GET /config` `display`.
- **Shared reads:** `kind` added to `GET /drops`' key parameters (`app/shared/shared_reads.py`, data only).
- **Server time (folded in at /pm's request, descriptions only):** a shared read's `X-Server-Time` may give the
  clock offset (stamped as it goes out, replays included); `GET /config` stays excluded.
- **Docs:** the four module READMEs, the TDD's products line (§4.x l.440), the staging runbook's From Postman, and
  a "1b. Add a business kit" request in the staging Postman collection (its body checked by the unit test).
- **Backlog row taken:** the settings tests' helpers in `tests/_settings.py` (B25e concurrency-clock NIT 6,
  `f525e12`): six test modules no longer import each other's helpers.
- **Test helpers:** `live_drop` and `awarded_drop` take an optional `product_id` (a kit made through the admin
  route can be won), so the B33 tests add no clock read or deadline of their own (B13a).

## 2. Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| 1 | `Winner.registeredCount` / `entryFeeSantim`; entry + bid fees = `winnerSpentSantim`; still shared | `test_b33_home_additions.py::test_winner_receipt_adds_up` (ETB 7 entry, 3 players, 7 bids: this drop's ledger rows, ENTRY_FEE_DEBIT 700 + BID_DEBITs 200 + 300 + 500 = 1,700 = `winnerSpentSantim`), `::test_winner_registered_count_is_the_drops` (ACTIVE only, batched, = the drop's `registeredCount`), `::test_winners_page_is_still_shared` (`public, max-age=0, s-maxage=10`, a replay with `Age`, `no-store` with a token); `test_b23a_winners_api.py::test_item_fields_match_result_product_and_ledger` (= the detail's count, fee and kind) |
| 2 | Kits: on detail, by-code, `kind=kit` list, winner row; the filter; 422s; old products; the cursor | `test_b33_home_additions.py::test_kit_shows_everywhere`, `::test_kit_winner_row_says_kit`, `::test_kind_filter`, `::test_old_products_read_as_products`, `::test_cursor_is_tied_to_its_kind`; `test_admin_products_api.py::test_create_kit`, `::test_kit_422s_name_the_items`, `::test_a_kit_makes_a_drop`, the new `test_invalid_bodies_store_nothing` cases; `tests/unit/test_admin_product_schema.py` (the kit refusals and the link and blank-name ones, the names that still pass, the loc, the bounds, every category, every `items` list and the `kind` enum against the contract and 0025); `tests/unit/test_drop_cursor.py`; `tests/unit/test_shared_reads.py::test_kind_is_part_of_the_key`; `test_b33_migration.py` (24 CHECK refusals, the backfill at 0024 → 0025, the refusal while a drop runs, the downgrade's refusal and round trip) |
| 3 | `GET /config` `display` from the settings, false and 50 | `tests/unit/test_client_config.py::test_display_defaults`, `::test_display_from_settings`, `::test_settings_refuse_bad_values` (3 new cases); `test_config_api.py::test_config_serves_launch_mode` |
| 4 | `maxSpendSantim` = `core.fees.max_spend`; = the enforced cap on custom terms | `test_b33_home_additions.py::test_max_spend_on_lists_and_detail` (default 16,800; custom 1,700), `::test_max_spend_is_the_enforced_cap` (entry ETB 7, ladder ETB 2 / 3 / 5, terms admin create takes: a player joins through the API, bids until 409 NO_BIDS_LEFT; `GET /drops/{id}/me` `spentSantim` = the card's = the detail's = 1,700 = what left the wallet = the day's spend counter) |
| 5 | Drift, WS schema, golden | `make openapi`: drift OK, 0 unimplemented, marks B21h 1 / B23f 1; the WS schema tests in `make check` (no WS change); `make golden`: no diff; `tests/contract/test_b33_responses_match_contract.py` (12 status lines validated) |

## 3. Runs
- **`make check`** on `d720e01`: 5,186 passed, 1 skipped; ruff, mypy (changed files), import-linter (6 kept)
  clean. (5,162 on `9dcecc4` before the review fixes.) bandit on `app` and 0025: clean.
- **`make openapi`**: drift OK, 0 operations marked unimplemented, marks B21h 1 / B23f 1. **`make golden`**: no
  diff. The WS schema tests ran in `make check` (no WS change).
- **The slow files the change reaches, by file** (owner's standing word), on `d720e01`, on battery at load 12–15
  (B28b's session running alongside), so no timing judged: the B33 files (home additions, migration, contract),
  `test_admin_products_api`, `test_drops_api`, `test_b23a_winners_api`, `test_config_api`,
  `test_b31_shared_reads`, `test_db_roles`, `test_migrations`, `test_b19_migration`, `test_join_live`,
  `test_admin_drops_api`, `test_my_drops_api`, `test_b23c_photo_consent`, and the B05 / B11 / B18 / B19a / B23a /
  B29 / B31 contract files: **537 tests, 535 passed**; 2 `test_b23a_winners_api` tests (`missing_sizes_are_null`,
  `mask_follows_current_opt_in`) lost `awarded_drop`'s 2 s race (TOO_LATE, 491 and 679 ms late) under that load,
  and both pass alone at load 3.3. The helper's timing is unchanged by B33 (an optional `product_id` only).
  Earlier on the branch: `test_key_in_progress.py`'s admin-product case passed.
- **`make gate DRY=1`** on `d3db676`: every perf test (19) because 0025 alters `products`, which is in
  `BID_TABLES` (B13d), and a broad slow selection (`tests/_drops.py`, `tests/_bidders.py` reach most API tests).
  **`make gate`, `make perf` and `make verify` not run** (the owner's standing word, 27 Nov 2026): owed in §3.
- Staging check (read-only, two anonymous `GET /v1/drops?status=upcoming` 2 s apart): Cloudflare answers
  `cf-cache-status: DYNAMIC`, the second answer came from the API's own copy (`age: 3`) with a fresh
  `X-Server-Time` (+2.2 s): the server-time rule's claim holds there.

## 4. Reviews
All four on the branch as it stood (`ca44630` and the uncommitted 0025 regex); the fixes are `d720e01` (and
`6e084d1`, `ca44630` before them). **contract-keeper re-read its fixes on `d720e01`:** MAJOR 1, MINOR 1–3 and NIT
1, 2, 3, 6 closed (`make openapi` OK, 241 tests); one new NIT (the CHANGELOG headline said "additive" without
naming the admin text tightening), fixed in the report commit. The other three reviewers didn't re-read. **No
BLOCKER or MAJOR open.**
- **contract-keeper:** 0 BLOCKER, 1 MAJOR, 3 MINOR, 6 NIT. Fixed: MAJOR 1 (a Deploy order line in the CHANGELOG:
  migrate first, roll back the code first, the frontend after the server), MINOR 1 (a replay stored by 0.13.40
  answers as 0.13.41's `AdminProduct`, with a test), MINOR 2 (the tightened text rules in the contract and the
  CHANGELOG), MINOR 3 (the Cache-Control rule names no cache in front of the API; staging checked), NIT 1
  (`minimum: 0` on `DropSummary`'s count and fee), NIT 2 (every `items` list and the `kind` enum pinned), NIT 3
  (the Sync note), NIT 4 (the plan records the additions), NIT 6 (`MyDropRow`'s cross-reference). Left: NIT 5
  (README's stale header line: /pm's board commit, §7).
- **security-privacy:** 0 BLOCKER, 0 MAJOR, 2 MINOR, 3 NIT. Fixed: MINOR 1 (bare-domain links, `t.me` / `wa.me`
  / `telegram.me` handles and `javascript:` refused in every product text: B29's NIT 7, now on every card
  through kit items), NIT 1 (no run of more than 2 combining marks; a name needs a letter or a digit), NIT 2
  (0025's item CHECK refuses C0, DEL, C1 and U+2028/9), NIT 3 (`KitItem.name` is plain text), and its contract
  note (`minPlayersToShow`'s maximum). **Left: MINOR 2** (§6): an anonymous `status=results&kind=kit` page walks
  every ended drop when kits are rare, and an unsigned cursor makes each request its own cache key; `GET /drops`
  has no statement timeout. Negligible at demo scale (tens of ended drops); the fixes need a 503 in the contract
  or a migration on `drops` (perf, the owner's go).
- **ledger-money:** 0 BLOCKER, 0 MAJOR, 0 MINOR, 7 NIT, all fixed: legal custom terms (ETB 7, ladder 2 / 3 / 5),
  the cap test checks the day's spend counter, the receipt test reads this drop's own ledger rows, B23a's
  figures helper checks the entry / bids split, each drop's row against its own detail, the entry-fee comments
  name `entry_fee_wrong` and the `entry_paid` CHECK, `maxSpendSantim` says gross and that a player's limit may stop
  them sooner. It found both figures equal what the server charges and caps in every state (free drops, late
  joiners, refunds, free tokens, safer-play limits, flags off); `make invariants` on the dev database: OK.
- **concurrency-clock:** 0 BLOCKER, 0 MAJOR, 1 MINOR, 3 NIT, all fixed: 0025 refuses (55006) while a drop is LIVE
  or PAUSED, checked unlocked first and again under the lock, and its docstring says who waits behind the lock
  (readers, and admin approvals and publish holding a drop row); one ALTER (one validation pass); the downgrade's
  checks run before its lock too; the deploy order. It confirmed no change touches the bid, join, close or engine
  transactions, and that the timing scan's output is byte-identical to main's.
- Two reviewers saw `tests/concurrency/test_join_live_races.py` fail twice (its stub `paused` lacks the
  `safer_play=` keyword the join passes since B20d): on main already, not in B33's diff, in BACKLOG already.

## 5. Deviations from the plan
- The B33 tests win their drops through the listed helpers (`ran_drop`, `awarded_drop` with a new optional
  `product_id`, `live_drop`) instead of a helper of their own: the timing scan (B13a) flagged a new 2 s deadline.
  So the kit's winner row comes from a kit made through `POST /admin/products` and won by `awarded_drop`.
- Beyond the plan's file list: the staging Postman collection and runbook (a way to make a kit on staging),
  `test_config_api.py::test_config_serves_launch_mode`, `test_b23a`'s receipt figures.
- `NOT VALID` / `VALIDATE` dropped from the plan before coding (one transaction holds ACCESS EXCLUSIVE to the
  commit anyway); the item element check is stricter than planned (exact keys and the name's length in the
  database too).
- **Folded in at /pm's request** (`ca44630`, descriptions only): the "Server time and CORS" rule lets a shared
  read's answer give the clock offset (drop-frontend's ask); `GET /config` stays excluded. With a unit test on
  the real middleware order.
- **Two backlog rows beyond the plan's:** B29 security NIT 7 (the review's MINOR 1 made it this task's) and the
  settings helpers (planned).
- **A product body's key hash leaves out the new defaults** (`6e084d1`): a retry across the deploy replays (and,
  after the review, answers with `kind` and `items`).

## 6. Follow-ups
- **§3 (owed, the owner's standing word):** B33's `make gate` with every perf test (B13d: 0025 alters
  `products`, in `BID_TABLES`; DRY=1 picked 19 perf tests and a broad slow set); it can share B12e's
  every-perf-test run.
- **Security MINOR 2 (left):** the `kind=kit` results page and crafted cursors (§4). Options: a local statement
  timeout on the list read with a 503 once B12h puts 503s in the contract; or `kind` copied onto `drops` at create
  with an index (a `drops` migration: perf, the owner's go); or the kit page driven from `products` with a
  `drops (product_id, status, start_at)` index (B29 NIT 9 wants that index too).
- **TDD §0 row 1 and ~l.760** still say every drop's max is ETB 168: the owner's V3 call is "each drop its own
  figure, the default terms 168" (plan §6 conflict 2). A wording fix at the TDD's next edit.
- **B12e takes migration 0026** (its spec, BACKLOG §4's heading and row, README's line): /pm's board fix.
- **The admin body cap (settled by B28b):** a worst-case `AdminProductCreate` could pass the old 64 KiB admin cap;
  B28b raised it to 128 KiB on `task/B28b` (`ADMIN_MAX_BODY_BYTES`, nginx, the contract's 0.13.42) with a test
  that a body at every maximum fits as UTF-8 JSON, kit items included (about 83 KB + 6 KB). Nothing for B33.
- **`MyDropRow.product`** carries no `kind` / `items`: only if drop-frontend wants a kit badge on Your drops.
- **Deploy:** staging gets 0025 between drops (the pre-deploy refuses otherwise), then the code. `LAUNCH_MODE`
  stays false until the owner wants small counts hidden (a Render environment variable, read at start-up).

## 7. Board changes for the merge (for /pm's board commit)
From the project lead's close (5 Dec 2026), as text: this branch edits no board file (B28b runs alongside and
touches the same ones). Line numbers are main `f140824`'s; match each edit by its text. **With B28b's close:** apply
both BACKLOG sets; for README "Next up" apply only the replacement below (it assumes both merged). B33 keeps
0.13.41 and B28b 0.13.42, swapped if B28b lands first.

- **B33 spec Done line** (after the Status paragraph, before `**Depends on:**`): "Done: merged into main `<merge>`
  (5 Dec 2026). Kits as a product kind with items and a `kind` filter on `GET /drops`; the winner receipt's
  `registeredCount` and `entryFeeSantim`; launch mode in `GET /config` (`display`); `DropSummary.maxSpendSantim`;
  five new categories; the shared reads' server-time rule. Contract 0.13.41 (patch, additive), migration
  0025_product_kinds. `make gate` and every perf test owed (BACKLOG §3)."
- **BACKLOG §1** (the last §1 row): "B33 — reviews on `ca44630` (with the uncommitted 0025 regex): security-privacy
  0 BLOCKER, 0 MAJOR, 2 MINOR, 3 NIT; ledger-money 0, 0, 0, 7 NIT; concurrency-clock 0, 0, 1 MINOR, 3 NIT;
  contract-keeper 0, 1 MAJOR, 3 MINOR, 6 NIT. Fixes `d720e01` (contract MAJOR 1, the deploy-order line; every MINOR
  but security MINOR 2; every NIT but contract NIT 5); contract-keeper re-read them on `d720e01`: every finding closed, one new NIT (the CHANGELOG headline named no tightening) fixed in the report commit. Runs: `make check` 5,186 passed on `d720e01`; slow
  files by file 537 (535 passed; 2 `awarded_drop` TOO_LATE races failed at load 12–15 on battery and passed alone at
  load 3.3); `make openapi` drift OK; `make golden` no diff. Merged `<merge>`; `make gate` and every perf test owed
  (§3). No BLOCKER or MAJOR open. Left: security MINOR 2 (§4 B12e); contract NIT 5 (README's header line, fixed by
  this board commit)."
- **BACKLOG §2** (after the 0.13.40 sync row, before B28b's 0.13.42 row): "drop-frontend syncs contract 0.13.41
  (B33, merged `<merge>`; additive; the shapes their PM confirmed on 5 Dec 2026 for F77/F78; no contract-request
  file). Mini-app, to build: `Product` / `DropSummary.product` `kind` (PRODUCT | KIT) and `items` (`[]`, or 2–12
  `{qty, name}`); `GET /drops?kind=product|kit` (the cursor tied to its kind: 422 across kinds; old cursors keep
  paging); `Winner` `kind`, `registeredCount`, `entryFeeSantim` (entry + bid fees = `winnerSpentSantim`);
  `DropSummary.maxSpendSantim` (each drop's own cap, no fixed ETB 168); `Config.display` {`launchMode`,
  `minPlayersToShow`} (false, 50); five new `ProductCategory` values (OTHER's picture for an unknown one); a shared
  read's `X-Server-Time` may give the clock offset, never `GET /config`'s (confirmed on staging). Admin (V14):
  `AdminProductCreate` / `AdminProduct` `kind`, `items`; the tightened product text rules. Deploy: on staging after
  the owner's redeploy (0025 first). /pm tells their PM at the merge (CHANGELOG 0.13.41), before their kits row and
  launch mode go to staging."
- **BACKLOG §3**, two rows next to B28b's: (a) "B33 (merged `<merge>`): `make gate` and every perf test owed at the
  owner's word (27 Nov 2026). DRY=1: all 19 perf tests (B13d: 0025 alters `products`, in `BID_TABLES`) and a broad
  slow selection. Ran instead: §1's B33 row. Command: `make gate DIFF=<merge>^1..<merge>`, AC power, alone. Any
  every-perf-test A/B on main after `<merge>` covers the perf half (the quiet slot's `make perf AB=788b43c`, or
  B12e's run). Watch the two `awarded_drop` races seen under load (B33 report §3) — before the demo." (b) "B33 at
  its staging deploy (0.13.41, migration 0025): migrate between drops first (0025 refuses with 55006 while a drop
  is LIVE or PAUSED; `lock_timeout` 2 s), then the code. The downgrade refuses while a kit or a new-category
  product exists. `LAUNCH_MODE` stays false until the owner wants counts hidden (Render env var, restart). Check:
  Postman's "1b. Add a business kit", then `GET /drops?kind=kit` — B33 report §3, §6 — at the next redeploy,
  before drop-frontend tests kits on staging."
- **BACKLOG §4, add:** under `### B12e`, after its `/winners` index row: "An anonymous
  `GET /drops?status=results&kind=kit` page reads past every final product drop when kits are rare (the kind is
  tested on the joined product, B33 plan D7: no index); an unsigned cursor misses the 5 s shared copy, and
  `GET /drops` has no statement timeout. Options: copy `kind` onto `drops` at create with an index (a drops
  migration: every perf test, paid once here); or drive the kit page from `products` with a `drops (product_id,
  status, start_at)` index (B29 NIT 9's index too); or a statement timeout with a 503 (B12g's timeout, once B12h
  puts 503s in the contract) — B33 security-privacy MINOR 2 (left), report §6 — B12e, before the pilot
  (assumed)". Under `### No task yet`: "TDD §0 row 1 ("max cost per drop … ETB 168", l.24) and the live room line
  ("spent ETB x / 168", ~l.763) read as one figure for every drop; since the owner's V3 call (5 Dec 2026) each drop
  has its own `maxSpendSantim` and 168 is the default terms (TDD l.201 already says so) — B33 plan §6 conflict 2 —
  the next task that edits `docs/tdd.md`" and "`MyDropRow.product` carries no `kind` or `items` (B33 plan D8: not in
  the confirmed shapes) — only if drop-frontend asks for a kit badge on Your drops".
- **BACKLOG §4, tick or change:** tick the "shared helper module for the settings tests" row (~l.2427): "— **B33**
  (`tests/_settings.py`, `f525e12`)"; tick the "`public_text_problem` lets a bare-domain link" row (~l.2672): "—
  **B33** (review fixes: a narrow bare-domain rule in admin product texts, plus combining-mark runs and a name
  needing a letter or digit)"; the B29 NIT 9 row (~l.2674): after "an index on `drops.product_id`" add "(also an
  option in ### B12e's kit page row, B33)"; the `safer_play` stub row (~l.2734): append "; seen failing again by two
  of B33's reviewers (5 Dec 2026)". The admin body cap: no B33 row (B28b's 128 KiB covers kits, with its test).
- **Moving B12e off 0025** (number-free, since B34a will likely take 0026 first): B12e spec l.1 "(migration 0025)"
  → "(its migration: the next free revision when it starts)", l.27 "applies 0025's upgrade" → "applies its
  upgrade", l.29 "done for 0025" → "done for its migration"; B12f spec l.6 "(0024's and 0025's)" → "(0024's and
  B12e's)"; B34 spec l.30–31 "0025 is held for B12e" → "0025 is B33's"; BACKLOG l.2296 heading "migration 0025" →
  "its own migration", l.2301 "(in 0025, …" → "(in its migration, …", l.2304 "does it for 0025" → "does it for its
  migration", l.1230 (§3 B18a row) "B12e's migration 0025" → "B12e's migration".
- **drop-frontend contract requests:** none.
- **README "Next up"** — replace the whole section (written for after both merges):
  - Header: "Updated 5 Dec 2026, main `<merge>` (contract 0.13.42, migration head 0025). B28b and B33 merged: the
    API caps request bodies itself (16 KiB, 128 KiB on admin paths) and the V3 Home's small additions are in (kits,
    the winner receipt, launch mode, each drop's max spend). Neither is on staging yet."
  - **In flight:** none.
  - **Next:** [B34](B34/spec.md) part a (`B34a`, proposed) — polls: the module, migration 0026, admin
    create/open/close, the shared `GET /polls/current` (M, ~2 h + gates; perf owed if it mounts in `api.py`). Your
    V3 order.
  - **Then:** B34 part b (`B34b`) — the vote and `Me.openPollChoice` (M, ~1.5 h); [B35](B35/spec.md) — Telegram
    sign-in (L, split at its plan gate; you create the bot); [B32](B32/spec.md) on your go; [B21j](B21j/spec.md)
    after your D1.
  - **Alongside, own session:** [B12i](B12i/spec.md) criterion 1 — the placement's order checks (S–M): no migration,
    contract or perf path, no file B34a touches; its `make gate` after B34a's.
  - **Not to pick yet:** [B23f](B23f/spec.md) — after the media answer. [B12e](B12e/spec.md) — your go for every
    perf test (it would cover B33's owed perf too); [B12f](B12f/spec.md) after it; [B12g](B12g/spec.md) — the
    timeout value; [B16f](B16f/spec.md) — until B12a or V14 reads delivery state.
  - **Your asks:** (1) Staging redeploy with B28b and B33: migrate 0025 between drops, then the code; a 17 KiB body
    gets 413 (optional). (2) `LAUNCH_MODE` stays false (counts shown) until you want counts hidden: Render env var,
    restart. (3) Your go for B32. (4) B21j's D1. (5) Staging: the gateway's Health Check Path `/livez`?; B25e's
    deploy steps; the 4 Dec redeploy's checks. (6) A quiet slot for the owed gates and perf, now with B28b's and
    B33's.
  - **Owed before launch:** §3 — demo: the owed gates (B21d…B31a, B25d–e, B26c, B27c, B12c–d, B16g, B28a, B28b, B33)
    and perf (B20b…B31a, B25d–e, B28b, B33 every test), the timed entries (B25, B30, B28b), full verify, rule 2/11,
    PRD; staging: the smoke checklist, the day-30 Postgres, 0017, 0020–0025; paid production: B20e, KYC; pilot: B18
    A/B, B21a knee; launch: B12.
  - **Waiting on others:** drop-frontend: their sync of 0.13.39–0.13.42 (0.13.41 has things to build: kits, the
    receipt, launch mode, max spend), their 024 → `in-contract`, F75's merge. AfroMessage's sender name →
    production SMS. The media host → B23f.
- **Next pick (the lead):** B34a — polls, first half (module, migration 0026, admin create/open/close, the shared
  `GET /polls/current`; M, ~2 h + gates): the owner's V3 order (B28b and B33, then B34, B35, B32); B34 as written is
  M–L, so split with the vote (B34b) second. Alongside: B12i criterion 1.
