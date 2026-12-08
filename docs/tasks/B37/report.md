# B37 report: winners stats and a category filter

Branch `task/B37`, chain mode (`/task B37 auto` from /pm, the owner's "Start B37", 8 Dec 2026). Contract
**0.13.46** (patch, additive). No migration, no money moves, no flag, no golden. Not merged, not pushed.

## 1. What changed
- **Contract 0.13.46** (`contracts/openapi.yaml`, `contracts/CHANGELOG.md`), drop-frontend's request 028 with the
  differences in §4:
  - `GET /winners` takes `category` (a `ProductCategory`) or `kind` (`kit`), one at a time. Both together are 422
    with `loc: [query, kind]`. `category=X` returns only PRODUCTs of category X; a kit counts only under `kind=kit`.
  - A cursor belongs to its chip. One from another chip, or from no chip, is 422 `loc: cursor`. Cursors made before
    0.13.46 still page the unfiltered list.
  - The 200 gains `stats` and `filters`. Both are required, sent on the first page, and null on later pages. They
    are also null on a first page whose count couldn't finish in time (see the review fixes).
  - The `Cache-Control` rule's `/winners` line now names `category` and `kind`.
  - The CHANGELOG has a sync note for drop-frontend: a 0.13.45 validator refuses 0.13.46 answers, the mocks need
    both members, and staging must be redeployed first.
- **Code:**
  - `app/core/reports.py`: `mean_half_up`, an integer half-up mean.
  - `app/modules/public_log/repo.py`:
    - one shared FROM/WHERE (`_WINNERS_FROM`) for the list and the counts;
    - 12 fixed list statements (cursor × `q` × no chip / kit / category);
    - `_WINNER_GROUPS`: one `GROUP BY p.kind, p.category` statement with `FILTER` aggregates, its sums cast to
      bigint.
  - `app/modules/public_log/service.py`:
    - the cursor's `f` member, and `winners_chip`;
    - `winners_overview`: chips with kits summed under `kind`, sorted most first, ties in `ProductCategory`'s order
      then kit; stats over AWARDED and FULFILLED only, null below `STATS_MIN_WINNERS` = 10, the average
      `mean_half_up(gross_spend(Σentry, Σspent), won)`;
    - `OverviewCopy`: keeps the counts 10 s per process, with an injected clock. The count runs in a savepoint; if
      it times out (57014), the page returns null for both and nothing recounts for 10 s.
  - `app/modules/public_log/router.py`: the two parameters; the copy lives on `app.state`, made on the first read
    (`api.py` unchanged).
  - `app/shared/shared_reads.py`: `/winners`' cache key params gain `category` and `kind`.
- **Docs:** `app/modules/public_log/README.md` (the `/winners` row); `docs/tasks/README.md` (B37 in flight).

## 2. Criteria ↔ evidence
| Spec criterion | Evidence |
|---|---|
| Each filter returns only its drops, with `q` and paging; a mismatched cursor is 422; both filters 422 | `test_b23a_winners_api.py::test_b37_filters_kind_and_category`, `::test_b37_filters_page_and_combine_with_q` (pages of 1 by chip, each cursor over HTTP, the cursor with no chip / another chip → 422, chip + `q`, an old cursor still pages), `::test_bad_params_422` (6 new rows: an unknown category, `kind=KIT`, `kind=product`, both orders of both filters → `loc: kind`); `test_b23a_winners.py::test_b37_cursor_carries_the_filter`, `::test_b37_cursor_from_another_filter_422`, `::test_b37_odd_filter_member_422`, `::test_b37_one_chip_at_a_time` |
| `stats` null at 9 qualifying winners, set at 10 | `test_b23a_winners.py::test_b37_stats_from_ten_winners`; `test_b23a_winners_api.py::test_b37_stats_and_filters_over_the_list` (13 real drops: 10 won → set; one more forfeited → 9 → null) |
| FORFEITED in neither the stats nor the average, but in the list and the chips | `test_b23a_winners.py::test_b37_forfeited_in_chips_not_stats`; `test_b23a_winners_api.py::test_b37_stats_and_filters_over_the_list` (12 listed, chips 12, stats over the 10 non-forfeited items' own figures) |
| A null `referencePriceSantim` left out of the total | `test_b23a_winners_api.py::test_b37_stats_and_filters_over_the_list` (a real null price, still counted in `prizesWon`); `test_b23a_winners.py::test_b37_unpriced_drops_still_count_as_won` |
| Rounding tested at .5 | `tests/unit/core/test_reports.py::test_mean_half_up` (2.5 → 3, 1.5 → 2, 1e14 + .5 → up), `::test_mean_half_up_refuses`; `test_b23a_winners.py::test_b37_average_rounds_half_up` (1.5, 1.4, 2.5, 0.5) |
| `filters` leaves out zeros, kits under `kind` only, most first | `test_b23a_winners.py::test_b37_filters_order_and_kits`, `::test_b37_unknown_category_sorts_last_among_ties`; over HTTP `test_b37_filters_kind_and_category` (a GAMING kit only under kit, a GAMING product under GAMING) |
| Shared answer's cache headers unchanged; no personal data in the new fields | `test_b23a_winners_api.py::test_b37_filtered_pages_are_shared` (`s-maxage=10` on chip pages, kept and replayed with `Age`, each chip its own entry); `tests/unit/test_shared_reads.py::test_only_the_routes_own_parameters_are_keys` (new rows); `tests/integration/test_b31_shared_reads.py` (unchanged, green); the new members are 3 integers and `{category\|kind, count}` (security review: `shareable()` and `_PERSONAL` unaffected) |
| Contract 0.13.46 + CHANGELOG, `make openapi` clean | `make openapi` → "contract drift: OK"; `tests/contract/test_b23a_responses_match_contract.py` (bodies with a stats row, a later page, both chips, the both-chips 422; the parameters and `STATS_MIN_WINNERS` tied to the contract); all of `tests/contract` green |
| The aggregates' copy (plan D1), its failure mode | `test_b23a_winners.py::test_b37_overview_copy`, `::test_b37_overview_survives_a_slow_count`; `test_b23a_winners_api.py::test_b37_overview_is_kept_ten_seconds`, `::test_b37_a_slow_count_keeps_the_page` (a real 57014 in the savepoint: 200 with the items, both null, one count for two reads) |
| Integer money | `type(...) is int` on the stats over HTTP; `test_b23a_winners.py::test_b37_a_decimal_sum_fails_loudly` |

### Runs (on battery, load ~5–6; no timing is claimed from any of them)
- `tests/integration/test_b23a_winners_api.py`: 32 passed on the final code `953128f` (the B37 tests plus every
  B23a test).
- The related files: `tests/contract/test_b23c_…`, `test_b33_…`, `test_b31_contract.py`, `test_b17_v2_contract.py`,
  `test_b34a_contract.py`, `tests/integration/test_b31_shared_reads.py`, `test_b33_home_additions.py`,
  `test_b23c_photo_consent.py`, `test_me_fields_api.py`, `tests/unit/test_api_headers.py`, `test_observability.py`,
  `tests/ingress/test_ingress.py`. 575 passed, 1 skipped (2 min 38 s), on `ed6f6ef`.
- `tests/contract/test_b23a_responses_match_contract.py` (slow tests included), `tests/unit/test_b23a_winners.py`,
  `tests/unit/test_shared_reads.py`, `tests/unit/core/test_reports.py`, all of `tests/contract`: green on the final
  code.

### `EXPLAIN (ANALYZE, BUFFERS)` of `_WINNER_GROUPS` (dev database, 223 won drops; spec scope 5)
- `GroupAggregate` ← `Sort` (223 rows, 40 kB) ← nested loops:
  - a hash join of `registrations` (seq scan, 1,220 rows) with `awards` (seq scan, 223);
  - `bids_drop_user_idx` for the winning bid;
  - `drops_pkey`, filtered on the won statuses and `closed_at`;
  - `products_pkey`, filtered on `cardinality(images) > 0`.
- Execution 2.0 ms (4.8 ms in the first run), 1,832 shared-buffer hits, no disk reads.
- Each step either uses an existing index or is a sequential pass over a table the list's own unindexed sort
  already scans. No new index. The index for `/winners` stays BACKLOG §4 B12e's: a migration on `drops`, which
  means every perf test under B13d.

## 3. Reviews (panel: contract-keeper, security-privacy, ledger-money)
- **ledger-money:** 0 BLOCKER, 0 MAJOR, 0 MINOR, 4 NIT.
  - Fixed: NIT 1 (`require_int` on the sums, so a lost bigint cast fails loudly; a new test), NIT 2 (a misnamed
    unit test renamed; the null-price evidence points to the integration test), NIT 3 (a docstring).
  - Left: NIT 4 (an odd-cent mean through SQL). The rounding is covered by the unit tests.
- **security-privacy:** 0 BLOCKER, 0 MAJOR, 2 MINOR, 4 NIT.
  - MINOR 1 fixed: a count past the 2 s limit was retried on every first page and turned it into a 503. It now runs
    in a savepoint; past the limit the page keeps its items with both members null, and nothing recounts for 10 s.
  - MINOR 2 (the `EXPLAIN`) done: §2.
  - NIT 1 fixed: `oneOf` on the chip entry.
  - NIT 2 fixed: "up to 20 s old in all" on a shared page.
  - NIT 3 fixed: an older count never replaces a newer one.
  - NIT 4 fixed: `kind=product` is named as a 422 in the contract.
- **contract-keeper:** 0 BLOCKER, 1 MAJOR, 2 MINOR, 3 NIT.
  - MAJOR 1 fixed. It was about the fallback, then uncommitted, which served an old copy after a timed-out count.
    That broke "null on later pages" and "up to 10 s". Now it returns nulls only, and the contract describes the
    rare null first page.
  - MINOR 1 fixed: the CHANGELOG sync note (a 0.13.45 validator, mocks, staging first).
  - MINOR 2 fixed: `oneOf`.
  - NIT 1 fixed: 20 s.
  - NIT 2 fixed: the cursor rule is one sentence.
  - NIT 3 fixed: keep showing the URL's chip while `filters` lags.
- The fixes (`5d2ec8b`, `b051cc9`, `953128f`) were not re-read by the reviewers.

## 4. Differences from request 028 (all in the contract or the CHANGELOG)
1. `category` returns PRODUCTs only. A kit counts only under `kind=kit` (028: "whose product has this category").
   This follows the spec.
2. `stats` and `filters` are required (always sent) where 028 had them optional. They are null on later pages, as
   028 said.
3. The average rounds half up (028: "to the nearest santim").
4. `filters` is `[]` with no winners (028 didn't say).
5. A filter entry is a `oneOf` (exactly one of `category` or `kind`). 028 said so only in prose.
6. New since 028: a rare first page with both members null when the count can't finish in time.
7. The spec says the app pages 6 at a time; the page stays 20 with no `limit`. 028 asks for none.

## 5. Deviations and decisions
- Size: M, not S (the lead's scope).
- D1: the aggregates get a 10 s copy per process. D2: always sent, null on later pages. D3: ties in
  `ProductCategory`'s order, then kit. All as planned.
- D4: the BACKLOG §4 `HTTP_STACK` row is left for the owner.
  - The lead recommended adding `shared_reads.py` to `tools/selection.py`'s `HTTP_STACK`.
  - `tests/meta/test_b13_gate.py::test_claude_md_names_make_gate_and_its_perf_paths` requires every `HTTP_STACK`
    path to be named in CLAUDE.md, so that change would edit CLAUDE.md, the owner's file.
  - B37 meets the row's trigger: it changes `shared_reads.py` without changing `api.py`.
  - By CLAUDE.md's wording ("api.py and its middlewares"), B37 touches a perf path, so `make perf AB=main` is owed.

## 6. Gates not run (standing rule of 27 Nov: related tests + `make check`)
- `make gate`: owed (BACKLOG §3).
- `make perf AB=main`: owed (BACKLOG §3), required by CLAUDE.md's wording (§5). B37's change to the shared-read
  middleware is two names added to `/winners`' parameter set. No timing is claimed.
- `make verify`: owed at the owner's word.
- `make check`: green on `953128f` (exit 0, 4 min 26 s; ruff, mypy, the unit and golden tests, import-linter 6 of 6
  kept; the pass count wasn't captured).

## 7. Follow-ups
- BACKLOG §4 `HTTP_STACK` row: its trigger is met by B37; the owner picks between `tools/selection.py` plus a
  CLAUDE.md line, or narrowing CLAUDE.md.
- drop-frontend: request 028 → `in-contract` at the merge (their file; /pm tells their PM). F100 ships its stats row
  and chips once staging answers 0.13.46.
- Money NIT 4 (an odd-cent mean through SQL in the integration test): optional, no row.
