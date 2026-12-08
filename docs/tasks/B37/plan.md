# B37 plan — Winners: stats and a category filter

**auto-approved** (chain mode from /pm, 8 Dec 2026: the owner's "Start B37"; the recommended answers below are
pre-approved under the standing rule: no money moves, no golden file, no breaking change, no protection removed,
no long run).

Scope brief: project-lead, mode scope (8 Dec): READY TO PLAN yes, size M (~1.5–2 h + tests; the spec says S),
no split, no migration (head 0028), contract 0.13.45 → 0.13.46 (patch).

## 1. The shape (contract 0.13.46)

`GET /winners` gains:
- **`category`** (`ProductCategory`) or **`kind`** (`[kit]`), one at a time. Both → 422 `VALIDATION`,
  `errors[].loc = [query, kind]`. `kind=kit`: the drops whose product is a KIT. `category=X`: the drops whose
  product is a **PRODUCT** of category X; a kit is under Kits only (a GAMING kit is never under GAMING), so no winner
  is counted under two chips. Both combine with `q` and paging.
- **The cursor carries the filter**, as `/drops`' `kind`: an optional `f` member (`"kind:kit"`,
  `"category:PHONE"`), absent without a filter, so every cursor made before 0.13.46 keeps paging the unfiltered list.
  A cursor used with another filter (or none) is 422 `loc: [query, cursor]`. `q` stays out of the cursor, as today.
- **`stats`** (required, `object | null`): `{prizesWon, totalPrizeValueSantim, averageSpentSantim}`.
  - Over every winner the list shows, ignoring `category`, `kind` and `q`; AWARDED and FULFILLED only (the owner:
    "Awarded + delivered only").
  - `totalPrizeValueSantim` sums their `referencePriceSantim`, a null one left out (it still counts in `prizesWon`).
  - `averageSpentSantim` = round half up (total `winnerSpentSantim` ÷ `prizesWon`) in integers
    (`core.reports.mean_half_up`); the total is `core.fees.gross_spend(Σ entry, Σ bid fees)`, the one formula.
  - Null when `prizesWon` < 10 (`service.STATS_MIN_WINNERS`, the owner's "From 10 winners"), and null on every
    page after the first (D2).
- **`filters`** (required, `array | null`): `[{category, count} | {kind: "kit", count}]` on the first page, null on
  later pages. Counts the rows the list shows under each chip (AWARDED, FULFILLED and FORFEITED), ignoring `q` and
  the active filter. Most first; ties in `ProductCategory`'s enum order, then `kit` (D3). Zeros left out (an empty
  history is `[]`).
- The `Cache-Control` rule's `/winners` line names `category` and `kind`; the 422 text names both new cases.

## 2. Acceptance → tests

| Acceptance criterion | Test(s) |
|---|---|
| `kind=kit` returns only kits, `category=X` only PRODUCTs of X (a kit of that category left out), with `q` and paging | `test_b23a_winners_api.py::test_b37_filters_kind_and_category`, `::test_b37_filters_page_and_combine_with_q` |
| A mismatched cursor is 422 (filter → none, none → filter, one filter → another); an old cursor still pages | `test_b23a_winners.py::test_b37_cursor_carries_the_filter`, `::test_b37_cursor_from_another_filter_422`; `test_b23a_winners_api.py::test_b37_filters_page_and_combine_with_q` |
| Both filters together are 422 with `loc` naming `kind`; a bad category is 422 | `test_b23a_winners_api.py::test_bad_params_422` (new rows) |
| `stats` null at 9 qualifying winners, set at 10 | `test_b23a_winners.py::test_b37_stats_from_ten_winners`; `test_b23a_winners_api.py::test_b37_stats_and_filters_over_the_list` |
| FORFEITED in neither the stats nor the average, but in the list and the chips | `test_b23a_winners.py::test_b37_forfeited_in_chips_not_stats`; `test_b23a_winners_api.py::test_b37_stats_and_filters_over_the_list` |
| A null `referencePriceSantim` is left out of the total | `test_b23a_winners_api.py::test_b37_stats_and_filters_over_the_list` (a real null), `test_b23a_winners.py::test_b37_unpriced_drops_still_count_as_won` |
| Rounding tested at .5 | `tests/unit/core/test_reports.py::test_mean_half_up` (2.5 → 3, 1.5 → 2, 1e14 + .5); `test_b23a_winners.py::test_b37_average_rounds_half_up` |
| `filters` leaves out zeros, kits under `kind` only, most first, ties fixed | `test_b23a_winners.py::test_b37_filters_order_and_kits` |
| `stats`/`filters` on the first page only, null later; the same figures under any `q` or filter | `test_b23a_winners_api.py::test_b37_stats_and_filters_over_the_list` |
| Counts equal the list's own rows (a broken award left out of both) | `test_b23a_winners_api.py::test_b37_stats_and_filters_over_the_list` |
| The shared answer's cache headers unchanged, filtered pages shared too; no personal data in the new fields | `tests/unit/test_shared_reads.py` (params), `tests/integration/test_b31_shared_reads.py` (existing), `test_b23a_winners_api.py::test_b37_filtered_pages_are_shared` |
| The aggregates' 10 s copy (D1): reused within 10 s, recounted after, by an injected clock | `test_b23a_winners.py::test_b37_overview_copy` |
| Contract 0.13.46 + CHANGELOG, `make openapi` clean; bodies validate | `tests/contract/test_b23a_responses_match_contract.py` (new bodies: filtered, with stats, a later page), `make openapi`, `tests/contract/test_b17_v2_contract.py` |
| Integer money, never Decimal | `test_b23a_winners_api.py::test_b37_stats_and_filters_over_the_list` (`type(...) is int`) |

## 3. Files

- `contracts/openapi.yaml` (first), `contracts/CHANGELOG.md`, `info.version` 0.13.46.
- `app/core/reports.py`: `mean_half_up` (pure, 100 % covered).
- `app/modules/public_log/repo.py`: one shared FROM/WHERE (`_WINNERS_FROM`) for the list and the counts; the
  filter clause (12 fixed statements); `_WINNER_GROUPS`: one statement, `GROUP BY p.kind, p.category` with
  `FILTER` aggregates, sums cast to bigint (an asyncpg `Decimal` otherwise: rule 1).
- `app/modules/public_log/service.py`: the cursor's `f`, `winners_overview` (pure over the group rows),
  `STATS_MIN_WINNERS`, the 10 s copy (`OverviewCopy`, clock injected), `winners(..., chip=)`.
- `app/modules/public_log/router.py`: `category: ProductCategory | None` (from `drops.interface`, so the generated
  schema `$ref`s it), `kind: Literal["kit"] | None`, both → 422; the copy made on the first read on `app.state`
  (as the cap: `api.py` unchanged).
- `app/shared/shared_reads.py`: `/winners`' params gain `category`, `kind` (else a filtered page is never shared).
- Tests as §2. No migration. No dependency.

## 4. Decisions (recommended answers, pre-approved)

- **D1 — the aggregates' own copy: yes**, 10 s per process (the shared read's N). An unshared first page (with `q`,
  with an Authorization header, or showing a mask) doesn't recount; at worst the chips and stats are 10 s behind the
  items, as a shared page already is. Monotonic clock, injected for tests (no new clock read in a test: B13a). The
  copy is read and filled inside the cap, the snapshot and the 2 s limit; concurrent misses each count (no
  single-flight: one cheap statement). (From the reviews: the count runs in a savepoint; past the 2 s limit the
  first page keeps its items with `stats` and `filters` null, and nobody recounts for 10 s. The contract says so.)
- **D2 — later pages:** `stats` and `filters` are always sent (required), null on later pages: request 028's own
  words ("null … on later pages"), and B36's always-sent rule.
- **D3 — ties:** the `ProductCategory` enum order (PHONE, TV, APPLIANCE, AIRTIME, OTHER, GAMING, BARBER, CAFE, JUICE,
  TAILORING), then `kit`.
- **D4 — BACKLOG §4 `HTTP_STACK` row: left for the owner.** The lead recommended option A (add `shared_reads.py`
  to `tools/selection.py`'s `HTTP_STACK`), but `tests/meta/test_b13_gate.py::test_claude_md_names_make_gate_and_its_perf_paths`
  requires every `HTTP_STACK` path in CLAUDE.md, so A edits CLAUDE.md too, and the row says CLAUDE.md is the
  owner's. B37 doesn't pick. By CLAUDE.md's own words ("`api.py` and its middlewares") B37 touches a perf path:
  `make perf AB=main` is owed with the rest (§3); the row stays open, its trigger noted as met by B37.

## 5. Query cost (`EXPLAIN`)

The counts read the same rows as the list: a pass over the won drops joined to products, awards, the winning bid
(pkey) and the registration (`(drop_id, user_id)` unique). No index serves the won-status set (the list's sort is
unindexed too, B23a plan §5); at demo scale it's a few hundred rows. The `EXPLAIN` on a seeded test database goes
in the report. A new index is BACKLOG §4 B12e's (a migration on `drops`, every perf test by B13d): not here.

## 6. Differences from request 028 and doc conflicts (listed, not resolved silently)

1. **`category` and kits.** 028: "Only winners of drops whose product has this category". The spec (later): PRODUCTs
   only; a kit is under Kits only. The contract says so. drop-frontend: a GAMING kit's win appears under Kits.
2. **`stats`/`filters` "optional" in 028 → required (always sent), null on later pages** (D2). A client that treats
   them as optional is unaffected.
3. **Rounding.** 028: "to the nearest santim"; the spec: half up, in integers. The contract says half up.
4. **`filters` empty history:** `[]` on the first page (028 doesn't say).
5. The spec says the app pages 6 at a time; the contract's page is 20 with no `limit`. 028 asks for none: no change.
6. CLAUDE.md calls `api.py`'s middlewares a perf path while `tools/selection.py` left out `shared_reads.py` (D4).

## 7. Gates and panel

- Standing rule (27 Nov): related tests + `make check`; `make gate`, `make perf AB=main` (required by CLAUDE.md's wording, D4) and
  `make verify` owed in BACKLOG §3. Related tests: the B23a unit/integration/contract files, B23c/B33/B31 contract
  files, `test_shared_reads.py`, `test_b31_shared_reads.py`, `test_api_headers.py`, `test_selection*`,
  `tests/unit/core/test_reports.py`, `make openapi`.
- Panel: contract-keeper, security-privacy, ledger-money (light). Not concurrency-clock (no lock, deadline or DB
  clock).

## 8. Risks

- Chip counts drifting from the list: one shared FROM/WHERE; a test sums the chips against the paged rows.
- Decimal from `SUM`: cast to bigint, asserted `int` in the test.
- A full pass per unshared first page: one statement, the 10 s copy, the 2 s limit (503 past it).
