# B36 — Rich prize content: description, key facts, highlights, kit item values and business ideas, joined in the last hour

**Status:** proposed 7 Dec 2026 by /pm. drop-frontend's PM asked for it from the owner's new drop page and business-kit
page (the owner, 7 Dec: "this 2, discuss with the backend PM"). The design: the owner's claude.ai design, section
"7 · Drop & business kit detail · MIX (recommended)", boards "Mix · drop, upcoming (signed in)" and "Mix · business
kit, upcoming (signed in)". /pm proposed these shapes to drop-frontend's PM on 7 Dec. Their contract request is
`../drop-frontend/docs/contract-requests/027-rich-prize-content.md` (their main `4815213f`, 7 Dec): these shapes,
unchanged, no limit changes. Match it, and list any difference in `plan.md`. Their F90b fills the blocks after the
0.13.45 sync.
The owner's answers (7 Dec, in drop-frontend's session, relayed by their PM): one language ("One language
(Recommended)"); B36 before B35 ("B36 prize content first"); the help card's link comes from the owner later
(`SUPPORT_CHAT_URL`). Starts on the owner's go in this session.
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
10. **The specification table keeps the admin's order.** `specs` is a `jsonb` object, and Postgres doesn't keep a
    jsonb object's key order. It sorts keys by length, then by bytes. So the design's table (Brand, Screen, Smart
    system, Ports, In the box) would come back reordered. Fix it without changing the shape: store the admin's key
    order beside it (for example `spec_order text[]`, the CHECK: the same keys as `specs`), and emit `specs` in that
    order on every read (JSON objects keep insertion order in the app's parser). The contract gains one sentence:
    "keys come in the order the admin gave them". Existing products keep today's order.

11. **`Product.imagesSmall`** (drop-frontend's reading, 7 Dec): an optional array of 160 px WebP URLs beside
    `images`, either empty or exactly as long as `images` (→ 422 otherwise), each under the image rules and
    `PRODUCT_IMAGE_HOSTS`. Its first entry equals `imageSmall` when both are given. It's for the gallery's 56 px
    thumbnails of photos 2–4, so 3G phones don't load full-size photos for them. Empty means the app shows only the
    first photo's thumbnail small.

## Admin create: every field (from the owner's design, 7 Dec 2026)
/pm read the design's detail component (`V3DropDetailMix`, the boards "Mix · drop, upcoming (signed in)" and "Mix ·
business kit, upcoming (signed in)") and mapped each element to what the admin enters. Rich content lives on the
**product**, written once. Every drop of that prize reuses it, and products are add-only.

**`POST /admin/products`** (✓ = today, **027** = this task):

| Field | Product | Kit | Where it shows | |
|---|---|---|---|---|
| `name` | required | required | title | ✓ |
| `kind` | PRODUCT | KIT | kit badge, which blocks show | ✓ |
| `category` | required | required (GAMING, BARBER, CAFE, JUICE, TAILORING…) | fallback pictures | ✓ |
| `images` (1–10), `imageMedium`, `imageSmall` | gallery (the design shows 4) | same | photo gallery, "1/4", thumbnails | ✓ |
| `imagesSmall` (0 or as many as `images`) | | | the gallery's small thumbnails | **027** (scope 11) |
| `referencePriceSantim` | prize worth | the whole kit's worth (= the item values' sum when given) | "Prize worth ETB 85,000" | ✓ |
| `costSantim` | required, admin only | same | never shown | ✓ |
| `condition` | NEW/USED/REFURBISHED | same | "Condition": the app writes the words ("New, sealed box") from the enum | ✓ |
| `warranty` (≤ 500) | | | "Warranty: 1 year from the shop" | ✓ |
| `deliveryTerms` (≤ 2000) | | | "Delivery: free in Addis…" | ✓ |
| `specs` (≤ 30) | the table | optional (the design: kits don't need it) | "Specifications" | ✓, order fixed by scope 10 |
| `description` (≤ 600) | | | "About the prize" | **027** |
| `keyFacts` (0–4) | e.g. 55" Screen, 4K HDR picture | e.g. 8 items in one prize, ETB 230k total value, 3 sockets needed, 3 × 4 m space | the four big tiles | **027** |
| `highlights` (0–4) | e.g. 4K picture, Smart TV | not allowed | "Highlights" | **027** |
| `items` (2–12) `qty`, `name` | not allowed | required | "In the kit", "8 items" (the qty sum) | ✓ |
| item `note` (≤ 80), `valueSantim`, `imageSmall` | | optional | each row's second line, value, picture; "Total value" | **027** |
| `businessIdeas` (0–3) | not allowed | e.g. "Charge per hour or per match." | "Start your business" | **027** |
| `referenceSource`, `retailerReference`, `stock` | admin evidence | same | not on the page | ✓ |

**`POST /admin/drops`:** nothing new. It takes `productId`, `startAt`, `registrationOpensAt`, `entryFeeSantim`,
`ladderSantim` and `phases`. Everything else on the page is the server's or the app's work: the code, status,
countdown and Ethiopian date, players, `joinedLastHour`, the cost card, max spend, the balance line, the phase chip,
"Coming up next", share and help.

**Open with the owner (not in this task unless they say):**
- **Language.** The design writes every prize text in both Amharic and English: name, description, tiles,
  highlights, specs, item names and notes, ideas, warranty, delivery. This task keeps one language (the owner's 5 Dec
  call). Pairs would turn each text field into `{en, am}` and move the task to M. drop-frontend's PM has put it to
  the owner.
- **Kit item pictures.** The design draws a small icon per item type (TV, console, controller), not a photo. 027's
  `imageSmall` takes a photo URL, and the app falls back to the kit's category picture. An `icon` list the app draws
  would be a fixed enum to keep in step on both sides; not proposed.
- **Fixing a typo** means a new product today (add-only). An admin edit of the content fields only (not name, price,
  kind or items) can come with the admin design, which is paused.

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
S–M: about 2–3 h plus tests (one migration, the admin schema and validation, the read models, one count, the spec
order).
