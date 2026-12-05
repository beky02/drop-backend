# B33 — V3 Home, the small additions: winner receipt fields, business kits, launch mode, a drop's max spend

**Status:** proposed 5 Dec 2026 by /pm, from the V3 joint plan (`docs/v3-joint-plan.md`). The owner asked /pm to plan
the new Home and sign-in design with drop-frontend's PM. drop-frontend's PM confirmed these shapes on 5 Dec 2026 (step
3; their lanes F77 and F78 build on them). The owner's V3 calls are in the plan's "The owner's decisions".
Done: merged into main `74a2903` (5 Dec 2026). Kits as a product kind with items and a `kind` filter on `GET /drops`; the winner receipt's
`registeredCount` and `entryFeeSantim`; launch mode in `GET /config` (`display`); `DropSummary.maxSpendSantim`;
five new categories; the shared reads' server-time rule. Contract 0.13.41 (patch, additive), migration
0025_product_kinds. `make gate` and every perf test owed (BACKLOG §3).
**Depends on:** B29 (merged `cbdc5a9`: admin product create) and B31 (merged `589980a`: the shared, token-less public
reads).
**Read first:**
- CLAUDE.md: rules 1, 7 and 11, the architecture boundaries, "Don't edit applied migrations".
- `docs/v3-joint-plan.md`; the owner's handoff `docs/drop-handoff-v3/` (BACKEND §2 Drop and KitItem, API §1
  DropCard and WinnerCard: the designer's sketch, not our names).
- drop-frontend's map: `../drop-frontend/docs/tasks/F77/v3-map.md` (rows 3, 5, 7 and 19).
- `contracts/openapi.yaml`: `Winner`, `GET /winners`, `Product`, `DropSummary` (and its `product`), `DropDetail`,
  `ProductCategory`, `GET /drops`, `GET /config`, `POST /admin/products`; the `Cache-Control` rule (B31).
- `app/modules/public_log/repo.py` (`_WINNERS_HEAD`) and `service.py` (`winners`, `gross_spend`).
- `app/modules/drops/repo.py` (`_LIST`, `_COLS`, `_FROM`) and `schemas.py` (`_summary_fields`).
- `app/modules/registrations/repo.py` (the batched ACTIVE count) and its interface.
- `app/core/fees.py` `max_spend`.
- `app/modules/client_config/service.py` (`defaultDrop`).
- B29's spec and report (admin product create: text rules, audit, image hosts).
- Migration `0015_drop_codes_catalogue.py` (`products.category` and its CHECK).

## Why
The V3 Home is built in the app from today's reads: the drop lists, `/winners`, `/me`, `/me/drops` and the socket
(plan Q0: no `GET /home`). Four things it shows aren't served yet:
- **The hero's winner receipt:** "ETB 10 entry + 5 bids", "980 players".
- **Business kits:** a prize that is a whole kit to start a small business, for example a game zone kit with 2 TVs,
  2 PS5s and 4 controllers. Kits have their own row on the Home and same rules as any drop.
- **Launch mode:** while DROP is new, a small player count hurts trust, so the app hides counts below a threshold.
- **A card's own "max spend":** admin sets each drop's entry fee and fee ladder, so "max ETB 168" isn't true for every
  drop. Each card needs its own figure without the detail read.

## Scope
1. **`Winner` gains `registeredCount` and `entryFeeSantim`** (both integers, required).
   - `registeredCount`: the drop's ACTIVE registrations, as `DropSummary.registeredCount` counts them. Read it for the
     page's drops in one batched query: the registrations module's ANY(:ids) count, through its `interface.py`.
   - `entryFeeSantim`: the entry fee the winner paid (their registration's `entry_fee_santim`, already selected).
     This makes entry + the bid fees equal `winnerSpentSantim`, and it equals the drop's entry fee. The description
     says so.
   - Both are public: an anonymous `GET /drops/{id}` already shows the count and the fee. Nothing personal is added,
     so B31's sharing rule is unchanged.
2. **Kits.**
   - **The product** gains `kind` (`PRODUCT` or `KIT`; existing products are `PRODUCT`) and `items`: an array of
     `{qty, name}`, empty for a product and at least 2 for a kit. The plan sets the bounds: qty 1–99, at most 12
     items, and a name follows the product name's text rules.
   - **Names stay in one language**, like product names (V2; the owner's language call may change both later).
   - **New `ProductCategory` values** for the kits the design shows: the plan proposes the list, for example GAMING,
     BARBER, CAFE, TAILORING. AIRTIME stays reserved for the parked starter drop. drop-frontend falls back to OTHER's
     picture for a value it doesn't know.
   - **`referencePriceSantim`** for a kit is the whole kit's value (the "prize worth"), and the description says so.
   - **Where it shows:**
     - `Product`, the drop detail's product;
     - `DropSummary.product`: the Home's big kit card lists the items;
     - `Winner`: `kind` only, so a kit's winner card can say so.
     The plan checks every place `Product` or `DropSummary.product` is built, admin answers included.
   - **`GET /drops` gains an optional `kind` filter** (`product` | `kit`).
     - With no filter it returns every drop, as today, so All drops keeps its kits.
     - The cursor stays tied to its `status`, and to its `kind` when one is given: a cursor from another filter is 422.
     - B31's shared-answer key includes `kind`.
     - The plan says which index serves a filtered page.
   - **`POST /admin/products` takes `kind`, `items` and the new categories.**
     - A `KIT` without at least 2 items, or a `PRODUCT` with any, is 422.
     - The audit line `product.created` gains the kind and the item count, still with no text.
     - Products stay add-only, as today.
   - **Admin drop create is unchanged.** A kit drop has the same rules, money and clock as any drop. One winner gets
     the whole kit (V3-5's suggested default): the claim and delivery are as today.
3. **Launch mode in `GET /config`:** a `display` object with `launchMode` (bool) and `minPlayersToShow` (int).
   - The client hides counts below the threshold. The server sends every count as today: counts aren't private.
   - **Where the values live:** server settings (`LAUNCH_MODE`, default false; `MIN_PLAYERS_TO_SHOW`, default 50 per
     V3-1, at least 0), set per environment, with no database row. An admin switch comes with the admin UI, which
     waits on the owner (29 Nov 2026). The plan may choose otherwise, with its reason.
4. **`DropSummary.maxSpendSantim`** (integer, required): `core.fees.max_spend(entry, ladder)` for that drop. The drop
   detail gets it too if it doesn't already show it. It's the figure the limits enforce: the plan names the code that
   enforces the cap, and a test checks both agree on a drop with custom terms.
5. **Contract:**
   - one additive version, the next free patch at plan time (B32 and B21j also want one; the plan updates the README
     line);
   - a `CHANGELOG` entry that says what the mini-app sees: new fields and a filter, nothing changes for a client that
     ignores them, and new category values (show OTHER's picture for one you don't know);
   - drop-frontend's contract requests, if they send any, go to `accepted` at the plan gate and `in-contract` on
     merge. The task session tells drop-frontend's PM.
6. **Migration:** the next free revision at plan time (0025 is held for B12e). It adds:
   - `products.kind` (text, NOT NULL, default `PRODUCT`, a CHECK);
   - `products.items` (jsonb, NOT NULL, default `[]`), or a `product_items` table, whichever the plan picks with its
     reason;
   - the widened `products_category_valid` CHECK.

   Existing rows stay valid. `products` is not a table the bid transaction uses: the plan confirms it, which keeps
   B13d's perf rule out.

## Not in scope
- A `GET /home` aggregate (plan Q0).
- A guest socket ticket (plan Q1, waiting on the owner).
- Polls and Telegram sign-in: their own specs.
- The hero's admin order.
- An admin launch-mode switch.
- Amharic product names.
- A kit item's value.
- The "Coming next: …" line: it's app copy.
- Phone masks: unchanged; `/winners` keeps its opt-in rule.

## Acceptance criteria
1. `GET /winners` rows carry `registeredCount` and `entryFeeSantim`. `entryFeeSantim` + the winner's bid fees =
   `winnerSpentSantim` (a test). A page without an Authorization header is still shared under B31's rules (a test).
2. A kit made through `POST /admin/products` with 2 or more items shows `kind` and `items` on:
   - `GET /drops/{id}`, `GET /drops/by-code/{code}`;
   - `GET /drops?status=upcoming&kind=kit`;
   - its winner row.

   `kind=product` leaves it out; no `kind` includes it; a `PRODUCT` with items and a `KIT` with 1 item are 422; old
   products read as `PRODUCT` with `[]`. A cursor reused across `kind` values is 422.
3. `GET /config` carries `display.launchMode` and `display.minPlayersToShow` from the settings, defaults false and 50.
4. `DropSummary.maxSpendSantim` equals `core.fees.max_spend` for the drop. On a drop with a custom entry fee and ladder
   it equals the cap the limits enforce (a test).
5. Contract drift, the WS schema check (no WS change) and `make golden` pass (no golden change).

## Gates
- `make check`, the task's own tests, and the slow files it touches, by file: admin products, the drop lists, winners,
  config, the migration's tests.
- No perf path: not `app/entrypoints/api.py`, the bid path, the engine or the gateway. The plan confirms the migration
  isn't on a table the bid transaction uses.
- `make gate` owed under the owner's standing word (BACKLOG §3).
- **Reviews:**
  - contract-keeper (required);
  - security-privacy (admin item text rules; nothing personal on a shared answer);
  - ledger-money (`maxSpendSantim` and `entryFeeSantim` are money figures shown to players, and must equal what the
    server charges and caps).

**Size:** M (~2–3 h + gates). One contract version, one migration, four small read changes and one admin input
change. **Owner decisions:** none expected. The shapes are drop-frontend's confirmed ones. Category names, item
bounds, jsonb or table, and settings or a row take the recommended answers under the standing approval of 27 Nov 2026:
no money moves, the contract change is additive, no protection is removed.
