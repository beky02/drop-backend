# Contract changelog

## 0.13.47 — 2026-12-09
Patch bump (after B37's 0.13.46). B38 (9 Dec 2026; drop-frontend's request 029 for the Winner detail page, F103, the
shape /pm proposed; the owner's go of 9 Dec): **each bid's clock in the bid log.** Additive. No money moves, no
migration, no flag, no WS event, no `ErrorCode`, no golden. `log.csv`, the hash inputs and
`tools/verify_hash_chain.py` don't change: the new members aren't hashed.
- **`PublicBid`** (`GET /drops/{dropId}/bids`, the players' log while LIVE or PAUSED and the public one) gains two
  **required** members, always sent:
  - `resetS` (integer ≥ 1 | null): the clock right after the bid, in whole seconds rounded up. It is the phase's
    reset whenever the reset set the deadline. When the deadline in force was already later (a bid soon after a step
    down to a shorter reset, or soon after a resume), the bid didn't move it, and `resetS` is the clock as it stood.
  - `clockLeftMs` (integer ≥ 0 | null): the time left on the deadline in force when the bid was accepted. Pauses are
    accounted for: a pause uses none of it; after a resume it is the deadline the resume set. The clock after the bid is
    max(`clockLeftMs`, `resetS` × 1000) to the second.
  - Null never means a guess. `clockLeftMs` is null for every bid of a drop paused and resumed before 29 Nov 2026,
    for the first bid of a drop the engine didn't start (test and dev data: `make seed`'s LIVE and AWARDED drops and
    `make seed-drop`'s LIVE one), unless a resume came before that bid, and for a broken record. `resetS` is null only for a record the bid path can't write. No drop on staging has a null today.
- **Differences from request 029:**
  - `clockLeftMs` is integer|null (029: integer);
  - `resetS` is integer|null, and its meaning is pinned down: it is the clock after the bid, which is the phase's
    reset except when the bid didn't move the deadline. 029's "as the engine decided it": the bid's own transaction
    decides it;
  - both are required (029 didn't say).
- **For drop-frontend at sync:** regenerate the types. The mocks' bid rows need both members. Show "—" for a null.
  A 0.13.46 validator refuses 0.13.47 bid-log answers (`additionalProperties: false`). Staging answers 0.13.46
  until it is redeployed: until then, treat both members as possibly absent (F103 shows the log without its Clock
  column).

## 0.13.46 — 2026-12-08
Patch bump (after B36's 0.13.45). B37 (8 Dec 2026; drop-frontend's request 028 for the desktop Winners page, F100,
the shape /pm proposed; the owner's answers of 8 Dec: forfeited wins "Awarded + delivered only", the stats row "From
10 winners"): **winners stats and a category filter.** Additive. No money moves, no migration, no flag, no WS event,
no `ErrorCode`, no golden.
- **`GET /winners`** takes `category` (a `ProductCategory`) or `kind` (`kit`), one at a time, each combining with
  `q`. `category=X` is the PRODUCTs of category X only: **a business kit is under `kind=kit` only**, whatever its
  category (a game-zone kit, GAMING, is a Kits win), so no winner is under two chips (request 028 said "whose product
  has this category"). Both together → 422 `VALIDATION`, `errors[].loc: [query, kind]`. A cursor belongs to its
  filter, as `GET /drops`' `kind`: one used with another filter, or with none, is 422 `loc: [query, cursor]`.
  Cursors from 0.13.45 keep paging the unfiltered list. `category` and `kind` are part of the shared answer's key
  (the `Cache-Control` rule's line says so). `kind=product` is 422 here (it is a `GET /drops` value, not a chip).
- The 200 gains two **required** members (request 028 had them optional; always sent, so nothing to test for absence):
  - `stats` (`{prizesWon, totalPrizeValueSantim, averageSpentSantim}` | null): over every winner the list shows,
    ignoring `q` and the chip, AWARDED and FULFILLED only (a FORFEITED win stays in `items` and `filters`). The total
    leaves out a null `referencePriceSantim`; the average is the mean `winnerSpentSantim` (entry included) rounded
    **half up** to the santim (028: "to the nearest santim"). Null below 10 such winners (hide the row) and on every
    page after the first.
  - `filters` (`[{category, count} | {kind: "kit", count}]` | null): the chips' counts over the rows the list shows
    (AWARDED, FULFILLED, FORFEITED), ignoring `q` and the active chip. Most first, ties in `ProductCategory`'s order
    then `kit`, zeros left out: `[]` with no winner (028 didn't say). Null on later pages. Each entry has exactly one
    of `category` or `kind` (a `oneOf` in the schema: the generated type is a union).
  - Both are counts and sums only, on the shared answer; the server keeps its own copy of them for 10 s, so they may
    be up to 10 s behind the items (a shared page's up to 20 s old in all): keep showing the chip the URL names even
    when `filters` doesn't list it yet.
  - Rarely, when the server can't count them within the read's time limit, a **first** page answers 200 with its
    items and both null (show All only, hide the stats row); the server then doesn't recount for 10 s.
- **For drop-frontend at sync:** regenerate the types; the URL's chip goes into both the first and the later
  requests. As with 0.13.45: (a) the 200 object is `additionalProperties: false`, so a validator built from 0.13.45
  refuses every 0.13.46 answer, and a 0.13.46 one refuses a mock without `stats` and `filters` (both required: null on
  a later page, `stats` null below 10); (b) staging answers 0.13.45 until it is redeployed, so F100 should treat both
  as possibly absent until staging answers 0.13.46 (then the stats row stays hidden and only All shows).

## 0.13.45 — 2026-12-07
Patch bump (after B34b's 0.13.44). B36 (7 Dec 2026; drop-frontend's request 027, the shapes agreed with their PM, the
owner's answers of 7 Dec: one language, B36 before B35): **rich prize content for the new drop and business-kit pages.**
Additive and optional on input; every new response member is always sent (null or `[]`). No money moves, no flag, no WS
event, no `ErrorCode`, no golden. Migration 0028 (no client change; between drops). F90b fills the hidden blocks after
this sync.
- **`Product`** (the drop page: `GET /drops/{dropId}`, `GET /drops/by-code/{code}`, admin create's answer) gains,
  each required (always sent):
  - `description` (string | null, ≤ 600): "About the prize", both kinds. Plain text, one language; up to 3 line breaks
    (`\n` only), the only exception to the one-line rule. Show it as text, never as HTML or Markdown.
  - `keyFacts` (0–4 `KeyFact {value ≤ 12, label ≤ 28}`): the four big tiles, both kinds, in the admin's order.
  - `highlights` (0–4 `Highlight {title ≤ 40, line ≤ 120}`): PRODUCT only (a KIT's is `[]`).
  - `businessIdeas` (0–3 strings ≤ 100): KIT only, "Start your business" (a PRODUCT's is `[]`).
  - `imagesSmall` (https URLs): every photo 160 px, empty or exactly as long as `images`, in its order, and then its
    first entry is `imageSmall` (sent too). For the gallery's thumbnails; empty → use `images` (or show only the first
    photo small).
  - `specs`: **keys now come in the order the admin gave them** (Postgres reordered them before). A product made before
    0.13.45 keeps the order it had. Render in the order received. Frontend note: a JavaScript object puts integer-like
    keys ("2", "2024") first whatever their order in the JSON; spec keys are words today.
- **`KitItem`** gains `note` (string | null, ≤ 80: the row's second line), `valueSantim` (integer | null, 0 – 10 M ETB:
  the row's **total**, not a unit price: 2 × PS5 = 13600000) and `imageSmall` (https | null: the row's picture; null →
  the kit's category picture). One schema, so the list cards' `product.items`, the drop page and `AdminProduct` all
  carry them. Either every item of a kit has `valueSantim` or none does; when all do, they add up to the product's
  `referencePriceSantim`, so the page's "Total value" is that sum.
- **`DropDetail.joinedLastHour`** (required integer ≥ 0): the drop's ACTIVE registrations whose join time is in the
  last 60 minutes by the server's clock ("318 joined in the last hour"). On the shared, token-less, B31-cached answer
  (a few seconds stale), read with `registeredCount` in one go (never more than it). While `display.launchMode` is on,
  hide it when `registeredCount` is below `minPlayersToShow` (`display.launchMode`'s text now lists it).
  **No joiners' initials or avatars** are sent (they would come from other players' handles on a shared answer, which
  nothing opts players into: rule 11, B31's reasoning); the board's avatars are dropped. 0 on the admin answers (a
  DRAFT).
- **`POST /admin/products`** (`AdminProductCreate`) takes `description`, `keyFacts`, `highlights`, `businessIdeas`,
  `imagesSmall`, and on each kit item `note`, `valueSantim`, `imageSmall`. Every text follows the existing text rules
  (no phone numbers, long digit runs, emails, links, contact handles or control characters; one line, but the
  description's breaks) and, like a name, needs a letter or a digit (never only blank-looking characters); every image
  URL is a `ProductImageUrl` under `PRODUCT_IMAGE_HOSTS`. 422 `VALIDATION` with
  `errors[].loc` naming the field: over a length or a count; highlights on a KIT (`[body, highlights]`); business ideas
  on a PRODUCT (`[body, businessIdeas]`); some items valued and others not, or values not adding up to
  `referencePriceSantim` (a null one included) (`[body, items]`); `imagesSmall` of another length than `images`, or a
  non-empty one without `imageSmall` or whose first entry isn't it (`[body, imagesSmall]`); an image host the deployment
  doesn't list (`product.image_host`). Products stay add-only (no edit). `POST /admin/drops` takes nothing new.
  The audit row adds counts only (key facts, highlights, business ideas, valued items, small images), no text.
  `AdminProductCreate` declares `referencePriceSantim` before `items` in the server's model (the sum check reads it);
  the contract's property order is unchanged.
- **`AdminProduct`** gains the five `Product` members, required (every member is sent), and `specs` in the admin's
  order.
- **Idempotency:** a body without the new members hashes as before 0.13.45, so a retry across the deploy replays; a
  stored `POST /admin/products` answer from before reads with the new members empty, and a stored `POST /admin/drops`
  answer from before gains `joinedLastHour` 0 (a DRAFT). A replay of either serves `specs` in the admin's order, as the
  first answer did (the stored copy keeps no key order; the server reorders it). The same key with the same content in
  another spec order is the same request (the first answer replays).
- **For drop-frontend at sync:** (a) `KitItem` and `AdminProduct` are `additionalProperties: false`, and from this
  deploy every kit item (`GET /drops` cards, the drop page, admin) carries the three new members, null on existing
  kits: a validator built from 0.13.44 would refuse them (nothing validates live answers today; the mocks need them).
  (b) `DropDetail.joinedLastHour` and `Product`'s five new members are required: every mock `DropDetail` needs them.
  Staging runs 0.13.44 until this deploys, and TypeScript won't guard a missing member, so ship F90b once staging
  answers 0.13.45 (or treat the members as possibly absent until then).
- **Frontend (F90b):** fill "About the prize", the key facts, highlights, the kit rows' note, value and picture and
  "Total value", "Start your business" and "N joined in the last hour"; hide each while empty (never a placeholder).

## 0.13.44 — 2026-12-05
Patch bump (after B34a's 0.13.43). B34b (5 Dec 2026; the second half of B34, the owner's "lets have the vote"; the
shapes drop-frontend's PM confirmed at B34a's plan gate, unchanged): **the vote, and your own choice on `GET /me`.**
Additive: one user-facing write, one schema (`PollChoice`), one required `Me` field (as 0.13.29's `Me.stats`), two
`ErrorCode` values and **the contract's first 410**; text in the rate-limit rule, the `polls` tag, `GET /me`'s summary
and `GET /polls/current`'s description (it points at the vote). No WS event, golden, flag or money change. Migration
0027 (no client change): the read-only database role no longer reads `idempotency_keys`, so a vote's stored key can't
be timed against the live totals (B34b security review m1). F81 builds against this.
- **`POST /polls/{pollId}/votes`** `{optionId}` (tag `polls`, Idempotency-Key, a session and the current consent):
  one vote per player per poll, never changed. The order of the checks is `PATCH /me/preferences`' (the session:
  401, or 403 `FORBIDDEN` for a suspended or closed account; the body and the key: 422; the consent: 403
  `CONSENT_REQUIRED`; the rate limit: 429, the `/me/*` writes' bucket, one per user). Then a retry with the key of
  a 201 gets the stored 201 first; then, in this order:
  - an unknown poll, or one players never saw (not opened yet, set aside without being opened, or still open and
    before its `opensAt`) → 404 `NOT_FOUND`;
  - closed by staff, or past its `endsAt` by the server's clock → **410 `POLL_CLOSED`**, whatever a shared copy of
    `GET /polls/current` still shows (the vote decides); final for that poll (a poll never reopens); a repeated
    vote after the end is 410, not 409;
  - an option that isn't one of this poll's → 422 `VALIDATION`;
  - a second vote with another key → 409 `ALREADY_VOTED`, the first choice unchanged.
- **201** `{poll: Poll, choice: PollChoice}`: the poll as `GET /polls/current` shows it with the vote counted (your
  own answer, never shared; a shared copy read next may be up to 30 s older, a vote or more behind), and your
  choice. Write both into your cache: no re-read of the poll or of `GET /me`. A replay returns the stored 201 (its
  totals as they were then); the key with another option or on another poll is 422. 503 + `Retry-After`
  (`KeyBusy`) while a request with the key is in progress or the server is briefly busy: nothing changed, retry
  with the key.
- **`PollChoice`** `{pollId, optionId}`: your own vote, only ever sent to you.
- **`Me.openPollChoice`** (required, `PollChoice | null`, next to `onboarding`): your vote in the poll
  `GET /polls/current` shows now (opened, from its `opensAt` until before its `endsAt` by the server's clock), else
  null: not voted in it, or no poll current (none open, ended, closed). Show it only when its `pollId` is the shown
  `Poll.id`; a copy from an earlier poll in the same session counts as not voted. A shared copy of the poll read may
  show a poll up to 30 s after its end while this is already null; a vote then answers 410.
- **`ErrorCode`** gains `ALREADY_VOTED` (409) and `POLL_CLOSED` (410), at the end of the list.
- **Privacy:** no answer says who voted for what but the voter's own vote answer and `GET /me`; votes aren't logged
  or audited per voter. The public read and the admin results stay totals only.
- **Rate limits (info):** "`/me/*` writes" now reads "`/me/*` writes and the poll vote (… one bucket per user)".
- **Frontend (F81):** the Home's vote section. A guest's tap opens sign-in first (401); without the current consent,
  the rules screen (403 `CONSENT_REQUIRED`); on 201 write `poll` over the cached `GET /polls/current` and `choice`
  into `Me.openPollChoice`; on 409 show the choice from `Me.openPollChoice` (read `GET /me` if your copy is null or
  for another poll); on 410 hide that poll's section at once, even while a shared copy still shows it (up to 30 s);
  the next poll comes with the Home's lists. **Sync 0.13.44 is not types-only:**
  - one new user-facing write (tag `polls`): an area with an alias (e.g. `pollVote`) and its errors `{401:
    [UNAUTHENTICATED], 403: [CONSENT_REQUIRED, FORBIDDEN], 404: [NOT_FOUND], 409: [ALREADY_VOTED], 410:
    [POLL_CLOSED], 422: [VALIDATION], 429: [RATE_LIMITED], 503: [INTERNAL]}`; a handler (201 `{poll, choice}`, one
    vote per user, the stored 201 on a replay; the key with another option or on another poll is 422, so the mock's
    replay print needs the poll id, not only the body); the scenarios for those 9 codes, `pollVote:NETWORK` and
    `pollVote:LOST` (a write with an Idempotency-Key);
  - `contract.test.ts`: user-facing operations +1 (42 → 43 after 0.13.43's sync), coded scenarios +9 (231 → 240),
    LOST scenarios 16 → 17, and the writes-with-a-key list gains the vote; its "answers outside the contract" test
    needs a `pollId` in its `ids` (the mock's current poll) and a `bodyFor` row `{optionId}` for the vote, or those
    rows hit `/polls//votes`, which no handler matches;
  - **410 is a status the contract never used before**: the error-status types already take any non-2xx, but check
    anything that lists statuses by hand;
  - `ERROR_CODES` gains `ALREADY_VOTED` and `POLL_CLOSED` (the equality check against the enum);
  - every `Me` fixture and mock gains `openPollChoice` (null by default; the mock vote sets it);
  - generated types gain the path, `PollChoice` and `Me.openPollChoice`; marks unchanged.
  **Deploy:** the vote answers on staging only after the owner's redeploy with B34a's 0026, this task's 0027 and this
  server.

## 0.13.43 — 2026-12-05
Patch bump (after B28b's 0.13.42). B34a (5 Dec 2026; the V3 Home's "You pick the next prize", the owner's "lets have
the vote"; shapes sent to drop-frontend's PM at the plan gate): **the current poll, a shared public read, and the
admin routes that make, open and close polls.** Additive: one public operation, four admin operations, four schemas,
a `PollId` path parameter and a `polls` tag; text in two info rules. No `ErrorCode`, WS event or golden change;
migration 0026 (`polls`, `poll_options`, `poll_votes`). The vote and the voter's choice come in B34b (0.13.44): F81 builds against that.
- **`GET /polls/current`** (public, `security: []`, tag `polls`): always a 200 `{poll: Poll | null}`. A poll is
  current while staff have opened it and the server's clock is in [`opensAt`, `endsAt`): not shown before it opens,
  no longer shown from its end (no job). At most one poll is open at a time.
  - `Poll` `{id, title, endsAt, totalVotes, options}`; `PollOption` `{id, label, votes, percent}`, in the poll's
    order (2–6). `percent` is a whole number 0–100: the options add to exactly 100 when there are votes (the
    largest remainder; ties to the larger count, then the earlier option), all 0 with none. `title` and `label` are
    one language (English by default), like product names.
  - Totals only: no answer says who voted for what.
  - Per-process caps of reads in flight (the shareable read, with no token and no query, has its own) and a time
    limit on the read (503 + `Retry-After`, as `GET /winners`). No
    rate limit at the ingress (as `GET /drops`: the Home reads it on every open, and carrier NAT puts many people
    behind one address), so the operation declares no 429.
- **The `Cache-Control` rule:** `GET /polls/current` is a sixth shared read, N = 30 (drop-frontend asked 30–60 s):
  without an Authorization header `public, max-age=0, s-maxage=30`; with one (any, as on `GET /winners`) the same
  body, `no-store`. "All five send `Vary`" is now six. A shared copy may still show a poll for up to 30 s after its
  `endsAt` or an admin's close; the vote decides by the server's clock (B34b).
- **Admin (B34a; ADMIN, OPS; one admin; audited; the admin UI waits on the owner, so the API and the Postman
  collection only):** `POST /admin/polls` (`AdminPollCreate` `{title, opensAt, endsAt, options: [{label}]}`, 2–6
  options with distinct labels (ignoring case, spacing and look-alike forms: Unicode NFKC, case folding, runs of
  blanks as one), a product name's text rules; `endsAt` after the server's clock and at most 90 days
  after `opensAt`) → 201 `AdminPoll` (DRAFT); `POST /admin/polls/{pollId}/open` → 200 (409 `INVALID_STATE` unless
  a DRAFT before its end with no other poll open; an open poll past its end is closed first);
  `POST /admin/polls/{pollId}/close` → 200 (an open poll early, or a DRAFT set aside; a CLOSED one → 409);
  `GET /admin/polls` → the 20 newest with their totals. All three writes take an Idempotency-Key; open and close
  take no body. Audit rows (the three writes; the list isn't audited) carry counts and times, never text, a vote or
  a user. The roles sentence names them.
- **Frontend:** no screen to build yet: F81 waits on B34b (the vote, `Me.openPollChoice`). The read can be wired
  now: send it **without** the token, read it with the Home's lists (no socket event), and draw no section on
  `poll: null`. **Sync 0.13.43 is not types-only** (contract-keeper MAJOR 1): `GET /polls/current` is a new
  user-facing operation (tag `polls`), so the mocks' typecheck fails until an area lists it — an alias (e.g.
  `currentPoll`) with errors `{503: [INTERNAL]}`, a handler (200 `{poll: null}`, and 200 with a poll) and the
  scenarios `currentPoll:INTERNAL` and `currentPoll:NETWORK` (it is a read: no LOST one). In `contract.test.ts` the
  user-facing operations go 41 → 42 and the coded scenarios 230 → 231; the admin operations are outside its filter.
  Generated types also gain the four admin paths, `Poll`, `PollOption`, `AdminPollCreate`, `AdminPoll` and the
  `PollId` parameter; marks unchanged.

## 0.13.42 — 2026-12-05
Patch bump (after B33's 0.13.41). B28b (5 Dec 2026; from B28a's reviews: staging has no nginx in front, and nothing
in the API capped a request body but the webhook's 8 KiB, so a body of any size was read whole): **the API caps
request bodies itself, at the ingress's numbers, and the admin number is now 128 KiB.** Not breaking: no
operation, field, status, `ErrorCode`, WS event, migration or golden change; descriptions only. In production nginx
answers first; the API's cap is its second line. The one production change takes more, never less: the admin
ingress's limit rises from 64 KiB to 128 KiB.
- **Body size (info, a new bullet after the ingress paragraph, whose 0.13.40 sentence "This whole paragraph is
  production's" stands):** wherever it runs, the API answers a body over 16 KiB (16,384 bytes), or over 128 KiB
  (131,072) on the admin endpoints, with 413 `VALIDATION` before the token, the Idempotency-Key or the body is checked
  (nothing was changed). It refuses by `Content-Length` or, for a body without one, as soon as the bytes read pass
  the cap. A body of exactly the cap is accepted. This holds on any path the API's own 404 rules let through, so such
  a body to a path the API doesn't serve gets the 413, not the 404 (a CORS preflight is answered as a preflight).
  The API closes its connection after the answer (`Connection: close`; a proxy in front may keep the client's
  open), and after its guards' 404s and a preflight, which it gives without reading a body that was sent. A
  client still sending a large body may see the connection reset instead of the 413: a lost answer. In production
  the ingress answers first; on staging the API's is the only problem+json 413. The API's answer has the ingress's `type`, `title`, `status` and
  `code`, and unlike the ingress's it carries a `detail`, `X-Request-ID`, `X-Server-Time` and, for an allowlisted
  origin, the CORS headers. Conventions' "Request bodies are exact" points to it: the 413 comes before the 422 of a
  body that can't be read.
- **The admin limit, 64 KiB → 128 KiB** (the ingress paragraph and Body size; the owner's word, 5 Dec 2026). With
  every field at its maximum, an `AdminProductCreate` body can pass 64 KiB. Measured on valid bodies:
  - all-ASCII text with 12 image URLs of 2,048 characters: 39,459 bytes;
  - Amharic as raw UTF-8 (what browsers, Postman and httpx send): 68,179 bytes;
  - 4-byte characters as raw UTF-8: 82,539 bytes;
  - B33's kit items (0.13.41) add up to about 6 KB.

  128 KiB holds all of these, so the admin ingress and the API accept every such product body sent as raw UTF-8. A
  client that `\u`-escapes non-ASCII text can still pass 128 KiB with every field at its maximum (Amharic about 88 KB,
  4-byte characters about 197 KB): send JSON as UTF-8.
- **The webhook** keeps its own rule (its operation): over its size limit (8 KiB by default) a body is unverified,
  so 400, or 429 over its rate limit, never this 413. Its sentence on the ingress's 413 and 403 now says
  "in production", as 0.13.40 did for the others, and adds that the API's 16 KiB cap doesn't apply there. Its
  spelling rule adds that a body over 16 KiB gets the 413 first on a path that differs only in case after
  `/v1/webhooks/`, and with another method on its path.
- **Frontend:** nothing to build. No mini-app body comes near 16 KiB (the largest public body is a support case of
  2,000 characters). **Admin (V14):** send product bodies as UTF-8 JSON (`JSON.stringify` does); any product within
  `AdminProductCreate`'s limits then fits 128 KiB. A 413 `VALIDATION` is final: don't retry it. No request is answered.
  **Sync 0.13.42:** generated types unchanged (descriptions only); marks unchanged by this patch.

## 0.13.41 — 2026-12-05
Patch bump (after B25e's 0.13.40). B33 (5 Dec 2026, the V3 Home's small additions; shapes confirmed by
drop-frontend's PM in the V3 joint plan): **business kits, the winner receipt's player count and entry fee, launch
mode and each drop's own max spend.** Additive: new response members, a new optional query parameter, new
optional request members and new enum values. Nothing changes for a client that ignores them; no `ErrorCode`, WS
event or golden change; migration 0025 (`products.kind`, `products.items`). One tightening, on an operation the
mini-app never calls: `POST /admin/products`'s text rules (below).
- **Business kits.** A prize may be a whole kit to start a small business (a game zone: 2 TVs, 2 PS5s, 4
  controllers), won whole by one winner, with the same rules, money and clock as any drop. New `ProductKind`
  (`PRODUCT` | `KIT`) and `KitItem` (`qty` 1–99, `name` 1–120, one language like product names).
  - `Product` and `DropSummary.product` gain `kind` and `items` (required: `[]` for a PRODUCT, 2–12 for a KIT, in
    the admin's order). Every product made before 0.13.41 reads `PRODUCT` with `[]`. A kit's `referencePriceSantim`
    is the whole kit's value.
  - `Winner` gains `kind` only (a kit's winner card can say so; the items are on the drop).
  - `GET /drops` takes an optional `kind=product|kit`. Without it every drop is listed, kits included, as before
    (All drops keeps its kits). A cursor is tied to its `status` and, when given, its `kind`: reused across `kind`
    values (or between a page with one and a page without) it is 422 `VALIDATION`. Cursors from before 0.13.41
    keep paging with no `kind`. `kind` is part of the shared answer's key (the `Cache-Control` rule).
  - `ProductCategory` gains `GAMING`, `BARBER`, `CAFE`, `JUICE`, `TAILORING` (the kits' pictures; any product may
    use them). **Show OTHER's picture for a value you don't know** (more may come in a patch). `ProductCategory`'s
    description says "picture and filter group" now, not "kind". These values can reach every answer that carries a
    category (`Product`, `DropSummary.product`, `Winner`, `MyDropRow.product`, admin answers).
  - Admin: `AdminProductCreate` takes `kind` (default `PRODUCT`) and `items` (default `[]`): a KIT needs 2–12, a
    PRODUCT none (422, `errors[].loc` `[body, items]`); item names follow the product name's rules. `AdminProduct`
    gains `kind` and `items`. The `product.created` audit line gains the kind and the item count, still no text. A
    kit drop is made as any drop (`POST /admin/drops` with the kit's `productId`).
- **The winner receipt.** `Winner` gains `registeredCount` (the drop's ACTIVE registrations, as
  `DropSummary.registeredCount`: "980 players") and `entryFeeSantim` (the winner's paid entry, which is the drop's
  entry fee: with the bid fees it makes `winnerSpentSantim`, "ETB 10 entry + 5 bids"). Both are already public on
  the drop; `/winners` stays shared as before (B31: only a mask or a photo makes a page `no-store`).
- **Launch mode.** `GET /config` gains `display` {`launchMode` (false by default), `minPlayersToShow` (50 by
  default, ≥ 0)}: server settings per deployment (`LAUNCH_MODE`, `MIN_PLAYERS_TO_SHOW`), no admin switch yet. While
  `launchMode` is true the app hides a player count below the threshold; every answer still carries every count.
- **Each drop's max spend.** `DropSummary` gains `maxSpendSantim` (required, ≥ 0): the drop's entry fee + its
  ladder's fees, the cap the server enforces (no bid past the ladder's end), so a card shows its own figure without
  the detail read. `DropDetail` already carried it (now with `minimum: 0`). Lines about every drop keep reading
  `GET /config` `defaultDrop.maxSpendSantim`.
- **Admin text rules, tightened (admin clients only; security review MINOR 1, B29's NIT 7):** a product's texts
  (name, kit item names, specs, warranty, delivery terms, the references) now also refuse a bare-domain link
  (`shop.com`, `drop.et/x`), a `t.me` / `wa.me` / `telegram.me` handle, a `javascript:` text and more than 2
  combining marks in a row; a name (a product's, a kit item's) needs a letter or a digit. A body B29 took may now
  answer 422 (`errors[].loc` names the field); "2.5L", "v1.2", "Wi-Fi 6" and "55-inch TV" still pass. Item names
  are plain text (`KitItem.name`): never HTML, Markdown or a link. Not breaking for the mini-app (it never writes
  products).
- **Deploy order:** migrate first (0025, between drops: it refuses with 55006 while a drop is LIVE or PAUSED;
  `lock_timeout` 2 s, retry on 55P03), then the API, the gateways, the engine and the worker. A 0.13.41 process
  on 0024 fails every drop read, list, publish and `/winners` (42703); a 0.13.40 process runs on 0025 unchanged
  (its new products take PRODUCT and `[]`). To undo: roll the code back first, then downgrade (refused while a
  KIT or a product of a B33 category exists, or a drop runs). An admin retry across the deploy with the same
  Idempotency-Key replays: a product's stored answer from 0.13.40 is sent with `kind` PRODUCT and `items` `[]`.
  **Frontend: server first.** A 0.13.40 server ignores `kind` (it lists every drop) and leaves out
  `product.kind` / `items`, `maxSpendSantim`, `Winner.registeredCount` / `entryFeeSantim` / `kind` and
  `display`: show the kits row only for items whose `product.kind` is KIT (a missing `kind` reads as PRODUCT).
- **Server time (info, drop-frontend's ask through /pm):** the offset rule no longer excludes the shared reads. A
  shared read's answer, token-less included, carries an `X-Server-Time` stamped when the API sent it, also when the
  API replays it from its own copy (the header middleware stands outside that copy; `max-age=0`, so a browser never
  reuses one without asking), so a guest's "starts in" countdown may take its offset from the drop lists. Still
  never from `GET /config` (`max-age=60`: the browser reuses it with its old header). No cache stands in front of
  the API; one that did would change this rule first. Descriptions only: the server is unchanged.
- **Frontend:** the kits row and big cards (`kind=kit`), the kit badge on winner cards, launch mode, the receipt's
  entry + bids and player count, the card's own max. No contract request is answered (the shapes came from the V3
  joint plan, step 3). **Sync 0.13.41:** generated types gain `ProductKind`, `KitItem`, `Config.display` and the new
  members (fixtures typed as `DropSummary`, `Product`, `Winner` or `Config` need the new required members;
  `openapi-typescript` renders `AdminProductCreate.kind` / `items` as required, like `specs`, though the server
  defaults them); marks unchanged (B21h 1, B23f 1). B21j's planned bump moves to the next free patch.

## 0.13.40 — 2026-12-04
Patch bump (after B28a's 0.13.39). B25e (4 Dec 2026; the owner's ask in /pm's session: a test drop on staging should
be able to start about 5 minutes after it is made): **the start lead is the server's setting, 15 minutes by default
and never less in production.** Not breaking: no operation, field, status, `ErrorCode`, WS event, migration or golden
change; descriptions only. Production is unchanged (15 minutes; it refuses to start with less).
- **Admin create (`AdminDropCreate`'s schedule), publish (and its 409) and the postpone (its request, its approval
  and its `startAt`):** "at least 15 minutes away" now reads "at least the server's start lead away: 15 minutes by
  default and never less in production; a test environment may set it shorter, down to 1 minute". The approval
  re-checks with the server's lead (the same setting). `guardrail.start_too_soon` (422) and publish's 409
  `INVALID_STATE` are unchanged; their `detail` names the lead the server uses ("at least 1 minute" on such a test
  environment). The 15-minute reminder and DROP_STARTING still go once, as their window opens 15 minutes before
  the start, to who has joined by then: a drop published less than 15 minutes ahead reminds nobody who joins after
  its publish, and one published less than 10 minutes ahead (or a postpone's new start that close) reminds nobody.
- **The ingress paragraph (info, folded in from B28a's review):** labelled production's as a whole, and the two
  sentences that point at it (CORS: "the ingress's own answers", rate limits: "at the ingress") say so too. Staging
  has no such ingress: none of its answers (the encoded-path 400, the 16 KiB 413, the per-address 429, the
  allowlist 403) comes from one there; a 502 or 504 from the host in front of staging is a lost answer too. Nothing
  changes in production.
- **ws-events (the top description; drop-frontend's question, F71 L6 / F12i N3):** on one socket, nothing newer than
  a `sub`'s answer (its snapshot, or its lobby) comes before it: messages for that drop that arrive while the server
  reads it are held and sent after it, without the bids and `you` it already covers. A lifecycle message or
  `registered` count the answer already reflects may still follow it: apply it as always (applying it again is
  harmless). Per socket, not across a replaced one. The gateway already works this way; the contract now says it.
- **Frontend:** nothing to build. The mini-app never creates, publishes or postpones drops, and a drop's countdown
  reads `startAt` whatever the lead (on staging a drop may now go from published to live in minutes). No contract
  request is answered; F71 L6 / F12i N3 is answered by the ws-events bullet (nothing to build). **Sync 0.13.40:** generated types unchanged (descriptions only); marks unchanged (B21h 1, B23f 1).
  B21j's planned bump moves to 0.13.41.

## 0.13.39 — 2026-12-04
Patch bump (after B31a's 0.13.38). B28a (4 Dec 2026; the owner's decision in /pm's session: the admin API must be
reachable at a normal https URL on staging, not only through an SSH tunnel): **staging serves the admin endpoints
at a public address of their own.** Not breaking: no operation, field, status, `ErrorCode`, WS event, migration or
golden change; descriptions only. Production is unchanged (the admin ingress, its allowlist and the TOTP identity
proxy).
- **The admin endpoints rule:** "served only by the admin ingress … reached through the VPN or an IP allowlist"
  now holds for production; staging serves them at an admin address of their own too (still `/admin/*` only, any
  other path under `/v1` 404 `NOT_FOUND`), a public https address with no VPN, allowlist or ingress: the admin token
  is the only check there, and no 403 `FORBIDDEN` comes from an allowlist. The contract names no host (deployment
  facts stay in the backend's runbook). The ingress paragraph's admin-ingress answers (the 64 KiB body limit, the
  allowlist 403) now say "production".
- **The admin token (the info sentence and the `adminBearer` scheme's description):** in staging the admin tokens
  are signed by the operators with a staging-only key (no identity proxy, no 2FA; one key signs every admin id, so
  the two-admin approvals are a rehearsal there), as since B28; the token rules (ES256, `typ: at+jwt`, audience
  `drop-admin`, the roles, at most 1 h) are unchanged.
- **Frontend:** nothing to build. The mini-app never calls admin endpoints. For V14 (the admin UI): once the console
  has a host, calling the staging admin address from a browser needs a backend change first (the admin service
  takes no CORS origin today); staging tokens are minted by an operator (no sign-in), and the free admin service
  may take about a minute to wake after 15 idle minutes. No request is answered. **Sync 0.13.39:** generated types
  unchanged (info and a scheme description only); marks unchanged (B21h 1, B23f 1).

## 0.13.38 — 2026-12-04
Patch bump (after B16g's 0.13.37). B31a (4 Dec 2026; drop-frontend's request 025, after F64's real-backend smoke: a
Detail opened a few seconds after a postpone got the shared copy made before it and kept the old start for its
10-minute life): **an admin's or the engine's change to a drop ends the server's own shared copies of the drop
reads.** Not breaking: the same answers, only fresher. No operation, field, status, `ErrorCode`, WS event, migration
or golden change; descriptions only.
- **The `Cache-Control` rule's shared-reads paragraph (new sentences):** a publish, postpone, cancel, pause, resume,
  start or close of a drop ends the server's shared copies of `GET /drops/{dropId}`, `GET /drops/by-code/{code}` and
  every `GET /drops` page **within about a second** (not "at once", as request 025 asked: the server hears the change
  through its outbox relay, a poll every 50 ms and a Redis message), so no read after that is answered from a copy
  made before the change. **While the server can't hear these changes** (its event channel down or behind) a copy
  may still be up to N seconds old, as before. A cache outside the server may serve one for up to N seconds. Counts,
  a LIVE drop's `deadlineAt`, a `joinOpen` that turns with time (at `registrationOpensAt`, at `deadlineAt`), a
  prize's end (AWARDED → FULFILLED or FORFEITED) and a winner's handle aren't such changes: still up to N seconds
  old. `GET /drops/{dropId}/result` and `GET /winners` keep their N (30 and 10). The earlier list of what may be up
  to N seconds old no longer names "`startAt` after a postpone", and the server keeps an answer "for up to N
  seconds".
- **`GET /drops`, `GET /drops/by-code/{code}`, `GET /drops/{dropId}`:** "may be up to 5 s old" now adds "about a
  second after an admin's or the engine's change to the drop"; the detail's list names what stays up to 5 s old
  (counts, a LIVE drop's `deadlineAt`, a `joinOpen` that turns with time, a prize's end, the winner's handle) apart
  from `status`, `startAt` and `postponedFromStartAt`, which follow a change within about a second.
- **Frontend (mini-app):** nothing to build. Keep applying a socket event's own fields (the WS schema's rule). The
  server sends the end of the copies just before the drop's socket event (`postponed`, `cancelled`, `paused`,
  `resumed`, `started`, `closed`), so a re-read on the event is fresh in the common case (not strictly: a Redis
  failure between the two is retried a second later). **The bound is
  "usually about a second, up to 5 s"**: while the server can't hear changes, a Detail opened in that window can
  still get a copy up to 5 s old and keep it for the app's 10 minutes: your call whether a SCHEDULED drop's answer
  should live that long. **Staging:** the about-a-second rule holds only once both the API (the subscription) and the
  worker process (the admin surface and the engine, which write the new events) run this version; until then keep
  F64's smoke reading past the shared age (6 s). Not covered, yours to ask: a prize's end and a winner's handle on
  the drop reads. Request 025 → `in-contract` on the merge.

## 0.13.37 — 2026-12-03
Patch bump (after B26c's 0.13.36). B16g (3 Dec 2026; drop-frontend's ask after F63, "stay signed in"; the owner's
yes through drop-frontend's PM, then directly in /pm's session, "Start both"): **a lost refresh answer gets one
retry.** Not breaking: a refresh that answered 401 answers 200 only inside the new window. No operation, field,
`ErrorCode`, WS event, migration or golden change; descriptions only.
- **`POST /auth/refresh` (new description, 200 and 401 text):** the same refresh token sent again within
  `REFRESH_RETRY_WINDOW_S` of its rotation (**30 s**; a change of it is a contract patch; 0, the strict rule, is
  the operators' off switch), while the token that rotation issued is still unused, answers **200 with a fresh pair
  from the same session**. The server replaces the unused token (it can't hand it back: it keeps only hashes);
  sending the replaced token later is reuse and revokes the session. **Once per rotation:** a second retry, a retry
  after the window or after the issued token was used, is reuse (401, the session revoked), as before. The new
  token slides as on any refresh; the 90-day maximum from the login stays.
- **The conventions' Sessions rule:** still single-flight. A lost answer (a timeout, a dropped connection, a
  gateway error without a problem body, or this API's 500 `INTERNAL`) is no longer "log in again": **retry once,
  at once (once back online), with the same token, still holding the single-flight lock, and keep the retry's
  answer.** Give the refresh request a timeout well under the window (10–15 s: the window counts from the server's
  rotation). Abort the abandoned request and ignore its answer if it arrives late (its token was usually replaced;
  if it reached the server after the retry, the next refresh answers 401: log in again). A 429 or 503 with
  `Retry-After` on the retry is not a second lost answer: retry after the delay. A second lost answer in a row, or
  any 401, means log in again. The 429 / 503 "not used" rule is unchanged. The 500 convention's refresh note
  follows ("a lost answer", was "log in again").
- **`POST /auth/logout`:** an old copy sent inside the window (within it of its rotation, while the token that
  rotation issued is unused and no retry was taken) ends the session as a plain logout; otherwise, as before, it
  ends the family as reuse detection does. 204 either way.
- **Rate limits:** "a used token is never limited" (was "a reused token"): reuse detection, or the one retry,
  always answers.
- **Frontend (mini-app, F63 follow-up):** on a lost refresh answer, retry once instead of signing out (the rule
  above); nothing else changes. **Mocks or fixtures** that treat every second use of a refresh token as reuse need
  the one retry inside the window to test the follow-up. **Admin:** nothing (admin uses its own tokens, ADR-010).
- **Sync 0.13.37.** Generated types: doc comments only (`POST /auth/refresh`: its new description, the 200 and 401
  descriptions; `POST /auth/logout`'s description). No type change; no mark added or removed (B21h 1, B23f 1
  stay).

## 0.13.36 — 2026-12-03
Patch bump (after B31's 0.13.35). B26c, with B25c folded in (3 Dec 2026; the owner made drop-frontend's V14 admin
console the next phase, "Start B26c"): **admin create with phase kinds, no hard stop and no funding gate.** This
delivers 0.13.0's approved admin-create items ("Both are request changes in a patch"); **breaking for admin-create
clients**, shipped as a patch on the owner's word (3 Dec 2026: "ship B26c as patch 0.13.36"). No operation,
`ErrorCode`, WS event, migration or golden change; the WS schema changes descriptions only.
- **Admin (V14, F11) — `POST /admin/drops`:** every phase sends a `kind` (`AdminPhase.kind`, required: WARMUP,
  HEATING, HOT, FINAL, LAST in this order, each at most once, the last FINAL or LAST), so **1–5 phases** (was 1–8).
  **Never send `maxDurationS` or `minRegistrations`**: both are refused (422 VALIDATION, bodies are exact). The
  kinds are stored with the phases and served as given.
- **Admin — new phase limits:** `resetS` at most 3600 (an hour; `guardrail.reset_too_long`), `fromS` at most 10800
  (three hours; `guardrail.phase_too_late`). The 10 s minimum's `errors[].type` is now
  **`guardrail.reset_too_short`** (was `guardrail.reset_below_30s`). Kinds: `guardrail.kinds_not_in_order`,
  `guardrail.last_kind_not_final` at `phases[i].kind`; a missing or unknown kind is a schema error. No 422 names
  "the safety stop" any more (`guardrail.max_duration_out_of_range` and `guardrail.phase_after_safety_stop` are no
  longer produced). `AdminDropCreate`'s description lists every phase type in its check order.
- **Admin — publish:** checks the phase rules again, so a DRAFT made before 0.13.36 with 6–8 phases answers 422
  `guardrail.phases_length`, and one with a reset above 3600 s `guardrail.reset_too_long` (create it again); a
  DRAFT made before 0.13.36 without kinds (1–5 phases) publishes and is named by its number of phases, as
  `Phase.kind` says. A stored set of kinds is checked again (`guardrail.kind_unknown` for a partial one, only
  SQL can make it).
- **Admin — replays across the deploy:** a replay of an admin command first sent before 0.13.36 may still carry
  `minRegistrations` in its stored `AdminDropRow`; an old create body retried after the deploy answers 422 (the
  schema) instead of its stored 201, though the DRAFT exists: check `GET /admin/drops` before creating again.
- **Admin — `GET /admin/drops`:** `AdminDropRow.minRegistrations` is no longer sent (it wasn't required).
- **Admin create's 201 and every `DropDetail`:** `maxDurationS` is **always null** (deprecated, `[integer, null]`
  as before).
- **Mini-app:** nothing to do. `maxDurationS` was already nullable; `Phase.kind` (REST and WS) stays required and
  nullable: null only for a drop of 6–8 phases made before 0.13.36 (description only).
- **The marks:** every B26c and B25c mark goes (`AdminPhase.kind`'s `x-implemented`, the `x-pending`s on
  `AdminDropCreate`, its `maxDurationS` and `minRegistrations`, `DropDetail.maxDurationS` and
  `AdminDropRow.minRegistrations`). The fallbacks retired: phases without `kind`, the 1–8-phase range,
  `maxDurationS` / `minRegistrations` in the request.
- **In this repo:** `tools/staging_drops.py` sends the kinds and neither field (its `--min-registrations` flag
  goes); `docs/postman/drop-staging-admin.postman_collection.json` follows (re-import it after the deploy: a saved
  old request answers 422).
- **Sync 0.13.36.** Generated types: `AdminPhase.kind` goes from `kind?:` to `kind: "WARMUP" | "HEATING" | "HOT" |
  "FINAL" | "LAST"` (required); `AdminDropCreate.maxDurationS`, `AdminDropCreate.minRegistrations` and
  `AdminDropRow.minRegistrations` are removed; `DropDetail.maxDurationS` keeps its type (`number | null`). In the
  generated marks table the B25c (2) and B26c (4) rows go; B21h 1 and B23f 1 stay. Mocks or fixtures that build
  those admin types need the same change.

## 0.13.35 — 2026-12-03
Patch bump (after B25a's 0.13.34). B31 (3 Dec 2026; the owner's cost stance, "we should not overload our backend
server and increase cost", and the owner's standing approval for the plan): **the bell without a poll, and shared
public reads.** Answers drop-frontend's contract request **024**. Not breaking: descriptions and response headers
only. No operation, field, enum value, `ErrorCode`, WS event, migration or golden change.
- **The bell (024 A):** `GET /me/notifications` no longer asks for a 60-second poll. Read `unreadCount` when the app
  comes back into view after being away (drop-frontend uses 30 s) and after the user's own actions that can change
  it; **never on an interval**. (Supersedes the joint plan's V9 "refetch on focus and every 60 s".)
- **Shared reads (024 B):** the 200s of `GET /drops`, `GET /drops/{dropId}`, `GET /drops/by-code/{code}`,
  `GET /winners` (any `q`, `cursor`) and `GET /drops/{dropId}/result` to a request **without an Authorization
  header** send `Cache-Control: public, max-age=0, s-maxage=N` (N = 5 s for the drop lists, a drop and by-code,
  10 s for `/winners`, 30 s for a result; a change of N is a contract patch, never above 60), where the drop reads
  sent no `Cache-Control` and `/winners` and `/result` sent `no-store`. The server keeps such an answer for N
  seconds itself (one database read per process per key, the path and its query, per N seconds), so it may be up to
  N seconds old: counts, statuses, `joinOpen`, `startAt` after a postpone, a LIVE drop's `deadlineAt` (count down
  from the socket in the live room). An answer from a cache (the server's own included) may carry `Age`, for
  caches: the app needn't read it. With any Authorization header: `no-store` as before (also on `/winners`).
  Errors stay `no-store`.
- **`Vary` (departs from 024 B):** all five send `Vary: Authorization, Origin` (024 asked for `Vary: Origin`), with
  or without a token, so a shared cache never answers a token request from the shared body or the reverse. Nothing
  for the app to do.
- **`isRegistered` (024 C):** only with a token (a private answer); for the shared answer, send no token and take
  "joined" from `GET /me/drops` (or `GET /drops/{dropId}/me` on a drop's own screens).
- **Privacy (024 D; departs from its "within N seconds" for the mask):** an answer that shows a `winnerPhoneMask`
  (or, from B23f, a `deliveryPhotoUrl`) is **never shared** (`no-store`): an opt-out still hides them at once, as
  the contract promised; don't write "within N seconds" copy for it. Only an opt-in may take up to N seconds to show.
  Counts, statuses, `joinOpen`, handles and a result's AWARDED → FULFILLED/FORFEITED may show up to N seconds late
  in a shared answer.
- **Server time:** never take the clock offset from a shared read's anonymous answer either (as `/config`): a cache
  may hand it out with an old `X-Server-Time`.
- **Frontend (mini-app, F57):** the bell stops polling; the drop lists, Detail, by-code, `/winners` and a result go
  without the token (`/result` keeps it only when the screen needs `mine` or `refundedSantim`); "joined" from
  `GET /me/drops`. **Admin:** nothing.
- **Server (no client change):** a bounded in-process cache of those anonymous bodies (`PUBLIC_READ_CACHE_BYTES`,
  default 4 MiB, `0` turns it off), concurrent misses of one read wait for the first. No shared cache is in front of
  the API today (Render's edge caching isn't on the free plan; staging answers `cf-cache-status: DYNAMIC`).
- **WS `registered`** (description only): trust `GET /drops/{id}` **with a token** for the exact count; a shared
  answer may be up to 5 s older than the event.
- **Sync 0.13.35.** Generated types: doc comments only (`DropSummary.isRegistered`, `DropResult.winnerPhoneMask`,
  `Winner.winnerPhoneMask`, and the descriptions of `GET /me/notifications`, `GET /drops`, `GET /drops/{dropId}`,
  `GET /drops/by-code/{code}`, `GET /drops/{dropId}/result` and `GET /winners`; WS `registered`). No type change;
  no mark added or removed.

## 0.13.34 — 2026-12-03
Patch bump (after B29's 0.13.33). B25a, part 1 (3 Dec 2026; the owner's O6, approved 1 Dec 2026, and the owner's
standing approval for the plan): **no funding gate** (joint plan O6, ADR-020 §4; declared in 0.13.0). Not breaking:
server output narrows (POSTPONED is no longer produced; WS `postponed` always carries both its times) and the
schedule rules loosen (15 minutes instead of 30; no T−30 rule for registration). No operation, `ErrorCode`,
migration or golden change.
- **Money (the owner's O6):** the engine's T−30 gate and its entry-fee refunds are gone. A drop starts at its
  `startAt` whatever its registrations and keeps its entry fees; one that ends with no bid (NO_WINNER) refunds
  nothing. **Only a cancel refunds** (every entry fee and every bid fee paid from the balance, as before). An admin's
  postpone refunds nothing (0.13.32).
- **Frontend (mini-app):**
  - **WS `postponed`:** `startAt` and `postponedFromStartAt` are **required** (always sent): every `postponed` is an
    admin's postpone (the drop stays SCHEDULED; show the new countdown). The funding gate's `postponed` without
    them (the drop stopped, entries refunded) is no longer sent: drop that branch.
  - **POSTPONED** stays in `DropStatus` (so WS `snapshot.status`), `DropResult.status`, the `GET /drops` results
    list and `/me/drops`' finished tab for **old drops** the gate stopped (staging has some): keep rendering them;
    no new drop gets it. No copy may promise that a drop with too few players is postponed or refunded (PRD §9's
    "no one is charged" went with the gate).
- **Frontend (admin, V14):**
  - **publish** needs `startAt` at least **15 minutes** away (409 `INVALID_STATE`; 30 before); admin create's
    `startAt` too (422 `guardrail.start_too_soon`), and a postpone's new start (422 `guardrail.start_too_soon`,
    checked again at the approval). `registrationOpensAt` only has to be before `startAt`:
    `guardrail.registration_after_funding_gate` is no longer produced.
  - `minRegistrations` is stored and **decides nothing**; admin create still requires it until B25c (with V14).
- **Server (no client change):** the engine has no gate action and writes no `drop.funding_gate` or
  `drop.postponed` audit row; the worker still tells players of a `drop.postponed` event written before the deploy.
  **Deploy:** no migration. The engine goes first (on Render it runs in the worker, with the admin API), between
  drops: no drop starting within 30 minutes, as an old engine still gates a drop at T−30 until the new one leads;
  create, publish or postpone nothing until the new engine leads (`engine_leader_acquired`), or an old engine
  could gate a drop published 15–30 minutes ahead, or just postponed, and refund it. Then the gateways and the
  API, in any order. Staging's drops already POSTPONED stay POSTPONED. **Rolling the engine back past 0.13.34
  turns the gate back on** for the SCHEDULED drops made or postponed since: fix forward, or first mark them
  passed (`funding_checked_at`, the runbook's B25a note).
- **Sync 0.13.34.** Generated types: WS `postponed.startAt` and `postponed.postponedFromStartAt` become `string`
  (not optional). In the generated marks table the five B25a rows go; the other eight stay (B21h 1, B23f 1, B25c 2,
  B26c 4). Fixtures and mocks that build a WS `postponed` need both times.

**Retires** (once the server answers 0.13.34): the app's "no `startAt` = the funding gate's stop and refund"
branch.

**Marks removed** (B25a): `GET /drops`, publish's T−30 rule (`POST /admin/drops/{dropId}/{action}`),
`DropStatus`, `AdminDropCreate`'s T−30 registration rule, WS `postponed`. No B25a mark is left.

## 0.13.33 — 2026-12-02
Patch bump (after B25's 0.13.32). B29 (2 Dec 2026; the owner's standing approval for the plan): **admins add
catalogue products** over the admin API, so a drop can be made for a new product without SQL. Not breaking: two new
operations and three new schemas; nothing existing changes shape. No `ErrorCode`, migration or golden change.
- **Frontend (admin, V14; the owner from Postman on staging until then):**
  - **`POST /admin/products`** (`AdminProductCreate`) + Idempotency-Key, roles ADMIN and OPS, one admin → **201**
    `AdminProduct`; a retry with the same key returns the stored 201, the same key with another body is 422.
    Required: `name` (1–120), `condition`, `category`, `costSantim` (integer santim, 0..1,000,000,000), `images`
    (1–10, `ProductImageUrl`: https, plain ASCII, a host and a path, ≤ 2,048 characters; the first is the main
    image). Optional: `specs` (≤ 30 entries, keys 1–60, values 1–300), `referencePriceSantim`, `referenceSource`,
    `retailerReference`, `imageSmall`, `imageMedium`, `warranty`, `deliveryTerms`, `stock` (default 1). The texts
    users see take no phone numbers, long digit runs, emails, links or control characters, and no leading or
    trailing blanks (422 `VALIDATION`, `errors[].loc` names the field). `name`, `specs` and the two references fill
    one line (no line breaks, U+2028 or U+2029); `warranty` and `deliveryTerms` may have several. Where the
    deployment lists image hosts (`PRODUCT_IMAGE_HOSTS`; required in production, empty on staging for now) an image
    on another host, or with a port, is 422 (`errors[].type` `product.image_host`). Audited `product.created` (enums,
    santim and counts; no text, not even the name). Products are never changed or removed through the API: a wrong
    one is replaced by a new one.
  - **`GET /admin/products`**, roles ADMIN, OPS, FINANCE, COMPLIANCE: the 500 newest `AdminProduct`s, newest first,
    each with `dropCount` (drops that use it, DRAFTs included) and `createdAt`.
  - `POST /admin/drops`' description no longer says the catalogue has no admin route.
- **Frontend (mini-app):** nothing changes (`Product` is as before).

## 0.13.32 — 2026-12-01
Patch bump (after B23b's 0.13.31). B25, part 1 (1 Dec 2026; the owner's standing approval for the plan, and the
owner's own answers at its gate): **an admin postpones a scheduled drop, with two admins** (joint plan O6, A5,
ADR-020, ADR-013's amendment; declared in 0.13.0). Not breaking: one operation, one enum value and the fields that
carry the first start are built as declared (the drop staying SCHEDULED after a postpone was the breaking part, in
0.13.0). No `ErrorCode` or golden change. Migration **0023** (`admin_approvals`, `drops`, `notice_fanouts`).
**The owner's answers** (1 Dec 2026): **no cap** on how far ahead or how often a drop is postponed and no refund
window; **any other admin may approve** (cancel's creator rule doesn't apply); a drop an admin postponed **skips
the funding gate** at its new start; the postpone SMS line below is approved.
- **Frontend (admin, V14):**
  - **`POST /admin/drops/{dropId}/postpone {startAt, reason, approvalId?}`** + Idempotency-Key, roles ADMIN and
    OPS, two different admins as pause, resume and cancel: without `approvalId` → **202** `AdminApproval`
    (`action: postpone`, `startAt` = the requested start; nothing changes yet); another admin sends the same
    `startAt`, a `reason` of their own and that `approvalId` → **200** `AdminDropRow`. 409 `NEEDS_APPROVAL` for your
    own request; 409 `INVALID_STATE` for a drop that isn't SCHEDULED, whose start time has passed, a postpone of
    yours already pending, or an approval expired, used or set aside; **422** for another `startAt` than the
    request's (`errors[].type` `approval.start_at`), a start not later than the current one (also one in the past:
    `guardrail.start_not_later`) or less than 30 minutes away (`guardrail.start_too_soon`), checked again at the
    approval on the database clock (the request stays PENDING), a reason with personal data, a bad `approvalId`;
    **503 `KeyBusy`** at once while the same key's first request runs (retry with the same key). Neither admin's
    reason is shown to users. Times to the ms. **A request alone holds nothing back:** until B25a the funding gate
    still runs 30 minutes before the start of a drop nobody postponed yet (and may stop and refund it), so approve
    before then for a drop that may not fund.
  - **`AdminDropRow.postponedFromStartAt`** (required now, null unless moved) and **`pendingApprovals`** lists
    pending postpones too, each with its `startAt` (`AdminApproval.startAt`: postpone only, absent otherwise).
- **Frontend (mini-app):**
  - **`DropSummary.postponedFromStartAt`** (so `DropDetail` too; required now, null unless moved): the drop's first
    start, kept through later postpones; `startAt` is the new one. **`MyDropRow.postponedFromStartAt`** is set (it
    was always null). V3/V8: "Moved to …". A postponed drop stays SCHEDULED, in `upcoming`, open to joins.
  - **WS `postponed`** (V5's waiting room) now carries **`startAt`** (the new start) and **`postponedFromStartAt`**;
    the drop doesn't end: show the new countdown. **Until B25a** the funding gate can still send `postponed`
    **without** them for a drop it stopped and refunded (status POSTPONED, joining closed): tell the two apart by
    `startAt`'s presence. A drop an admin moved is never gated.
  - **`Notification.type DROP_POSTPONED`** (V9) is written: `params {startAt, previousStartAt}` (the new start and
    the one it replaced), to each player registered when the postpone was applied, **one per postpone** (a second
    postpone writes another). The entry carries over and isn't refunded (O28's line in the app).
  - **DROP_STARTING** goes **once per start**: a drop postponed after its 15-minute reminder gets another reminder
    (SMS and DROP_STARTING) 15 minutes before its new start.
- **The SMS** (by the user's `smsReminders`, as the reminder; a break doesn't stop it: it isn't a nudge; not sent if,
  before it goes, the drop is postponed again (the later one's goes) or cancelled), approved by the owner: en "{product} drop moved to {when} (Addis time). Your entry carries over to the new time; it isn't
  refunded."; am (a draft for the M6 copy review) "{product} DROP ወደ {when} (በአዲስ አበባ ሰዓት) ተዛውሯል። የመግቢያ
  ክፍያዎ ለአዲሱ ሰዓት ይቆያል፤ ተመላሽ አይደረግም።". `{when}` is dd/mm HH:MM, Addis time.
- **Server (no client change):** no money moves in a postpone (no ledger row; registrations, `bidsUsed` and
  `spentSantim` unchanged); the notices are written in the approval's transaction; the hash chain's genesis uses
  the start the drop starts at (`h0` unchanged). The engine re-arms at the new start.
- **Deploy order** (contract-keeper MAJOR 1): migrate (0023, between drops: it locks `drops` and refuses while a drop
  is live, paused or starting within 20 minutes, so no reminder window falls in the gap), then **the worker and the
  gateways together**, then **the API**; no postpone until every process runs 0.13.32. A 0.13.31 gateway would
  strip `postponed`'s `startAt` (the app would read the funding gate's stop and a refund), and a 0.13.31 worker
  would send the old "join again" text (its reminder marks are filled by a trigger). **After the first postpone,
  0023 can't be undone**: rolling back past B25 is forward-fix only (let pending postpone requests expire first: the
  old `GET /admin/drops` can't list one). **Until every API runs
  0.13.32**, `DropSummary`/`AdminDropRow` can come without `postponedFromStartAt` and the postpone path answers 401,
  403 or 422 from the old `/{action}` route.
- **Sync 0.13.32.** Generated types: `postponedFromStartAt: string | null` required on `DropSummary` and
  `AdminDropRow`; `AdminApproval.action`'s `postpone`, `AdminApproval.startAt?` and WS `postponed`'s `startAt?` /
  `postponedFromStartAt?` are unchanged (there since 0.13.0): only their marks go. In the generated marks table the
  B25 rows go and the re-tagged ones read B25a / B25c. **No marked operation and no marked WS property is left**
  (only `AdminPhase.kind`, B26c, is still `x-implemented: false`): tests that pin a B25 mark or need a marked
  operation (`packages/api/src/implemented.test.ts`, `scripts/sync-contracts.test.mjs`) need synthetic marks, as
  0.13.9, 0.13.10 and 0.13.12 asked before.
  **Mocks and fixtures** that build a `DropSummary` or an `AdminDropRow` need `postponedFromStartAt` (`null` is
  fine); the admin mock can serve the postpone's 202/200.

**Retires** (once the server answers 0.13.32): the "the postpone path isn't served" note; V14's postpone stub.

**Marks removed** (B25): the postpone operation, `AdminApproval.action` `postpone`, `AdminApproval.startAt`,
`DropSummary.postponedFromStartAt`, `AdminDropRow.postponedFromStartAt`, `MyDropRow.postponedFromStartAt`'s
`x-pending`, `Notification.type` `DROP_POSTPONED`, WS `postponed.startAt` and `postponed.postponedFromStartAt`.
**Re-tagged:** to **B25a** (the funding gate goes): `GET /drops`, publish's T−30 rule, `DropStatus`,
`AdminDropCreate`'s T−30 registration rule, WS `postponed`; to **B25c** (admin create refuses `minRegistrations`,
with V14 after B25a; B26c may fold it): `AdminDropCreate.minRegistrations`, `AdminDropRow.minRegistrations`. No B25
mark is left. The marks, by task:
- **B25a** (changes later): `GET /drops` (POSTPONED is no longer produced (no funding gate)); `POST /admin/drops/{dropId}/{action}` (publish no longer waits for a funding gate (start at least 30 minutes away stays B25a's call)); `DropStatus` (POSTPONED is no longer produced: the funding gate goes); `AdminDropCreate` (no T−30 rule for registration (no funding gate)); `WS postponed` (the funding gate goes: every postponed message has startAt and postponedFromStartAt)
- **B25c** (changes later): `AdminDropCreate.minRegistrations` (removed: admin create refuses minRegistrations); `AdminDropRow.minRegistrations` (no longer sent)

## 0.13.31 — 2026-11-30
Patch bump (after B23c's 0.13.30). B23b (30 Nov 2026, the owner's standing approval): **your bid receipts on
`GET /drops/{dropId}/me`** (request 017's receipts; its other half, `endedAt`, since 0.13.9; joint plan A6; declared
in 0.13.0). Not breaking: one response field is built as declared and is now always sent. No operation, request,
`ErrorCode`, WS, migration or golden change.
- **Frontend (mini-app):**
  - **`MyDropState.bids`** (required now): your own accepted bids in this drop, **oldest first** (by `seq`), at most
    10, each a `MyBidReceipt` `{bidId, seq, bidNumber, feeSantim, paidWith, acceptedAt}` with the values that bid's
    `BidAccepted` (201) gave. Read in the same snapshot as the rest of the answer, so it has `bidsUsed` items, and
    `spentSantim` = `entryPaidSantim` + the `feeSantim` of the `BALANCE` receipts. **`[]`** when you aren't
    registered, before your first bid, and after a cancel refunded your registration (the answer is then "not
    registered", `isRegistered: false` with zero counts, B22b). It stays after the drop ends (AWARDED, FULFILLED,
    FORFEITED). Never anyone else's bids: the server reads them by your session, never by anything you send.
  - **During a live drop** the room's `you` still carries no receipts (no WS change): add each of your bid's 201
    `BidAccepted` to the list, or read `/me` again when a `you`'s `bidsUsed` is ahead of it (a bid from another
    phone).
  - **Report a problem (F10d, PRD S9):** prefill `POST /support/cases` `bidIds` from `bids[].bidId` (at most 10, the
    route's own limit), after a reload, on another phone or from the result screen of a drop that ended. `paidWith`
    is `BALANCE` for every bid since 0.13.2 (`FREE_TOKEN` only on test data from before, which moved no money: don't
    show its `feeSantim` as paid). A receipt is the bid as charged; its refunds are in the wallet history.
  - **A cancelled drop's bids:** `bids` is `[]` there (above), though `GET /drops/{id}/result`'s `mine` still shows
    `bidsUsed` and the gross `spentSantim` beside `refundedSantim`. For a report about it, attach `dropId` and quote
    the wallet history's reference: `GET /wallet/ledger` keeps each bid's `BID_DEBIT` and its `DROP_CANCEL_REFUND`,
    both with the bid's `reference` (`DRP-XXXXX-B04`), which names one bid. If the report flow needs a cancelled
    drop's `bidId`s, ask (an additive patch).
  - **Sync 0.13.31.** The generated types: `MyDropState.bids: MyBidReceipt[]` required. In the generated marks table
    the two B23b rows go (`MyDropState.bids`, `MyBidReceipt`). **Mocks, fixtures and samples** that build a
    `MyDropState` need `bids` (`[]` is fine); the `GET /drops/{id}/me` mock can serve the bids it accepted.
- **Descriptions only:** `MyBidReceipt.feeSantim` says when it was debited and has `minimum: 1` (as the database
  holds it); `DropResult.mine.spentSantim` says it is gross also for a cancelled drop, where `/me` answers "not
  registered" (it said "as `MyDropState`").
- **Frontend (admin):** nothing.
- **Server (no client change):** one more statement in `GET /drops/{id}/me`'s read-only snapshot, only for a
  registration with bids: at most 10 rows by `bids (drop_id, user_id)`. No lock; the bid path is unchanged.
- **Deploy order:** none (no migration). **Until every API runs 0.13.31**, `MyDropState` can come without `bids`:
  keep F10d's "the drop is attached" fallback until then.

**Retires** (once the server answers 0.13.31): F10d's fallback for a `MyDropState` without `bids`. A report whose
`bids` is `[]` (no bid yet, a cancelled drop) still sends the drop alone.

**Contract requests answered:** **017** in full (the receipts here; `DropResult.endedAt` since 0.13.9, B19b): its
front matter moves from `accepted` to `in-contract` (then `synced` with drop-frontend's 0.13.31 sync).

**Marks removed** (B23b): `MyDropState.bids`, `MyBidReceipt`. No B23b mark is left.

## 0.13.30 — 2026-11-30
Patch bump (after B22e's 0.13.29). B23c, part 1 of the delivery photo (30 Nov 2026, the owner's standing approval;
the media pipeline is split off as **B23f**): **the winner's photo consent**, **the admin's `publicPhotoUrl`**
(stored, not published yet) and **`Winner.deliveryStatus`** (request 022, the owner's call). Joint plan O24, A7;
declared in 0.13.0. Not breaking: one operation and one optional request field are built as declared, and only
output is added. No `ErrorCode`, WS or golden change. Migration 0022 (on `awards`).
- **Frontend (mini-app):**
  - **`PUT /awards/{dropId}/photo-consent {show}`** + Idempotency-Key → 200 `Claim` (V7's toggle). Only the winner
    (403 `FORBIDDEN` for anyone else, an unknown drop id too). `show: true` needs the current rules (403
    `CONSENT_REQUIRED`); **`show: false` never does**: don't gate the withdrawal behind the consent screen. Any time:
    while UNCLAIMED, after `claimDeadline`, for a forfeited win. The value it already has: 200, nothing changed. 429
    with the claim routes' per-user limit (one bucket for the claim, the callback and the consent); 503 `KeyBusy` at
    once while the same key's first request runs: retry with the same key. **The order the server answers in**
    (mocks: today's consent mock answers 403 before 422 and never CONSENT_REQUIRED): 401; 403 `FORBIDDEN` for a
    suspended or closed account; 422 (the body, the key header); 403 `CONSENT_REQUIRED` (`show: true` only); 429;
    403 `FORBIDDEN` (not the winner); 503; 422 (the key used for another request); 200.
  - **`Claim.showDeliveryPhoto`** is required now, on every `Claim` (`GET /awards/{dropId}`, the claim, the callback,
    the consent, the admin routes): false until the winner says so. **A replay of any of these keys reads it as it
    is now** (like the personal fields), also one first answered before 0.13.30: a retried withdrawal never says
    "hidden" while a later request showed it.
  - **The photo itself isn't shown yet:** `Winner.deliveryPhotoUrl` stays null until **B23f** (its `x-pending` moves
    from B23c to B23f): the server publishes a photo only after re-encoding it without metadata, which B23f builds.
    Keep the Winners tab's card without the photo (or with the product image).
  - **`Winner.deliveryStatus`** (required, `DELIVERED | null`; request 022): DELIVERED once the prize was handed over
    (the drop is FULFILLED), else null, and always null for a forfeited win. **The owner's answer to 022 was B,
    "DELIVERED only"**: show the "Delivered" pill for DELIVERED and no pill otherwise; there is no public "Delivery
    booked" state (it would tell everyone that a valuable prize is about to change hands).
  - **Sync 0.13.30.** The generated types: `Claim.showDeliveryPhoto: boolean` required; `Winner.deliveryStatus:
    "DELIVERED" | null` required; the consent operation unmarked. In the marks table the C34 operation,
    `Claim.showDeliveryPhoto` and `publicPhotoUrl` go; `Winner.deliveryPhotoUrl`'s pending row names B23f. **Mocks**
    that build a `Claim` need `showDeliveryPhoto`, and those that build a `Winner` need `deliveryStatus`; a test
    that deletes `showDeliveryPhoto` from a mock claim won't type-check. Keep the runtime fallback for a `Claim`
    without the field until production runs 0.13.30 (the deploy order below).
- **Frontend (admin, V14):** `PATCH /admin/claims/{dropId}` takes **`publicPhotoUrl` only with `status:
  DELIVERED`** (beside `proof`), optional, set once when the delivery is recorded: **a later PATCH can't add or
  change it** (DELIVERED is final: 409 `INVALID_STATE`). A path on DROP's media host (the deployment's `MEDIA_HOST`,
  exactly its host and port; `localhost:3000` in `make dev`), https, at most 500, segments of ASCII letters, digits
  and `_ ~ - .` (none empty or starting with a dot; no percent-encoding, user info, query or fragment), and never an
  ID-check photo: not this request's `proof.photoUrl` nor any claim's recorded one, however spelled (host case,
  `:443`, percent-encoding, path case, `..`, a query). Otherwise 422 `VALIDATION`, nothing stored. It is stored, not
  published, until B23f. **Where DROP's media host lives is B23f's first question** (an owner or ops call): until
  then leave the field out outside dev.
- **Server (no client change):** migration **0022** adds `awards.show_delivery_photo` (false) and
  `awards.public_photo_url` (only on a FULFILLED award; set once by its own trigger, `awards_public_photo_guard`;
  0011's `guard_award()` is untouched), and hides the photo's URL (and the unused `delivery`, `proof`) from the
  read-only role. New setting **`MEDIA_HOST`**, required in staging and production; what the call desk uploads there
  must not be served publicly as it is (the raw upload has its EXIF / GPS: B23f re-encodes it). `DropResult`'s award
  read now keeps only the winner's own bid (a broken row only, B23a's NIT).
- **Deploy order:** set `MEDIA_HOST`, migrate, then the API. Migrate outside a drop's closing window (no LIVE drop
  near its deadline): 0022 waits at most 2 s for `awards`, and a drop's close that comes in meanwhile waits behind
  it (late bids may get 503 for those seconds); on a lock timeout (55P03) retry it. A 0.13.29 API runs on the new
  schema. Roll back the code first, then downgrade. **Until every API runs 0.13.30**, a `Claim` can come without
  `showDeliveryPhoto`, a `Winner` without `deliveryStatus`, the consent route answers 404, and a PATCH with
  `publicPhotoUrl` answers 422 `VALIDATION` (an unknown field).

**Retires** (once the server answers 0.13.30): the mocks for the consent route and `Claim.showDeliveryPhoto`, and the
claim screen's fallback for a `Claim` without `showDeliveryPhoto`.

**Contract requests answered:** 011, the consent half (the photo shows with B23f); **022** (the owner's B:
`deliveryStatus: DELIVERED | null`).

**Marks removed** (B23c): `PUT /awards/{dropId}/photo-consent`, `PATCH /admin/claims/{dropId} body.publicPhotoUrl`,
`Claim.showDeliveryPhoto`. **Marks moved to B23f** (the split; `python -m tools.contract_marks`). No B23c mark is left.
- **B23f** (changes later): `Winner.deliveryPhotoUrl` (set while the winner consents (PUT /awards/{dropId}/photo-consent))

## 0.13.29 — 2026-11-30
Patch bump (after B26b's 0.13.28). B22e (30 Nov 2026, the owner's standing approval; `AckTrue` and a server-only
refactor split off as B22g, with no contract change): **Me's stats and Home's "Get started" come from the server**,
**Home's checklist can be closed**, and **`smsReminders` is on by default for an account not made by sign-up** (joint
plan O14, O42, A8; declared in 0.13.0).
Not breaking: only output and one optional patch field are added; no operation, `ErrorCode`, WS or golden change.
Migration 0021 (the database index the stats need; the new column; the new default).
- **Frontend (mini-app):**
  - **`Me` gains two required objects**, read in the same answer as the rest of `/me`, your own only:
    - `stats {dropsJoined, wins, monthWins}`: `dropsJoined` counts each drop you joined, a refunded one included
      (the drop was cancelled or postponed); leaving before the start removes it. `wins` counts the prizes you won,
      a forfeited one included (as `GET /winners`). `monthWins` is those of `wins` whose drop closed in this Addis
      Ababa calendar month (UTC+3), on the server's clock at the answer: it goes back to 0 at Addis midnight on the
      1st.
    - `onboarding {dropJoined, checklistHidden}`: Home's 2-step "Get started". `dropJoined` is `stats.dropsJoined` >
      0; `checklistHidden` is `preferences.homeChecklistHidden`.
  - **`Preferences.homeChecklistHidden`** (required in the answer; false for a new account) and
    **`PreferencesPatch.homeChecklistHidden`**: close the checklist with `PATCH /me/preferences
    {homeChecklistHidden: true}` (false shows it again). **It needs the current consent**, like `locale`: it isn't
    an opt-out, so on a session without it the patch is 403 `CONSENT_REQUIRED` and nothing changes. A phone account
    accepted the rules at sign-up, so in phase 1 that is only after the rules version changes.
  - **A replay** of a `PATCH /me/preferences` first sent before 0.13.29 (the same Idempotency-Key) returns its stored
    200, which has no `homeChecklistHidden`: treat it as false, or read `GET /me`.
  - **`smsReminders`' default:** sign-up's switch still decides for a phone account (every account in production in
    phase 1). An account made any other way (the telebirr login: phase 2; in dev and test the telebirr mock's and
    `make seed`'s accounts) now starts with it on. An account made before 0.13.29 keeps its value (no backfill: the
    owner's D1). **What the switch covers, written down:** the drop-start reminder, and the result and cancel
    notices that aren't about money or a win (a drop you lost; a drop that ended without a winner; a drop postponed
    or cancelled with nothing to refund), as the server has sent them since 0.11.0 (B10). Money and win notices go
    by SMS whatever it says; new-drop alerts follow `newDropAlerts`. Its descriptions (`Preferences.smsReminders` and
    sign-up's `smsReminders`) say so now: they named the reminder only. **Copy:** the A4 sign-up switch and Settings'
    switch should say what it covers ("SMS notices: reminders, results, schedule changes" or similar), not
    "reminders" only.
  - **Sync 0.13.29.** The generated types: `Me.stats` and `Me.onboarding` become required; `homeChecklistHidden:
    boolean` required on `Preferences`, optional on `PreferencesPatch`. In the generated marks table the five B22e
    rows go (`Me.stats`, `Me.onboarding`, `Preferences.homeChecklistHidden`, `PreferencesPatch.homeChecklistHidden`,
    and `Preferences`' pending). The Me tab, Home's checklist and Settings can drop their mocks for these fields.
    **Mocks, fixtures and samples** that build a `Me` need `stats` and `onboarding`, and those that build a
    `Preferences` need `homeChecklistHidden` (the generated types make them required).
- **Frontend (admin):** nothing.
- **Server (no client change):** migration **0021** adds `registrations_user_drop_idx` on `registrations (user_id,
  drop_id)`, which `GET /me/drops` and the stats read by (built without blocking joins or bids), the column
  `users.home_checklist_hidden` (false), and `true` as `users.sms_reminders`' default. `/me` stays one read in one
  snapshot, with one more statement (the counts).
- **Deploy order:** migrate first, **between drops** (0021 refuses while a drop is LIVE or PAUSED or a SCHEDULED one
  starts within 5 minutes, as 0015, 0016 and 0020 do for running drops), then the API: the new API reads the new
  column. A 0.13.28 API runs on the new schema, and the new default holds from the migration on. Roll back the code
  first, then downgrade, between drops. **Until every API runs 0.13.29**, `/me` can come without `stats`,
  `onboarding` or `homeChecklistHidden`, and a patch carrying `homeChecklistHidden` sent to an older process answers
  422 `VALIDATION` (an unknown field): keep the local fallback (the checklist closed on the device) until then.

**Retires** (once the server answers 0.13.29): the mocks for `Me.stats`, `Me.onboarding` and
`Preferences.homeChecklistHidden`, and a local-only "checklist closed" flag.

**Contract requests answered:** none (O14 and O42, declared in 0.13.0).

**Marks removed** (B22e): `Me.stats`, `Me.onboarding`, `Preferences.homeChecklistHidden`,
`PreferencesPatch.homeChecklistHidden`; pending: `Preferences` (smsReminders on by default for accounts not made by
sign-up).

## 0.13.28 — 2026-11-30
Patch bump (after B22f's 0.13.27). B26b, part 1 of its split (30 Nov 2026, the owner's standing approval; the rest
is **B26c**, with drop-frontend's V14 admin console): **every phase is sent with its `kind`** (joint plan A3, declared
in 0.13.0; ADR-020 §2). Not breaking: `kind` was marked and never sent, and only output is added. No operation,
`ErrorCode` or golden file changes, no migration, and admin create accepts exactly what it accepted.
- **Frontend (mini-app):**
  - **`kind` comes in three places, required and nullable:** `DropDetail.phases[].kind` (openapi `Phase`), the WS
    snapshot's `phases[].kind` and the lobby's `phase.kind` (`lobby`, `lobby.tick`). Each is WARMUP, HEATING, HOT,
    FINAL or LAST, in this order, each at most once, the last FINAL or LAST. Show the phase word and the red of FINAL
    and LAST by `kind`; the lobby's `phase.kind` is the kind of the drop's phase at `phase.index`.
  - **null only for a drop of 6–8 phases** (admin create accepts up to 8 until B26c caps them at 5; none of the seed
    or default drops): every phase of such a drop is null. A null `kind` has no phase word and no FINAL / LAST red:
    show a neutral phase (its number), never a name taken from the index (index 4 of a six-phase drop is not Last
    call). Today's `assertPhase` throws on more than five phases: a null `kind` must not reach it.
  - **The server's `kind` is the authority.** 0.13.11 said "don't infer Last call from index 4: `kind` comes with
    B26b": it has come. Never infer it from the index or the reset, even for an old drop: the server names a drop
    stored without kinds (made before B26b, or by admin create until B26c) by its number of phases: 5 → WARMUP,
    HEATING, HOT, FINAL, LAST; 1–4 → the first ones of WARMUP, HEATING, HOT, then FINAL last (4 → WARMUP, HEATING,
    HOT, FINAL, the defaults before B26a; 1 → FINAL). A drop stored with its kinds (`make seed`, `make seed-drop`;
    admin create from B26c) is sent with them.
  - **Sync 0.13.28.** The generated types: `kind?:` → `kind: "WARMUP" | "HEATING" | "HOT" | "FINAL" | "LAST" | null`
    on openapi `Phase`, WS `phase` and `lobbyFields.phase` (`packages/live/src/ws-types.ts`). The mocks, fixtures and
    samples need a `kind` on every phase (the five defaults' kinds, as `GET /config` `defaultDrop` already gives
    them). In the generated marks table, `Phase.kind`, `ws:phase.kind` and `ws:lobbyFields.phase.kind` (B26b) go;
    `AdminPhase.kind` (B26c) is new, and every other B26b row becomes B26c (below). `packages/ui/src/phase/phases.ts`
    can name phases by `kind` (Last call its own) instead of by index.
- **Frontend (admin):** admin create's phases are their own schema now, **`AdminPhase`** (`{fromS, resetS}`; its
  `kind` marked B26c): the response's `Phase` requires a `kind` that admin create still refuses (422 `VALIDATION`
  on an unknown field, `loc` `["body","phases",i,"kind"]`) until B26c, with V14. The request is unchanged (only the
  generated type's name for `AdminDropCreate.phases[]`). Its 201 (`DropDetail`) now carries a `kind` on every phase,
  named by the rule above, since admin create stores no kinds until B26c. A replay of a create first sent before
  0.13.28 returns its stored 201 without `kind`: read the drop again (`GET /drops/{dropId}`).
- **Server (no client change):** the kinds are stored with the phases in `drops.phases` (each item's `kind`
  beside `from_s` and `reset_s`) and never hashed: `hash_0` keeps `phases` as `[[fromS,resetS],…]`, so every genesis
  hash and the golden files stay as they are. No backfill: an older drop is named at read time by the rule above.
- **Deploy order:** the API and the gateways first, or together (no migration). Until every API and gateway runs
  0.13.28, a phase can arrive without `kind` (an older process, or an anonymous drop read cached a moment before):
  treat a missing `kind` like null.

**Retires** (once the server answers 0.13.28): the index-based phase names in live mode (`phases.ts`' "the fifth
reads as Final"); a null `kind` shows a neutral phase, not an index-based name.

**Contract requests answered:** 019, the rest (the phase kinds a live join relies on; join while live was synced in
0.13.13).

**Marks removed** (B26b): `Phase.kind`, `WS phase.kind`, `WS lobbyFields.phase.kind`.

**Marked** (B26c): `AdminPhase.kind`.

**Marks for B26c** (`python -m tools.contract_marks`):
- **B26c**: `AdminPhase.kind`
- **B26c** (changes later): `DropDetail.maxDurationS` (always null); `AdminDropCreate` (phases take a kind (1–5 phases, the last FINAL or LAST); fromS and resetS get upper caps); `AdminDropCreate.maxDurationS` (removed: admin create refuses maxDurationS)

## 0.13.27 — 2026-11-30
Patch bump (after B22d's 0.13.26). B22f (30 Nov 2026, the owner's standing approval): **the inbox writes
CLAIM_UPDATE and DEMO_CREDIT** (joint plan A8, declared in 0.13.0). Not breaking: no field, operation or `ErrorCode`
changes, no WS change, no golden file, no migration. Two `Notification.type` values the server didn't send yet now
come, with the `params` they always declared.
- **Frontend (mini-app):**
  - **CLAIM_UPDATE** `{status}`: your prize claim's status changed; `params.status` is the new `Claim.status` (never
    UNCLAIMED: the award itself is PRIZE_WAITING), `dropId` / `dropCode` / `productName` the prize's drop. **One per
    change, whoever made it:** your own (confirming your details → DETAILS_CONFIRMED; "call me again" while we're
    calling or after we couldn't reach you, or sending your details again after we couldn't reach you →
    CALLBACK_REQUESTED), the call desk's (CALLING, UNREACHABLE), an admin's (DELIVERY_AGREED, OUT_FOR_DELIVERY,
    DELIVERED, FORFEITED) and the 14-day job's (FORFEITED, for an unclaimed or unreachable prize). **None when the
    status stays the same:** a new name; a new number before we stopped reaching you; a new slot while a delivery is
    agreed; a call that changes nothing. **The same status can come again** (a claim can go back to CALLING, or
    between DELIVERY_AGREED and OUT_FOR_DELIVERY, a new slot after a failed delivery included): show each row, and
    take the claim's current state from `GET /awards/{dropId}`. A row carries the status only: no name, number, slot
    or address. Your own action makes an unread row too (it raises the bell by one); render it as you see fit.
  - **Written with the change:** unlike the drop notices (a few seconds later, by the worker), both rows are in the
    inbox once the request that made them has answered: after your own claim, callback or sign-up, refetching the
    bell shows it. `GET /me/notifications`' description says so now.
  - **DEMO_CREDIT** `{amountSantim}`: demo money was added: once at sign-up (`SIGNUP_TEST_CREDIT_SANTIM`, ETB 1,000
    by default) and for each credit an admin adds (`POST /admin/users/{userId}/test-credit`, OPS or FINANCE).
    `dropId`, `dropCode` and `productName` are null (their descriptions now say so: null only for DEMO_CREDIT).
    Only where demo money is allowed (dev, test, staging): production never sends it. **In dev:** a fresh sign-up's
    inbox holds one DEMO_CREDIT row. A fresh sign-up is already at the ETB 1,000 cap, so `make test-credit` answers
    409 `BALANCE_CAP` (and writes no row) until the account spends; then it adds one. A telebirr mock login gets no
    demo money, and the balances `make seed` and `make seed-drop` give their accounts come with no row (they show as
    "Demo money" in the history all the same).
  - **No backfill:** rows start with this server. A claim that changed, or a credit made, before it has no row.
  - **Marks:** these two rows are dated a moment before their change commits (as the result rows are), so an
    `{all, upTo}` sent in that moment, with an `upTo` newer than one of them, can mark it read before it was shown.
    It stays in the list; only the bell counts one fewer.
  - **Sync 0.13.27.** The two B22f rows of the generated marks table (`implemented.gen.ts`) go; no renderer change
    (both types are already rendered from `type` and `params`).
- **Frontend (admin):** nothing.
- **Server (no client change):** both are written in the transaction that commits the change or the credit, before
  its audit row (a claim's also before its key store), so a row is never seen before its change commits. A replayed request (its Idempotency-Key) or a
  second run of the 14-day job writes no second row. Neither is a nudge: a break, an exclusion or a switch doesn't
  stop them (as PRIZE_WAITING and DROP_CANCELLED).
- **Deploy order:** any (no migration): a 0.13.26 API simply doesn't write the two types.

**Retires** (once the server answers 0.13.27): nothing in live mode (both types were already rendered from `type` and
`params`); the mock's rows stay, now matching the server.

**Contract requests answered:** none.

**Marks removed** (B22f): `Notification.type CLAIM_UPDATE`, `Notification.type DEMO_CREDIT`.

## 0.13.26 — 2026-11-29
Patch bump (after B21h's 0.13.25). B22d, part 1 of its split (29 Nov 2026, the owner's standing approval; the rest
is B22e and B22f): **four of Me's fields are served** (joint plan A8, declared in 0.13.0) and **a preferences
patch that only turns notices or the mask off works without the current consent** (0.13.0's "withdrawing is never
consent-gated"). Not breaking: no field or `ErrorCode` goes, no WS change, no golden file, no migration. Two
behaviours change for a session without the current consent: an opt-out answers 200 where it answered 403, and an
invalid body answers 422 where it answered 403 (a client bug either way, and the 422 it gets after consenting).
- **Frontend (mini-app):**
  - **`Me` gains four required fields:**
    - `phoneMaskedOwn`: your own number with its first digit and its last 3 (`+251 9•• ••• 642`, O15), for your own
      screens (Settings, Me). Only `GET /me` sends it. Others still see only the 2-digit mask, opt-in.
    - `verification`: `SMS` for an account made by phone (sign-up), the only kind in production in phase 1;
      `TELEBIRR_KYC` for one made by the telebirr login (phase 2), however it signs in later. **In dev and test**
      the telebirr mock's and `make seed`'s accounts are `TELEBIRR_KYC`: on `make dev` expect it.
    - `pendingClaim`: one prize whose claim hasn't ended, or null. **The one waiting on you comes first:** the
      oldest (by when you won it) UNCLAIMED (confirm your details) or UNREACHABLE (ask for a call back) one, both
      forfeited at `claimDeadline`; with none waiting on you, the oldest waiting on DROP (DETAILS_CONFIRMED,
      CALLING, CALLBACK_REQUESTED, the delivery). Its `status` is `Claim.status` (never DELIVERED or FORFEITED):
      show it by status, as the claim screen does. **One claim only:** with several prizes, My drops'
      `claimStatus` shows each. An UNCLAIMED or UNREACHABLE one past its `claimDeadline` stays, with that status,
      until the server forfeits it (a job that runs every minute). No personal claim field is in it. `code`
      carries `DropSummary.code`'s pattern. (0.13.0's words, "a prize waiting for the winner's action", didn't
      match its enum, which always listed the statuses waiting on DROP: the ranking keeps both.)
    - `handleChangeableAt`: when the 30-day rule next allows a rename. The last rename + 30 days while they run,
      else the time of this answer: not in the future = allowed now. A rename is also refused while you're in a
      LIVE or PAUSED drop (409 `HANDLE_LOCKED_LIVE`), which this field doesn't show.
  - **Settings' opt-outs work before the consent screen:** `PATCH /me/preferences` with only `showMaskedPhone`,
    `smsReminders`, `remindersEnabled` and/or `newDropAlerts`, each `false` (nothing else in the body), answers
    200 without the current rules version. Turning off one that is already off passes too. Any other patch
    (`locale`, or one of them `true`) is still 403 `CONSENT_REQUIRED`, and nothing is changed. **The order
    changed:** after the session (401, 403 `FORBIDDEN`), the body is checked, so an invalid body is 422
    `VALIDATION` with or without the consent (it was 403 without it), then the consent, then the rate limit (429);
    a reused Idempotency-Key (422) is checked last, inside the write, as before. The opt-outs share the `/me/*`
    rate limit. This route's 403 now has its own description (it was the shared `ConsentRequired`).
  - **Not yet:** `Me.stats`, `Me.onboarding`, `homeChecklistHidden` and `smsReminders`' default are B22e's (with
    the database index the stats need). The inbox's CLAIM_UPDATE and DEMO_CREDIT rows are B22f's. Keep the mock's
    fields for them.
  - **Sync 0.13.26.** In the generated marks table the B22d rows for the four fields and the two pendings go. The
    other B22d rows now read B22e (`stats`, `onboarding`, `homeChecklistHidden` ×2, `Preferences`' pending) or
    B22f (the two `Notification.type` values).
- **Frontend (admin):** nothing.
- **Server (no client change):** `/me` stays one read in one snapshot. `pendingClaim` reads the award and the claim's
  status only. The own mask is sent only in its owner's `/me` (it is computed with the owner's profile) and never
  logged.
- **Deploy order:** the API first, or together (no migration): a 0.13.25 API leaves the four fields out and keeps the
  opt-outs consent-gated, so a mini-app synced to 0.13.26 that relies on them ships with the API or after it.

**Retires** (once the server answers 0.13.26): tolerating a `Me` without `phoneMaskedOwn`, `verification`,
`pendingClaim` or `handleChangeableAt` (the mock's values for them), and any client rule that kept Settings'
opt-outs behind the consent screen.

**Contract requests answered:** none.

**Marks removed** (B22d): `Me.phoneMaskedOwn`, `Me.verification`, `Me.pendingClaim`, `Me.handleChangeableAt`;
pending: `the contract` and `PATCH /me/preferences` (a patch that only turns these off works without the current
consent).

**Marks moved to B22e and B22f** (B22d's split; `python -m tools.contract_marks`):
- **B22e**: `Preferences.homeChecklistHidden`, `PreferencesPatch.homeChecklistHidden`, `Me.stats`, `Me.onboarding`
- **B22e** (changes later): `Preferences` (smsReminders on by default for accounts not made by sign-up (sign-up sets it from its switch))
- **B22f**: `Notification.type CLAIM_UPDATE`, `Notification.type DEMO_CREDIT`

## 0.13.25 — 2026-11-29
Patch bump (after B22b's 0.13.24). B21h, part A of its split (29 Nov 2026, the owner's standing approval; part B is
the leave and the top-up): **the sign-in's and the sign-up's 503 now say that a request with the same
Idempotency-Key may still be in progress** (request 020, these two routes). Wording only: no behaviour, field,
`ErrorCode` or WS change, no golden file, no migration.
- **Frontend (mini-app):**
  - **`POST /auth/otp/verify`** and **`POST /auth/signup`** already answered a repeat while the first request with
    its key runs with 503 `INTERNAL` + `Retry-After` at once (their descriptions said so since 0.13.3 / 0.13.4; the
    server takes the number's or the token's row without waiting). Their 503 responses now say it too: verify's was
    the shared `Busy` text and is now its own, sign-up's gains the key. What a retry with the same key gets is
    B16's rule, not `KeyBusy`'s stored response: if the one in progress was yours and succeeded, a fresh session (or,
    on verify for a new number, a fresh sign-up token), within the replay window; otherwise a fresh check (verify)
    or evaluation (sign-up; 400 if a sign-up with another key used the token). Sign-up's old "otherwise 400" was too
    broad: a first that failed (409, 422) leaves the token usable.
  - **Don't retry once the first answer has arrived:** on these two routes a retry with the key after the first
    succeeded mints a fresh session (or sign-up token) and revokes (or voids) the one you hold, so a double send
    that got both the 200/201 and this 503 keeps the 200/201 and drops the retry. Otherwise keep the key and retry
    after `Retry-After`. Match on 503 + `INTERNAL`, not on `detail` (on these two routes it is the shared busy
    text, and it may change). A 503'd verify still counts as one of the number's checks (the 429's 6 per network
    in 10 minutes), but never as a wrong try.
  - **Sync 0.13.25.** No mark changes: the root `x-pending` (B21h) still names the leave and the top-up.
- **Frontend (admin):** nothing.
- **Deploy order:** any.

**Contract requests answered:** 020 further in part (the sign-in and the sign-up; the leave and the top-up are
B21h's part B, the top-up's item 2 with D1). Its status stays accepted.

## 0.13.24 — 2026-11-29
Patch bump (after B20c's 0.13.23). B22b, part 1 of its split (29 Nov 2026, the owner's standing approval; the rest
is B22d): **My drops** (joint plan A8, F26a, F30): `GET /me/drops` and `MyDropRow`, declared in 0.13.0 and built
now, with **request 021** (`MyDropRow.product.image`). Additive: no field or `ErrorCode` goes, no WS change, no
golden file, no migration.
- **Frontend (mini-app):**
  - **My drops and Home's "Your drops" can use the server.** `GET /me/drops?tab=active|finished&cursor` is served:
    pages of 20, `nextCursor` back as `cursor` with the same `tab` (a cursor from the other tab, a malformed one, one
    over 200 characters, or a missing or unknown `tab` is 422 `VALIDATION`). It needs a session, not the current consent (a read, as
    `GET /me`).
  - **Which drops:** every drop you joined and didn't leave, refunded ones included (a cancelled drop stays in
    Finished with its refund). `active`: SCHEDULED, LIVE and PAUSED, **LIVE and PAUSED first**, then the soonest
    `startAt`, then `dropId`; a LIVE drop past its `deadlineAt` stays in Active until its result (show "result
    coming", and no "bid back": its `mine.nextFeeSantim` is still set, but no bid is taken then). `finished`: the
    rest, newest end first, then `dropId` descending: a drop the clock ended by its close time, a cancelled one by
    when it was cancelled, an old POSTPONED one by the funding check. A drop that starts or ends between two pages may be missed
    or shown twice: reload from the first page on focus.
  - **Request 021:** `MyDropRow.product.image` (required) is the main photo, as `DropSummary.product.image`. Show
    `imageSmall` when it isn't null, else `image`.
  - **A row's figures:** `mine.spentSantim` is your entry fee + bid fees paid from the balance, gross, as
    `DropResult.mine.spentSantim`, also on a cancelled drop, where `GET /drops/{dropId}/me` answers as not
    registered. `outcome.refundedSantim` is what came back when the drop was cancelled, or postponed by the funding
    gate (drops before B25): the entry fee and the bid fees paid from the balance, the same figure as
    `DropResult.refundedSantim` and the DROP_CANCELLED notice's `params.amountSantim`; 0 otherwise.
    `mine.maxSpendSantim` is at least 1. `mine.nextFeeSantim` is null on a finished drop. `mine.isLeader` is never
    true on a CANCELLED drop. `leaderHandle` is the last bidder while it runs and the winner once awarded (null
    before the first bid, and on NO_WINNER, CANCELLED and POSTPONED). `outcome` is null while the drop is Active;
    `outcome.claimStatus` is your claim's `Claim.status` when you won (UNCLAIMED until you confirm the details),
    with `Claim.status`'s enum (and null). `code` carries `DropSummary.code`'s pattern, `product.imageSmall`
    `Product.imageSmall`'s `^https://`.
  - **`postponedFromStartAt` is always null until B25** (marked `x-pending`).
  - **Mocks:** `GET /me/drops` rows carry `product.image` (the drop's main photo, as `DropSummary.product.image`):
    with `additionalProperties: false` and `image` required, a mock row without it fails the type check and an ajv
    check of `MyDropRow`. `claimStatus` takes `Claim.status`'s values only. The mock keeps its own cursor.
  - **Sync 0.13.24.** In the generated marks table the B22b rows for `GET /me/drops` and `MyDropRow` go; every other
    B22b row now reads B22d (the same fields, the next task); one B25 pending row comes
    (`MyDropRow.postponedFromStartAt`).
- **Frontend (admin):** nothing.
- **Server (no client change):** the list is one read in a single snapshot, the caller's registrations only;
  another player appears by handle only (`leaderHandle`), and a claim by its status only.
- **Deploy order:** the API first, or together (no migration): a 0.13.23 API answers 404 on `GET /me/drops`, so the
  mini-app synced to 0.13.24 ships with the API or after it.

**Retires** (once the server answers 0.13.24): any live-mode fallback that builds My drops' rows from other routes,
and showing a row with no photo when `imageSmall` is null.

**Contract requests answered:** 021 (`MyDropRow.product.image`, option (a)): in the contract now, so its front
matter moves from `accepted` to `in-contract` (then `synced` with the sync).

**Marks removed** (B22b): `GET /me/drops`, `MyDropRow`.

**Marked** (B22b): `MyDropRow.postponedFromStartAt`, null until B25 (`python -m tools.contract_marks`).
- **B25** (changes later): `MyDropRow.postponedFromStartAt` (set for a drop an admin postponed)

**Marks moved to B22d** (B22b's split; `python -m tools.contract_marks`):
- **B22d**: `Preferences.homeChecklistHidden`, `PreferencesPatch.homeChecklistHidden`, `Me.phoneMaskedOwn`, `Me.verification`, `Me.stats`, `Me.onboarding`, `Me.pendingClaim`, `Me.handleChangeableAt`, `Notification.type CLAIM_UPDATE`, `Notification.type DEMO_CREDIT`
- **B22d** (changes later): `the contract` (a preferences patch that only turns notices and the mask off works without the current consent); `PATCH /me/preferences` (a patch that only turns these off works without the current consent); `Preferences` (smsReminders on by default for accounts not made by sign-up (sign-up sets it from its switch))

## 0.13.23 — 2026-11-29
Patch bump (after B21e's 0.13.22). B20c, part 1 of its split (29 Nov 2026, the owner's standing approval; part 2,
the production guard, is B20d): **safer play off** does what 0.13.0 announced (O20, ADR-021 §3). Its six marks go:
the `x-implemented: false` 409s of `PUT /me/limits` and `POST /me/break`, and the `x-pending` B20c entries on those
two, the join and the bid. No field, `ErrorCode` or shape change (descriptions only, WS included); no golden file,
no migration.
- **Frontend (mini-app):**
  - **While `GET /config` `flags.saferPlay` is false** (phase 1, everywhere today): `PUT /me/limits` and
    `POST /me/break` answer **409 `FLAG_OFF`** and change nothing (a response stored with that key while it was on
    replays instead). A join and a bid never answer `ON_BREAK`, `LIMIT_REACHED_DAILY` or `LIMIT_REACHED_MONTHLY`
    (a bid's decision stored before still replays: its first decision is final); `EXCLUDED` (set by DROP
    operations) still answers. Spend is still counted, so `Me.limits`' and `Wallet`'s spend fields and the `you`
    limit fields keep moving and **may be above the limit** (don't show them while it is off, as before; clamp a
    meter if you do). A break or self-exclusion taken while it was on no longer stops a join or a bid (ADR-021 §6),
    and the bidder's own `you` after a bid can then carry its `breakUntil` (it was always null there); a new
    top-up still answers `ON_BREAK` until it ends (`Me.breakUntil` says so).
    Nothing to build in the app: the screens are hidden behind `flags.saferPlay` already (V11 waits for P5).
    **Mocks:** `PUT /me/limits` and `POST /me/break` answer 409 `FLAG_OFF` while `flags.saferPlay` is false (the
    join's mock already follows it).
  - **Wording:** "Until B20c it is always on" leaves both routes' descriptions; their 409s say nothing is changed or
    stored and that a stored response replays first.
  - **Sync 0.13.23.** In the generated marks table the B20c rows go (the two 409s and the four pendings).
- **Frontend (admin):** none.
- **Server (no client change):** the setting comes from each process's settings (`SAFER_PLAY_ENABLED`, read when it
  starts), not a flag row. A refused `PUT /me/limits` or `POST /me/break` takes its key's lock, replays a stored
  response if there is one, and answers 409 before touching `user_limits` (no row is created). Until B20d,
  production enforces nothing more than staging does with the setting off: the owner holds production deploys with
  paid flags until B20d merges (29 Nov 2026).

## 0.13.22 — 2026-11-29
Patch bump (after B22c's 0.13.21). B21e, part 1 of its split (29 Nov 2026, the owner's standing approval; part 2 is
B21h): **a repeat while its key's first request still runs answers 503 at once** on the account's and the admin's
keyed routes, as the conventions have said since 0.13.0 (request 020, item 1). Additive: no field or `ErrorCode`
changes; one shared response (`KeyBusy`) is added, and six served operations (and one not built yet) gain the 503
they could already answer; no golden file, no migration.
- **Frontend (mini-app):**
  - **A same-key repeat while the first is still running answers 503 `INTERNAL` with `Retry-After: 1` at once**:
    nothing was changed or stored by it, and the first one goes on. Retry after the delay with the same key: you get
    the first's stored response, or a fresh evaluation if it failed. Until now these routes made the repeat wait for
    the first (up to about 2 s, then the same 503 or the stored answer), so **a resend after a lost answer may now
    get this 503**: keep the key and send it again after `Retry-After`. Match on 503 + `INTERNAL`, not on the
    `detail` text (it reads "a request with this Idempotency-Key is still in progress, retry shortly" and may
    change). On `POST /me/consent`, `PATCH /me/preferences`, `PATCH /me/handle`, `POST /me/notifications/read`,
    `PUT /me/limits`, `POST /me/break`, `POST /support/cases`, `POST /awards/{dropId}/claim` and
    `POST /awards/{dropId}/callback`. Their 503 is the new shared `KeyBusy` response; consent, preferences,
    notifications read, limits and the break had no 503 listed (the conventions' "any operation may return 503"
    covered it). `PUT /awards/{dropId}/photo-consent` (not built yet, B23c) gets `KeyBusy` too.
  - **Unchanged:** bids (a same-key repeat gets the first's decision, 0.13.20), the join (0.12.1), the sign-in and the
    sign-up (each already answers a repeat while one runs with 503 at once, as its description says). The
    conventions now also say what a join gets when another request of yours still uses its key (one on another
    route, or a join to another drop): it waits, about 2 s at most and before it touches the drop, then answers 422
    `VALIDATION` or 503 (as it always did; written down now). Until B21h the
    leave (`DELETE /drops/{dropId}/registrations`) and the top-up create may still make a repeat wait; the top-up's
    503 names B21h instead of B21e (D1, wording only).
  - **Sync 0.13.22.** In the generated marks table the root row's task becomes B21h (its change narrowed to the leave
    and the top-up).
- **Frontend (admin):** the same rule on `POST /admin/drops`, `POST /admin/drops/{dropId}/{action}` (publish, pause,
  resume, cancel: the request and the approval), `POST /admin/claims/{dropId}/attempts`, `PATCH /admin/claims/{dropId}`,
  `POST /admin/users/{userId}/test-credit` and `POST /admin/users/{userId}/sessions/revoke`: a second send with the key
  of one still running answers 503 at once instead of waiting and replaying. **A 503 here doesn't mean the first
  failed:** keep the key until an answer that isn't 503 (a test credit is still booked once with it; a fresh key
  would book another). Their 503 is `KeyBusy` (`POST /admin/drops` had none listed); so is the postpone's
  (`POST /admin/drops/{dropId}/postpone`, not built yet, B25).
- **Server (no client change):** each of these routes takes its key's lock without waiting
  (`pg_try_advisory_xact_lock`, the same lock space as before) as its first lock, before any row lock: consent,
  preferences, limits and the break took their row first until now. A ticked live join and a same-key consent or
  preferences no longer meet under the drop lock (found in B20b's review): the join waits for its key, if at all,
  before the drop.
- **Deploy order:** any.

**Retires:** nothing (020: nothing is built on it).

**Contract requests answered:** 020 in part (item 1 on these routes; the top-up's item 2 is B21h's, D1). Its status
stays accepted.

**Marks moved to B21h** (narrowed to the leave and the top-up; `python -m tools.contract_marks`). No B21e mark is left.
- **B21h** (changes later): `the contract` (a repeat while its key's first request runs answers 503 at once on the leave and the top-up too)

## 0.13.21 — 2026-11-29
Patch bump (after B21c's 0.13.20). B22c, part 3 of B22's split (29 Nov 2026; D1–D3 the owner's, at its plan gate):
**the T−15 reminder** (joint plan O21, A8, V9). Additive: no field or code goes, no golden file changes, no
migration.
- **Frontend (mini-app):**
  - **DROP_STARTING is written.** When a drop's reminder goes out (15 minutes before its `startAt`, within about
    5 s; after a worker restart up to 10 minutes before, never later), each player registered then gets one
    DROP_STARTING notice with `params {startAt}`, the drop's start: write the time from it, not a fixed "15
    minutes". It follows no switch (whatever `smsReminders` and `remindersEnabled` say). None for a player who
    joins after that moment, nor for one on a break or excluded.
  - **One reminder, the SMS 15 minutes before** (O21), to the players registered then whose `smsReminders` is
    on. Show "We'll text you 15 minutes before" only while it is on **and** the drop's `startAt` is more than 15
    minutes away: a later join gets no SMS and no DROP_STARTING. **There is no 1-minute reminder** (the PRD's
    push one waits for push and the reminder chips, phase 2).
  - **No OUTBID, reminder or DROP_STARTING while you are on a break or excluded** (checked when each is written
    or queued, and the SMS again when it is sent). A player back from a break gets the next OUTBID, not the
    ones before.
  - **Sync 0.13.21.** In the generated marks table the `Notification.type` DROP_STARTING row (B22c) goes.
- **Frontend (admin):** nothing.
- **Server (no client change):** the result SMS to the other players names the winner by the winning bid's
  handle, as `DropResult.winnerHandle` and WINNER_ANNOUNCED do. The 15-minute SMS no longer says "Top up now"
  (phase 1 has no top-up): "{product} drop starts in 15 min. Open DROP to be ready." A suspended or closed
  account gets no DROP_STARTING or OUTBID (as no SMS).
- **Deploy order:** any. A 0.13.20 worker writes no DROP_STARTING (the bell shows it once this one runs).

**Retires** (once the server answers 0.13.21): any client fallback for an unwritten DROP_STARTING.

**Contract requests answered:** none.

**Marks removed** (B22c): `Notification.type DROP_STARTING`. No B22c mark is left.

## 0.13.20 — 2026-11-29
Patch bump (after B22a's 0.13.19). B21c, part 1 of its split (29 Nov 2026, the owner's standing approval; part 2,
020's in-progress rule for every keyed route, is B21e): **the bid decision ceiling is enforced**, as 0.13.0
described it (joint plan A6). No field, status, `ErrorCode`, golden file or migration changes: only marks go and
one 503 cause is named. Not breaking.
- **Frontend (mini-app):**
  - **A bid is decided within `GET /config` `bid.decisionCeilingMs` (3000) of the server taking it up (before its
    session is checked), or answers 503 `INTERNAL` with `Retry-After`**, nothing charged or stored: retry it with
    the same Idempotency-Key, and it is decided afresh (or gets the key's stored decision, if another request with
    it was decided meanwhile). The bid's 503 description names this cause. No decision is begun after the ceiling,
    but when the server is overloaded the answer (201, 409 or 503) can reach you after it, usually within about
    2 s (the server waiting for a database connection, a slow statement, or another request with the same key):
    keep "Still checking your bid…" until the answer; a resend with the same key is always safe.
  - **A same-key repeat while the first is still running** (the live room's one resend after a lost answer) gets
    the first's decision, 201 or 409, once it is made; if the first was answered 503, the repeat is decided on its
    own. **020's bid question, answered: no.** Unlike 020's rule for the other routes (B21e), a bid's same-key
    repeat doesn't answer 503 at once: it waits, within its own ceiling, for the first's decision; like any bid it
    can itself answer 503, and its retry with the key then gets the stored decision.
  - **The top-up's 503** names B21e (D1, the owner's) instead of B21c for "a request with this Idempotency-Key is
    still in progress" (wording only; the top-up is unchanged).
  - **Sync 0.13.20.** In the generated marks table: the pendings of `POST /drops/{dropId}/bids` (B21c's; B20c's
    stays) and `Config.bid` go; the contract's B21c row becomes B21e.
- **Frontend (admin):** none.
- **Server (no client change):** the bid's transaction carries a `statement_timeout` from the time left, set by its
  first query (the key lookup: no extra round trip); a statement timeout (57014) is a 503, never a 500.

**Contract requests answered:** none in full (020 is B21e's; its bid question is answered above).

**Marks removed** (B21c): pending: `POST /drops/{dropId}/bids` (decided within 3 s or 503 with nothing stored (a
statement timeout on the bid)), `Config.bid` (the bid decision ceiling is enforced).

**Marks moved to B21e** (`python -m tools.contract_marks`):
- **B21e** (changes later): `the contract` (a repeat while its key's first request runs answers 503 at once on every keyed route)


## 0.13.19 — 2026-11-28
Patch bump (after B20b's 0.13.18). B22a, part 1 of B22's split (28 Nov 2026, the owner's standing approval): **the
notifications inbox** (joint plan A8, V9): `GET /me/notifications`, `POST /me/notifications/read` and
`Me.unreadNotifications`, declared in 0.13.0 and built now. Additive: no field or code goes, no golden file
changes. Migration 0019 (the inbox's own tables).
- **Frontend (mini-app):**
  - **The bell can use the server.** `GET /me/notifications` (newest `createdAt` first, pages of 50, `unread=true`,
    `unreadCount`) and `POST /me/notifications/read` (`{ids}` or `{all: true, upTo}`, Idempotency-Key, 204) are
    served; `Me.unreadNotifications` is now **required** (the same count as `unreadCount`).
  - **What the server writes today:** OUTBID (one per drop, updated in place and unread again, only while the
    drop runs; `params {handle, nextFeeSantim}`), PRIZE_WAITING (to the winner when the drop is awarded; no
    params), WINNER_ANNOUNCED (to the drop's other players only; `params {handle}`, the winning bid's handle as
    `DropResult.winnerHandle`) and DROP_CANCELLED (to each player of a cancelled drop; `params {amountSantim}`).
    No notice for a drop that ends without a winner, nor (until B25) for a drop the funding gate POSTPONED (it
    is refunded and ends; its SMS still goes). The other four types are marked (below) and not written yet.
  - **Request 023:** a DROP_CANCELLED notice carries `params.amountSantim`, that player's
    `DropResult.refundedSantim` (the money-copy `notifications.refund` needs no extra request per row). It is 0
    when nothing was paid (a free entry with no bids): leave the amount out of the text then.
  - **Notices arrive a few seconds after what they tell** (the worker writes them after the commit): an OUTBID
    within about 5 s of the bid, a result or cancel notice within about 5 s of the drop's end. Keep refetching on
    focus and every 60 s.
  - **`upTo`:** send the newest item of the inbox as the client last fetched it. An `upTo` that is unknown,
    someone else's or older than 90 days marks nothing (still 204). If `upTo` is an OUTBID updated since that
    fetch, its new `createdAt` counts.
  - **The cursor** carries the `unread` filter: pass it back with the same `unread`, or 422 `VALIDATION`.
  - **Marks share the `/me/*` write limit** (30 a minute per user, with consent, preferences and the rename):
    send one `{all: true, upTo}` when the inbox is viewed rather than one `{ids}` per row.
  - **Kept 90 days** from a notice's `createdAt` (an OUTBID's last update); older ones are no longer listed or
    counted.
  - **Sync 0.13.19.** In the generated marks table the B22 rows for the inbox go (`GET /me/notifications`,
    `POST /me/notifications/read`, `Notification`, `Me.unreadNotifications`); four value rows come
    (`Notification.type` DROP_STARTING: B22c, DROP_POSTPONED: B25, CLAIM_UPDATE and DEMO_CREDIT: B22b); the rest of
    B22 now reads B22b.
- **Frontend (admin):** nothing.
- **Server (no client change):** the inbox is its own table (not B10's SMS/push queue), written only by the worker
  from committed rows: OUTBID from the drop's committed bids (by seq: the bidder of a bid outbids the bidder
  before it), the result and cancel notices in the same transaction as B10's SMS fan-out for that drop. It holds
  a public handle and amounts, never a phone number or mask (a database check on its keys). Deleted after 90 days
  by an hourly job.
- **Deploy order:** migrate (0019), then the API and the worker. A 0.13.18 API doesn't serve the inbox routes (404)
  and its `Me` has no `unreadNotifications`, so the mini-app synced to 0.13.19 ships with the API or after it. A
  drop LIVE or PAUSED at the deploy gets its outbids so far on the worker's first pass (each user's newest, dated
  then); drops that ended before get no inbox rows.

**Retires** (once the server answers 0.13.19): any client fallback for the unbuilt inbox and tolerating `Me`
without `unreadNotifications`.

**Contract requests answered:** 023 (the refund on a DROP_CANCELLED notice).

**Marks removed** (B22a): `GET /me/notifications`, `POST /me/notifications/read`, `Notification`,
`Me.unreadNotifications`.

**Marked** (B22a): the `Notification.type` values not written yet (`python -m tools.contract_marks`).
- **B22b**: `Notification.type CLAIM_UPDATE`, `Notification.type DEMO_CREDIT`
- **B22c**: `Notification.type DROP_STARTING`
- **B25**: `Notification.type DROP_POSTPONED`

**Marks moved to B22b** (B22's split; `python -m tools.contract_marks`):
- **B22b**: `GET /me/drops`, `Preferences.homeChecklistHidden`, `PreferencesPatch.homeChecklistHidden`, `Me.phoneMaskedOwn`, `Me.verification`, `Me.stats`, `Me.onboarding`, `Me.pendingClaim`, `Me.handleChangeableAt`, `MyDropRow`
- **B22b** (changes later): `the contract` (a preferences patch that only turns notices and the mask off works without the current consent); `PATCH /me/preferences` (a patch that only turns these off works without the current consent); `Preferences` (smsReminders on by default for accounts not made by sign-up (sign-up sets it from its switch))

## 0.13.18 — 2026-11-28
Patch bump (after B21b's 0.13.17). B20b, part 2 of B20's split (28 Nov 2026, the owner's standing approval):
**the entry-fee tick, acknowledged once per account** (ADR-019 §2, ADR-003's amendment, joint plan A4). This
delivers the tick part of 0.13.0's approved breaking item ("The first join of an account needs the tick … else
409"): the body, the code and the `Me` field were declared in 0.13.0 and marked B20b since 0.13.13. Migration 0018
(`users.entry_fee_ack_at`); no golden file changes.
- **Frontend (mini-app):**
  - **Until the account has acknowledged once, every join answers 409 `ENTRY_FEE_ACK_REQUIRED`** unless it carries
    `{acknowledgeNonRefundable: true}`, **a free entry's too** (nothing is charged for it; the tick is about entry
    fees in general). The order: ALREADY_JOINED and replays, FLAG_OFF, JOIN_CLOSED, EXCLUDED, ON_BREAK, then
    `ENTRY_FEE_ACK_REQUIRED`, then INSUFFICIENT_FUNDS and LIMIT_REACHED_*. Show the tick while
    `Me.entryFeeAcknowledged` is false and on this 409 (the server decides, whatever `/me` said).
  - **Every account starts un-ticked**, the ones from before 0.13.18 too (no backfill): on staging that is every
    test account, except those `make seed` / `make seed-drop` registered in a seeded drop. Each is asked once.
  - **Only a join that registers (201) records the tick.** Any refused join records nothing (e.g.
    INSUFFICIENT_FUNDS, LIMIT_REACHED_*, a 503): its retry with the original key sends the body again (the top-up
    flow of A4b included). ALREADY_JOINED (200) records nothing. Refetch `/me` after a ticked 201 and after the
    409.
  - **The body is exact:** `{acknowledgeNonRefundable: true}` or no body (an empty one). `{}`, `false`, `null`,
    another field, or a body with another content type → 422 `VALIDATION` after the session (and before the
    drop is looked up: a 422 comes before a 404); JSON that can't be read → 422 `json_invalid` before the
    session, as everywhere.
  - **The body isn't part of the request for the Idempotency-Key** (a new exception in the root description): a
    retry with the same key gets the stored 201/200 with the body or without it. Sending it from a ticked account
    changes nothing. (The mock fingerprints the body in its replay and answers 404 before the body's 422; the
    server does neither. `use-join.ts` always resends the body it first sent, so nothing breaks live.)
  - **A busy account row is a 503 before the start too:** a join that records the tick never waits for the
    account's row (a login, consent, preferences write or rename in flight): it tries again twice, then 503 with
    `Retry-After`, nothing charged or stored, as a busy wallet. Handle it as every Retry-After 503.
  - **`Me.entryFeeAcknowledged` is required** (boolean; never false again once true).
  - **Sync 0.13.18.** In the generated marks table the three B20b rows go (`POST /drops/{dropId}/registrations
    body`, `ErrorCode.ENTRY_FEE_ACK_REQUIRED`, `Me.entryFeeAcknowledged`), so live mode starts sending the body
    (`sendsAck`). Until that sync, a 0.13.18 server refuses every un-ticked account's join with the 409 and the
    tick can't be sent (see the deploy order).
- **Frontend (admin):** nothing.
- **Server (no client change):** `users.entry_fee_ack_at` is set once, by the join that recorded it, at its time
  (the join's `registeredAt`), and a database guard refuses any change once set. An un-ticked join without the
  body is answered without the drop's lock, so it never queues with the drop's bids.
- **Deploy order:** migrate (0018), then the API. A 0.13.17 API ignores the join's body (it records nothing and
  refuses nothing), so the mini-app synced to 0.13.18 may ship first or together with the API. Between the API's
  deploy and that sync, un-ticked accounts can't join.

**Retires** (once the server answers 0.13.18): any client fallback for the unbuilt tick (the gate that kept the body
out of live mode), and tolerating `Me` without `entryFeeAcknowledged`.

**Contract requests answered:** none (the tick came from the joint plan, not a request).

**Marks removed** (B20b): `POST /drops/{dropId}/registrations body`, `ErrorCode` value `ENTRY_FEE_ACK_REQUIRED`,
`Me.entryFeeAcknowledged`. No mark names B20b; B20c's pending on the join stays.

## 0.13.17 — 2026-11-28
Patch bump (after B23d's 0.13.16). B21b, part 2 of B21's split (28 Nov 2026, the owner's standing approval): **the
bid log is for its players while a drop runs, `log.csv` is published once it ends** (ADR-019 §4, joint plan A6,
O5), and **`paused` says when the pause began and how much time was left** (request 005, A5). This delivers 0.13.0's
approved breaking items for the bid log; like B21a's, it lands with drop-frontend's V5 (the owner, 28 Nov 2026). No
operation, `ErrorCode`, golden file or migration changes.
- **Frontend (mini-app):**
  - **`GET /drops/{dropId}/bids` while LIVE or PAUSED needs a player:** no Authorization header → 401
    `UNAUTHENTICATED`; a header that doesn't verify (or an ended session) → 401; a suspended or closed account → 403
    `FORBIDDEN`; signed in without an ACTIVE registration in the drop → 403 `NOT_REGISTERED` (all problem+json). Send
    the session's bearer token with every bid log read while the drop runs. At every other status (SCHEDULED, and
    once the drop has ended) it is public as before: an Authorization header is verified but its answer discarded
    (even a bad one reads the log). `security` is `[{}, { bearer: [] }]`. The order: 422, 404, then 401, then 403
    `FORBIDDEN`, then 403 `NOT_REGISTERED`. **Any screen that reads a running drop's bid log** (the lobby, the fairness
    drop log, `apps/miniapp/src/features/fairness/drop-log.tsx`) shows it only to its players: 401 → sign in, 403
    `NOT_REGISTERED` → join (then read it with the token).
  - **`GET /public/drops/{dropId}/log.csv` answers 409 `INVALID_STATE` until the drop ends** (SCHEDULED, LIVE,
    PAUSED), for everyone, players too: the verifier's file is published once the drop is over. A drop that ended
    without starting (cancelled before its start, POSTPONED) gives the header alone, as before. Offer the CSV link
    only once the drop has ended (the fairness drop log offers it always today).
  - **WS `paused` carries `pausedAt` and `remainingMs`** (both required): when the pause began (the drop's time, never
    before its last bid, or its start before the first; as a snapshot's `pausedAt`) and the time left then, the drop's
    `deadlineAt` (snapshot, lobby) minus `pausedAt`, in ms. Show the clock frozen at `remainingMs` until `resumed`; a
    client that connects during the pause reads the same from its snapshot (or lobby) `deadlineAt - pausedAt`. After a
    database clock step back `pausedAt` can be a little later than the frame's `serverTime`: show `remainingMs`, don't
    derive the pause's age from `serverTime`.
  - **Request 005's rest, as the root description already says:** every time in every server message is RFC 3339 UTC
    with milliseconds (`YYYY-MM-DDTHH:MM:SS.mmmZ`; the contract still says `date-time`, without a pattern, so your
    hand-written fixtures keep validating), and a client may ping every `GET /config` `live.minPingIntervalMs` (2 s)
    or more, with a `sub` in every slot, without being closed 1008.
  - **Sync 0.13.17.** In the generated marks table the B21b rows go: `GET /drops/{dropId}/bids 401` and `403`,
    `GET /public/drops/{dropId}/log.csv 409`, `WS paused.pausedAt`, `WS paused.remainingMs` and both routes'
    pendings.
- **Frontend (admin):** the approval of a **resume** can answer 503 `INTERNAL` with `Retry-After` (already listed for
  `POST /admin/drops/{dropId}/{action}`) when the database clock stepped back behind the pause: nothing changed, the
  request stays PENDING; approve it again after `Retry-After`. The console doesn't read the public bid log.
- **Server (no client change):** a pause and a resume take the drop's time (`core.clock.bid_now`, B15): after a step
  back of the database clock a pause can't be stamped before the last bid (a resume would have given the step as
  extra time, or an earlier phase's reset), and a resume read while the clock is behind its pause is 503, retried by
  the admin (it was a 500; resumed at the pause, the next bids could take an earlier phase). Settings that
  would close a client pinging at `live.minPingIntervalMs` refuse to load, in every process (`GATEWAY_CLIENT_MSG_LIMIT`
  must fit a ping every interval through its window, one more for a late one, plus `GATEWAY_MAX_SUBSCRIPTIONS` subs).
- **Deploy order:** a `paused` sent by a gateway older than 0.13.17 (it trims the message to `reason`), or written by
  an API older than 0.13.17 before the deploy, lacks both new fields. Serve V5 only once the gateways run 0.13.17;
  until then a `paused` without `remainingMs` means `sub` again (the snapshot's `deadlineAt - pausedAt`), as the root
  description's "send sub again whenever one disagrees" allows. Deploy the API, then the gateways, as for 0.13.15.

**Retires** (once the server answers 0.13.17): 005's "while PAUSED show 'Paused' without a countdown" (show
`remainingMs` frozen); tolerating a `paused` without `pausedAt` / `remainingMs` (only for a server older than 0.13.17);
any anonymous or non-player read of a running drop's bid log, and any read of `log.csv` before the drop ends.

**Contract requests answered:** 005 (the paused fields, milliseconds and the client ping rule, its own alternative to a
heartbeat; its `you` after a snapshot and coalesced bids with `fromSeq` were in the contract since B08).

**Marks removed** (B21b): `GET /drops/{dropId}/bids 401`, `GET /drops/{dropId}/bids 403`,
`GET /public/drops/{dropId}/log.csv 409`, `WS paused.pausedAt`, `WS paused.remainingMs`; pending: `GET
/drops/{dropId}/bids` (players only while live; the optional bearer), `GET /public/drops/{dropId}/log.csv` (409 until
the end). No mark names B21b.

## 0.13.16 — 2026-11-28
Patch bump. B23d (the owner's standing approval, 27 Nov 2026; O16): **a winner whose account was made by phone types
the recipient's name at the claim**, as 0.13.0 described it (A7). `Claim` gains `nameEditable`, `detailsEditable`
and `confirmedAt`, all now **required**; `NAME_REQUIRED` and `NAME_LOCKED` are produced. No golden CSV or WS change.
Migration 0017 (`prize_claims` only).

- **`POST /awards/{dropId}/claim {contactPhone, recipientName?}`:**
  - **An account without a KYC name** (made by phone): its first call needs `recipientName` (3–60 Latin or Ethiopic
    letters, spaces and `. ' -`, starting with a letter: `GET /config` `claimName`). Missing → 422 `NAME_REQUIRED`
    (it was 422 `VALIDATION` "not taken yet" since 0.13.4); outside the rule, or `null` → 422 `VALIDATION`. A later
    call may send a new name (it replaces the typed one) or leave it out (it is **kept**: the description now says
    so; 0.13.0's "missing → NAME_REQUIRED" is the first call's).
  - **An account with a KYC name:** `recipientName` sent → 422 `NAME_LOCKED`, also the same name and on a later call
    (it was 422 `VALIDATION`, an unknown field). Without it, the KYC name is copied as before.
  - **The order of the checks**, for any account: the body's rules first (422 `VALIDATION`, also a `recipientName`
    outside `claimName` or `null`), then the state (from DELIVERY_AGREED on, and from `claimDeadline`, every call is
    409 `INVALID_STATE`, also with a missing or locked name), then the name (`NAME_REQUIRED` / `NAME_LOCKED`). So a
    KYC account that echoes a KYC name outside `claimName` gets `VALIDATION`, not `NAME_LOCKED`: don't send the
    name for a KYC account at all.
  - From DELIVERY_AGREED on the name can't be changed (the call desk has no route for it either; the contract said
    "only on the phone with the call desk" for both, which stays true for the number only).
  - A replay with the same Idempotency-Key and body returns the stored answer, with the name read now. The same key
    with another name is 422 `VALIDATION` (a different request). A body without `recipientName` hashes as before.
    A key stored before 0.13.16 replays with the three new fields filled from the claim as it is now.
- **`Claim`:**
  - `nameEditable`: the name is typed (also while UNCLAIMED for an account without a KYC name) and the details are
    editable. Always false for a KYC name. It now also says "not from `claimDeadline`" (0.13.0 said only "until
    DELIVERY_AGREED"): it implies `detailsEditable`.
  - `detailsEditable`: `POST …/claim` may still be called (UNCLAIMED, DETAILS_CONFIRMED, CALLING, CALLBACK_REQUESTED
    or UNREACHABLE, before `claimDeadline`), as of when the response was made.
  - `confirmedAt`: when the details were first confirmed; null while UNCLAIMED and for an award forfeited unclaimed.
    (Claims made before 0017 get the earlier of their round's start and their first call: dev and test data only.)
  - `recipientName`: null while UNCLAIMED for an account without a KYC name, and **null again 90 days after the claim
    ended**, when a typed name is deleted with `contactPhone` (a KYC name stays).
  - Every answer that carries `Claim` has them: `GET /awards/{dropId}`, `POST …/claim`, `POST …/callback`, and the
    call desk's `POST /admin/claims/{dropId}/attempts` and `PATCH /admin/claims/{dropId}`.
- **Privacy** (server, no client change): a typed name never goes into the audit log (its rows say `nameTyped` /
  `nameChanged`, booleans) or a log line (the logs' and Sentry's redaction treats `recipientName` /
  `recipient_name` as secret), and the Idempotency-Key's stored copy leaves it out.
- **`AdminClaimRow.recipientName`, `Config.claimName`, `idChecked` and `PATCH /admin/claims/{dropId}`'s
  DELIVERED line** (the ID is checked against the claim's `recipientName`): wording only.
- **Frontend:** sync 0.13.16.
  - E1 for an account without a KYC name (`GET /awards/{dropId}` `recipientName: null`, `nameEditable: true`)
    shows a name field checked with `Config.claimName`, and sends `recipientName`; E2/E3 offer "change name" while
    `nameEditable`, and the phone change while `detailsEditable`. Map 422 `NAME_REQUIRED` and `NAME_LOCKED`.
  - The generated marks table (`implemented.gen.ts`) loses B23d's six entries (the body field, the two codes, the
    three `Claim` properties) and the operation's pending change; no B23d mark is left.
  - Every `Claim` mock (`packages/api/src/mocks/areas/awards/fixtures.ts`) needs `nameEditable`, `detailsEditable`
    and `confirmedAt` (null while UNCLAIMED), or the typed fixtures and `mocks/contract.test.ts`'s `required` check
    fail.
  - The claim mock follows the order above: `VALIDATION` by `claimName`, then 409 from DELIVERY_AGREED on or past
    `claimDeadline`, then `NAME_REQUIRED` only on a phone account's first call without the name and `NAME_LOCKED`
    for a KYC account that sends one; the flags follow the status, the deadline and the name's source.
- **Frontend (admin):** nothing changes (the call desk shows `recipientName` as before).
- **Unchanged:** every money, bid and join rule; the claim's statuses and transitions; the call desk's routes.

**Retires** (once the server answers 0.13.16): treating `NAME_REQUIRED` as "the app can't claim this prize yet";
tolerating the three fields' absence (keep that only for a server older than 0.13.16).

**Deploy order:** migrate (0017), then the server. In between, the old server's claims still work: 0017 gives
`confirmed_at` the database clock by default, and every claim the old server makes is a KYC one. A server older
than 0.13.16 refuses `recipientName` (422 `VALIDATION`) and doesn't send the three fields, so send the name and
read them only once the server answers 0.13.16.

**Contract requests answered:** none (A7 is the agreement).

**Marks removed** (B23d): `POST /awards/{dropId}/claim body.recipientName`, `ErrorCode NAME_REQUIRED`, `ErrorCode
NAME_LOCKED`, `Claim.nameEditable`, `Claim.detailsEditable`, `Claim.confirmedAt`; pending: `POST
/awards/{dropId}/claim` (the recipient's name typed at the claim for phone accounts). No B23d mark is left.

## 0.13.15 — 2026-11-28
Patch bump (after B23e's 0.13.14). B21a, part 1 of B21's split (28 Nov 2026, the owner's standing approval; B21b:
the bid log for players only while live and `paused` with its times, B21c: the bid decision ceiling and 020's
in-progress rule): **the players-only live room**, as 0.13.0 described it (ADR-019 §3, joint plan A5). No
operation, `ErrorCode`, golden file or migration changes. This delivers 0.13.0's approved breaking items **no
spectators** (`POST /live/ticket` needs a session) and **the lobby** (a non-player's `sub` gets the drop's clock,
not the room). **B21 lands together with drop-frontend's V5:** the owner chose to merge B21a into backend `main`
now (28 Nov 2026) and deploy both together; today's spectator "Watch live" stops working against a backend at
0.13.15, and the mini-app's lobby code needs the `phase.kind` change below.
- **Frontend (mini-app):**
  - **`POST /live/ticket` needs a session:** without an Authorization header it answers 401 `UNAUTHENTICATED` (it gave
    a spectator ticket before); `security` is bearer only. A ticket minted before the deploy without a session closes
    its socket 4401: get a new ticket (signed in).
  - **`sub` depends on who you are and where the drop is:**
    - **registered in the drop** (any status): the room, unchanged: `snapshot`, your `you`, every `bid`,
      `registered` and lifecycle message;
    - **not registered, LIVE or PAUSED**: one **`lobby`** (`status`, `deadlineAt`, `pausedAt`, `phase {index,
      resetS}`, `nextPhaseAt`, `registeredCount`, `bidCount`, `joinOpen`; `seq` = the latest bid seq, `serverTime`),
      then **`lobby.tick`** (the same fields, at most one a second per drop, only when one changed for you) and the
      lifecycle messages. Never a `bid`, `registered` or `you`, and no snapshot while the drop runs; no bidder's
      handle or mask (until `closed` names the winner). The gap rule is for room subs only;
    - **not registered, SCHEDULED**: nothing in answer; `started` (then a `lobby`, and lobby messages from then
      on), `cancelled` and `postponed` only (no `registered`, no `phase.soon`);
    - **anyone, once the drop has ended** (AWARDED, NO_WINNER, CANCELLED, the old POSTPONED): its snapshot, with
      `isRegistered` false for someone who wasn't in it, then lifecycle messages only.
  - **Unasked lobby frames:** a lobby sub also gets a `lobby` it didn't ask for after `started` and after the
    server lost its event feed (then a snapshot instead if the drop ended meanwhile): replace what you hold, as
    after a sub. Apply `lobby` / `lobby.tick` in the order they arrive (each is stamped when it is sent).
  - **After joining, `sub` again** on the same socket for the room (the server doesn't move a lobby sub by itself).
  - **`lobby.tick` also comes with no bid:** when a phase is reached (`phase`, `nextPhaseAt`) and at 0:00 (`joinOpen`
    false). After `closed` or `cancelled` no more ticks: `sub` again for the ended drop's snapshot.
  - **`lobby.phase.kind` is not sent yet and is no longer required:** phases carry no kind until B26b, so it is
    marked (`x-task: B26b`) and the implemented view drops it from `required`, as with `Phase.kind` and WS
    `phase.kind`. The generated type changes (`packages/live/src/ws-types.ts`: `kind:` → `kind?:`), which breaks
    `apps/miniapp/src/features/drops/live-clock.tsx`'s `phaseKind: live.lobby.phase.kind` at compile time: show the
    lobby's phase by `index` (and its `resetS`) until B26b serves the kind.
  - **Sync 0.13.15.** In the generated marks table: `ws:lobby`, `ws:lobby.tick`, `ws:lobbyFields` and the pendings of
    `POST /live/ticket` and `ws:snapshot` go; every other B21 row becomes B21b or B21c (below);
    `ws:lobbyFields.phase.kind` (B26b) is new.
- **Frontend (admin):** none (the admin console doesn't use the live socket).
- **Server (no client change):** a lobby is rebuilt from the drop's shared snapshot at most once a second per drop per
  gateway process, and only after something on the drop's stream moved it or its clock reached a phase or 0:00; no
  new Redis traffic. Deploy the API before the gateways (an old API still mints spectator tickets, which a new
  gateway refuses).

**Contract requests answered:** none (005 is B21b's, 020 B21c's).

**Marks removed** (B21a): `WS lobby`, `WS lobby.tick`, `WS lobbyFields`; pending: `POST /live/ticket` (a session is
needed), `WS snapshot` (no snapshot of a SCHEDULED, LIVE or PAUSED drop for a sub that isn't registered).

**Marks moved to B21b and B21c** (`python -m tools.contract_marks`):
- **B21b**: `GET /drops/{dropId}/bids 401`, `GET /drops/{dropId}/bids 403`, `GET /public/drops/{dropId}/log.csv 409`, `WS paused.pausedAt`, `WS paused.remainingMs`
- **B21b** (changes later): `GET /drops/{dropId}/bids` (while LIVE/PAUSED: 401 without a session, 403 NOT_REGISTERED without a registration; security becomes an optional bearer); `GET /public/drops/{dropId}/log.csv` (409 INVALID_STATE until the drop ends)
- **B21c** (changes later): `the contract` (a repeat while its key's first request runs answers 503 at once on every keyed route); `POST /drops/{dropId}/bids` (decided within 3 s or 503 with nothing stored (a statement timeout on the bid)); `Config.bid` (the bid decision ceiling is enforced)

**Marked** (B26b): `WS lobbyFields.phase.kind` (and no longer required: a marked property can't be).
- **B26b**: `WS lobbyFields.phase.kind`

## 0.13.14 — 2026-11-28
Patch bump. B23e (the owner's standing approval, 27 Nov 2026): **the share page is served**, as A7 and request 013
asked. A share link is `https://<links.shareHost>/d/<code>`. It previews in messengers and sends people to the app.
No `ErrorCode`, golden CSV, WS or migration change.

- **New `GET /share/{code}`** (and `HEAD`; the new tag `share`, not for the app to call): the share host's ingress
  serves `/d/<code>` from it.
  - **A link-preview crawler**, known by its `User-Agent`, gets 200: an HTML page with Open Graph and Twitter tags
    from the drop's state and a link to the app. The tags give the product, its image, the start (Addis) and the
    entry fee while upcoming, "Live now" while LIVE or PAUSED, "ended" or "cancelled" after, never the winner.
  - **Everyone else** gets 302 to `https://<links.webHost>/drop?code=<code>` (canonical spelling), with no database
    read.
  - The API answers a path that isn't a code with a 404 HTML page, and a crawler's code with no published drop
    too. Through the share host a path that isn't code-shaped never reaches the API: the ingress answers it
    itself, as problem+json like its other own answers (404; 400 for a refused spelling, 403 for another method).
  - English. Nothing about the sharer or the visitor (O25). Through the share host, 200 and 302 are
    `public, max-age=60` and anything else `no-store`; every HTML answer carries `Vary: User-Agent`. 429 at the
    edge (a per-address limit of its own), 503 over the crawler reads' cap.
  - The copy is a draft for M6's copy review.
  - The contract's general rules name it: the share page's 404 is the one error that isn't problem+json, its 200 and
    302 join the cacheable answers, and its limit joins the ingress's.
- **`GET /drops/{dropId}/share`:**
  - `url` is now the share page, `https://<links.shareHost>/d/<code>` (it was `https://<links.webHost>/drop?code=`).
  - It gains `pattern: "^https://"` and 013's description. Staging and production serve exactly the share page; a
    development server's `SHARE_URL_TEMPLATE` is its own setting, and its default (and `.env.example`'s) is the
    share page, https. A `.env` copied before 0.13.14 still holds `http://localhost:3000/drop?code={code}`: change
    that line to `https://localhost:3000/d/{code}`, or delete it.
  - The operation stays deprecated, and `text` is unchanged.
- **`Config.links.shareHost`:** the share page is served, so its mark is gone. `GET /drops/by-code/{code}`'s wording
  says a share link opens the share page first.
- **Server and ingress** (no client change): the reference public ingress gains the share host's server
  (`/d/<code>` only), and now routes the phone login's exact paths (`POST /auth/otp/request`, `POST
  /auth/otp/verify`, `POST /auth/signup`, `POST /auth/logout`, `GET /handles/check`, `GET /handles/suggest`), which
  it answered 404 before (B16c security review MINOR 3). A hosted phone login needs this ingress.
- **Frontend:** sync 0.13.14.
  - Building links stays as it is (`https://<config.links.shareHost>/d/<code>`, F31).
  - The generated marks table loses B23e's two entries.
  - **`packages/api/src/mocks/contract.test.ts`' coverage of user-facing operations** (every GET/PUT/POST/PATCH/
    DELETE outside `/admin/` and `/webhooks/`, `toHaveLength(41)`) finds one more, `GET /share/{code}`. Leave the
    `share` tag (or `/share/`) out of that filter: the count stays 41, and no mock handler is wanted (its 404 is
    HTML, which the "answers outside the contract are problem+json" test would refuse).
  - The `GET /drops/{dropId}/share` mock's `url` (`https://drop.test/drop/?code=…`) already matches `^https://`; it
    should become `https://drop.test/d/<code>` to mirror the server.
  - `GET /share/{code}` is the share host's page, so the API client doesn't call it.
- **Deploy order:**
  1. The share host's DNS and TLS, and the ingress's share server (`DROP_SHARE_HOST`, `DROP_SHARE_READS_*`,
     `drop/tls_share.conf`: `infra/deploy/nginx/README.md`). Until step 2, a share link already shared (F31 builds
     them) reaches an API without `/v1/share/`: a `no-store` problem+json 404, nothing worse.
  2. Then this server, with `SHARE_URL_TEMPLATE=https://<SHARE_HOST>/d/{code}`. Staging and production refuse to
     start with any other template; it replaces B19a's `…/drop?code={code}`.
- **Unchanged:** nothing moves money, takes a lock or reads the clock. The app's own share copy and links are
  unchanged.

**Contract requests answered:** 013 (in-contract: the https share page, `url`'s pattern and description).

**Marks removed** (B23e): pending: `GET /drops/{dropId}/share 200`, `Config.links.shareHost`. No B23e mark is left.

## 0.13.13 — 2026-11-28
Patch bump. B20a, part 1 of B20's split (28 Nov 2026, the owner's standing approval; B20b: the entry-fee tick,
B20c: safer play off and the production guard): **join while live**, as 0.13.0 described it (ADR-019 §1–2, O3,
O31). No operation, `ErrorCode` or golden file changes; the new required fields are always sent. This delivers
0.13.0's approved breaking item **`JOIN_CLOSED` narrowed**. A client that offers join only while SCHEDULED keeps
working (it just never shows the live join); drop-frontend's live join into the room is **F14** (request 019, V4).
Two server orders change: FLAG_OFF now comes before JOIN_CLOSED (it was after), and an account already in the drop
gets 200 ALREADY_JOINED before JOIN_CLOSED, EXCLUDED and ON_BREAK (it was after JOIN_CLOSED).
- **Frontend (mini-app):**
  - **Joining is open until 0:00:** `POST /drops/{dropId}/registrations` is accepted while the drop is SCHEDULED
    from `registrationOpensAt` (also past `startAt` until the engine starts it) and while it is LIVE before
    `deadlineAt`. JOIN_CLOSED now means not open yet, PAUSED, CANCELLED, over, LIVE past `deadlineAt`, or a join
    that met the close at 0:00 (nothing charged). Show the join sheet on a live card while `joinOpen` is true.
  - **`DropSummary.joinOpen`** (list, by code, detail; required): joining is open now, on the server's clock. The
    join itself decides again, so a tap a moment before 0:00 can still be JOIN_CLOSED.
  - **The 409 order:** FLAG_OFF | JOIN_CLOSED | EXCLUDED | ON_BREAK | (B20b: ENTRY_FEE_ACK_REQUIRED) |
    INSUFFICIENT_FUNDS | LIMIT_REACHED_*. 0.13.0's text listed ON_BREAK before EXCLUDED; the server always checked
    EXCLUDED first, and the text now says so. An account already in the drop gets 200 ALREADY_JOINED before any
    of them, also once joining has closed.
  - **A live join's 503:** from the start time on, a join never waits for the wallet: it tries again twice within
    about 70 ms, then answers 503 `INTERNAL` with `Retry-After` (nothing charged or stored): retry with the same
    key. Before the start time the 50 ms wait stays.
  - **`maxBids`** (the ladder's length; required) on `MyDropState`, WS `snapshot` and `you`. NO_BIDS_LEFT comes at
    the ladder's length (a ladder can be shorter than 10). A late joiner starts at bid 1 and the ladder's first fee.
  - **WS `registered`** is also sent while LIVE, after a late join. After joining a live drop, `sub` again for
    `you`.
  - `DropDetail.registrationClosesAt` is only the start time now (joining doesn't close there).
- **Frontend (admin):** `AdminDropRow.registeredCount` and the live monitor's count can grow while a drop is LIVE,
  and a registration's `registeredAt` can be after the start (a late join).
- **Server (no client change):** a join from the start time on locks the drop `FOR UPDATE`, as a bid does, and
  queues in turn with the bids, the close and the start (a join before the start time keeps `FOR SHARE`); joins
  that are sure to fail (past 0:00, paused) are refused before any lock (ADR-012's amendment, CLAUDE.md rule 3).

**Contract requests answered:** 019, part (join while live; the phase kinds it relies on are B26b's).

**Marks removed** (B20a): `DropSummary.joinOpen`, `MyDropState.maxBids`, `WS snapshot.maxBids`, `WS you.maxBids`;
pending: `POST /drops/{dropId}/registrations` (joins while LIVE; JOIN_CLOSED narrowed; the check order),
`POST /drops/{dropId}/bids` (NO_BIDS_LEFT at the ladder's length), `DropDetail.registrationClosesAt`,
`WS registered`.

**Marks moved to B20b and B20c** (`python -m tools.contract_marks`):
- **B20b**: `POST /drops/{dropId}/registrations body`, `ErrorCode ENTRY_FEE_ACK_REQUIRED`, `Me.entryFeeAcknowledged`
- **B20c**: `PUT /me/limits 409`, `POST /me/break 409`
- **B20c** (changes later): `PUT /me/limits` (409 FLAG_OFF while safer play is off); `POST /me/break` (409 FLAG_OFF while safer play is off); `POST /drops/{dropId}/registrations` (no limit checks while safer play is off); `POST /drops/{dropId}/bids` (no ON_BREAK or LIMIT_REACHED_* while safer play is off)

## 0.13.12 — 2026-11-28
Patch bump. B24 (the owner's standing approval, 27 Nov 2026): **the ledger's presentation fields and filters** are
served, as 0.13.0 described them (A9). `LedgerEntry` gains `group`, `reference`, `dropCode`, `productName` and
`bidNumber`, all now **required** (nullable where they can be absent); `GET /wallet/ledger` takes `?group=` and
`?q=` on the existing cursor. `label` is unchanged (the fallback). No `ErrorCode`, golden CSV, WS or migration
change.

- **What each entry carries:**

  | type | group | reference | dropId, dropCode, productName | bidNumber |
  |---|---|---|---|---|
  | BID_DEBIT | BID | `DRP-7K2Q9-B04` | its drop | its number |
  | ENTRY_FEE_DEBIT | ENTRY | `DRP-7K2Q9-E` | its drop | null |
  | DROP_CANCEL_REFUND | REFUND | its bid's (`DRP-7K2Q9-B04`) | its bid's drop | its bid's |
  | ENTRY_FEE_REFUND | REFUND | `DRP-7K2Q9-E` | its drop | null |
  | DISPUTE_REFUND | REFUND | the debit's it gives back | the debit's drop | the debit's bid's, or null |
  | TOPUP_CREDIT | TOPUP | `TB-` + the order id's last 6 hex | null | null |
  | TEST_CREDIT | TOPUP | `DEMO-` + its ref's last 6 hex | null | null |
  | ADMIN_ADJUSTMENT | OTHER | `ADJ-` + the approval id's last 6 hex | null | null |

  References are upper case (`reference`'s pattern). A cancelled drop gives one DROP_CANCEL_REFUND per bid, each
  with its own bid's reference (fold them in the app). `TB-…` is given now, not only in phase 2 (no TOPUP_CREDIT
  exists while top-ups are off).
- **`dropId`** is now also set on a DISPUTE_REFUND (the drop of the debit it gives back); no route books one yet, so
  no client has seen a null there that changes.
- **`?group=`** keeps one group (`TOPUP | ENTRY | BID | REFUND | OTHER`); **`?q=`** (1–32 letters, digits or `-`,
  `^[A-Za-z0-9-]{1,32}$`) keeps the entries whose `reference` starts with it, ignoring case (`drp-7k2q9-b0` finds
  bids 1–9 of that drop, `drp-7k2q9-b1` bid 10). A **whole** drop code read as `GET /drops/by-code/{code}` reads it
  (`DR-7K2Q9`, `dr-7k2q9`, `7K2Q9`, `DR7K2Q9`, Crockford's look-alikes) finds that drop's entries (drop-frontend's
  answer, 28 Nov 2026); nothing else is searched: a partial code (`DR-7K`), a code with more after it
  (`DR-7K2Q9-B04`), a product name or an amount finds nothing. Pass both unchanged with the cursor; no entry is
  skipped or repeated across pages. An unknown `group`, an empty `q`, or a `q` with anything but letters, digits and
  `-` (a space inside, `%`, `_`, `#`, Ethiopic) is 422 `VALIDATION`: trimming isn't enough for a free-text box, so
  send only those characters, or show "no results" on that 422.
- **Frontend:** sync 0.13.12 (V10's Transactions screen reads these):
  - the generated marks table (`implemented.gen.ts`) loses the two parameters and the five `LedgerEntry` properties;
    no B24 mark is left, and **no marked query parameter is left in the contract**, so
    `packages/api/src/implemented.test.ts`'s marked-query case (`GET /wallet/ledger?group`, `"B24"`, and its "a marked
    query parameter is found whatever its value" test) needs a synthetic fixture, or goes;
  - every `LedgerEntry` mock (`packages/api/src/mocks/areas/wallet/`) needs all five fields (`dropCode`,
    `productName`, `bidNumber` null where the table says), or the typed fixtures and `mocks/contract.test.ts`'s
    `required` check fail;
  - **mock values must match the two new patterns** (`mocks/contract.test.ts` checks patterns with ajv):
    `reference` `^(DRP-[0-9A-HJKMNP-TV-Z]{5}-(E|B[0-9]{2})|(TB|DEMO|ADJ)-[0-9A-F]{6})$`, so a `TB-`/`DEMO-`/`ADJ-`
    tail is 6 **upper-case hex** characters (the demo fixture's `DEMO-7K2Q9A` in `mocks/areas/wallet/fixtures.ts`
    fails: `K` and `Q` aren't hex; e.g. `DEMO-7F2A9C`), and `dropCode` `DropSummary.code`'s `^DR-[0-9A-HJKMNP-TV-Z]{5}$`.
    `contract.test.ts`'s own `/^DEMO-[0-9A-Z]{6}$/` is looser than the contract;
  - the wallet mock should serve `group`, `q` (with the whole-code reading) and their 422s.

- **Frontend (admin):** nothing changes (the console has no ledger screen yet).
- **Unchanged:** every amount, balance and `label`; the cursor and its 422; the order (newest first by the wallet's
  version); `type`'s values; nothing moves money, takes a lock or reads the clock.

**Retires** (once the server answers 0.13.12): parsing `label` for the drop, the bid number or a reference;
tolerating the five fields' absence (keep the `label` fallback for a server older than 0.13.12).

**Deploy order:** server first. A server older than 0.13.12 ignores `group` and `q` (unknown query parameters) and
answers every entry, so filter only once the server answers 0.13.12.

**Contract requests answered:** none.

**Marks removed** (B24): `GET /wallet/ledger ?group`, `GET /wallet/ledger ?q`, `LedgerEntry.group`,
`LedgerEntry.reference`, `LedgerEntry.dropCode`, `LedgerEntry.productName`, `LedgerEntry.bidNumber`. No B24 mark is
left.

## 0.13.11 — 2026-11-27
Patch bump. B26a, part 1 of B26's split (27 Nov 2026, the owner's standing approval): **no hard stop, and "Last
call"** in the clock, as 0.13.0 described them (ADR-020, O4/O18). A drop has no maximum length: a bid sets
`max(current, now + reset)` and a resume `now + max(time left, reset)`, uncapped; the shortest reset is 10 s and the
default phases end in Last call (LAST 0:10 from 60 min). Every drop still ends: each player has at most `maxBids`
bids, so the bound is in bids, not time (ADR-020 §3), and each late joiner raises it (joins while LIVE: B20). **Three
golden CSVs are regenerated** (the owner, 27 Nov 2026: "Yes A"). No operation, `ErrorCode` or schema
shape changes. **Frontend:** sync 0.13.11 in V5a's PR (drop-frontend's **F37**, which waits for this half of B26;
`Phase.kind` and `maxDurationS: null` are B26b's):
- **A sync that must stop before this patch** (F23b's, to 0.13.10) takes drop-backend at `b35ab73` (0.13.10, main
  before B26a's merge): `CONTRACTS_SRC` at a checkout of that commit. Otherwise ship that sync and F37 as one PR:
  syncing 0.13.11 fails `core-ts`' and the mocks' golden tests until F37's changes are in.
- **golden:** `clock_cases.csv`, `phase_cases.csv` and `resume_cases.csv` (from `tools/gen_golden.py`): no hard
  stop, five default phases `[(0,300),(1200,180),(2100,60),(2700,30),(3600,10)]`. Columns are unchanged; the
  header comments no longer carry `max_duration_s=` (and `phase_cases.csv` now declares `phases=` before its old
  text). Rows: **clock 11 → 15, phase 9 → 11, resume 8 → 10**. `hard_stop_caps`, `hard_stop_with_pause`,
  `capped_at_hard_stop` and `capped_after_earlier_pauses` are gone; `final_late` moved to 59:59.999; new rows cover
  Last call and runs past the old 3 h stop; `phase_cases.csv`'s `10000000` row now expects phase 4, 10 s (was
  3, 30 s). `core-ts` drops `hardStop()` (its export too) and the `min(…)`; tests that parse `max_duration_s=` from
  a header, pin four phases or the old `phase_cases.csv` comment, or count rows need the new values; a mocks
  fixture that builds phases from `clock_cases.csv`'s header and appends LAST gets five phases already (and no
  `max_duration_s`);
- **`hash_chain_cases.csv` and `daily_root_cases.csv` are unchanged:** their drop keeps the four phases it was
  hashed with, `[(0,300),(1200,180),(2100,60),(2700,30)]` (`contracts/README.md`), not today's five defaults: pin
  those if a test reads it;
- the generated marks table (`implemented.gen.ts`) loses the three B26 `x-pending` entries below, and the other B26
  marks become **B26b**.

- **Frontend (mini-app):**
  - Nothing caps the countdown at 3 h of live time: read `deadlineAt` as sent (the live client already does).
  - A reset can be under 30 s in any phase (10 s minimum); `GET /config` `defaultDrop.phases` has five, the last
    LAST. Don't infer Last call from a short reset or from index 4: `kind` comes with B26b.
- **Frontend (admin):** admin create takes resets down to 10 s. 9 s → 422 `guardrail.reset_below_30s` ("a reset must be
  at least 10 s"; the type keeps its old name until B26b renames it with V14). `maxDurationS` is still required and
  range-checked (every `fromS` below it), but the clock ignores it: a drop runs past it. Resume's deadline is never
  capped.
- **Server (no client change):** migration 0016 drops `drops`' hard-stop CHECK (no replacement guard: pause and
  cancel, and B12a's drop-length alert before the pilot); `max_duration_s` stays, unused.
- Unchanged: every money, bid and join rule; the ladder; the genesis hash (`kind` is never hashed).

**Deploy order:** between drops (migration 0016 refuses while a drop is LIVE or PAUSED), the migration, then the
server, and no mixed server versions while a drop runs. No `minAppBuild` bump: no deployed client clamps the deadline
(the live client shows the server's `deadlineAt`; only the practice sim runs the clock maths), so the pairing with F37
is for the golden sync, not the runtime. **Don't roll the server back below 0.13.11 while a drop that ran past its old
stop (`startedAt + pausedTotalMs + maxDurationS`: the drop's own `maxDurationS`, which can be under 3 h) is LIVE or
PAUSED:** the older server refuses every bid and resume on it (a 500) until it ends; cancel it first. A client that
still clamps would show 0:00 at that drop's own `maxDurationS`.

**Contract requests answered:** none.

**Marks removed** (B26a): `POST /admin/drops/{dropId}/{action}` (pending: no safety stop: resume's deadline isn't
capped), `Config.defaultDrop` (pending: a fifth default phase, LAST 0:10 from 60 min), `WS resumed` (pending: no
safety stop: the deadline isn't capped). No B26 mark is left.

**Marks moved to B26b** (`python -m tools.contract_marks`):
- **B26b**: `Phase.kind`, `WS phase.kind`
- **B26b** (changes later): `DropDetail.maxDurationS` (always null); `AdminDropCreate` (phases take a kind (1–5 phases, the last FINAL or LAST); fromS and resetS get upper caps); `AdminDropCreate.maxDurationS` (removed: admin create refuses maxDurationS)

## 0.13.10 — 2026-11-27
Patch bump. B23a, part a of B23's split (the project-lead's split, the owner's standing approval, 27 Nov 2026):
**the Winners tab's list** (`GET /winners`) is served, as 0.13.0 described it, with a `503` it lacked (the
operation answered 404 until now, so no client relied on its responses). `Winner` keeps its 14 required fields;
its descriptions now say how each is read, and `code` gains `DropSummary.code`'s pattern. `deliveryPhotoUrl` is
always null until B23c. No `ErrorCode`, golden CSV or WS change. **Frontend:** sync 0.13.10:
- the generated marks table (`implemented.gen.ts`) loses `GET /winners` and `Winner`, gains
  `Winner.deliveryPhotoUrl` (pending B23c), and retags every other B23 mark to its part (below). Four tests pin
  what changes:
  - `packages/api/src/implemented.test.ts` uses `GET /winners` / `"B23"` as its marked-operation case: take another
    marked operation (e.g. `PUT /awards/{dropId}/photo-consent`, `"B23c"`, or `GET /me/drops`, `"B22"`);
  - `scripts/sync-contracts.test.mjs` pins `"GET /winners": "B23"` in `tables.operations`: the same;
  - `packages/api/src/mocks/areas/winners/operations.ts` declares errors `{422, 429}`: add `503: ["INTERNAL"]`, or
    `mocks/contract.test.ts`'s "exactly the ones the contract declares" fails;
  - `e2e/live-backend.smoke.ts` (F26a) expects the "Recent winners" region hidden against drop-backend: against a
    0.13.10 server with a won drop it shows;
- the winners mock (`mocks/areas/winners/handlers.ts`) should match a code **exactly**, read leniently (as
  `GET /drops/by-code/{code}`: `dr-7k2q9`, `7K2Q9`; today it matches any part of a code), trim `q`, and serve the
  422s and the 503 below and `deliveryPhotoUrl: null`.

**Retires** (once the server answers 0.13.10): the live-mode hiding of the winners sections (Home's "Recent
winners", the smoke test above): `GET /winners` answers. (F04a's strip from `GET /drops?status=results` is already
gone: F26a's Home reads `GET /winners`.)

**Deploy order:** the server and the public ingress first. The reference ingress is deny-by-default (ADR-017):
0.13.10's template routes `/v1/winners` (with the public log reads' per-address limit); an older ingress answers
its own 404, as an older server does. Home's strip hides on a failed read; F31's Winners tab should treat a 404 as
"not yet".

- **Frontend (mini-app):**
  - **`GET /winners?cursor&q=`** (public: an Authorization header is ignored, even one that doesn't verify): drops
    won (AWARDED, FULFILLED, FORFEITED), newest `closedAt` first, ties by `dropId` descending, pages of 20. Pass
    `nextCursor` back as `cursor` with the same `q`; null on the last page. A cursor is opaque: send it as given.
  - **`q`** (1–60 characters, trimmed; omit it rather than send an empty one): the product name (case-insensitive,
    any part of it; `%` and `_` match themselves) or the drop's code exactly, read as `GET /drops/by-code/{code}`
    reads it (`dr-7k2q9` and `7K2Q9` find `DR-7K2Q9`; part of a code finds nothing). It never searches a phone
    number or anything else about the winner (O23): label the box "product or code", and a phone-shaped query
    need not be sent (it finds nothing).
  - **`Winner`** reads as the drop's result (`GET /drops/{dropId}/result`): the same `code`, `closedAt`,
    `winnerHandle` (hashed with the winning bid: a later rename doesn't change it, where `DropSummary.winnerHandle`
    shows the current handle), `winnerBidsUsed`, `winnerSpentSantim` (entry fee + bid fees, before any refund) and
    `winnerPhoneMask` (only if the winner opted in, their current choice). The product's `productName`, `image`,
    `imageSmall` / `imageMedium` (**null** when the catalogue has none, where `Product` and `DropSummary.product`
    leave them out: BACKLOG's B19a NIT 5, said rather than aligned), `referencePriceSantim` and `category`, as
    `GET /drops/{dropId}` sends them.
  - **`deliveryPhotoUrl`** is always null until B23c (the photo and the winner's consent).
  - **422 `VALIDATION`** (with `errors[].loc` naming the parameter) for a malformed `cursor`, and for a `q` longer
    than 60 characters, empty after trimming, or holding a control or format character. **503** (`Busy`,
    `Retry-After: 1`) when the server's winners reads are at their cap or a read took too long: retry. **429** at
    the ingress: the public log reads' per-address limit now counts `GET /winners` too.
  - No delivery status on `Winner` (request 022 stays proposed: it publishes a winner's delivery state, a product
    call for the owner when a task needs it).
- **Frontend (admin):** nothing changes.
- **Server and ingress (no client change):** the reference ingress routes `GET /v1/winners` (per-address log-read
  limit, its error log at `emerg`: `?q=` is free text); the logs' and Sentry's redaction treats a `q=` value as
  secret.
- Unchanged: every money, bid and join rule; every other operation.

**Contract requests answered:** 011, part (the list; the photo consent is B23c's). After the split: 013 (the share
page) is B23e's, 017's receipts (`MyDropState.bids`; 0.13.9 said "B23's") are B23b's, 022 stays proposed.

**Marks removed** (B23a): `GET /winners`, `Winner`.

**Marks added** (B23a):
- **B23c** (changes later): `Winner.deliveryPhotoUrl` (set while the winner consents (PUT /awards/{dropId}/photo-consent))

**Marks moved to B23b–B23e** (`python -m tools.contract_marks`; no mark names B23 any more):
- **B23b**: `MyDropState.bids`, `MyBidReceipt`
- **B23c**: `PUT /awards/{dropId}/photo-consent`, `PATCH /admin/claims/{dropId} body.publicPhotoUrl`, `Claim.showDeliveryPhoto`
- **B23d**: `POST /awards/{dropId}/claim body.recipientName`, `ErrorCode NAME_REQUIRED`, `ErrorCode NAME_LOCKED`, `Claim.nameEditable`, `Claim.detailsEditable`, `Claim.confirmedAt`
- **B23d** (changes later): `POST /awards/{dropId}/claim` (the recipient's name typed at the claim for phone accounts)
- **B23e** (changes later): `GET /drops/{dropId}/share 200` (url is the share page, https://<shareHost>/d/DR-XXXXX with no query (no sharer id)); `Config.links.shareHost` (the share page is served)

## 0.13.9 — 2026-11-27
Patch bump. B19b, part 2 of B19's split (the owner, 27 Nov 2026): **the result's V2 fields and the bid log's order**
are served, as 0.13.0 described them. `DropResult` gains seven fields, all now **required** (nullable where they can
be absent); the bid log reads newest first. No `ErrorCode`, golden CSV or WS change. **Frontend:** sync 0.13.9:
- the generated marks table (`implemented.gen.ts`) loses the two parameters and the seven `DropResult` properties;
  no B19b mark is left. So `packages/api/src/implemented.test.ts`'s marked-query case
  (`GET /drops/{dropId}/bids?order`) needs another marked parameter (e.g. `GET /wallet/ledger?group`, B24);
- every `DropResult` mock (`packages/api/src/mocks/areas/drops/fixtures.ts`, `noWinner` included) needs all seven
  fields, `winnerPhoneMask: null` included, or the typed fixtures and `mocks/contract.test.ts`'s `required` check
  fail;
- the bids mock (`mocks/areas/bids/handlers.ts`) should serve `order=desc`, `beforeSeq` and the mix 422s below.

**Retires** (once the server answers 0.13.9): tolerating the seven fields' absence; F10b's "the day's hash can't be
shown" for a cancelled drop (`fairness-view.ts`'s `dayOf`: use `endedAt`); never sending `order` / `beforeSeq`.

**Deploy order:** server first. A server older than 0.13.9 silently ignores `order=desc` and `beforeSeq` (an unknown
query parameter) and answers oldest first, so read newest first only once the server answers 0.13.9.

- **Frontend (mini-app):**
  - **`GET /drops/{dropId}/result`** always sends (each one required):
    - `code`: the drop's code, as `DropSummary.code`.
    - `endedAt`: `closedAt` for a drop that closed (AWARDED, NO_WINNER, FULFILLED, FORFEITED); the time of the
      cancel for a drop cancelled after its start; **null** for POSTPONED and for a drop cancelled before its start.
      Its Africa/Addis_Ababa day is the daily root that holds `finalHash`, and it equals that root's
      `drops[].endedAt` for the drop (request 017: a cancelled drop's day hash can now be shown).
    - `winningBid {seq, handle, acceptedAt}`: the last bid, which won (`seq` = `totalBids`; `handle` as hashed with
      the bid, = `DropResult.winnerHandle`, so a later rename doesn't change it; `DropSummary.winnerHandle` shows the
      current handle since 0.13.8); null without a winner.
    - `bidderCount`: distinct bidders (accounts with at least one accepted bid); 0 without bids.
    - `winnerBidsUsed` (1–10) and `winnerSpentSantim` (entry fee + bid fees, the winner's own `mine.spentSantim`,
      before any refund: a later dispute refund isn't subtracted): null without a winner (NO_WINNER, CANCELLED,
      POSTPONED).
    - `winnerPhoneMask`: only if the winner opted in (`showMaskedPhone`), their **current** choice (an opt-out hides
      it at once, as on `PublicBid.phoneMask`); null otherwise and without a winner.
  - **`GET /drops/{dropId}/bids?order=desc`**: newest first, `beforeSeq` (exclusive) to page on with the last
    item's `seq`; omit `beforeSeq` for the newest page. A page shorter than `limit` reached the first bid.
    **422 `VALIDATION`** (with `errors[].loc` naming the parameter) for any `afterSeq` with `order=desc` (even
    `afterSeq=0`: `afterSeq`'s `default: 0` is for `order=asc`, so a client that fills in defaults must not send it
    with `desc`), for `beforeSeq` without `order=desc` (absent or `asc`), for an `order` other than `asc` / `desc`
    and for `beforeSeq` below 1. `order=asc` (the default) is unchanged.
- **Frontend (admin):** nothing changes. `DropResult.endedAt` is not `AdminDropReport.endedAt`: the public one is
  null for POSTPONED and for a drop cancelled before its start (no chain, so no daily root), where the report's is
  set.
- Unchanged: every money, bid and join rule; the log's rows and hashes; `winnerHandle`, `closedAt`, `totalBids`,
  `finalHash`, `mine` and `refundedSantim`.

**Contract requests answered:** 017, part (`DropResult.endedAt`); its receipts (`MyDropState.bids`) are B23's.

**Marks removed** (B19b): `GET /drops/{dropId}/bids ?order`, `GET /drops/{dropId}/bids ?beforeSeq`,
`DropResult.code`, `DropResult.endedAt`, `DropResult.winningBid`, `DropResult.bidderCount`,
`DropResult.winnerBidsUsed`, `DropResult.winnerSpentSantim`, `DropResult.winnerPhoneMask`. No B19b mark is left.

## 0.13.8 — 2026-11-27
Patch bump. B16e: **the handle rename** (`PATCH /me/handle`) is served, as 0.13.0 described it, with a 503 it
lacked (the operation answered 404 until now, so no client relied on its responses). Two `ErrorCode` values
(`HANDLE_CHANGE_TOO_SOON`, `HANDLE_LOCKED_LIVE`) and `Problem.nextChangeAt` are now sent. No other schema, golden
CSV or WS change. **Frontend:** sync 0.13.8:
- the generated marks table (`implemented.gen.ts`) loses `PATCH /me/handle`'s row, the two `ErrorCode` values and
  `Problem.nextChangeAt`, so `scripts/sync-contracts.test.mjs`'s check of that operation's tag (B16d or B16e,
  whichever sync it last took) goes: no B16e mark is left;
- the mocks' declared errors for `PATCH /me/handle` (`packages/api/src/mocks/areas/me/operations.ts`) need
  `503: ["INTERNAL"]`, or `mocks/contract.test.ts`'s "exactly the ones the contract declares" fails.

- **Frontend (mini-app):** **`PATCH /me/handle {handle}`** + Idempotency-Key, after consent (403
  `CONSENT_REQUIRED` before), in the `/me/*` writes' rate limit (429) → 200 `{handle, handleChangeableAt}`.
  - The rule is sign-up's (`Config.handle`): 422 `HANDLE_INVALID` with `reason`.
  - **409 `HANDLE_LOCKED_LIVE`** while you are registered in a LIVE or PAUSED drop, or in the minute before a
    SCHEDULED drop you joined starts (so a bid sent at the start never carries a handle given up a moment
    before). Earlier, a SCHEDULED or POSTPONED drop you joined doesn't lock it.
  - **409 `HANDLE_TAKEN`**: another account holds it ignoring case, or it is exactly your own handle (as
    `GET /handles/check` answers TAKEN).
  - **409 `HANDLE_CHANGE_TOO_SOON` with `nextChangeAt`** (date-time, always present with it): once per 30 days on
    the server's clock. The first rename after sign-up may come at once. **A change of case only of your own
    handle (`selam_42` → `Selam_42`) is a rename: the 30 days start** (the owner, 27 Nov 2026).
  - Order when several apply: the rule, LOCKED_LIVE, your own handle, TOO_SOON, another account's. A retry with
    the key of a 200 gets the stored 200 before any of them.
  - **503 + `Retry-After` (new on this operation):** you joined a drop while the rename ran, or the account was
    busy for a moment. Nothing changed: retry with the same key.
  - A replay with the same key returns the stored 200; the same key with another body is 422 `VALIDATION`. Errors
    aren't stored: a retry decides again.
  - Past bids keep the handle they were hashed with: the public log and a drop's bid list never change. New
    bids, the live room, `GET /me` and a drop's `winnerHandle` (read now, also for past drops) show the new
    handle, so a past drop's card can show the new handle and its bid history the old one. `Me.handleChangeableAt` is still B22's (marked): until then keep
    the 200's `handleChangeableAt`, or read `nextChangeAt` from a 409.
- **Frontend (admin):** nothing changes. Each rename is audited (`user.handle_changed`, the new and the old handle).
- Unchanged: every money, drop, bid and sign-up rule; reserved names and look-alikes come before launch (the owner,
  27 Nov 2026), and a handle given up by a rename is free for anyone at once.

**Contract requests answered:** none.

**Marks removed** (B16e): `PATCH /me/handle`, `ErrorCode HANDLE_CHANGE_TOO_SOON`, `ErrorCode HANDLE_LOCKED_LIVE`,
`Problem.nextChangeAt`. No B16e mark is left.

## 0.13.7 — 2026-11-27
Patch bump. B19a, part 1 of the split the owner approved (27 Nov 2026): **drop codes and the catalogue**. Every
drop has its code, `GET /drops/by-code/{code}` is served, links use `/drop?code=`, and products carry a category
and two image sizes, as 0.13.0 described them. The result fields and the bid log's order are B19b's, so their marks
now carry **B19b**. No golden CSV, `ErrorCode` or WS change. **Frontend:** sync 0.13.7.

**Retires** (once the server answers 0.13.7): the mini-app's fallbacks for a drop without `code` (building links
by id, no by-code lookup), for a product without `category`, and "every size is `image`" where the catalogue gives
the sizes. Keep reading `?id=` for links already sent.

**Deploy order:** pair this server deploy with drop-frontend's 0.13.7 sync. A mini-app on 0.13.6 or older opens no
new share link (they carry `?code=`, which it reads only once by-code is unmarked), and the server can no longer
send `?id=` links (`SHARE_URL_TEMPLATE` refuses `{drop_id}`). Keep the fallbacks above until the server's drop
reads answer with `code`.

- **Frontend (mini-app):**
  - **`DropSummary.code`** (so also `DropDetail`, every `GET /drops` item and admin create's 201) is always sent
    and now **required**: `DR-` + 5 Crockford base32 characters (`^DR-[0-9A-HJKMNP-TV-Z]{5}$`), given when the
    drop is made (a DRAFT has one), unique, never changed. Every drop made before 0.13.7 got one.
  - **`GET /drops/by-code/{code}`** answers as `GET /drops/{dropId}` (optional token → `isRegistered`, 401 for a
    bad token, the same caching). It reads the code case-insensitively, with or without `DR-` (`DR7K2Q9` too),
    with O read as 0 and I or L as 1. A DRAFT, an unknown code or anything that isn't a code (another length, U,
    other punctuation) is 404 `NOT_FOUND`, never 422 (the path's `minLength`/`maxLength` are gone: any string). Open a `/drop?code=` link with it. **Paths are logged:**
    send typed text only once it reads as a code (normalise it in the client), never a phone number or other
    text someone typed into the code box (the ingress masks a path that isn't code-shaped).
  - **Links:** `GET /drops/{dropId}/share`'s `url` is `<webHost>/drop?code=<code>` (was `/drop?id=<uuid>`): read
    `code` from the link; an old `?id=` link still opens with `GET /drops/{dropId}`. The share page is B23's.
  - **`Product.category`** and **`DropSummary.product.category`** (PHONE | TV | APPLIANCE | AIRTIME | OTHER) are
    always sent and **required**; every product made before 0.13.7 is OTHER. AIRTIME stays in the enum for the
    parked starter drop; no phase-1 product uses it. `referencePriceSantim` (nullable) on `Product` and on
    `DropSummary.product` was always sent and is now **required** on both.
  - **`imageSmall`** (160 px wide, WebP) and **`imageMedium`** (720 px wide, WebP) on `Product` and
    `DropSummary.product` (request 012): https URLs from DROP's catalogue, **left out when the catalogue has none**
    (show `image` then). The server doesn't resize or check the size.
  - **Caching:** the anonymous drop reads' errors (404, 422, 429, 5xx) are now `no-store`; only their 200s may be
    cached (`info.description`). Before 0.13.7 an anonymous 404 went out without `Cache-Control`. (A request with a
    token was `no-store` already.)
- **Frontend (admin):** admin create's 201 carries the new drop's `code` and its product's category and sizes.
  A replay of a create first sent before 0.13.7 returns its stored 201, without `code` or the product's category:
  read the drop again (`GET /drops/{dropId}` once it is published). Products still have no admin route (seed and
  SQL only, the owner, 27 Nov 2026); one comes as its own task if the console needs it. `AdminDropRow` has no
  `code` yet (ask for it if the console wants it).
- Unchanged: every money, bid and join rule; `DropStatus`'s V2 words (in its description since 0.13.0).
- **Server (no client change):** `SHARE_URL_TEMPLATE` takes `{code}` instead of `{drop_id}` (a deployment with the
  old placeholder refuses to start); migration 0015 (`drops.code`, `products.category`, `image_small`,
  `image_medium`).

**Contract requests answered:** 012 (built). 017's `endedAt` is B19b's.

**Marks removed** (B19a): `GET /drops/by-code/{code}`, `Product.imageSmall`, `Product.imageMedium`,
`Product.category`, `ProductCategory`, `DropSummary.code`, `DropSummary.product.imageSmall`,
`DropSummary.product.imageMedium`, `DropSummary.product.category`, `DropSummary.product.referencePriceSantim`,
`GET /drops/{dropId}/share 200` (pending: links use /drop?code=). No B19 mark is left.

**Marks moved to B19b** (`python -m tools.contract_marks`):
- **B19b**: `GET /drops/{dropId}/bids ?order`, `GET /drops/{dropId}/bids ?beforeSeq`, `DropResult.code`, `DropResult.endedAt`, `DropResult.winningBid`, `DropResult.bidderCount`, `DropResult.winnerBidsUsed`, `DropResult.winnerSpentSantim`, `DropResult.winnerPhoneMask`

## 0.13.6 — 2026-11-27
Patch bump. B16d: **support's session revoke** is served, as 0.13.0 described it. The owner split B16d (27 Nov
2026): the handle rename (`PATCH /me/handle`) is **B16e**'s now, so its marks carry B16e. No schema, `ErrorCode` or
WS change; no golden CSV changed. Nothing changes for the mini-app's behaviour; the admin console gets one
operation. **Frontend:** sync 0.13.6: the generated marks table (`implemented.gen.ts`) retags `PATCH /me/handle`
B16d → B16e and drops the revoke's row, so `scripts/sync-contracts.test.mjs`'s check of `"PATCH /me/handle":
"B16d"` needs the new tag.

- **Frontend (admin, V14):** **`POST /admin/users/{userId}/sessions/revoke {reason}`** + Idempotency-Key, roles
  SUPPORT and OPS (ADMIN, FINANCE and COMPLIANCE → 403), one admin: 204, empty. It ends every session of the user
  at once: their refresh tokens answer 401 from then on, their access tokens 401 on the next request, and their
  live sockets close with 4401 at the server's next session check (within about a minute). 204 also when the user
  has no live session. Audited with the admin, the `reason` and how many sessions it revoked (one past its
  90 days that was never revoked counts too). 404 `NOT_FOUND` for no
  such user, 422 `VALIDATION` for a `userId` that isn't a UUID or a `reason` shorter than 5, longer than 500 or
  holding personal data (a phone number, a long digit run, an email, a link), 503 + `Retry-After` when the
  account is busy for a moment (nothing changed; retry with the same key). A replay with the same key returns
  the stored 204 and ends nothing new; the same key with another reason or another user is 422. **A sign-in that
  completes while the revoke finishes, or after it, may keep its new session**: revoke again (whoever holds the
  number can sign in with a code, so a lost number needs its SIM blocked too).
- **Frontend (mini-app):** nothing changes. A revoked user's app sees what a refresh-token reuse already gives:
  401 on refresh (back to the phone login) and the socket's 4401.
- Unchanged: every money, drop, bid and handle rule; the WS schema.

**Contract requests answered:** none.

**Marks removed** (B16d): `POST /admin/users/{userId}/sessions/revoke`. No B16d mark is left.

**Marks moved to B16e** (`python -m tools.contract_marks`):
- **B16e**: `PATCH /me/handle`, `ErrorCode HANDLE_CHANGE_TOO_SOON`, `ErrorCode HANDLE_LOCKED_LIVE`, `Problem.nextChangeAt`

## 0.13.5 — 2026-11-27
Patch bump. B16a: **demo money**. Every new phone account starts with demo money where demo money is allowed, and
the admin console gets the user search and the test credit, both as B17 described them in 0.13.0. No schema,
`ErrorCode` or WS change; no golden CSV changed. For a client that follows 0.13.4, only the balance a new account
starts with and one label change, and two admin operations are served. **Frontend:** sync 0.13.5.

**Retires:** the mini-app's "a new account's balance is 0 after sign-up" (0.13.4) where `money.demo` is true, and
the admin console's "not built yet" for the user search and the test credit.

- **Frontend (mini-app):**
  - **`POST /auth/signup`** credits the new account demo money in its own transaction, where demo money is
    allowed (`GET /config` `money.demo` true: every deployment but production): a `TEST_CREDIT` entry, once per
    account, and a replay credits nothing again. The amount is a server setting, **ETB 1,000 by default, which is
    the balance cap**, so a new account's top-up room (`topupRoomSantim`) is 0 until it spends. In production a
    new account starts at 0, as before. The `x-pending` (B16a) is off. Its 409 may also be `FLAG_OFF` where the
    deployment's database refuses demo money (a misconfiguration the server refuses at start-up): nothing is made
    and the token stays usable.
  - **The `TEST_CREDIT` label** in `GET /wallet/ledger` is now **"Demo money"** (was "Test credit") in English
    and Afaan Oromo (which shows the English); the Amharic stays "የሙከራ ገንዘብ" for the copy review. `group` and
    `reference` stay B24's.
- **Frontend (admin, V14):** both operations as 0.13.0 describes them, roles OPS and FINANCE, one admin:
  - **`POST /admin/users/search {phone, reason}`**: the number in the body in any form `POST /auth/otp/request`
    takes, never in the URL; a 9–16 character `phone` that isn't an Ethiopian mobile is 422 `VALIDATION` with
    `reason: PHONE_INVALID` (any other bad body, a plain 422 `VALIDATION`). 200 `{user}`, or `user:
    null` when no account holds the number. Each search is audited with the admin, the `reason` and the matched
    user id (or none), never the number. Limited per admin (429 `RATE_LIMITED` + `Retry-After`).
  - **`POST /admin/users/{userId}/test-credit {amountSantim, reason}`** + Idempotency-Key: 200 `{entryId,
    balanceAfterSantim}`, a `TEST_CREDIT` entry ("Demo money"), audited. 409 `BALANCE_CAP` over the cap (nothing
    credited: **an account fresh from sign-up is already at the cap**), 409 `FLAG_OFF` where demo money isn't
    allowed (production), 404 `NOT_FOUND` for no such user, 422 for a reason with personal data, 503 + `Retry-After`
    when the balance is busy. A replay with the same key returns the stored answer.
- Unchanged: every drop, bid and other money rule; the WS schema.
- **Server (no client change):** the API's version is read from this file's `info.version` (B16c concurrency-clock
  MINOR 5), so a contract bump no longer edits `app/entrypoints/api.py`.

**Contract requests answered:** none.

**Marks removed** (B16a): `POST /auth/signup` (pending: the demo credit), `POST /admin/users/search`,
`POST /admin/users/{userId}/test-credit`. No B16a mark is left.

## 0.13.4 — 2026-11-26
Patch bump. B16c, part 1 of the split the owner approved (26 Nov 2026): **a new number makes its account**.
`POST /auth/signup`, `GET /handles/check` and `GET /handles/suggest` are served, and `GET /config` `flags.otpLogin`
is true where the phone login is served. The rename (`PATCH /me/handle`) and support's session revoke are B16d's,
so their marks now carry **B16d**. No golden CSV changed. The one tightening is on an operation no client calls
yet (sign-up's key, below), so nothing changes for a client that follows 0.13.3. **Frontend:** sync 0.13.4.

- **Frontend (mini-app):**
  - **`flags.otpLogin`** is true where the phone login is served: `OTP_LOGIN_ENABLED` (on by default), and outside
    dev and test builds only with a real SMS provider (B16b). Dev and e2e builds get `true` now: switch the entry
    to the phone login there. Where it is false, `/auth/otp/*` and `POST /auth/signup` answer 404. **A staging
    build on the telebirr mock still has no sign-in until B16b** (a real SMS provider); 0.13.3 said until B16c.
  - **`POST /auth/signup`** as 0.13.0 describes it: the sign-up token, a handle, `locale`, `smsReminders`,
    `isAdult: true` and `consentVersion` (`GET /config` `consent.currentVersion`) make the account, its consent and
    its session in one transaction (201 `Session`, `consentRequired` false). **Its `Idempotency-Key` must be a
    version-4 UUID** (`IdempotencyKeyV4`, as on verify): any other is 422 `VALIDATION`. A replay with the same key,
    token and body within 15 minutes answers 201 with a fresh session and revokes the first one's family, only while
    that family is live and the account ACTIVE; otherwise 400 `SIGNUP_TOKEN_INVALID`. The same key with another body
    is 422 `VALIDATION`. A failed sign-up (409 `HANDLE_TAKEN`, 422) stores nothing: the token stays usable and the
    same key may be retried with a new handle. A second sign-up with the same token while one runs answers 503 at
    once (retry with the same key). 404 where the phone login isn't served. **No demo credit at sign-up yet**
    (B16a): a new account's balance is 0 (an `x-pending` on the operation).
  - **The handle rule** (`GET /config` `handle`): 422 `HANDLE_INVALID` with `reason`, checked in this order:
    `TOO_SHORT` (< 3), `TOO_LONG` (> 16; more than 64 is a `VALIDATION`), `BAD_CHARACTERS` (anything but ASCII
    Latin letters, Ethiopic letters, ASCII digits and `_`, or a first character that isn't a letter; the server
    never trims or changes a handle), `MIXED_SCRIPTS`, `NOT_ALLOWED` (6 or more digits anywhere in the handle; the
    blocked-words list is empty for the demo, the owner's D1). Handles are unique ignoring case (409
    `HANDLE_TAKEN`). **The digit rule is tighter than 0.13.1's** (the owner, 26 Nov 2026): "no run of 6" let a
    number split by `_` through (`T09112_23344`), so it is now at most 5 digits in all, in the server and in
    `GET /config`'s `handle.pattern` (its lookahead is `(?!(?:[^0-9]*[0-9]){6})`). An input filter that reads the
    pattern follows; one that copied the rule should take the new one.
  - **The `handle` and `claimName` patterns in `GET /config` changed** (same rule, exact letters): Ethiopic letters
    are now exactly the assigned letters of the four Ethiopic blocks. The 0.13.1 ranges also let 51 unassigned code
    points through (U+1249, U+2D97, U+AB07 …), which no keyboard types but the bid log can't take. An input filter
    that reads the pattern needs no change; one that copied the ranges should take the new ones.
  - **`GET /handles/check`** and **`GET /handles/suggest`**: a `Signup-Token` header (a live, unused token; using it
    there doesn't use it up) or a session; an `Authorization` header is read first. 401 without either. Per client
    IP, then per token or user (429 `RATE_LIMITED`). Check: `reason` null when available, else the rule's reason,
    else `TAKEN` (another account holds it ignoring case, or it is exactly your own handle). Suggest: three
    different free handles that pass the rule (a Latin word, `_` and 2–4 digits, e.g. `Falcon_42`). Nothing is
    held. A suspended or closed account's session is 403 on both.
- **Admin console:** nothing yet (support's session revoke is B16d).
- Unchanged: every money, drop and bid rule; the WS schema.

**Contract requests answered:** none.

**Marks removed** (B16c): `POST /auth/signup`, `GET /handles/check`, `GET /handles/suggest`,
`ErrorCode SIGNUP_TOKEN_INVALID`, `ErrorCode HANDLE_TAKEN`, `ErrorCode HANDLE_INVALID`, `Problem.reason TOO_SHORT`,
`Problem.reason TOO_LONG`, `Problem.reason BAD_CHARACTERS`, `Problem.reason MIXED_SCRIPTS`,
`Problem.reason NOT_ALLOWED`.

**Marks added** (`python -m tools.contract_marks`):
- **B16a** (changes later): `POST /auth/signup` (the demo credit, where demo money is allowed, in the sign-up transaction)

**Marks moved to B16d** (`python -m tools.contract_marks`):
- **B16d**: `PATCH /me/handle`, `POST /admin/users/{userId}/sessions/revoke`, `ErrorCode HANDLE_CHANGE_TOO_SOON`, `ErrorCode HANDLE_LOCKED_LIVE`, `Problem.nextChangeAt`

## 0.13.3 — 2026-11-26
Patch bump. B16, part 1 of the split the owner approved (26 Nov 2026): **signing in with an SMS code** is served.
Sign-up, the handle routes, the rename and the admin session revoke are B16c's, so their marks now carry **B16c**.
No golden CSV changed. **Breaking only for a staging build on the telebirr mock** (below: its sign-in answers 404
until B16c); none runs today (the owner, 26 Nov 2026, so a patch). Nothing else changes for a client that follows
0.13.2. **Frontend:** sync 0.13.3.

- **Frontend (mini-app):** `POST /auth/otp/request`, `POST /auth/otp/verify` and `POST /auth/logout` are live, as
  0.13.0 describes them, with the 0.13.3 rules below. `GET /config` `flags.otpLogin` **stays false until B16c**
  serves sign-up (a new number's verify answers `PROFILE_REQUIRED` with a sign-up token that nothing takes yet), so
  dev builds keep today's entry until then; dev and e2e may call the three routes now. Both `/auth/otp/*` routes
  answer **404** where the phone login isn't served: `OTP_LOGIN_ENABLED` off (it is on by default), or a staging
  or production build whose codes would go to the test sink, which lists what it got (a real SMS provider, B16b,
  serves them there).
  - **Verify's `Idempotency-Key` must be a version-4 UUID** (random, RFC 4122 variant; parameter
    `IdempotencyKeyV4`): any other is 422 `VALIDATION`. The contract already asked for v4 from the client; on this
    route the key is half a credential.
  - The same key with the same phone and another code within the 2-minute replay window is 422 `VALIDATION` and
    **counts as a wrong try** (the replay is no way around the 3-try lock). A new code voids the last one's
    replay: a replay after asking for a new code is checked against the new code.
  - A second verify of the same number while one is running answers 503 `INTERNAL` with `Retry-After` at once.
  - **Code caps**, per number and client network (an IPv4 address or an IPv6 /64): 5 an hour and 10 in 24 hours,
    rolling; per number 20 in 24 hours whatever the network, except that a network with no code to the number in
    the last hour always gets one more, so a stranger can keep the owner out an hour at most; and per client IP and
    IPv6 site (/48). A repeat inside `resendAvailableAt` isn't counted. 429 `RATE_LIMITED` carries `Retry-After`;
    429 `OTP_LOCKED` carries `lockedUntil` and `Retry-After`. A 503 on request means the SMS couldn't be handed
    over: ask again after `Retry-After` (the request's 503 is written out, no longer the shared `Busy`).
  - **Verify budgets:** per client IP, per IPv6 site, and 6 checks of one number from one network in 10 minutes,
    whatever they answer (429 `RATE_LIMITED`): polling for someone's next code costs a stranger many networks.
  - `POST /auth/logout` may answer 503 (`Busy`, nothing changed).
  - **Sessions now slide 30 days with a 90-day cap** (O34): each refresh token lives 30 days, and a session ends 90
    days after its login at the latest (0.13.2: 7 and 30).
  - New accounts default to `locale: en` (O8), also the ones a telebirr login creates.
- **`POST /auth/telebirr`** (dev builds, phase 2): where `TELEBIRR_MODE` is mock it is served only by dev and test
  builds; staging answers **404** (ADR-018 Decision 1: no account without the SMS proof; the owner, 26 Nov 2026).
  **Breaking for a staging build on the mock:** it has no sign-in until B16c serves sign-up and turns `otpLogin` on,
  so demo on a dev build until then. A telebirr login matches on
  telebirr's open id only: if telebirr's number belongs to another account (one made by phone), it answers **403
  `FORBIDDEN`** and nothing is created or changed. A right code for a number held by an account a telebirr login made
  signs in to that account (the account is the number; ADR-018).
- Unchanged: every money, drop and bid rule; the WS schema.

**Contract requests answered:** none.

**Marks removed** (B16): `POST /auth/otp/request`, `POST /auth/otp/verify`, `POST /auth/logout`, `OtpVerifyResult`,
`Problem.triesLeft`, `Problem.lockedUntil`, `ErrorCode CHANNEL_UNAVAILABLE`, `ErrorCode OTP_LOCKED`,
`ErrorCode INVALID_CODE`, `ErrorCode CODE_EXPIRED`, `Problem.reason PHONE_INVALID`, and the `x-pending` entries
`the contract` (the session's 30-day sliding refresh and 90-day cap; the phone login's replay rule) and
`Preferences` (locale en by default for new accounts).

**Marks moved to B16c** (`python -m tools.contract_marks`):
- **B16c**: `POST /auth/signup`, `GET /handles/check`, `GET /handles/suggest`, `PATCH /me/handle`, `POST /admin/users/{userId}/sessions/revoke`, `ErrorCode SIGNUP_TOKEN_INVALID`, `ErrorCode HANDLE_TAKEN`, `ErrorCode HANDLE_INVALID`, `ErrorCode HANDLE_CHANGE_TOO_SOON`, `ErrorCode HANDLE_LOCKED_LIVE`, `Problem.nextChangeAt`, `Problem.reason TOO_SHORT`, `Problem.reason TOO_LONG`, `Problem.reason BAD_CHARACTERS`, `Problem.reason MIXED_SCRIPTS`, `Problem.reason NOT_ALLOWED`

## 0.13.2 — 2026-11-26
Patch bump. B18a: **paid bids only** (request 018, the owner's O36: no free bids, ever). The server never grants or
spends a free bid token; the token fields stay, deprecated since 0.13.0, with the fixed values they now always
carry. No golden CSV changed (the ladder, the clock and the limits are unchanged), no breaking change.
**Frontend:** sync 0.13.2. The eight B18a marks are gone, so live mode can rely on every value below.

- **Frontend (mini-app):** free tokens are never granted: **send `useFreeToken: false` or leave it out** (now
  optional; ignored; if sent it must be a boolean, else 422). True, false and absent with one Idempotency-Key are the
  same request. Every bid is paid from the balance at its ladder fee: `BidAccepted.paidWith` is always `BALANCE`
  (`FREE_TOKEN` stays in the enum for generated types, never sent), and with paid bidding off every bid answers 409
  `FLAG_OFF`, whatever `useFreeToken` says. A client still sending `useFreeToken: true` is now charged the ladder
  fee where 0.13.1 spent a token or answered `FLAG_OFF`. A key first used before 0.13.2 still matches the body it
  was sent with, and its replay returns the stored answer (which may say `FREE_TOKEN`: test data only).
  **Ignore `freeTokens`** on `Me`, `Wallet` and WS `you`: always `0`. WS `cancelled` and the cancel no longer give
  tokens back (none are used).
- **Frontend (admin):** **ignore the token report fields**: `AdminDropReport.tokenBids` and `tokenFaceValueSantim`
  are always `0`, and the monthly compliance CSV's `free_tokens` rows (`granted`, `used`, `expired`) stay, always
  `0` (request 018 item 6: kept, not removed). A drop with token bids from before 0.13.2 (test data only) counts
  them in `bids` but not in `balanceBids`, so don't check `bids = balanceBids + tokenBids`. The
  `FREE_TOKENS_ENABLED` flag is locked OFF in the database: it can't be turned on (show it as off, or not at all).
- Unchanged: every other bid rule, order and code; `GET /config` (it never carried a token flag).

**Contract requests answered:** 018 (in-contract: every item; the token fields go in a later major version).

**Marks removed** (B18a, all eight): `POST /drops/{dropId}/bids`, `Me.freeTokens`, `BidRequest.useFreeToken`,
`BidAccepted.paidWith`, `Wallet.freeTokens`, `AdminDropReport.tokenBids`, `AdminDropReport.tokenFaceValueSantim`,
`WS you.freeTokens`.

## 0.13.1 — 2026-11-25
Patch bump. B18 (part A of the split the owner approved, G1): `GET /config` is served, CORS and `X-Server-Time` are
on, and the 001 and 006 tidies. No golden CSV changed, no breaking change. **Frontend:** sync 0.13.1. B18's marks are
gone, so live mode and e2e can call `GET /config`; the paid-bids-only marks (request 018) now carry **B18a**, which
removes them in 0.13.2.

- **Frontend:** **`GET /config` is live** (C1, request 009). Read it at boot. `consent.currentVersion` is the
  version the server expects: compare it with the version of the rules text the app ships; equal, send it as
  `POST /me/consent`'s `version` (and `POST /auth/signup`'s `consentVersion`, B16); different, reload (the consent
  gate's rule: never record a version whose text the user wasn't shown). `consent.termsUrl` / `privacyUrl` give
  the links. Public: the Authorization header is ignored (an expired token still gets 200); `Cache-Control: public,
  max-age=60`, a strong ETag (`If-None-Match` → 304) and `Vary: Origin`. Where each value comes from is in the
  operation's description: `flags.otpLogin` is **false until B16** serves the phone login, `flags.telebirrLogin`
  true only where the real telebirr is wired (production, phase 2, or staging on telebirr's testbed; while both are
  false, where `TELEBIRR_MODE` is mock, dev and demo builds keep today's mock `POST /auth/telebirr`), `money.demo` true outside production, `flags.saferPlay` false (the safer-play setting, off in
  phase 1). `defaultDrop` holds today's terms: entry ETB 10, the ladder ETB 2–40, **four phases** (WARMUP 5:00 from
  0, HEATING 3:00 from 20 min, HOT 1:00 from 35, FINAL 0:30 from 45): "Last call" comes with B26, which lowers the
  minimum reset to 10 s (`x-pending` B26 on `Config.defaultDrop`). `handle` and `claimName` give the rules B16 and
  B23 enforce (patterns in `\uXXXX` ranges, valid with the `u` and `v` flags, so also as an HTML `pattern`).
  `bid.decisionCeilingMs` is enforced from B21 and the share page at `links.shareHost` is served from B23 (their
  `x-pending`): until B23, share with `GET /drops/{dropId}/share`'s url.
- **Frontend:** **`X-Server-Time` on every REST answer from the API** (request 010): epoch ms, the same database-clock
  estimate as the socket's `serverTime`, for countdowns outside the live room (the offset as with `pong`). **Never
  take the offset from `GET /config`**: it may come from the HTTP cache with a near-zero round trip and a time up to
  60 s old. Display only.
- **Frontend:** **CORS**: an exact-origin allowlist set per deployment (none by default; dev adds the app's local
  origin). Allowed: GET, POST, PUT, PATCH, DELETE with `Authorization`, `Content-Type`, `Idempotency-Key`,
  `Signup-Token`; no credentials. `Access-Control-Expose-Headers: Retry-After, X-Server-Time` on every API answer,
  errors included, so a mini-app on another origin reads `Retry-After` on 429 and 503 (request 010's auth point).
  `ETag` and `If-None-Match` are not CORS headers here: cross-origin, let the browser's cache revalidate `/config`.
  **The ingress's own answers** (its 400, 403, 404, 413, 429) carry neither header yet: cross-origin they look like
  a network failure (BACKLOG, B12b). The anonymous drop reads now send `Vary: Authorization, Origin`.
- **Frontend:** 001's tidy: shared responses `Unauthenticated` (401 on user operations: refresh once, re-send as it
  was), `AdminUnauthenticated` (401 on admin operations), `ConsentRequired` (403 CONSENT_REQUIRED | FORBIDDEN on the
  consent-gated writes) and `Forbidden` (403 FORBIDDEN, account suspended or closed), referenced wherever an
  operation's 401 or 403 said exactly that. The same statuses and schema as before: generated types may get new
  names. Other 401s and 403s stay inline: the optional-bearer reads (`GET /drops`, `/drops/{dropId}`,
  `/drops/{dropId}/result`: a token that doesn't verify → 401, call without one), admin roles, NOT_REGISTERED,
  AGE_RESTRICTED. The `Problem` response is no longer referenced; it stays (removing it would break a client
  that names it).
- **Frontend:** 006: `ws-events.schema.json` `$defs/base` declares `type` (a string), so ajv's `strictRequired` can
  be turned back on. With ajv `strict: true`, also `addKeyword` the four mark keywords (`x-implemented`, `x-task`,
  `x-pending`, `x-unimplemented-values`), since 0.13.0: unknown keywords fail to compile.
- **Frontend (admin):** `GET /config` `defaultDrop` is what the create form starts from; admin create still takes
  every term. Until B26 drop each phase's `kind` (admin create refuses unknown fields) and send `maxDurationS` (at
  most 10800, above the last `fromS`); until B25 send `minRegistrations`. The admin address doesn't serve `/config` (ADR-017: it serves `/admin/*` only): read it from the
  public address, like the console's other non-admin calls, whose allowlist then holds the console's origin too.
  Admin answers carry `X-Server-Time`; the admin process has its own allowlist (the console's origin only).

**Contract requests answered:** 001 (the shared responses), 006, 009, 010. 018 → B18a (0.13.2).

**Fixed:** the 0.13.0 notes said `Me.handleChangeableAt` [B16]; its mark (and the marks list) say B22.

**New marks** (what `/config` serves before its task enforces it):
- **B21** (changes later): `Config.bid` (the bid decision ceiling is enforced)
- **B23** (changes later): `Config.links.shareHost` (the share page is served)
- **B26** (changes later): `Config.defaultDrop` (a fifth default phase, LAST 0:10 from 60 min)

**Marks removed** (B18): `GET /config`, `Config`, `LocaleUrls`, `TextRule`, `the contract` (X-Server-Time on every
response; CORS with Retry-After and X-Server-Time exposed). **Re-tagged B18 → B18a**, unchanged otherwise:
- **B18a** (changes later): `POST /drops/{dropId}/bids` (useFreeToken optional and ignored; paidWith always BALANCE); `Me.freeTokens` (always 0); `BidRequest.useFreeToken` (optional and ignored); `BidAccepted.paidWith` (always BALANCE); `Wallet.freeTokens` (always 0); `AdminDropReport.tokenBids` (always 0); `AdminDropReport.tokenFaceValueSantim` (always 0); `WS you.freeTokens` (always 0)

## 0.13.0 — 2026-11-25
Minor bump (README rule: breaking while < 1.0). B17, the V2 contract, decided by the owner (`docs/v2-joint-plan.md`
§4, O12): **every phase-1 shape at once, before the server builds them.** Phase 1 is phone login and demo money;
telebirr login and top-ups are phase 2. The breaking items and deprecations below are the joint plan's §4, approved
by the owner as written (25 Nov 2026). No golden CSV changed (B26 moves `clock_cases.csv` and `phase_cases.csv` in a
0.13.x patch). **Frontend:** sync 0.13.0 once (V0) and build every V2 screen against mocks; gate live mode and e2e
on the marks below. **Coming from 0.12.1** (drop-frontend's last sync): read 0.12.2 and 0.13.0, and where two
entries differ the newer wins.

**The marks** (`openapi.yaml` info, `contracts/README.md`, `tools/contract_marks.py`). Read by drop-backend's tests
and drift tool and by drop-frontend:
- `x-implemented: false` with `x-task: <task>` on an operation, a response, a parameter, a request body, a property,
  a schema or a WS message: not built yet. A marked response property is optional until its task makes it
  required in a patch, so tolerate its absence. A marked operation answers 404 until then (except
  `POST /admin/drops/{dropId}/postpone`, which today's `/{action}` route answers 422 or 401). **Never send a marked
  request field or parameter to the real server**: bodies are exact (422), and an unknown query parameter is
  silently ignored (e.g. `order=desc` before B19).
- `x-unimplemented-values: {VALUE: <task>}` on an enum (`ErrorCode`, `Problem.reason`): values not produced yet.
- `x-pending: [{task, change}]` on what is served today and changes later (a rule, a tightening, a removal). The
  schema keeps today's shape (a removed request field stays, deprecated, until its task); the description gives the
  V2 rule and what holds "until" the task.
- Each task removes its marks in a patch (0.13.x) whose entry names the fallback it retires. The list of every mark
  with its task is at the end of this entry. drop-backend's tests compare the code with the contract **without** the
  marks (the implemented view), so a mark can't hide a field the server already sends.

**Breaking for the mini-app** (sync before the backend deploys B21; **B21 lands together with drop-frontend's V5**,
on both mains, because today's mini-app can't read lobby views):
- **Frontend:** **no spectators** (B21): `POST /live/ticket` needs a session (401 without one). `sub` to a drop you
  are registered in gives the room as today (plus `snapshot.maxBids`, B20); to a LIVE or PAUSED drop you aren't in,
  the new `lobby` message, then `lobby.tick` (at most once a second, only on change) and the lifecycle messages,
  never bids or `you`; to a SCHEDULED drop you aren't in, its lifecycle messages only (`started`, `cancelled`,
  `postponed`; after `started`, a `lobby`); to an ended drop, its snapshot as today. After a join, `sub` again. The
  lobby carries `pausedAt` for a paused clock. **The gap rule is for room subs only**: a lifecycle message whose seq is
  ahead of the last lobby seq is not a gap (WS root description).
- **Frontend:** **`JOIN_CLOSED` narrowed** (B20): a LIVE drop takes joins until its `deadlineAt` (`joinOpen` on the
  drop), decided under the drop's lock on the server's clock; a join that meets 0:00 is JOIN_CLOSED with nothing
  charged. Closed while PAUSED, CANCELLED or over. The join's 409 check order is FLAG_OFF → JOIN_CLOSED → ON_BREAK /
  EXCLUDED → ENTRY_FEE_ACK_REQUIRED → INSUFFICIENT_FUNDS → LIMIT_REACHED_*; ALREADY_JOINED and replays answer first.
  The first join of an account needs the tick: optional body `{acknowledgeNonRefundable: true}` (marked), else 409
  ENTRY_FEE_ACK_REQUIRED; `Me.entryFeeAcknowledged`. A live join can answer 503 + `Retry-After` (now declared): retry
  with the same key. A late join isn't in the public bid log or the day's root, like a join before the start (the
  chain covers bids only; request 019's question).
- **Frontend:** **the bid log while live** (B21, O5): `GET /drops/{dropId}/bids` while LIVE or PAUSED answers 401
  without a session and 403 `NOT_REGISTERED` without a registration; public before and after. `log.csv` answers 409
  `INVALID_STATE` until the drop ends (a drop cancelled before its start: the header alone).
- **Frontend:** **no hard stop** (B26, O4): `DropDetail.maxDurationS` is `[integer, null]` and deprecated (null from
  B26); a drop's last phase may reset to 0:10 ("Last call", `Phase.kind` LAST). Every drop still ends: each player has
  at most `maxBids` bids. Don't compute or show a maximum length; use `kind`, not the phase index (5 kinds; FINAL and
  LAST in red). Until B26 the server sends today's values (and core-ts keeps its clamp until V5a with B26's golden
  patch).
- **Frontend:** **safer play off in phase 1** (B20, O20): `PUT /me/limits` and `POST /me/break` answer 409
  `FLAG_OFF` while the server's setting is off, and joins and bids never answer `LIMIT_REACHED_*` or `ON_BREAK` then
  (spend is still counted; `EXCLUDED`, set by DROP operations, still applies). `GET /config` says
  `flags.saferPlay: false`: hide the limits, breaks, self-exclusion and the reality check (V11).
- **Frontend:** **postpone** (B25, O6): a postponed drop stays SCHEDULED with its new `startAt` and
  `postponedFromStartAt`; registrations and entries carry over, nothing is refunded. WS `postponed` carries `startAt`
  and `postponedFromStartAt` and no longer ends the drop: show the new countdown ("Moved to …"). POSTPONED stays in
  `DropStatus` (old drops) but is no longer produced; `GET /drops` lists a postponed drop under upcoming.

**New for the mini-app** (every one marked; the task in brackets):
- `GET /config` [B18]: flags, `money.demo`, consent (version and the per-locale terms and privacy URLs, request 009),
  the phone, OTP, handle and claim-name rules, `bid.decisionCeilingMs`, `live.minPingIntervalMs`, support, links,
  the default drop terms (with phase kinds, no `maxDurationS`) and `minAppBuild` (a cached build below it reloads).
  Public, `max-age=60` with an ETag. No `topup` block until phase 2 (the owner, plan D2), no safer-play keys (P5), no
  starter drop (O2).
- **Server time and CORS** [B18, request 010]: `X-Server-Time` (epoch ms) on every response; CORS for allowlisted
  origins with `Access-Control-Expose-Headers: Retry-After, X-Server-Time`.
- **Phone login** [B16]: `POST /auth/otp/request` (the same 202 whether or not the number has an account; voice →
  409 CHANNEL_UNAVAILABLE; 429 OTP_LOCKED with `lockedUntil`), `POST /auth/otp/verify` (never 401; `result`
  SIGNED_IN with a session or PROFILE_REQUIRED with a 15-minute single-use `signupToken`; 400 INVALID_CODE with
  `triesLeft`, CODE_EXPIRED; the 3rd wrong try locks the number 10 minutes), `POST /auth/signup` (`isAdult: true`,
  the 18+ tick, O9: no date of birth; consent in the same transaction; HANDLE_TAKEN, HANDLE_INVALID with `reason`),
  `GET /handles/check`, `GET /handles/suggest` (a `Signup-Token` header or a session), `PATCH /me/handle` (once per
  30 days, never while in a live drop), `POST /auth/logout` (an old, already rotated token ends its whole session,
  as reuse detection does). **A replay of verify or sign-up mints a fresh session and never re-sends a secret**
  (the Idempotency rule's new exception), only while the first session is live and the account active; the key
  is scoped to the number, never logged. A right code for a suspended or closed account → 403 `FORBIDDEN`, with no
  session and no token. The verify body is `{phone, code}` with 6 digits (`otp.codeLength`); the server redacts
  that `code` in its logs. Sessions slide 30 days with a 90-day cap.
  `Me.displayName` is nullable (a phone account has no KYC name). `POST /auth/telebirr` is phase 2.
- **Drops** [B19 unless named]: `code` (`DR-` + 5 Crockford), `GET /drops/by-code/{code}` (every link uses
  `/drop?code=`), `Product.imageSmall` / `imageMedium` (request 012), `category`, `referencePriceSantim` on
  summaries, `joinOpen` [B20], `postponedFromStartAt` [B25], `Phase.kind` [B26]; `DropStatus` carries the V2 words
  (upcoming, live, "result coming", paused, settled, no winner, cancelled).
- **Bids** [B21]: decided within `bid.decisionCeilingMs` (3 s) of arriving, or 503 with nothing stored; a same-key
  repeat while the first runs gets its decision. **Every keyed route:** a repeat while the first request runs answers
  503 + `Retry-After` at once (request 020; the top-up 503 says so). The bid log: `order=asc|desc` and `beforeSeq`
  [B19]. `MyDropState.maxBids` [B20], `MyDropState.bids` (receipts, request 017) [B23].
- **Results** [B19]: `DropResult.code`, `endedAt` (request 017, optional until built), `winningBid`, `bidderCount`,
  `winnerBidsUsed`, `winnerSpentSantim`, `winnerPhoneMask` (only if the winner opted in). No end reason (every drop
  ends on the clock); NO_WINNER entries aren't refunded (O7).
- **Winners, claim, share** [B23]: `GET /winners` (request 011, with A7's names: `imageSmall`, `imageMedium`,
  `deliveryPhotoUrl`; forfeited wins listed; no phone search); the claim's `recipientName` for phone accounts
  (NAME_REQUIRED, NAME_LOCKED), `nameEditable`, `detailsEditable`, `confirmedAt`, `showDeliveryPhoto`;
  `PUT /awards/{dropId}/photo-consent`; the share page `https://<shareHost>/d/<code>` (Open Graph, no sharer's name,
  302 to the app; request 013) becomes `GET /drops/{dropId}/share`'s `url`.
- **drop-frontend's last three, folded in before the sync:** `MyDropRow.mine.maxSpendSantim` [B22]; sign-up takes
  `smsReminders` (the A4 switch, O14: drop-start SMS reminders, on in the app by default) instead of
  `newDropAlerts`, which starts off and is changed from Me [B16]; **`GET /drops/{dropId}/share` is deprecated**
  (kept, working, optional): the app builds `https://<links.shareHost>/d/<code>` itself, so signed-out visitors can
  share too.
- **Me and the inbox** [B22]: Me `phoneMaskedOwn` (your last 3 digits), `verification`, `stats`, `onboarding`,
  `pendingClaim`, `entryFeeAcknowledged` [B20], `handleChangeableAt` [B22], `unreadNotifications`; `GET /me/drops`
  (Active / Finished); `GET /me/notifications` and `POST /me/notifications/read` (OUTBID one per drop, updated in
  place; DROP_POSTPONED with the new and the old start; 90 days); `homeChecklistHidden`; drop-start SMS reminders on
  by default (one, 15 minutes before).
- **Ledger** [B24]: `LedgerEntry.group`, `reference`, `dropCode`, `productName`, `bidNumber`; `?group=` and `?q=`
  (a reference prefix). `label` stays as the fallback.
- **Copy:** the hidden-number line is "Verified · number hidden" (O15; WS `bidRow.phoneMask`, `showMaskedPhone`).
- **Masks have a pattern** (`+251 9•• ••• •42`; your own `phoneMaskedOwn` shows 3 digits): every mask field,
  `PublicBid.phoneMask`, the WS `phoneMask` / `leaderPhoneMask` and `Me.phoneMasked` included (the server already
  sends that form).
- **Withdrawing is never consent-gated:** `PUT /awards/{dropId}/photo-consent {show: false}` [B23] and a
  `PATCH /me/preferences` that only turns notices or the mask off [B22] work without the current rules version.
- **Server time and CORS** allow the request headers `Authorization`, `Content-Type`, `Idempotency-Key` and
  `Signup-Token`; `X-Server-Time` is the same clock as the socket's `serverTime`.
- **New `ErrorCode`s** (marked): CHANNEL_UNAVAILABLE, OTP_LOCKED, INVALID_CODE, CODE_EXPIRED, SIGNUP_TOKEN_INVALID,
  HANDLE_TAKEN, HANDLE_INVALID, HANDLE_CHANGE_TOO_SOON, HANDLE_LOCKED_LIVE [B16], ENTRY_FEE_ACK_REQUIRED [B20],
  NAME_REQUIRED, NAME_LOCKED [B23]. `Problem.reason` is one field whose values are documented per code
  (LADDER_INVALID's, HANDLE_INVALID's, PHONE_INVALID); new Problem fields `triesLeft`, `lockedUntil`,
  `nextChangeAt`.

**Deprecated** (removed only in a major bump): `BidRequest.useFreeToken` (send `false`; B18 makes it optional and
ignored), `BidAccepted.paidWith = FREE_TOKEN` (never sent from B18), `freeTokens` on Me, Wallet and WS `you`
(always 0 from B18), `AdminDropReport.tokenBids` and `tokenFaceValueSantim` and the compliance CSV's `free_tokens`
rows (kept, always 0 from B18), `GET /drops/{dropId}/share`'s `text`, `maxDurationS`, `minRegistrations` (paid bids
only, request 018; no hard stop; no funding gate).

**Admin console**
- **Frontend (admin):** **no hard stop and no funding gate**: admin create's phases take a `kind` (1–5 phases, the
  last FINAL or LAST) and resets down to 10 s [B26]; `maxDurationS` [B26] and `minRegistrations` [B25] stay required
  until their tasks, deprecated, and are then refused, and B26 makes `kind` required in admin create. Both are
  request changes in a patch: the admin console's V14 lands with B25 and B26 (send the old fields until then).
- **Frontend (admin):** a phone account's winner has no KYC name before B23: `AdminClaimRow.recipientName` is
  nullable, and the ID check matches the claim's `recipientName`.
  `GET /config` `defaultDrop` is the default to start from.
- **Frontend (admin):** `POST /admin/drops/{dropId}/postpone {startAt, reason, approvalId?}` [B25]: **two
  different admins** (the owner, 25 Nov 2026), as pause and cancel: 202 with a PENDING `AdminApproval` (its new
  `startAt`; `action` gains `postpone`), then another admin's approval with the same `startAt` → 200. SCHEDULED
  only, any later date, entries carry over, every registrant told; `reason` audited, not shown to users. Publish
  stops waiting for the T−30 gate with B25. `AdminDropRow.postponedFromStartAt` [B25].
- **Frontend (admin):** users [B16, B16a]: `POST /admin/users/{userId}/sessions/revoke {reason}` (SUPPORT, OPS;
  live sockets close within about a minute), `POST /admin/users/search {phone, reason}` (a read, no
  Idempotency-Key; the number in the body only; audited with the reason and the match; OPS, FINANCE; rate limited),
  `POST /admin/users/{userId}/test-credit {amountSantim, reason}` (OPS, FINANCE; demo money; refused in production).
  The `reason` fields go beyond the joint plan's A2/A3 (the security review): audited, no personal data.
- **Frontend (admin):** the claim's `publicPhotoUrl` [B23], separate from `proof.photoUrl` (never published).
- **Frontend (admin):** the token report fields are deprecated (always 0 from B18). Products have no admin route yet
  (seed only): B19 adds one in an additive patch if the console needs the image sizes and category before then.

**Contract requests, answered by number** (drop-frontend's `docs/contract-requests`):
001 done (its shared 401/403 responses are tidied in B18) · 002, 003, 004, 007, 016 done in earlier versions ·
005 → B21 (`paused.pausedAt`, `paused.remainingMs`, times with ms; a 2 s ping rule instead of a heartbeat;
`snapshot.pausedAt` and `bid.fromSeq` exist since 0.6.0) · 006 → B18 (`$defs/base.type`; `shortfallSantim` already
has `minimum: 1`) · 008 moot (no free tokens, no returns) · 009 → B18 (`/config` `consent`, instead of a Session
field) · 010 → B18 (`X-Server-Time`, the CORS expose headers) · 011 → B23 (`GET /winners`, A7's field names) · 012 →
B19 (`imageSmall`, `imageMedium`) · 013 → B23 (the https share page) · 014 → phase 2, with telebirr top-ups · 015 →
waits with safer play (P5): no reality check in 0.13.0 · 017 → B23 (`MyDropState.bids`) and B19 (`DropResult.endedAt`,
optional until built) · 018 → B18 (paid bids only: the deprecations above) · 019 → B20 (join while live; the phase
kinds it relies on: B26) · 020 → B21 (the in-progress rule, written above for every keyed route).

**Fixed:** `AdminDropReport.registrations` and `costCountedSantim` had a description that a comma cut short (the
schema read part of it as a property name).

**Every mark and its task** (`python -m tools.contract_marks` prints these; a test checks each mark is listed):

*Not built yet* (`x-implemented: false`, `x-unimplemented-values`):
- **B16**: `POST /auth/otp/request`, `POST /auth/otp/verify`, `POST /auth/signup`, `POST /auth/logout`, `GET /handles/check`, `GET /handles/suggest`, `PATCH /me/handle`, `POST /admin/users/{userId}/sessions/revoke`, `ErrorCode CHANNEL_UNAVAILABLE`, `ErrorCode OTP_LOCKED`, `ErrorCode INVALID_CODE`, `ErrorCode CODE_EXPIRED`, `ErrorCode SIGNUP_TOKEN_INVALID`, `ErrorCode HANDLE_TAKEN`, `ErrorCode HANDLE_INVALID`, `ErrorCode HANDLE_CHANGE_TOO_SOON`, `ErrorCode HANDLE_LOCKED_LIVE`, `Problem.triesLeft`, `Problem.lockedUntil`, `Problem.nextChangeAt`, `Problem.reason TOO_SHORT`, `Problem.reason TOO_LONG`, `Problem.reason BAD_CHARACTERS`, `Problem.reason MIXED_SCRIPTS`, `Problem.reason NOT_ALLOWED`, `Problem.reason PHONE_INVALID`, `OtpVerifyResult`
- **B16a**: `POST /admin/users/search`, `POST /admin/users/{userId}/test-credit`
- **B18**: `GET /config`, `Config`, `LocaleUrls`, `TextRule`
- **B19**: `GET /drops/by-code/{code}`, `GET /drops/{dropId}/bids ?order`, `GET /drops/{dropId}/bids ?beforeSeq`, `Product.imageSmall`, `Product.imageMedium`, `Product.category`, `ProductCategory`, `DropSummary.code`, `DropSummary.product.imageSmall`, `DropSummary.product.imageMedium`, `DropSummary.product.category`, `DropSummary.product.referencePriceSantim`, `DropResult.code`, `DropResult.endedAt`, `DropResult.winningBid`, `DropResult.bidderCount`, `DropResult.winnerBidsUsed`, `DropResult.winnerSpentSantim`, `DropResult.winnerPhoneMask`
- **B20**: `PUT /me/limits 409`, `POST /me/break 409`, `POST /drops/{dropId}/registrations body`, `ErrorCode ENTRY_FEE_ACK_REQUIRED`, `Me.entryFeeAcknowledged`, `DropSummary.joinOpen`, `MyDropState.maxBids`, `WS snapshot.maxBids`, `WS you.maxBids`
- **B21**: `GET /drops/{dropId}/bids 401`, `GET /drops/{dropId}/bids 403`, `GET /public/drops/{dropId}/log.csv 409`, `WS paused.pausedAt`, `WS paused.remainingMs`, `WS lobbyFields`, `WS lobby`, `WS lobby.tick`
- **B22**: `GET /me/drops`, `GET /me/notifications`, `POST /me/notifications/read`, `Preferences.homeChecklistHidden`, `PreferencesPatch.homeChecklistHidden`, `Me.phoneMaskedOwn`, `Me.verification`, `Me.stats`, `Me.onboarding`, `Me.pendingClaim`, `Me.handleChangeableAt`, `Me.unreadNotifications`, `MyDropRow`, `Notification`
- **B23**: `POST /awards/{dropId}/claim body.recipientName`, `PUT /awards/{dropId}/photo-consent`, `GET /winners`, `PATCH /admin/claims/{dropId} body.publicPhotoUrl`, `ErrorCode NAME_REQUIRED`, `ErrorCode NAME_LOCKED`, `MyDropState.bids`, `Claim.nameEditable`, `Claim.detailsEditable`, `Claim.confirmedAt`, `Claim.showDeliveryPhoto`, `MyBidReceipt`, `Winner`
- **B24**: `GET /wallet/ledger ?group`, `GET /wallet/ledger ?q`, `LedgerEntry.group`, `LedgerEntry.reference`, `LedgerEntry.dropCode`, `LedgerEntry.productName`, `LedgerEntry.bidNumber`
- **B25**: `POST /admin/drops/{dropId}/postpone`, `DropSummary.postponedFromStartAt`, `AdminDropRow.postponedFromStartAt`, `AdminApproval.action postpone`, `AdminApproval.startAt`, `WS postponed.startAt`, `WS postponed.postponedFromStartAt`
- **B26**: `Phase.kind`, `WS phase.kind`

*Changes later* (`x-pending`):
- **B16** (changes later): `the contract` (the session's 30-day sliding refresh and 90-day cap; the phone login's replay rule); `Preferences` (locale en by default for new accounts)
- **B18** (changes later): `the contract` (X-Server-Time on every response; CORS with Retry-After and X-Server-Time exposed); `POST /drops/{dropId}/bids` (useFreeToken optional and ignored; paidWith always BALANCE); `Me.freeTokens` (always 0); `BidRequest.useFreeToken` (optional and ignored); `BidAccepted.paidWith` (always BALANCE); `Wallet.freeTokens` (always 0); `AdminDropReport.tokenBids` (always 0); `AdminDropReport.tokenFaceValueSantim` (always 0); `WS you.freeTokens` (always 0)
- **B19** (changes later): `GET /drops/{dropId}/share 200` (links use /drop?code=)
- **B20** (changes later): `PUT /me/limits` (409 FLAG_OFF while safer play is off); `POST /me/break` (409 FLAG_OFF while safer play is off); `POST /drops/{dropId}/registrations` (joins while LIVE before deadlineAt; JOIN_CLOSED no longer covers 'already started'; the check order; no limit checks while safer play is off); `POST /drops/{dropId}/bids` (no ON_BREAK or LIMIT_REACHED_* while safer play is off; NO_BIDS_LEFT at the ladder's length); `DropDetail.registrationClosesAt` (joining no longer closes at the start); `WS registered` (also while LIVE, after late joins)
- **B21** (changes later): `the contract` (a repeat while its key's first request runs answers 503 at once on every keyed route); `POST /drops/{dropId}/bids` (decided within 3 s or 503 with nothing stored (a statement timeout on the bid)); `GET /drops/{dropId}/bids` (while LIVE/PAUSED: 401 without a session, 403 NOT_REGISTERED without a registration; security becomes an optional bearer); `POST /live/ticket` (a session is needed: no spectator tickets (401 without one); security becomes bearer only); `GET /public/drops/{dropId}/log.csv` (409 INVALID_STATE until the drop ends); `WS snapshot` (no snapshot of a SCHEDULED, LIVE or PAUSED drop for a sub that isn't registered)
- **B22** (changes later): `the contract` (a preferences patch that only turns notices and the mask off works without the current consent); `PATCH /me/preferences` (a patch that only turns these off works without the current consent); `Preferences` (smsReminders on by default for accounts not made by sign-up (sign-up sets it from its switch))
- **B23** (changes later): `GET /drops/{dropId}/share 200` (url is the share page, https://<shareHost>/d/DR-XXXXX with no query (no sharer id)); `POST /awards/{dropId}/claim` (the recipient's name typed at the claim for phone accounts)
- **B25** (changes later): `GET /drops` (a postponed drop stays SCHEDULED (upcoming); POSTPONED is no longer produced); `POST /admin/drops/{dropId}/{action}` (publish no longer waits for a funding gate (start at least 30 minutes away stays B25's call)); `DropStatus` (POSTPONED is no longer produced: a postponed drop stays SCHEDULED); `AdminDropCreate` (no T−30 rule for registration (no funding gate)); `AdminDropCreate.minRegistrations` (removed: admin create refuses minRegistrations); `AdminDropRow.minRegistrations` (no longer sent); `WS postponed` (no longer ends the drop: a new start, entries carried over)
- **B26** (changes later): `POST /admin/drops/{dropId}/{action}` (no safety stop: resume's deadline isn't capped); `DropDetail.maxDurationS` (always null (no hard stop)); `AdminDropCreate` (phases take a kind (1–5 phases, the last FINAL or LAST) and resets down to 10 s); `AdminDropCreate.maxDurationS` (removed: admin create refuses maxDurationS); `WS resumed` (no safety stop: the deadline isn't capped)

## 0.12.2 — 2026-11-25
Patch bump (README rule: not breaking; the rest is additive). B12 (plan D5, D6; ADR-017): a database that can't be
reached answers 503 instead of 500; in staging and production the admin endpoints have an address of their own;
the answers the ingress gives itself are written down, and the three public log reads declare their 429. No route,
schema or `ErrorCode` changed.
**Frontend:** this version may be synced. **Mini-app:** nothing to change, as long as its public-log reads handle a
429 like any other (now declared there; the limit is per client address, so users behind one carrier NAT address
share it: back off, and keep the live view on the socket's snapshot). **Admin console:** in staging and
production, send `/admin/*` to the admin ingress's base URL (per environment, from ops) and everything else to
the public one: the admin ingress answers 404 to any other path, and 403 to an address outside its allowlist
(below). **Coming from 0.5.0** (the last sync): read 0.6.0 to 0.12.2, and where two entries differ the newer wins.

**Changed**
- **Any operation, 503 (was 500):** a request that can't reach the database for a moment (a refused or lost
  connection, a database failover or restart, a standby that refuses writes, too many connections, or every
  connection of the server busy for about 2 s, a server setting) answers 503 `INTERNAL` with `Retry-After`, like
  any other brief overload. Before 0.12.2 it answered 500 `INTERNAL`, and when every connection was busy it first
  waited up to 30 s. As with other 503s (top-ups, webhooks and `POST /auth/telebirr` keep their own notes), this
  request changed nothing: retry after the delay with the same Idempotency-Key. (A database address that stops
  answering altogether can still end in the ingress's 504: a lost answer.)
- **Any operation, 500:** a request that lost its database connection while saving a change, or after part of it
  was saved, answers 500 `INTERNAL`: the change may or may not have been saved, as when a response is lost. Retry
  with the same Idempotency-Key, which returns the stored response if it was saved (bids: a 500 is now named as an
  answer to retry with the same key). `POST /auth/refresh` keeps its own rule: after a 500, log in again.
- **Admin endpoints:** in staging and production they are served only by the admin ingress (an address of its own,
  through the VPN or an IP allowlist; ADR-010 already put them behind it). On the public address every `/admin/*`
  path answers 404 `NOT_FOUND`. The admin ingress serves `/admin/*` only (any other path: 404) and answers 403
  `FORBIDDEN`, without `detail`, to an address outside its allowlist. **Admin console:** `/admin/*` to the admin
  ingress's base URL, everything else to the public one. Locally one process still serves every path.

**Added (documented, not new behaviour of the API)**
- **The ingress's own answers** (conventions): 400 `VALIDATION` for an encoded `/`, `.`, `\` or NUL, `//`, a `.`
  or `..` segment, or a `#` in the path; 404 `NOT_FOUND` for a path it doesn't serve; 413 `VALIDATION` for a body
  over 16 KiB
  (8 KiB on the webhook, 64 KiB on the admin ingress); 403 `FORBIDDEN` for a webhook from an unknown sender or for
  the admin ingress from outside its allowlist; 429 `RATE_LIMITED` with `Retry-After`. All problem+json with
  `Cache-Control: no-store`. Its 502 and 504, and its 400 or 414 for a request line or header too long to read,
  are nginx's own pages without a problem body or `Cache-Control`: a 502 or 504 is a lost answer.
- **429 on the public log reads:** `GET /drops/{dropId}/bids`, `GET /public/drops/{dropId}/log.csv` and
  `GET /public/hash/daily/{date}` are limited per client address at the ingress (Rate limits) and now declare the
  429: retry after `Retry-After`.

No `ErrorCode` added. No golden CSV changed. No WebSocket message changed (a `/live` handshake over the sockets one
address may hold at once answers 429 at the ingress: reconnect as after any close).

## 0.12.1 — 2026-11-24
Patch bump (README rule: not breaking). B09l: wording only. No route, schema, status or header changed.
**Frontend:** this version may be synced. Nothing to change. **Coming from 0.5.0** (the last sync): read 0.6.0 to
0.12.1, and where two entries differ the newer wins.

**Changed (same statuses, same retry rule)**
- **`POST /drops/{dropId}/registrations`, 503:** while one join of a user to a drop is in progress, another join of
  the same user to the same drop, **with the same key or another**, answers 503 `INTERNAL` with `Retry-After` at
  once, without waiting: nothing charged or stored, retry with its key. Before 0.12.1 a same-key join waited for
  the first one, and a join with another key queued behind it. While registration is open the retry gets the
  stored answer (the same key, if the first one succeeded), 200 `ALREADY_JOINED` (another key, after the first one
  succeeded), or is evaluated again (the first one failed). A join that finds the user's wallet busy waits at
  most 50 ms for it, then answers the same 503, as since 0.10.1.
  **Frontend:** nothing to change; a double tap can see this 503. If the retry of a double tap answers 409
  `JOIN_CLOSED` (the start passed in that second), trust the first answer's 201, or `isRegistered` from
  `GET /drops/{dropId}/me`.
- **`POST /drops/{dropId}/bids`, 503:** each of a busy bid's tries counts against the per-user cap across drops
  (see Rate limits). Once that is used up, the bid answers its 503 `INTERNAL` with `Retry-After` without trying
  again. **Frontend:** nothing to change.

No `ErrorCode` added. No golden CSV changed. No WebSocket message changed.

## 0.12.0 — 2026-11-24
Minor bump (README rule: breaking while < 1.0). B11: the public bid log, the drop result, the daily root, support
cases, admin reports. The support request is exact (`additionalProperties: false`); the `PublicBid`, `DropResult`,
support 201 and daily-root responses are exact with every field required.
**Frontend:** this version may be synced. Check every item marked **Frontend**. **Coming from 0.5.0** (the last sync):
read 0.6.0 to 0.12.0, and where two entries differ the newer wins.

**Mini-app**
- **Frontend:** `GET /drops/{dropId}/bids` (public): `PublicBid` gains required `bidNumber` and `prevHash`; `hash`
  and `phoneMask` become required (`phoneMask` null unless the bidder opted in, their current choice). `afterSeq` is
  exclusive; page on with the last `seq`. 404 for an unknown or DRAFT drop, 422 for bad parameters, 503 with
  `Retry-After` when the server is busy with log reads (retry; the same holds for `log.csv`).
- **Frontend:** `GET /drops/{dropId}/result` (D1–D4) is implemented. It takes an optional session (like
  `GET /drops`): with one, `mine` and `refundedSantim` are the caller's; a token that doesn't verify → 401, a
  suspended or closed account → 403. Unknown or DRAFT → 404, a dropId that isn't a UUID → 422.
  `status` is one of AWARDED, NO_WINNER, FULFILLED, FORFEITED, CANCELLED, POSTPONED; **any other status → 409
  `INVALID_STATE`** (show the live screen, not a result). Every field is now present (nullable ones as null).
  `finalHash` is the genesis hash for NO_WINNER, null for a drop that never started. `refundedSantim` (CANCELLED,
  POSTPONED) is what came back to the caller's balance (0 with a session but no registration). **`mine.won` is
  also true on a FORFEITED drop**: check `status` before showing "You won".
- **Frontend:** `POST /support/cases`: the body is exact; `bidIds` at most 10, no repeats, each one of the caller's
  own bids (someone else's or an unknown id → 422, the same answer); with `dropId` the bids must be in that drop,
  and a `dropId` that isn't a published drop → 422; `message` 1–2000 characters, not only spaces, without
  control characters (line breaks and tabs are fine) or text-direction controls (U+202A–202E, U+2066–2069). 201 `{caseId (uuid), createdAt}`. Rate limited per user (429 with
  `Retry-After`), consent-gated (403), 503 with `Retry-After` (retry with the same key).
- **Frontend (fairness page, S8):** `GET /public/drops/{dropId}/log.csv` columns
  `seq,handle,bid_number,accepted_at,prev_hash,hash`, row 0 the genesis; header only before the start.
  `GET /public/hash/daily/{date}` adds required `publishedAt`, `drops[].status`, `drops[].endedAt`; 404 until the
  day is published (from 00:05 Addis the next day). The day's drops are those that **ended** that day (closed, or
  cancelled after the start), not only "closed"; `drops[].status` is one of AWARDED, NO_WINNER, FULFILLED,
  FORFEITED, CANCELLED. `contracts/README.md` has the formulas and the two verifier commands to link to: tell
  people to pass `--final` (an OK without it isn't anchored to anything published).
- **Golden:** new `golden/daily_root_cases.csv` (the daily root of a set of final hashes). Like every golden file,
  reproduce every row (README rule; it matters as soon as the fairness page checks a root). No other golden file
  changed.

**Admin console**
- **Frontend (admin):** `GET /admin/reports/drops/{dropId}` → `AdminDropReport` (ADMIN, OPS, FINANCE,
  COMPLIANCE): fees from the ledger, net of every refund; `costCountedSantim` only for AWARDED and FULFILLED.
- **Frontend (admin):** `GET /admin/reports/drops?month=YYYY-MM` (same roles) and
  `GET /admin/reports/compliance?month=YYYY-MM` (ADMIN, FINANCE, COMPLIANCE): `text/csv` downloads; the metrics
  are listed in the operation. Show `meta.complete`: a month that isn't complete can still change. Text cells
  that start like a spreadsheet formula (`= + - @`) come with a `'` in front.
- **Frontend (admin):** `GET /admin/support/cases?cursor=` (SUPPORT, OPS): newest first, 100 a page.
- `AdminDropRow.feesCollectedSantim` is unchanged (gross of dispute refunds, from the registrations); the reports
  use the ledger.

No `ErrorCode` added. No WebSocket message changed.

## 0.11.0 — 2026-11-24
Minor bump (README rule: breaking while < 1.0). B10: the prize claim by phone call (E1–E3, G7) and the admin call
desk. `Claim.contactPhone` and `AdminClaimRow.contactPhone` become nullable, and both schemas are now exact
(`additionalProperties: false`) with every field required.
**Frontend:** this version may be synced. Check every item marked **Frontend** (mini-app and admin console). **Coming
from 0.5.0** (the last sync): read 0.6.0 to 0.11.0, and where two entries differ the newer wins.

**Mini-app (`/awards/{dropId}`, `…/claim`, `…/callback`)**
- **Frontend:** **403 for everyone but the winner**, also for a drop without an award or an unknown id. Offer the
  claim entry when `GET /drops/{dropId}/me` says `isLeader` on an AWARDED, FULFILLED or FORFEITED drop (that
  means "you won"); a 403 from `GET /awards/{dropId}` means it isn't theirs.
- **Frontend:** `GET`: while UNCLAIMED, `recipientName` is the KYC name and `contactPhone` the account's own
  number: prefill E1 with it. Status → screen is in the `Claim` description.
- **Frontend:** `POST …/claim {contactPhone}`: the body is exact (a `recipientName` → 422). `contactPhone` is
  `+2519…` or `+2517…` with ASCII digits only (the same numbers as before; other digits used to fail the server
  with a 500). The first call → DETAILS_CONFIRMED; later calls change the number until DELIVERY_AGREED; a call
  while UNREACHABLE (a new number or the same) also asks for a call. 409 `INVALID_STATE` from DELIVERY_AGREED on,
  after the claim ended, or after `claimDeadline`.
- **Frontend:** `POST …/callback` (no body): UNREACHABLE or CALLING → CALLBACK_REQUESTED; DETAILS_CONFIRMED and
  CALLBACK_REQUESTED → 200, unchanged; 409 `INVALID_STATE` otherwise or after the deadline.
- **Frontend:** both writes can answer 401, 403 `CONSENT_REQUIRED` / `FORBIDDEN`, 409, 422, 429 `RATE_LIMITED`
  and 503 `INTERNAL` (retry with the same key).
- **Frontend:** a retry with the same key returns the stored response with `recipientName`, `contactPhone` and
  `agreedSlot.place` as they are now: the server keeps no personal data with a key.
- **Frontend:** `Claim` has new required fields `agreedSlot` (`place` null once deleted), `deliveredAt`,
  `lastAttemptAt`, `supportNumber`; **`contactPhone` is null** 90 days after the claim ended (DELIVERED or
  FORFEITED) and for an award forfeited before it was claimed: show "number deleted".
- **The 14-day deadline:** an UNCLAIMED or UNREACHABLE award is FORFEITED at `claimDeadline` (the drop's status
  becomes FORFEITED too). A claim that was confirmed and is waiting for a call is not forfeited by the deadline.

**Admin console (`/admin/claims…`)**
- **Frontend (admin):** roles: queue and attempts OPS and SUPPORT; `PATCH` OPS only. ADMIN, FINANCE and
  COMPLIANCE → 403 (the rows carry contact phones): hide the call desk for them.
- **Frontend (admin):** `GET /admin/claims`: the order and what is left out are described; at most 500 rows; new
  required `overdue`; `status` is an enum of the six open statuses; `contactPhone` may be null.
- **Frontend (admin):** `POST …/attempts`: the body is exact; `note` 1–500 characters without phone numbers
  (also spelled with Ethiopic numerals or letters for digits), emails or links. The two-unanswered-calls rule
  (2 h apart) and WRONG_NUMBER → UNREACHABLE are described; from UNREACHABLE, NO_ANSWER and WRONG_NUMBER leave
  it so. 404 without an award, 409 when UNCLAIMED or ended.
- **Frontend (admin):** `PATCH`: the body is exact; `status` required; `agreedSlot {at, place}` (both required)
  with DELIVERY_AGREED, `proof {photoUrl (https), idChecked: true}` with DELIVERED, `reason` (new, 5–500) with
  FORFEITED, each refused with another status. DELIVERED makes the award and the drop FULFILLED; FORFEITED (also
  from UNCLAIMED) makes them FORFEITED. While `PRIZE_FULFILLMENT_ENABLED` is OFF (the default),
  OUT_FOR_DELIVERY answers 409 `FLAG_OFF` (checked after the 404); recording the delivery of a prize already out
  still works.
- Replays on these routes also read the personal fields now (as above).

No `ErrorCode` added. No golden CSV changed. No WebSocket message changed.

## 0.10.2 — 2026-11-23
Patch bump (README rule: not breaking). B09d: wording only, about the telebirr webhook, which clients never call. No
route, schema, status or header changed.
**Frontend:** this version may be synced. Nothing to change. **Coming from 0.5.0** (the last sync): read 0.6.0 to
0.10.2, and where two entries differ the newer wins.

**Changed (`POST /webhooks/telebirr/payment` only)**
- **Copies:** once a message's 3 copies are stored and one was processed (or flagged, for a 400), later copies are
  answered again without being stored or processed. A copy that can be read when none of the stored ones could is
  stored once more and processed.
- **Spelling:** only the plain path reaches it. Percent-encoding, another case, an empty segment or a trailing slash
  is 404 (a trailing slash was a redirect).
- **400 and 429:** after a body that didn't arrive whole, the server closes the connection.
- **503:** also when the server has too many notifies in progress.

## 0.10.1 — 2026-11-23
Patch bump (README rule: not breaking). B09c: wording only. No route, schema, status or header changed.
**Frontend:** this version may be synced. Nothing to change. **Coming from 0.5.0** (the last sync): read 0.6.0 to
0.10.1, and where two entries differ the newer wins.

**Changed (same statuses, same retry rule)**
- **`POST /drops/{dropId}/bids`, 503:** a bid no longer waits for its bidder's busy wallet while it holds the drop.
  It lets the drop go and tries twice more within about 70 ms, then answers 503 `INTERNAL` with `Retry-After` as
  before: nothing stored, retry with the same key. The drop's other bids never wait for it. Each try is decided when
  it runs, so one that runs after the deadline is 409 `TOO_LATE`. **Frontend:** nothing to change.
- **`POST /drops/{dropId}/registrations`:** a join waits at most 50 ms in all for a busy wallet, then answers 503
  `INTERNAL` with `Retry-After` (the convention every operation has): nothing charged or stored, retry with the same
  key. No frontend change.

## 0.10.0 — 2026-11-23
Minor bump (README rule: breaking while < 1.0). B09j: a request body the server can't read gets one answer, the
422 of malformed JSON, and only UTF-8 is read. No route, schema or declared status changed: every operation that
takes JSON already declares 422.
**Frontend:** this version may be synced. Check every item marked **Frontend**. **Coming from 0.5.0** (the last
sync): read 0.6.0 to 0.10.0, and where two entries differ the newer wins. This entry replaces 0.9.1's item about a
body answered 400.

**Breaking for clients that send these (the mini-app doesn't)**
- **A JSON body must be UTF-8 without a byte-order mark.** One in UTF-16 or UTF-32 (with a byte-order mark or
  without), or in UTF-8 with one, was read and is now refused: 422 `VALIDATION` before the session is checked. So is
  a body with `NaN`, `Infinity` or `-Infinity`, or with a name twice in one object (the last value used to count).
  **Frontend:** nothing to change: `fetch` with `JSON.stringify` sends none of these. Never build a body by hand.
- **What was 400 `VALIDATION` is now 422 `VALIDATION`:** bytes that aren't UTF-8, nesting deeper than the parser
  allows, an integer of more than 4300 digits. Like malformed JSON, the problem has one error of type
  `json_invalid` whose `loc` starts with `body`, and it comes before the session is checked. The payment webhook
  reads its own body and keeps its 400. **Frontend:** treat it like any `json_invalid`: a bug in the client.

**Corrected (the server already did this)**
- **A body is read as JSON only when sent as `application/json` or `application/*+json`**, and a `charset`
  parameter is ignored (the body is read as UTF-8). A body with another content type (`text/json` too), or none,
  isn't read as JSON: it is refused with 422 after the session is checked. No frontend change.

## 0.9.1 — 2026-11-22
Patch bump (README rule: not breaking). B09h: wording only. No route, schema, status or behaviour changed.
**Frontend:** this version may be synced. Check every item marked **Frontend**. **Coming from 0.5.0** (the last
sync): read 0.6.0 to 0.9.1, and where two entries differ the newer wins. The entries of 0.7.0 to 0.9.0 were
corrected in place.

**Corrected (the server already did this)**
- **An order can become FAILED or EXPIRED after finance was told of a payment for it**, so neither proves that no
  money was taken. **Frontend:** never say that none was taken, and offer "contact support".
- **A payment that telebirr reported refunded before it was credited waits, also if it fits**, and is never
  credited. **Frontend:** it looks the same as one waiting for room (`notCreditedReason: BALANCE_CAP`), so word every
  waiting payment for both ("paid, waiting"), never promise that it will be added, and offer "contact support" when it
  doesn't clear.
- **A request body that can't be read as JSON for another reason is answered 400 `VALIDATION`** on every route that
  takes a JSON body, before the session is checked: bytes that aren't UTF-8, UTF-16 or UTF-32, nesting deeper than the
  parser allows, an integer of more than 4300 digits. It isn't declared per operation yet. A body that isn't JSON at
  all is 422, as before. **Frontend:** send UTF-8 without a byte-order mark, and treat a 400 as a bug in the client.
- **Three items of 0.7.0 are marked now.** **Frontend:** handle a null `dropId`, a top-up's 409 `FLAG_OFF` and
  `BALANCE_CAP`, and its 502 and 503.
- **When the server asks telebirr again, when a payment is flagged as late, when a top-up's key is bound, how long
  an order holds room, what the webhook judges and keeps, and who can make room for a cancel.** No frontend change.

## 0.9.0 — 2026-11-22
Minor bump (README rule: breaking while < 1.0). B09e: replayed payment sheets follow the rules (R9), and the
wallet, webhook and bid-503 text says what the server does.
**Frontend:** regenerate types, then check every item marked **Frontend**. **Coming from 0.5.0** (the last sync):
read 0.6.0 to 0.9.0, and where two entries differ the newer wins. Don't build anything older entries say about
returns, `refundableSantim` or a refund webhook: 0.8.0 removed them.

**Breaking for the mini-app**
- **A replayed `POST /wallet/topups` is no longer word for word** (R9): `telebirrPayload` is null unless the order
  is PENDING, before `payableUntil` and allowed now (flag, break, exclusion, final phase, cap). Still 201, with no
  reason: such a replay is never a 409. **Frontend:** to reopen a sheet, send the POST again with the same key and
  open only what it returns, never a payload you kept. On null say "this top-up can't be paid now" and poll the
  order: the replayed `status` can be old.

**Changed**
- `TopupOrder.telebirrPayload` values are strings (it was "any object"; the server always sent strings).
  **Frontend:** regenerate types.
- A payment made after `payableUntil` is handled like any other payment. It is flagged to finance as late only if the
  message that made the order PAID is timed after it (`paidAt`, or a fresh notify's `notifyTime`, which is when it was
  sent). telebirr hasn't yet confirmed that it refuses one. **Frontend:** a late payment is not a failure: show what
  the poll says.

**Corrected (the server already did this)**
- **`payableUntil` is server time.** **Frontend:** compare it on `pong.serverTime`, never on the device's clock, or
  don't compare and let the same-key POST decide.
- **A 409, 502 or 503 of `POST /wallet/topups` can leave an order**, which keeps its key and, while open, holds
  its room. **Frontend:** retry with the same key. A new key is for another amount or a new attempt, and can meet
  `BALANCE_CAP` until the old order is closed or 20 minutes old.
- **A4b:** top up at least max(100, shortfallSantim) **and at most `topupRoomSantim`**. **Frontend:** never round a
  preset above the room. If the room is too small, reopen the pending top-up or say what fills it.
- **`topupRoomSantim` is the cap's limit only.** **Frontend:** still handle the other refusals.
- **No time is promised for a credit**, and PENDING can outlast 24 hours. **Frontend:** don't say "within 5
  minutes". Stop polling after a few minutes without saying it failed, and offer "contact support". Do the same
  for a waiting payment that doesn't clear: nothing can settle those by hand yet.
- **A top-up's key is free for bids** (their keys are their own namespace). On every other user route it is 422.
  **Frontend:** keep one new key per action.
- **The bid 503:** more of its causes are listed, and the drop's other bids do wait briefly for a bidder's busy wallet.
  **Frontend:** retry with the same key after `Retry-After`.
- **Admin cancel 409 `BALANCE_CAP`:** the request stays pending until `expiresAt`. **Frontend (admin):** keep its
  Approve button, offer pause for a LIVE drop, and send the admin to finance.
- **telebirr's webhook:** what counts as verified (and is never limited), that the first 3 copies are each
  processed, that an old notify's amount is judged only if the order is PAID, and that a 400 can hold a credit
  and a 503 may have been applied. No frontend change.

## 0.8.0 — 2026-11-22
Minor bump (README rule: breaking while < 1.0). B09g: **DROP never sends money to telebirr** (ADR-016). There are
no returns and no payouts. Refunds of drops and disputes still go into the DROP balance.
**Frontend:** regenerate types, then check every item marked **Frontend**.

**Breaking for the mini-app**
- **Removed `POST /wallet/returns` and `GET /wallet/returns/{returnId}`** (404 now), with `WalletReturn` and the error
  code `INSUFFICIENT_REFUNDABLE`. **Frontend:** remove the return sheet, its status screen and every "returns still
  work" text on breaks and exclusions.
- **`Wallet.refundableSantim` is gone. `Wallet.waitingTopupSantim` is new and required.** **Frontend:** show it as
  "paid, waiting". It isn't spendable.
- **`TopupOrder.notCreditedReason: BALANCE_CAP` now means waiting**, not refunded: the order is credited later and the
  field becomes null, unless telebirr reported it refunded: see the next item. **Frontend:** replace "a refund was
  requested" with the waiting text. Don't treat it as final.
- **A waiting payment that telebirr reported refunded from its side** is never credited. It still counts in
  `waitingTopupSantim`, but takes up no room. **Frontend:** never compute the room yourself, and don't promise
  a time for a waiting payment.
- **Open top-ups use up `Wallet.topupRoomSantim`** until telebirr closes them or they are 20 minutes old.
  **Frontend:** reopen the pending order's sheet (same key) instead of creating another. If the room is used up by
  an open payment, say so.
- **`LedgerEntry.type` lost `RETURN_TO_TELEBIRR_DEBIT` and `RETURN_REVERSAL`.** **Frontend:** drop them from
  exhaustive switches.
- **Before the payment sheet, say that a top-up can't be returned to telebirr** (PRD S6). **Frontend:** new copy in
  am, en and om.

**Golden**
- **Removed `golden/refund_alloc_cases.csv`.** **Frontend:** delete the copy and its test. The others are unchanged.

**Removed for telebirr**
- `POST /webhooks/telebirr/refund`. The payment webhook is the only one. A signed refund notify sent to
  it is stored, flagged to finance and answered 400. The removed URL answers 404.

## 0.7.0 — 2026-11-22
Minor bump (README rule: breaking while < 1.0). B09 implements the wallet: top-ups, the telebirr webhooks, returns
to telebirr, the balance and the history. All amounts below are santim.
Edited in 0.9.0: what 0.8.0 removed (returns, the refund webhook) is marked, and false sentences are corrected.
More are corrected in 0.9.1.
**Frontend:** regenerate types, then check every item marked **Frontend**.

**Breaking for the mini-app**
- **New error code `TOPUP_CLOSED_FINAL_PHASE`** (409 on `POST /wallet/topups`, PRD §7.2): while the user is
  registered in a drop that is live or paused in the last of its phases, **every** new top-up of that user is refused,
  also from the wallet and from A4b of another drop. **Frontend:** handle it in exhaustive switches and on every
  screen that offers a top-up; don't offer the chips in that drop's final phase.
- **New top-ups answer 409 `ON_BREAK` (with breakUntil) or `EXCLUDED`** during a break or exclusion, as join and bid do.
  **Frontend:** hide top-up then. (Returns, which 0.7.0 kept open here, are gone in 0.8.0.)
- **The new `Wallet.topupRoomSantim` is required.** **Frontend:** it is the maximum of the top-up sheet: don't
  compute "cap - balance" any more. (`refundableSantim`, required in 0.7.0, is gone in 0.8.0.)
- **`TopupOrder`**: `payableUntil` (new: 15 minutes after the create), `telebirrPayload`, `balanceAfterSantim` and
  the new `notCreditedReason` are always present (null when they don't apply; `payableUntil` never is).
  **Frontend:** open the sheet only for a payload that isn't null and not after `payableUntil`; `GET` always sends
  null, so ask for it again with the POST (0.9.0). A PAID order with `notCreditedReason: BALANCE_CAP` was **not**
  added to the balance: show it as waiting (0.8.0).
- **`POST /wallet/topups` binds its key** to the order and amount from the first attempt that records an order
  (a 429 records none). **Frontend:** after a 409, 502, 503 or timeout retry with the **same** key and body
  (every check runs again before a payload goes out); for another amount use a new key.
- **FAILED and EXPIRED top-ups can become PAID, and PENDING can last** (a late confirmation has no time bound; a
  payment that can't be applied doesn't change the status by itself, but a later valid notify or answer can,
  and no tool lets finance settle one yet). **Frontend:** on G4, don't promise that no money was taken; poll
  with backoff for a few minutes, then stop; refresh the wallet when the screen is shown again.
- **`LedgerEntry.dropId` is required** (null where there is no drop). **Frontend:** handle null: such an entry
  links to no drop.
- **The request body of `POST /wallet/topups` is exact**, with a maximum of 100000. **Frontend:** send only
  `amountSantim`.
- **`GET /wallet/ledger`:** `nextCursor` is always sent (null on the last page); `cursor` is opaque, at most 64
  characters, and a malformed or empty one is 422. **Frontend:** leave the parameter out for the first page.

**Breaking for the admin console**
- `POST /admin/drops/{dropId}/cancel` can answer 409 `BALANCE_CAP` (rare: one participant's refund would pass the
  200000 ceiling; nothing was cancelled or refunded). **Frontend (admin):** show it and send the admin to finance.

**Added**
- The returns' status route and small returns: gone in 0.8.0. **Frontend:** don't build them.
- `POST /wallet/topups` 409 `FLAG_OFF` (top-ups switched off) and `BALANCE_CAP` (more than `topupRoomSantim`).
  **Frontend:** on `FLAG_OFF` say top-ups are unavailable. On `BALANCE_CAP` refetch the wallet and show the room.
- Declared answers: 401, 403, 404, 409 (with their codes), 422, 429, 502 and 503 on the wallet routes; 400 (now a
  problem+json body), 429 and 503 on the webhook, whose 200 has an empty body. **Frontend:** after a top-up's 502
  or 503, retry with the same key (503: after `Retry-After`) and don't say that the payment failed.
- Rate limits: top-ups (per user, plus 5 new orders per 15 minutes and 20 per Addis day).
  **Frontend:** respect `Retry-After`; for top-ups it can be hours, so show it as "try again later".
- `POST /drops/{dropId}/bids` can answer 503 when the bidder's own wallet is busy for more than a moment (more
  of its causes: 0.9.0).
  **Frontend:** retry with the same key after `Retry-After`, as for any 503.

**Clarified**
- `POST /wallet/topups`: the balance changes only after telebirr confirms and there is no live event.
  **Frontend:** poll `GET /wallet/topups/{orderId}`, refetch the wallet and send `sub` again to refresh `you`.
- A4b: the top-up has its own key; the join is retried with the join's original key, once the order is PAID and
  credited. **Frontend:** top up at least max(100, shortfallSantim) and at most `topupRoomSantim`.
- `GET /wallet/ledger`: 50 a page, newest first; labels follow the saved locale (om gets English for now);
  `dropId` is set for bid and entry fees and for their cancel and postpone refunds.
- The webhook takes no Idempotency-Key and answers 200 only after commit. What arrives unverified is
  stored up to its first KiB, an oversized body too, or not at all over the rate limit. The rest as 0.9.0 says.

**Dev stack:** the telebirr mock's `/simulate/*` routes need the header `X-Drop-Dev: 1` and a local Host, so a web
page can't call them. **Frontend (dev):** a fake payment sheet calls them through the dev server, not the browser.

## 0.6.0 — 2026-11-22
Minor bump (README rule: breaking while < 1.0). B08 implements the WebSocket gateway and `POST /live/ticket`.
**Frontend:** regenerate types, then check every item marked **Frontend**.

**Breaking for the mini-app**
- **Coalesced `bid` messages.** When bids come faster than about 5 per second, one `bid` message stands for
  several: `fromSeq` is the first bid it covers, `seq` (= `bid.seq`) the last, and `recentBids` holds the last 5 it
  covers (oldest first, ending with `bid`); every other field is the last bid's. **Frontend:** the gap rule is now
  "a `bid` whose `fromSeq` (or `seq`, without `fromSeq`) is more than 1 above the last bid seq you applied, or a
  lifecycle message whose seq is ahead of it" (with the 0.5.0 rule every coalesced message would trigger a
  re-`sub`); dedupe stays "skip a `bid` whose `seq` you already applied"; a message can overlap what you have
  (right after a snapshot): add to the feed only the rows of `recentBids` (or `bid`) whose seq is above your last.
- **A `you` or `registered` ahead of your last bid is not a gap.** A bidder's own `you` can arrive up to about
  200 ms before the coalesced `bid` it follows. **Frontend:** don't re-`sub` on one (0.5.0 said "another message's
  seq ahead of the last bid you applied" for every message).
- **New `error` message** `{type, code, dropId, serverTime}`: `NOT_FOUND` (no such drop: don't retry; after 5 on
  one connection the next unknown drop closes it with 1008) or `TOO_MANY_SUBSCRIPTIONS` (one connection follows at
  most 10 drops by default). These codes are the channel's own, not the REST `ErrorCode`. **Frontend:** handle it
  in exhaustive switches; `sub` only to drops the API listed.
- **Unasked snapshots.** The server sends a fresh `snapshot` for every drop you follow after it lost its event feed.
  **Frontend:** whenever a `snapshot` arrives, replace that drop's state, as after a `sub`.
- **Close codes.** 4401 (no valid ticket, or the session ended or the account stopped being active, checked at
  connect and about every minute: get a new ticket; if that answers 401/403, sign in again), 4409 (the same user has
  more than 5 connections on one server: this one, their oldest, was closed; don't reconnect automatically), 1008
  (more than 30 messages in 10 s by default, or more than 5 `NOT_FOUND` on one connection), 1009 (a message over
  4096 bytes: a client bug, don't resend it), 1012 (server restarting), 1013 (try again later: the server lost its
  event feed, is full, couldn't reach its database or Redis, or the client read too slowly). **Frontend:** after
  1008, 1012, 1013 or any other close (1000, 1006 on a network drop, 1011) reconnect with backoff and a **new**
  ticket; show "Reconnecting… Your bids are safe" meanwhile.
- **`POST /live/ticket`'s `url` is the URL to open, ticket included** (`wss://…/v1/live?ticket=…`). **Frontend:**
  open `url` as it is; don't append the ticket again (`ticket` alone is there if you build the URL yourself).
- **`snapshot.pausedAt`** (set only while PAUSED) and the clock fields per status: SCHEDULED, POSTPONED and
  CANCELLED have `deadlineAt`, `phaseIndex`, `resetS` and `nextPhaseAt` null; LIVE is as read, at most about a
  second before `serverTime`; PAUSED is frozen at `pausedAt` (time left = `deadlineAt − pausedAt`); AWARDED and
  NO_WINNER are frozen at the close. **Frontend:** show a paused clock from `pausedAt`, not from your own clock.

**Changed**
- `POST /live/ticket` works: no Authorization header → a spectator ticket; with a session → bound to it (no consent
  needed); a header that doesn't verify → 401 `UNAUTHENTICATED`; suspended → 403; 429 (per user, or per client IP
  without a session); 503 + `Retry-After`. It takes **no Idempotency-Key** (every call returns a new one-time
  ticket), now listed with `/auth/*` and webhooks in the conventions. **Frontend:** get a new ticket for every
  connection, right before connecting.

**Clarified**
- `you` goes only to the signed-in user it belongs to, for a drop they are registered in: right after each
  `snapshot` (same seq), after their bids and after they are outbid. A spectator (no session, or not registered)
  gets none. **Frontend:** after joining while watching, send `sub` again to get your `you`.
- `registered`: about one per second per drop at most, with the count read when it is sent.
- The rates and limits above (5 `bid` messages a second, 10 subscriptions, 30 messages in 10 s, 5 connections per
  user per server) are server settings and may change without a contract bump.
- `snapshot`: `recentBids` are the last 20 bids, oldest first; masks follow each bidder's current choice within
  about a second (one who opted out shows `null` on every bid, also earlier ones; `bid` messages already sent keep
  the mask they had); `leaderHandle` is null on a CANCELLED drop; a drop whose prize was delivered or forfeited
  still shows AWARDED.
- `serverTime` is the server's estimate of the database clock (which decides every deadline).
- **Frontend:** on `cancelled` and `postponed`, refetch `GET /drops/{id}/me` and the wallet after a random 0–2 s
  delay, so that thousands of clients don't refetch in the same instant.

## 0.5.0 — 2026-11-21
Minor bump (README rule: breaking while < 1.0). B07 implements the drop engine (funding gate, start, close,
`phase.soon`) and the two-admin pause, resume and cancel. **Frontend:** regenerate types, then check every item marked
**Frontend**.

**Breaking for the admin console**
- `POST /admin/drops/{dropId}/{pause|resume|cancel}` now work (they answered 422). Roles ADMIN, OPS. **Two different
  admins:** the first command (no `approvalId`) answers **202 with an `AdminApproval`** (PENDING, `expiresAt` 15 min
  later); another admin sends the same command for the same drop with that `approvalId` → applied, 200
  `AdminDropRow`. **Frontend (admin):** show pending requests from `AdminDropRow.pendingApprovals` with an Approve
  button that re-sends the command with `approvalId` and the approver's own `reason` (their audit note).
- 409 `NEEDS_APPROVAL`: approving your own request, or approving the cancel of a drop you created (PRD §8: nobody
  both schedules a drop, in the scheduler form, and approves its cancellation). Whoever published it may approve, so
  two admins can always cancel a drop: its creator requests, the other approves. **Frontend (admin):** say that
  another admin must approve it; hide the Approve button on your own requests and on cancels of drops you created.
- 409 `INVALID_STATE` also for: a second request from the same admin while their first for that command and drop is
  pending (other admins may request it too, so nobody can hold a command for everyone; once one request is applied,
  the others for that command are set aside as `SUPERSEDED`); an expired, used or set-aside approval; pausing or
  cancelling a LIVE drop whose deadline has passed (it is being closed and its last bidder wins); resuming a drop that
  isn't PAUSED; cancelling a POSTPONED, DRAFT or finished drop. **Frontend (admin):** list every pending request, each
  with its own Approve button.
- 422 `VALIDATION` for an `approvalId` that is malformed, unknown, or for another drop or command. `approvalId` is
  now `format: uuid` (it was a string of up to 64 characters), on every action: a malformed one answers 422, also on
  `publish`, which otherwise ignores it. **Frontend (admin):** send the `approvalId` exactly as the 202 gave it.
- The route declares 503 `INTERNAL` + `Retry-After` (a lock wait). **Frontend (admin):** wait `Retry-After` seconds
  and retry with the same Idempotency-Key.
- **The requester's `reason` of a pause or cancel is public**: users see it in WS `paused` / `cancelled` and in
  `DropResult.cancelReason`. It is still refused if it holds personal data, now more strictly, on every action (422
  `VALIDATION`): 7 or more digits whatever separates them (commas, stars, runs of spaces; full-width digits count),
  emails also spelled "(at)", links (`://`, `www.`), and control or format characters (NUL, bidi overrides; a
  newline is fine). **Frontend (admin):** label the field as shown to users.
- `publish` needs `startAt` at least **30 minutes** away (409 `INVALID_STATE`), and `POST /admin/drops` needs `startAt`
  at least 30 minutes ahead and `registrationOpensAt` at least 30 minutes before `startAt` (422 `VALIDATION`,
  `errors[].type` `guardrail.start_too_soon` / `guardrail.registration_after_funding_gate`). The funding gate counts
  registrations at T−30 min. `publish` checks the schedule again, so a DRAFT made before 0.5.0 whose
  `registrationOpensAt` is later than `startAt` − 30 min answers 422 `guardrail.registration_after_funding_gate` (loc
  `["drop", "registrationOpensAt"]`): create a new draft. **Frontend (admin):** validate both in the scheduler form.
- `AdminDropRow.pendingApprovals` (required array, usually empty) and the new `AdminApproval` schema.

**Breaking for the mini-app**
- **Dedupe only `bid` messages on `seq`.** Every lifecycle message (`started`, `phase.soon`, `paused`, `resumed`,
  `closed`, `cancelled`, `postponed`) carries the seq of the last bid before it, the same seq as that bid, so the old
  blanket rule "clients dedupe on seq" would throw away a `closed`, `paused` or `cancelled` after any bid, a second
  `paused`, and a re-sent `phase.soon`. Delivery is at least once and, around an engine handover, not strictly in
  order. **Frontend:** dedupe and gap-check `bid` on seq only; apply every lifecycle message; send `sub` again when
  a message's seq is ahead of the last bid you applied or a lifecycle message disagrees with what you hold.
- **POSTPONED drops are listed under `results`** (with the other final statuses), no longer under `upcoming`, where
  their passed start would sort them first for good. **Frontend:** show a Postponed badge in Results.
- `MyDropState.isLeader` is **false on a CANCELLED drop** (it stayed true for the last bidder). **Frontend:** never
  show "you're leading" on a cancelled drop.
- WS gains **`postponed`** (`{type, dropId, seq, serverTime}`): the funding gate found too few registrations, every
  entry fee was refunded and the drop won't start (a new date is a new drop). **Frontend:** handle it in exhaustive
  switches; in the waiting room show "postponed, your entry fee is back" and refetch `GET /drops/{id}/me`.

**Clarified**
- `DropStatus`: POSTPONED is final. A drop that ends goes straight to AWARDED (it had bids) or NO_WINNER; CLOSED is
  reserved and not produced today.
- WS `closed.finalHash` is the head of the hash chain: the last bid's hash, or the genesis hash when there were no
  bids. `phase.soon` is sent once per boundary, 60 s ahead, and again if a pause moved the boundary. `resumed`:
  `deadlineAt` = now + the longer of the time left at the pause and the current reset, capped at the safety stop;
  phases and the safety stop count live time (`now − startedAt − pausedTotalMs`). `paused` / `cancelled` carry the
  admin's public reason; on `cancelled` every entry and bid fee is back and used free tokens are given back as new
  30-day tokens. **Frontend:** on `cancelled` / `postponed`, refetch `GET /drops/{id}/me` (no per-user `you` follows).
- Golden: new **`contracts/golden/resume_cases.csv`** (the resume rule above, from `tools/gen_golden.py`). The mini-app
  doesn't compute resumes; sync the file anyway so both repos hold the same set.

## 0.4.0 — 2026-11-21
Minor bump (README rule: breaking while < 1.0). B06 implements bids and rate limits. **Frontend:** regenerate
types, then check every item marked **Frontend**.

**Breaking for the mini-app**
- **429 `RATE_LIMITED` + `Retry-After`** can now come from `POST /auth/telebirr`, `POST /auth/refresh`, every
  `/me/*` write, and `POST`/`DELETE /drops/{dropId}/registrations`, as well as bids. Nothing was changed or
  stored. **Frontend:** wait `Retry-After` seconds and retry with the same Idempotency-Key; never show it as a
  failure of the action itself.
- **Refresh after this API's 429 or 503** (problem+json with `Retry-After`): the token was not used, so retry
  it **once with the same token** after that delay. This is the one exception to "never retry a refresh with
  the same token". Any other failure (a timeout, a gateway error without a problem body) still means logging
  in again. `/auth/refresh` now declares 503. **Frontend:** handle both in the single-flight refresher.
- `POST /auth/telebirr` may answer **503 `INTERNAL` + `Retry-After`**: too many telebirr exchanges in flight (the
  code was not sent) or a lock wait after the exchange (the code was used). **Frontend:** retry once with the
  same code; on a 401 get a fresh code from the bridge.
- **Bid idempotency differs from the global rule:** a bid's first decision is final. A retry with the same key
  returns the stored 201 **or 409** (same status and body), even if things changed since. **Frontend:** a new
  key per tap (TDD §9); reuse a key only to retry a request whose answer was lost. 401/403/404/422/429/503 are
  never stored.
- `BidRequest` is exact (`additionalProperties: false`), as the global convention already said. Integers must
  be sent without a fraction (`1`, not `1.0`) on every route. **Frontend:** nothing to change if bodies come
  from the generated types.
- **WS `you` (description only, no schema change):** `seq` is the bid the state follows (the same seq as that
  `bid` event). **Frontend:** never dedupe a `you` against public events; apply a `you` only if its `seq`
  isn't older than the last `you` applied; the outbid user's `you` is best effort, so also derive "not
  leading" from `bid.leaderHandle`. `spentSantim` = entry + bid fees paid from the balance.

**Additive / declared**
- `POST /drops/{dropId}/bids` now declares 401, 403 (`CONSENT_REQUIRED | FORBIDDEN`), 404 (`NOT_FOUND`), 422,
  429 and 503. The 409 description gives the decision order (`NOT_LIVE`, `TOO_LATE` + `lateByMs`,
  `ALREADY_LEADING`, `NOT_REGISTERED`, `NO_BIDS_LEFT`, `FEE_CHANGED`, `EXCLUDED`, `ON_BREAK` + `breakUntil`,
  `INSUFFICIENT_FUNDS` + `shortfallSantim`, `LIMIT_REACHED_DAILY`/`_MONTHLY`; `FLAG_OFF` is checked first and
  again at payment). `ON_BREAK` was already in the list. **Frontend:** `FEE_CHANGED` → refetch
  `GET /drops/{dropId}/me` and show the new fee.
- `components.headers.RetryAfter`, `components.responses.RateLimited` (every limited route) and `Busy` (the
  bid route's 503; login and refresh describe their 503 inline).
- `Problem.lateByMs` declares `minimum: 0`, `shortfallSantim` `minimum: 1`.
- Conventions: a "Rate limits" paragraph. Bids: one per user per drop every 700 ms (a same-key retry isn't
  limited by it) plus a per-user cap across drops; login per client IP; refresh per session (unknown tokens per
  client IP; a reused token is never limited); `/me` writes and join/leave per user. Values are server
  settings.

**Clarified**
- Free tokens: `useFreeToken: true` uses the token that expires first; with none usable the bid is paid from the
  balance at the same fee. A token bid moves no money: it doesn't count toward the spend limits, isn't in
  `spentSantim`, and `balanceAfterSantim` is the unchanged balance. `feeSantim` is still the ladder fee.
- `MyDropState.spentSantim` = entry fee + bid fees paid from the balance.
- **Admin:** `AdminDropRow.feesCollectedSantim` counts bid fees paid from the balance only (token bids move no
  money).
- Bids: with `useFreeToken: true` and no usable token (or the only one held by another of your bids), the
  balance fallback needs paid bidding (else `FLAG_OFF`). While a flag is off, `FLAG_OFF` may answer before
  `NOT_FOUND`. Bid Idempotency-Keys are their own namespace (not compared with other routes' keys).
- `BidAccepted`: `bidId` is the receipt id; `acceptedAt` is the database time of the decision; `deadlineAt` is
  the drop's deadline after the bid.

## 0.3.0 — 2026-11-21
Minor bump (README rule: breaking while < 1.0). B05 implements drops, registrations and admin create/publish.
**Frontend:** regenerate types, then check every item marked **Frontend**. The mini-app is affected (Home and
drop detail, exhaustive switches), not only the admin console.

**Breaking for the mini-app**
- `GET /drops` and `GET /drops/{dropId}` now take an **optional** bearer token (`security: [{}, {bearer: []}]`;
  they were `security: []`). Without an Authorization header nothing changes. With one, the items carry
  `isRegistered`, but any Authorization header that isn't a valid bearer token (expired access token, `Basic`,
  an empty `Bearer`) → **401 `UNAUTHENTICATED`**, and a suspended or closed account → **403 `FORBIDDEN`**.
  **Frontend:** on Home, after a 401, refresh once and retry, or retry without the header. Never treat it as
  "no drops".
- `DropStatus` gains `DRAFT`. User endpoints never return it, but `DropStatus` is shared by `DropSummary` and
  `DropResult`. **Frontend:** exhaustive switches must handle it.
- `ErrorCode` gains `INVALID_STATE` (409 on admin lifecycle commands: not a DRAFT, start passed, product has no
  image). **Frontend:** exhaustive switches must handle it.
- WS `registered` (no schema change, a documented rule): `seq` is the bid sequence, 0 before the start.
  **Do not dedupe `registered` events on `seq`**; take the latest `registeredCount`. It may lag or arrive out of
  order when joins commit at the same moment; the snapshot and `GET /drops/{id}` are exact.

**Breaking for the admin console**
- `AdminDropCreate` is exact (`additionalProperties: false`, also on `Phase`). The ladder and entry-fee ranges
  left the schema: every guardrail now answers 422 `LADDER_INVALID` with `reason` (an 11-fee ladder or an
  ETB 60 entry fee used to be `VALIDATION`). Phase and schedule rules are listed in the schema description and
  answer 422 `VALIDATION` with `errors[].loc` / `type: guardrail.<rule>`. `startAt` and `registrationOpensAt`
  must be in 2000–2099 UTC. `minRegistrations` ≤ 1,000,000; `maxDurationS` has no default (it was required
  anyway).
- `/admin/drops/{dropId}/{action}`: the body is exact; `reason` is 5–500 characters with no phone numbers,
  runs of 7+ digits, emails or other personal data (it goes into the hash-chained audit log); `approvalId` ≤ 64.
  `publish` returns 200 with `AdminDropRow`. Only `publish` is implemented; `pause`, `resume` and `cancel` answer
  422 until B07. A product with no image → 409 `INVALID_STATE` (create answers 422 `VALIDATION` for the same
  thing, on `productId`).
- `adminBearer` tokens need header `typ: at+jwt` (RFC 9068 access tokens; an ID token is refused).
- Roles: create and publish = ADMIN, OPS. List = ADMIN, OPS, FINANCE, COMPLIANCE. SUPPORT has no drop routes
  (403).

**Additive**
- `Problem.reason`, always present with `LADDER_INVALID`: `NOT_WHOLE_ETB` (checked first: a fee that isn't a
  multiple of 100 santim), then the first broken guardrail in golden-CSV order (`LADDER_LENGTH`,
  `FEE_NOT_POSITIVE`, `FEE_ABOVE_50`, `NOT_NON_DECREASING` / `STEP_ABOVE_1_7X`, `ENTRY_OUT_OF_RANGE`,
  `TOTAL_ABOVE_200`). **Frontend (admin):** show it next to the ladder.
- `DropSummary.registrationOpensAt` (required). Before it the drop is listed but join answers 409
  `JOIN_CLOSED`. **Frontend:** show "registration opens at …" from this field instead of calling join (G5 is for
  closed registration only).
- `Product.image` (required, = `images[0]`); `Product.images` has at least one item. This makes `DropDetail`
  (`allOf` `DropSummary`) consistent: the detail's product carries `image` too.
- `AdminDropRow.feesCollectedSantim` = entry + bid fees of ACTIVE registrations, gross of dispute refunds (none
  before B11). `fundingRatio` = fees / cost rounded half-up to 4 places, omitted when the cost is 0.
- `GET /drops` pages are 20 items; `nextCursor` is always present (null on the last page); `cursor` ≤ 200
  characters; a cursor from another `status` → 422.

**Clarified**
- Join's 200 means `ALREADY_JOINED` only (a different Idempotency-Key; body = the existing registration,
  `balanceAfterSantim` = current balance). A same-key retry returns the stored response with its original status
  (201), as the global convention says. **Frontend:** treat 200 and 201 alike.
- `DELETE …/registrations` answers 204 also when the user wasn't registered; 409 `JOIN_CLOSED` once
  registration has closed, `CANNOT_LEAVE_PAID` after a paid entry.
- Once published, a drop's product, entry fee, ladder, phases and safety stop never change.
- Responses now declared: 401/403/404/422 on the drops, registrations, `/drops/{id}/me` and share operations;
  401/403/422 on admin create, 401/403 on admin list, 401/403/404/409/422 on admin commands.
- Conventions: `Cache-Control: no-store` on every response except anonymous `GET /drops` and
  `GET /drops/{dropId}`, which send `Vary: Authorization`. An admin path that arrives percent-encoded answers
  404.

## 0.2.0 — 2026-11-21
Minor bump (README rule: breaking while < 1.0). The B04 endpoints are new to the implementation, but the
request schemas below are stricter than 0.1.2 described them. **Frontend:** regenerate types, then check the
items marked **Frontend**. (A 0.1.3 draft existed only on the B04 branch; this entry replaces it.)

- **Breaking:** request bodies are exact. `additionalProperties: false` now applies to `/auth/telebirr`,
  `/auth/refresh`, `/me/consent`, `/me/limits`, `/me/break` and `PreferencesPatch`. Unknown fields, `null`,
  wrong JSON types (`"100"`, `1` for a boolean) and snake_case names → 422 `VALIDATION`. `authCode` and
  `refreshToken` are 1–512 characters; the consent `version` is 1–64.
- **Breaking:** `PUT /me/limits` takes at least one field, with maxima 30000 / 200000 (the defaults are the
  maximums). Lowering applies at once; raising back up to the default waits 24 h (one shared
  `pendingEffectiveAt`). **Frontend:** cap the limit inputs at ETB 300 / ETB 2,000.
- **Breaking:** `POST /me/consent` needs `version` = `Me.currentConsentVersion`, else 422.
- **Breaking:** `Idempotency-Key` must be a UUID in the standard hyphenated form (`pattern` added). It is
  required on every state-changing POST/PUT/PATCH/DELETE except `/auth/*` and webhooks.
- Additive: `ErrorCode.AGE_RESTRICTED` (403 on `POST /auth/telebirr`). The telebirr DOB is under 18, or there is
  no DOB and the KYC level is below 2; no account is created. `FORBIDDEN` there means suspended or closed.
  **Frontend:** handle the new value in exhaustive switches; show the 18+ screen.
- Additive: `Me.consentRequired` and `Me.currentConsentVersion` (required). The mini-app ships the rules for
  one version; if `currentConsentVersion` differs from it, reload. The server only bumps the version after
  that frontend is live. **Frontend:** use these, not `consentVersion`, to decide on the consent screen.
- Tightened: `Me.displayName` and `Me.excludedUntil`, and `Limits.pending*`, are now required (they were
  always sent, possibly `null`). `breakUntil` covers breaks and the 6-month self-exclusion (409 `ON_BREAK`).
  `excludedUntil` covers ops-set exclusions only (409 `EXCLUDED`).
- Responses now declared:
  - `/auth/telebirr`: 401, 403, 422, 502.
  - `/auth/refresh`: 401, 422.
  - `/me`: 401, 403.
  - `/me/consent`: 401, 403, 422.
  - `/me/preferences`, `/me/limits`, `/me/break`: 401, 403, 422.
- Conventions (`info.description`):
  - **Consent gate:** 403 `CONSENT_REQUIRED` on every authenticated write except `POST /me/consent` and
    `POST /live/ticket`.
  - **Idempotency-Key replay:** the same key with the same request returns the stored response; a different
    request → 422. The replay check runs after the session and consent checks, and only successes are
    stored.
  - **Sessions:** the refresh token travels in the JSON body and is single-use. Reusing one revokes the
    session, including its live access tokens; sessions end 30 days after login. **Frontend:** refresh
    single-flight, never retry a refresh with the same token, and on any refresh 401 (or a lost response)
    log in again with `POST /auth/telebirr`.
  - **503 `INTERNAL` + `Retry-After`** when the server is briefly busy. Nothing changed; retry with the same
    key.
  - `Cache-Control: no-store` on `/auth/*` and `/me*`.

## 0.1.2 — 2026-11-21
- Docs only (no schema change): `Wallet.balanceCapSantim` caps **new money** only. Refund and reversal credits (`ENTRY_FEE_REFUND`, `DROP_CANCEL_REFUND`, `DISPUTE_REFUND`, `RETURN_REVERSAL`) may push `balanceSantim` above it, up to ETB 2,000 (B03 plan K1). **Frontend:** don't assume `balanceSantim <= balanceCapSantim`; clamp progress bars and treat negative top-up room as 0.

## 0.1.1 — 2026-11-20
- Additive: `ErrorCode` gains `INTERNAL` (status 500) so unhandled server errors still return a valid problem+json body. **Frontend:** after regenerating types, any exhaustive `switch` / `Record<ErrorCode, …>` (e.g. the i18n error map) fails type-check until it handles `INTERNAL`; map it to the generic "something went wrong" state.
- Additive: `Problem.errors` (VALIDATION only): `[{loc, msg, type}]` naming the fields that failed. Inputs are never echoed back.
- Note: operations don't declare `500`/`default` responses yet; any operation may return a `Problem` with `INTERNAL`. Declaring `default` on every operation is tracked as a follow-up.

## 0.1.0 — 2026-11-19
- Initial contract from TDD v1.2: auth, me, drops, registrations (entry fee), bids, wallet/top-ups/returns, awards/claims, live ticket, public log + daily hash, telebirr webhooks, admin drops/claims.
- WS schema: snapshot, registered, started, bid, phase.soon, paused, resumed, closed, cancelled, you, pong; client sub/unsub/ping.
- Golden CSVs: clock, phase, fee ladder, ladder validation (step ≤ 1.7×), limits, refund allocation, hash chain.
