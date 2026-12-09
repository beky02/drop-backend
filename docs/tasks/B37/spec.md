# B37 — Winners: stats and a category filter

**Status:** built 8 Dec 2026 on `task/B37` (contract 0.13.46; report `report.md`). Proposed 8 Dec 2026 by /pm. drop-frontend's PM asked for it for the owner's desktop Winners page (F100,
the boards "Winners · guest" and "Winners"). /pm proposed the shape on 8 Dec. Their contract request is
`../drop-frontend/docs/contract-requests/028-winners-stats-and-category-filter.md` (their main, 8 Dec), which uses
that shape unchanged. Match it, and list any difference in `plan.md`.
The owner's answers (8 Dec, relayed by drop-frontend's PM; the go is confirmed in /pm's session):
- forfeited wins: "Awarded + delivered only";
- the stats row: "From 10 winners".
**Depends on:** B23a (the public winners list), B23c (the winner fields), B33 (`kind`).
**Read first:**
- CLAUDE.md: rules 7 and 11, the architecture boundaries.
- `contracts/openapi.yaml`: `GET /winners` (the shared answer, its `Cache-Control` rule, the per-process cap on reads
  in flight, the time limit), `Winner`, `ProductCategory`, `ProductKind`, and `GET /drops`' `kind` (the cursor rule to
  copy).
- `app/modules/public_log/repo.py`, `service.py` and `router.py` (the winners read). B23a's spec and report.

## Why
The desktop Winners page shows two things 0.13.45 can't give:
- a stats row: prizes won · total prize value · the average a winner spent (entry included);
- chips (All · Phones · TVs · Home · Kits) with counts.
The app pages 6 winners at a time, so it can't count over the whole history itself.

## Scope
Additive. Contract 0.13.46 (patch). No migration expected, no money moves, no flag.
1. **Filters on `GET /winners`:** `category` (a `ProductCategory`) or `kind` (`kit`), one at a time (both → 422
   VALIDATION, `errors[].loc` names `kind`).
   - `kind=kit`: the drops whose product is a KIT.
   - `category=X`: the drops whose product is a **PRODUCT** with category X. Kits are left out, so a game-zone kit
     (category GAMING) is under Kits only and the chips never count one winner twice. The plan says so in the
     contract text.
   - Both combine with `q`. A cursor belongs to its filter, as `/drops`' `kind`: a cursor from one filter (or none)
     on another is 422.
2. **`stats`** on the first page only (no cursor): `{ prizesWon, totalPrizeValueSantim, averageSpentSantim } | null`.
   - It's over every winner, ignoring `category`, `kind` and `q`, so every first page carries the same figures.
   - It counts AWARDED and FULFILLED drops only (the owner: "Awarded + delivered only"; a FORFEITED prize reached
     nobody). FORFEITED wins stay in the list and in the chip counts.
   - `totalPrizeValueSantim`: the sum of their `referencePriceSantim`, leaving out a null one.
   - `averageSpentSantim`: the mean `winnerSpentSantim` (entry included, as `Winner.winnerSpentSantim`) over the same
     drops, rounded to the nearest santim, half up, in integer arithmetic (rule 1: never a float).
   - It's null when `prizesWon` is below 10 (a server constant, the owner's "From 10 winners"), and absent or null on
     later pages: the plan picks one and the contract says which.
3. **`filters`** on the first page only: `[{ category | kind, count }]`, exactly one of `category` or `kind` per entry,
   counting the rows the list itself shows (AWARDED, FULFILLED and FORFEITED) under that chip. It ignores `q` and the
   active filter. Most first, ties in a fixed order the plan names; zero counts left out. Labels are the app's copy.
4. **Privacy and caching (rule 11):** `stats` and `filters` are counts and sums only, with no handle, mask or photo.
   They sit on the shared answer under the existing `Cache-Control` rule. A page that is never shared, because it
   shows a `winnerPhoneMask` or a `deliveryPhotoUrl`, still carries them. The plan says whether the aggregates get
   their own short in-process cache, so an unshared first page doesn't recount, and keeps the read inside the
   existing cap and time limit.
5. **Query cost:** the plan checks the counts' plan (`EXPLAIN`) against the existing indexes on `drops`, `products`
   and the winners' join. A new index is a migration: say so in the plan, with B13d's perf rule if the table is one
   the bid transaction uses (`drops`).

## Out of scope
- The phone Winners page's chips (the app's, later, on the same fields).
- A desktop result page (the owner: "Phone result page" until one is designed).
- Per-category stats.

## Acceptance
- Each filter returns only its drops, with `q` and paging, and a mismatched cursor is 422. Both filters together are
  422.
- `stats` is null at 9 qualifying winners and set at 10. FORFEITED wins are counted in neither the stats nor the
  average, but they are in the list and the chip counts. A null `referencePriceSantim` is left out of the total. The
  rounding is tested at .5.
- `filters` leaves out zeros, puts kits under `kind` only, and orders most first.
- The shared answer's cache headers are unchanged, with no personal data in the new fields.
- Contract 0.13.46 with the CHANGELOG entry, and `make openapi` clean. Tests related to the task plus `make check`.
  `make gate` is owed per the standing rule.

## Size
S: about 1–2 h plus tests.
