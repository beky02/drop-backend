# B23a plan — `GET /winners`

**auto-approved** (chain mode, started by /pm). The plan-gate answers in §6 are **the owner's standing approval
(27 Nov 2026)** ("Yeah lets accept there recommendations"): the recommended answer is taken for each, the split
included.

Branch `task/B23a` from main `ebcdb1c` (contract 0.13.9, migration head 0015), in worktree `b23a-0fb489`.
Alongside: B26a (no hard stop, its own worktree; owns migration 0016, the golden files and contract 0.13.10, and
merges first). Shared files with B26a: `contracts/openapi.yaml` (different sections), `info.version`,
`contracts/CHANGELOG.md` (written as "0.13.x (B23a)" until B26a merges; B23a takes **0.13.11**; **renumbered
0.13.10** at /pm's word, 27 Nov 2026: B23a merges first, B26a takes 0.13.11 above it), and
`tests/contract/test_b17_v2_contract.py` (B26a is told before it is edited). Scope brief: the project-lead's pick,
relayed by /pm: B23a, M (~1.5–2 h + gates), no migration, no perf path.

## 1. Design

Everything is in `app/modules/public_log` (router, service, repo, README). The router is already mounted
(`app/entrypoints/api.py`'s `MODULE_ROUTERS`), so the HTTP stack doesn't change and no perf path is touched. No
migration, no lock, no clock read, no new deadline, no flag, no money moved, no setting added. The read runs in
the route's REPEATABLE READ, READ ONLY `snapshot()`, under the public log's per-process cap
(`PUBLIC_LOG_MAX_IN_FLIGHT`, over it 503 + `Retry-After: 1`).

### 1.1 The read
One fixed statement a page (bandit B608), `LIMIT 21` (20 + one to know there is a next page):

```sql
SELECT d.id, d.code, d.closed_at, p.name, p.images[1] AS image, p.image_small, p.image_medium,
       p.reference_price_santim, p.category, a.winner_user_id, b.handle,
       r.bids_used, r.entry_fee_santim, r.spent_santim
FROM drops d JOIN products p ON p.id = d.product_id
JOIN awards a ON a.drop_id = d.id JOIN bids b ON b.id = a.winning_bid_id
JOIN registrations r ON r.drop_id = a.drop_id AND r.user_id = a.winner_user_id
WHERE d.status IN ('AWARDED', 'FULFILLED', 'FORFEITED') AND cardinality(p.images) > 0
  [AND (d.closed_at, d.id) < (:after_closed, :after_id)]
  [AND (p.name ILIKE :pattern ESCAPE '\' OR d.code = :code)]
ORDER BY d.closed_at DESC, d.id DESC LIMIT :n
```

Four fixed variants (with or without the cursor, with or without `q`), as `drops/repo.py`'s `_LIST` does.

- **Who is listed:** drops won (AWARDED, FULFILLED, FORFEITED: O23, forfeited wins listed). NO_WINNER, CANCELLED,
  POSTPONED, LIVE, PAUSED, SCHEDULED and DRAFT never are. The public rule (`cardinality(p.images) > 0`) as every
  public read.
- **Order:** `closed_at` newest first, ties by id descending. `closedAt` = `drops.closed_at`, as
  `DropResult.closedAt`.
- **Cursor:** opaque base64url JSON `{"c": <closed_at ms>, "i": "<id>"}` of the page's last item, ≤ 200 chars
  (the contract's `maxLength`). Malformed (not base64, not JSON, wrong fields, a time outside 0…2100-01-01, not a
  UUID) → 422 `VALIDATION` with `loc: [query, cursor]` before a connection is taken. Not bound to `q`: a keyset
  position is valid under any filter (§6 D4).
- **`q`:** trimmed. Empty after the trim, or holding a control character (NUL would fail in Postgres: a 500) → 422
  `VALIDATION`, `loc: [query, q]`. Otherwise it matches the **product name** (case-insensitive substring, `%`, `_`
  and `\` escaped, so they match themselves) **or the drop's code** exactly, read leniently by
  `app.core.drop_codes.parse` (`dr-7k2q9`, `7K2Q9`, look-alikes; the same reading as `GET /drops/by-code/{code}`).
  It reads no `users` column, so a phone number, a local number or a mask's digits never match a winner (O23).
- **`winnerHandle`:** the handle hashed with the winning bid (= `DropResult.winnerHandle` and
  `winningBid.handle`, the bid log's): a later rename doesn't change it (§6 D2).
- **`winnerBidsUsed`, `winnerSpentSantim`:** the winner's registration, read as `DropResult` reads them (0.13.9):
  `bids_used`, and `entry_fee_santim + spent_santim`, gross, **before any refund** (a later dispute refund isn't
  subtracted). The figures always equal the result's (BACKLOG §4's B19b row). An award without a registration (a
  broken row the invariants report) is left out of the list by the inner join, not served with nulls the schema
  forbids (§6 D5).
- **`winnerPhoneMask`:** `users.public_identities` for the page's winners, read now: the winner's **current**
  opt-in (rule 11), null otherwise.
- **`deliveryPhotoUrl`:** always null in B23a (the photo and its consent are B23c's). `x-pending: B23c` on the
  property. Never `proof.photoUrl` (the ID-check photo).
- **The product:** `productName`, `image` (`images[1]`, the main image, as `Product.image`), `imageSmall`,
  `imageMedium` (null without one: the 0.13.0 shape, kept, §6 D7), `referencePriceSantim`, `category`.
- **Authorization header:** ignored (`security: []`): no auth dependency, so a header that doesn't verify is
  still 200.

### 1.2 The contract (0.13.10, patch; planned as 0.13.11)
- `GET /winners`: `x-implemented` / `x-task` removed; description: the order and ties, the cursor rule, `q`'s
  reading (name substring, exact code, never a phone), the handle as hashed with the bid; `503` (`Busy`: the public
  log's cap) added; `422` says "a malformed cursor, or a `q` that is empty after trimming or has a control
  character".
- `Winner`: unmarked; `winnerHandle`, `winnerBidsUsed`, `winnerSpentSantim` ("before any refund"),
  `winnerPhoneMask`, `closedAt` described as `DropResult`'s; `deliveryPhotoUrl` gets
  `x-pending: [{task: B23c, change: "set while the winner consents (PUT /awards/{dropId}/photo-consent); null
  until then"}]`.
- **Marks retagged** (the split, §6 D1; as B16's and B19's splits did): every other `x-task: B23` / `x-pending`
  B23 entry moves to its part: B23b (`MyDropState.bids`, `MyBidReceipt`), B23c (photo consent,
  `Claim.showDeliveryPhoto`, `publicPhotoUrl`), B23d (`recipientName`, `NAME_REQUIRED`, `NAME_LOCKED`,
  `Claim.nameEditable` / `detailsEditable` / `confirmedAt`, the claim's pending entry), B23e (the share page's two
  pending entries). No mark names B23 afterwards.
- `info.version` 0.13.10 (planned 0.13.11); CHANGELOG entry (marks removed, marks moved, frontend sync notes, request 011 part).
- No `ErrorCode`, WS, golden CSV or migration change.

### 1.3 Files
- `app/modules/public_log/repo.py` (the four statements), `service.py` (`winners`, cursor, `q`), `router.py`
  (`GET /winners`), `README.md`.
- `contracts/openapi.yaml`, `contracts/CHANGELOG.md`.
- Tests: `tests/integration/test_b23a_winners_api.py` (slow), `tests/contract/test_b23a_responses_match_contract.py`
  (slow), `tests/unit/test_b23a_winners.py` (cursor and `q`, fast), `tests/contract/test_b17_v2_contract.py`
  (C30, C32–C36 rows; `test_no_b23_mark_left`).
- Specs: `docs/tasks/B23a/spec.md` and the split specs `B23b`–`B23e`; `docs/tasks/B23/spec.md` gets a split note.

## 2. Acceptance criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| 1 | Only won drops are listed (AWARDED, FULFILLED, FORFEITED); NO_WINNER, CANCELLED, LIVE and SCHEDULED never | `test_b23a_winners_api.py::test_lists_won_drops_only` |
| 2 | Newest `closedAt` first, ties by id; pages of 20; the cursor walks every page once, then `nextCursor` null | `::test_newest_first_and_pages` (service with a page of 2), `::test_page_of_twenty` (unit: the router passes 20) |
| 3 | A malformed cursor or `q` → 422 `VALIDATION` naming the parameter, before a connection | `test_b23a_winners.py::test_bad_cursor_*`, `::test_bad_q_*`; `test_b23a_winners_api.py::test_bad_params_422` |
| 4 | Each item has the 14 fields, the product's from the catalogue, the winner's equal to `DropResult`'s (`code`, `winnerHandle`, `winnerBidsUsed`, `winnerSpentSantim`, `winnerPhoneMask`, `closedAt`) | `::test_item_fields_match_result_and_product` |
| 5 | `winnerSpentSantim` = entry fee + bid fees = the winner's ledger debits, gross | `::test_spend_equals_ledger` |
| 6 | The mask only while the winner opts in, their current choice | `::test_mask_follows_current_opt_in` |
| 7 | `q`: product name (case-insensitive, wildcards literal) or the exact code (lenient); a phone number, local number or a mask's digits never match | `::test_q_name_and_code`, `::test_q_never_matches_a_phone`; unit `::test_like_pattern_escapes` |
| 8 | `deliveryPhotoUrl` is null, even with a proof photo on the award | `::test_no_delivery_photo_yet` |
| 9 | An Authorization header is ignored (even one that doesn't verify) | `::test_authorization_ignored` |
| 10 | Over the public log's cap → 503 + `Retry-After: 1` | `::test_winners_are_capped` |
| 11 | Every answer validates against the contract (200, 422, 503) | `test_b23a_responses_match_contract.py` |
| 12 | Contract marks: `/winners` and `Winner` built, the photo pending B23c, every other B23 mark retagged, none names B23 | `test_b17_v2_contract.py` (C30, C32–C36, `test_no_b23_mark_left`), `test_routes_match_contract.py` |

## 3. Gates and reviews
- **At the owner's word (27 Nov 2026): no `make gate` / `make perf` / `make verify` for now.** Run: `make check`
  and the new test files (and the edited contract test). `make gate` is owed (BACKLOG §3), command
  `make gate` on `task/B23a` against `main` (base `ebcdb1c`, or B26a's merge once merged in), recorded in the
  report.
- No perf path (`app/modules/public_log` isn't one; `api.py` unchanged), so no `make perf`.
- New slow files run one session at a time with B26a (the handshake: "starting X now", a reply, "X ended").
- Reviews: **security-privacy** (a public list, the opt-in mask, `q` never matching a phone, the cap),
  **contract-keeper** (the patch, the retags, the frontend notes), **ledger-money** (`winnerSpentSantim`'s
  figure). concurrency-clock not needed (no lock, no clock).

## 4. Backlog rows taken (BACKLOG §4, B23)
- "`Winner.winnerSpentSantim` says before any refund … mask read now through `public_identities`" (B19b) → §1.1.
- "A missing image size: `Winner.imageSmall` / `imageMedium` required and nullable … align or say so" (B19a NIT 5)
  → **say so** (§6 D7): the CHANGELOG and `Winner`'s description.
- "Eight specs' Gates still say `make verify`" → B23's spec and the split specs say `make gate`.
- 011 (recent winners): the list part; the photo consent goes to B23c. 013 → B23e. 017 part → B23b. The photo
  rules row → B23c. `recipient_name` redaction → B23d. `shareHost`'s `x-pending` → B23e.

## 5. Risks and doc conflicts
- **Risk: the sort has no index** (`drops (status, start_at)` only). A seq-scan-and-sort of won drops is fine at
  demo scale (assumed by the lead); an index `(closed_at DESC, id DESC) WHERE status IN (won)` is a migration,
  left as a follow-up (B12c, before the pilot). Same for `q`'s `ILIKE`.
- **Risk: a CLOSED or SUSPENDED winner's opted-in mask** stays published (pre-existing, B12b's row from B19b):
  `/winners` adds one more place. Noted for B12b, not fixed here (it changes `users`).
- **Risk: an unbounded read rush** when the Winners tab opens for many: the cap bounds connections per process;
  a per-IP limit is the ingress's (ADR-017). No setting added (the lead's scope). **Corrected after the reviews**
  (security MINOR 1, contract MAJOR 1): the reference ingress didn't route `/v1/winners` at all; B23a adds the
  route with the log reads' per-address limit. And (security MINOR 2) `/winners` gets a cap of its own (the same
  size) and a 2 s statement limit, so a rush on the tab never 503s the bid log.
- **Conflicts between docs:** none blocking. The B23 spec's Gates say `make verify` (BACKLOG §4: read as
  `make gate`). The spec's scope is all of B23; this plan builds part a only (the split, D1). Request 022 (a
  delivery status on `Winner`) is proposed, not in the contract, and publishes a winner's delivery state (a product
  call): left out, request open (D6).

## 6. Plan-gate answers (the owner's standing approval, 27 Nov 2026: the recommendation taken)
- **D1 the split:** B23a `/winners` (this task); B23b `MyDropState.bids` (registrations, the bid path, perf; after
  B26a's gates); B23c the delivery photo (`publicPhotoUrl`, consent, an awards migration); B23d the claim's typed
  `recipientName` (O16, the redaction key); B23e the share page `/d/{code}`, its ingress route, `shareHost`'s
  `x-pending`. Every remaining B23 mark is retagged to its part. → **taken.**
- **D2 which handle:** the one hashed with the winning bid (= the result and the bid log), not the current one
  (`DropSummary`'s since 0.13.8). A winner tapped on the Winners tab opens a result that says the same name. →
  **taken.**
- **D3 the code in `q`:** an exact code, read leniently (`core.drop_codes.parse`), not a code substring. →
  **taken.**
- **D4 the cursor:** not bound to `q` (a keyset position works under any filter; the frontend sends the same `q`
  with the cursor). → **taken.**
- **D5 a broken award (no registration):** left out of the list (the invariants report it), not 500 and not nulls.
  → **taken.**
- **D6 request 022 (delivery status):** out of B23a; stays proposed; the owner is asked only when a task needs it.
  → **taken.**
- **D7 the image sizes' shape:** keep `Winner.imageSmall` / `imageMedium` required and nullable (0.13.0, already
  coded by drop-frontend), and say so: `Product` leaves a missing size out, `Winner` sends null. → **taken.**
- **D8 the 503:** `/winners` shares the public log's in-flight cap, and the contract gains its `503` (`Busy`). →
  **taken**, then changed by the security review (MINOR 2): a cap of its own, `PUBLIC_LOG_MAX_IN_FLIGHT` in size,
  made on the first read (no `api.py` change), and a statement time limit, both answered 503.
