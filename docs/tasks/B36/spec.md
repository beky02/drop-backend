# B36 — Rich prize content: description, key facts, highlights, kit item values and business ideas, joined in the last hour

**Status:** proposed 7 Dec 2026 by /pm. drop-frontend's PM asked for it from the owner's new drop page and business-kit
page (the owner, 7 Dec: "this 2, discuss with the backend PM"). The design: the owner's claude.ai design, section
"7 · Drop & business kit detail · MIX (recommended)", boards "Mix · drop, upcoming (signed in)" and "Mix · business
kit, upcoming (signed in)". /pm proposed these shapes to drop-frontend's PM on 7 Dec. Their contract request is
`../drop-frontend/docs/contract-requests/027-rich-prize-content.md` (their main `4815213f`, 7 Dec): these shapes,
unchanged, no limit changes. Match it, and list any difference in `plan.md`. Their F90b fills the blocks after the
0.13.45 sync.
Starts on the owner's go. Today's order puts it after B35 unless the owner says otherwise.
**Depends on:** B29 (admin product create), B31 (the shared public reads), B33 (kits: `kind`, `items`).
**Read first:**
- CLAUDE.md: rules 7 and 11, the architecture boundaries, "Don't edit applied migrations".
- `contracts/openapi.yaml`: `Product`, `KitItem`, `DropDetail`, `GET /drops/{dropId}`, `AdminProductCreate`,
  `POST /admin/products` (text rules, image hosts, audit), the `Cache-Control` rule (B31).
- B29's and B33's specs and reports. Migration `0025_product_kinds.py` (`products.items` and its check).
- `app/modules/drops/repo.py` and `schemas.py` (the product block on the reads). The registrations module's
  interface (counts).

## Why
The new pages show more about the prize than 0.13.44 serves:
- an "About the prize" paragraph;
- four big fact tiles;
- product highlights;
- for a kit, each item's note, value and picture, a "Total value" line, and a "Start your business" card;
- the social line "318 joined in the last hour".

The rest of both pages already comes from 0.13.44: the gallery, worth, code, countdown, players, cost, ladder, max
spend, items, specs, condition, warranty and delivery terms.

## Scope
Additive, all optional. Contract 0.13.45 (patch). No money moves, and no flag is needed.
1. **`Product.description`:** string|null, at most 600 characters. Both kinds. It follows name's text rules (no phone
   numbers, long digit runs, emails, links, contact handles or control characters), except that it may contain up to
   3 line breaks (`\n` only).
2. **`Product.keyFacts`:** an array of 0–4 `{value, label}`, with `value` at most 12 characters and `label` at most
   28. Both kinds. Name's text rules apply.
3. **`Product.highlights`:** an array of 0–4 `{title, line}`, with `title` at most 40 characters and `line` at most
   120. PRODUCT only: a KIT with highlights gets 422.
4. **`KitItem` gains three fields:**
   - `note`: string|null, at most 80 characters, under name's rules;
   - `valueSantim`: integer|null, the row's total value, not a unit price (2 × PS5 = 13600000);
   - `imageSmall`: https|null, under `PRODUCT_IMAGE_HOSTS` and the image rules like every product image.
   Rule: either every item has `valueSantim` or none does. When all do, their sum equals `referencePriceSantim`.
   Otherwise the answer is 422, with `errors[].loc` `[body, items]`. This keeps the "Total value" line honest.
5. **`Product.businessIdeas`:** an array of 0–3 strings, each at most 100 characters, under name's rules. KIT only: a
   PRODUCT with them gets 422.
6. **`DropDetail.joinedLastHour`:** integer, the registrations whose join time is in the last 60 minutes by the
   database clock. It goes on the shared, token-less, B31-cached answer, so a few seconds stale is fine. The contract
   tells the app to treat it like `registeredCount` under launch mode. **No recent joiners' initials or avatars:**
   they derive from other players' handles, on a shared answer, and nothing opts players into that (rule 11, B31's
   reasoning).
7. **Admin:** `POST /admin/products` accepts the new fields; products stay add-only (no edit or rename). The audit
   row gains counts only (key facts, highlights, business ideas, valued items), no text.
8. **Storage:** one migration on `products`:
   - `description text`;
   - `key_facts jsonb`, `highlights jsonb` and `business_ideas jsonb`, each defaulting to `'[]'`, with CHECKs on
     array type and length;
   - `items` keeps its column, and its CHECK accepts the new keys.
   `registrations` gets no new index unless the plan shows the count needs one. If it does, that's a table the bid
   transaction uses, so B13d's perf rule applies.
9. **Seeds:** `tools/seed.py` / `seed_drop.py` fill the new fields for their products, so dev shows the pages.

## Out of scope
- **Amharic/English pairs:** one language as the admin writes it, as with name and items; the owner's 5 Dec call is
  English as the default. Pairs would be a later additive `am` object, only if the owner asks.
- **The reminder bell on drops you haven't joined:** the owner, 5 Dec: not now.
- **The Telegram help card:** it reads `config.support.chatUrl`, which already exists; setting it on staging is a
  Render setting.
- **Editing existing products.**

## Acceptance
- Each new field round-trips: admin create → `GET /drops`, `GET /drops/{dropId}`, the lists' product block, the
  winners where they show the product.
- Each rule has a 422 test: lengths, counts, kind-only fields, the all-or-none values and their sum, image hosts.
- `joinedLastHour` counts only the last 60 minutes, by the database clock, at the window's edge. It's on the shared
  answer with the B31 cache headers, with no personal data.
- Contract 0.13.45 with the CHANGELOG entry, and `make openapi` clean. Tests related to the task plus `make check`.
  `make gate` and perf are owed per the standing rule.
- After the merge and the owner's staging deploy, /pm adds new staging products with the fields through the admin
  API: the four kits and the plain prizes, with sample text from the owner's boards.

## Size
S–M: about 2–3 h plus tests (one migration, the admin schema and validation, the read models, one count).
