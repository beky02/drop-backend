# B19a report — drop codes and the catalogue

**Status:** DRAFT (gate not run yet).

## What changed
The owner approved the plan at its gate (27 Nov 2026), every recommendation: the split (B19a here, B19b later),
`make gate` for the spec's `make verify` with B13d D2's cost accepted for 0015, the run beside B16d with the
contract chained, products seed-only, `category` NOT NULL `OTHER`, AIRTIME kept, request 012's sizes in the text.

- **Contract 0.13.7** (patch, written above B16d's 0.13.6): `GET /drops/by-code/{code}` served; `DropSummary.code`
  required; `Product.category` / `imageSmall` / `imageMedium` and `DropSummary.product.{imageSmall, imageMedium,
  category, referencePriceSantim}` built, `category` and `referencePriceSantim` required, the sizes optional (left
  out when the catalogue has none) with request 012's 160 px / 720 px; `ProductCategory` unmarked; the share
  operation's B19 `x-pending` off (links `/drop?code=`); the `Cache-Control` rule: only the 200s of the anonymous
  drop reads may be cached. The result fields and the bid log's `order` / `beforeSeq` retagged `B19b`. CHANGELOG
  0.13.7. No golden CSV, `ErrorCode` or WS change.
- **Migration 0015** (`0015_drop_codes_catalogue`): `drops.code` (DEFAULT `drop_code()`, 25 CSPRNG bits from
  `gen_random_uuid()`, drawn again while taken; existing drops backfilled row by row; NOT NULL, CHECK, UNIQUE
  `drops_code_uq`), `drops_code_frozen` (`BEFORE UPDATE OF code … WHEN distinct`: never fired by a bid's UPDATE);
  `products.category` (NOT NULL DEFAULT `OTHER`, CHECK), `image_small` / `image_medium` (https, ≤ 2,048). `lock_timeout`
  2 s, `drops` then `products` ACCESS EXCLUSIVE.
- **`app/core/drop_codes.py`** (pure, 100 %): `ALPHABET`, `PATTERN`, `parse` (any case, with or without `DR-` or
  `DR`, O → 0, I/L → 1, ASCII only, ≤ 12 characters; else None).
- **`app/modules/drops`:** `DropView.code`, `ProductView.category / image_small / image_medium`; `_COLS` reads them
  (`_LOCK_BID` unchanged); `get_public_by_code` (404 for a non-code, an unknown code, a DRAFT's); `GET
  /drops/by-code/{code}` declared before every `/drops/{dropId}/…` route (one `_detail` helper with `GET
  /drops/{dropId}`); `to_json` leaves out null sizes; `share` fills `{code}`.
- **`app/shared/config.py`:** `SHARE_URL_TEMPLATE` takes `{code}` (default `http://localhost:3000/drop?code={code}`);
  a template without exactly one `{code}`, or still holding `{drop_id}`, refuses to start. `.env.example`.
- **`app/entrypoints/api.py`:** `_PUBLIC_DROP_READ` takes `/v1/drops/by-code/<x>`; a public drop read is cacheable
  only on a 200 (every error `no-store`). The contract version reader moved to `app/shared/contract_version.py`
  (BACKLOG §4 fold, off the perf paths).
- **Seed and helpers:** `tools/seed.py` (PHONE and TV with both sizes; prints the codes); `tests/_drops.py`
  (`insert_product(category=, image_small=, image_medium=)`, `insert_drop(code=)`).
- **Docs:** TDD §4.1's B19a note; the drops and core READMEs; B19's spec notes the split; B19a's spec.

## Criteria ↔ evidence
(after the gate)

## Gates
(after the gate)

## Reviews
(after the reviews)

## Deviations

## Follow-ups

## Board changes for the merge
