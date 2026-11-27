# B19a report — drop codes and the catalogue

**Status:** ready for /pm to merge after B16d: code, contract 0.13.7 and migration 0015 done; three reviews (no
BLOCKER or MAJOR, every MINOR fixed); `make check` green; the migration's test file (46) and the API's three (114)
passed. **`make gate` and `make perf AB=main` owed at the owner's word.** Branch `task/B19a` in the worktree
`.claude/worktrees/b19-16ec44`, from `main` `12a1bd2`, beside B16d (parallel mode). Not pushed.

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
The tests for each criterion are in `plan.md` §2. What ran (no slow test ran but the migration's own file, below):

| Criterion | Evidence |
|---|---|
| 1. Every drop has a code (unique, frozen, backfilled) | `tests/unit/core/test_drop_codes.py` (the SQL's alphabet and pattern = core's = the contract's): passed. `tests/integration/test_b19_migration.py`: see Gates |
| 2. `GET /drops/by-code/{code}` | `test_drop_codes.py` (every spelling, look-alikes, non-codes, two Hypothesis properties, 100 % coverage): passed. `test_drops_api.py`'s by-code tests: written, **not run** (slow, owed with the gate) |
| 3. Caching | `tests/unit/test_api_headers.py` (by-code a public read; every non-200 `no-store`; other drop paths never cached; writes never): passed. `test_drops_api.py::test_cache_headers`: not run |
| 4. Codes on the wire | `test_drops_api.py`, `test_admin_drops_api.py::test_create_answers_the_code`, `test_b19a_responses_match_contract.py`: not run |
| 5. The catalogue fields | `test_b19_migration.py` (CHECKs): see Gates. `test_drops_api.py`'s catalogue tests: not run |
| 6. Links use `/drop?code=` | `tests/unit/test_shared_basics.py` (the template's checks, `{drop_id}` refused): passed. The share test: not run |
| 7. The contract | `tests/contract/test_b17_v2_contract.py` (C13, C17 here; C29, C31 B19b; no B19 mark; every mark in the CHANGELOG), `test_routes_match_contract.py` (by-code served): passed; `python -m tools.contract_drift`: OK. The response-schema tests (`test_b05…`, `test_b19a…`): not run |
| 8. Seed and helpers | `test_b19_migration.py::test_seed_products_carry_the_catalogue`: see Gates |
| 9. Route order | `test_drops_api.py::test_by_code_route_wins_over_drop_id_routes`: not run |
| 10. The version reader out of `api.py` | `tests/unit/test_contract_version.py`: passed |

## Gates
- **`make check`** on `16504db`: green (3,222 passed, 1 skipped, 8 xfailed; ruff, mypy, golden, import-linter: 6
  contracts kept).
- **After merging `main` (B16d, `57d731b`, contract 0.13.6)** into the branch (`9d45980`; conflicts only in
  `info.version`, kept 0.13.7, and the CHANGELOG, 0.13.7 above 0.13.6): `make check` green (3,227 passed, 1
  skipped, 7 xfailed), `make openapi` (contract drift OK), `tools.contract_marks` OK, `tests/contract -m "not
  slow"` passed.
- **Every fast test with coverage** (the gate's fast step, `-m "not slow and not perf and not load and not
  chaos" --cov --cov-fail-under=100`) on `1cf114c`: passed, 100 % (`app/core/drop_codes.py` included); re-run on
  the fast files after each review's fixes.
- **Static** (the gate's): ruff, `ruff format --check`, mypy (550 files), import-linter, contract drift, `make
  golden` (no diff), bandit: clean. pip-audit: not run (`uv.lock` unchanged).
- **`make gate DRY=1`** on `771382f`: 124 of 138 slow test files, 2,025 of 2,181 slow tests (0015 on `drops` and
  `products`, B13d D2), and all 18 perf tests (0015 on bid-transaction tables; `api.py`).
- **`make gate` and `make perf AB=main`: not run, owed at the owner's word** ("We will make any make runs, let
  move to other processes", 27 Nov 2026, relayed by /pm: no long `make` runs). See "Board changes for the merge".
- **The migration's own test file** (`tests/integration/test_b19_migration.py`, at /pm's allowance, after B16d's
  "ended"): **46 passed** on the fix commit. Its first run found two bugs, both fixed: `tools/seed.py` built the
  codes with `dict(result.tuples())`, which SQLAlchemy 2.1 reads as a mapping (`make seed` would have crashed),
  and the live-drop guard's test used `min(uuid)`, which Postgres lacks. So 0015's upgrade, backfill (900 drops),
  CHECKs, frozen code, function grants, the live-drop refusal and the downgrade ran on a real Postgres 16.
- **The API's new and changed test files** (`test_drops_api.py`, `test_admin_drops_api.py`,
  `test_b19a_responses_match_contract.py`), at the owner's yes (27 Nov 2026, "Yes, run them", after B16d's go):
  **114 passed** on `0492025`, first run.
- **Not run:** the other changed slow files (`test_b05_responses_match_contract.py`, `test_migrations.py`,
  `tests/ingress/test_ingress.py`) and every other slow test the diff reaches; they are in the owed `make gate`.

## Reviews
Run before the gate, on `6c5ba1e`–`771382f` (read-only; no slow test run during them).

- **security-privacy:** no BLOCKER, no MAJOR. Fixed in `2697622`:
  - MINOR 1: a typed code is the one hand-typed path parameter, so a phone number typed into the code box would
    reach nginx's access log. The public ingress now logs a by-code path that isn't code-shaped as
    `/v1/drops/by-code/-` (`drop-public.conf.template`, `tests/ingress/test_ingress.py::
    test_a_typed_drop_code_is_logged_only_when_code_shaped`, nginx README rule 9), and the contract asks the
    client to send normalised codes only. The app writes no access log; Sentry goes through `scrub`. (Span
    attributes keep the raw path: a follow-up, below.)
  - NIT 1: a non-code is refused before the snapshot (`service.public_code`): junk takes no pool connection.
  - NIT 2: image URLs are plain ASCII with a host (`HTTPS_URL`: no quotes, brackets, spaces, controls, bidi or
    zero-width characters, no empty host), tested with each.
  - NIT 3: the DRAFT / unknown / non-code 404s are compared whole (body and headers).
  - NIT 4: `drop_code()` gives up after 32 draws (`unique_violation`).
  - Checked and fine: no DRAFT leak (same SQL, same static 404, `no-store`), caching (only anonymous 200s, `Vary:
    Authorization, Origin`, no poisoning), codes from a CSPRNG and enumeration finds only what `GET /drops` lists,
    no input echoed, bound SQL only, the functions' owner, grants and `search_path`, the share template's checks.
- **contract-keeper:** no BLOCKER, no MAJOR. Fixed in `09b872e`:
  - MINOR 1: the CHANGELOG gets a **deploy order** (this server with drop-frontend's 0.13.7 sync: a mini-app on
    0.13.6 or older can't open `?code=` links, and the server can't send `?id=` ones any more), and "Retires"
    reworded (keep reading `?id=` for links already sent).
  - MINOR 2: an admin create first sent before 0.13.7 replays its stored 201 without `code`: said in the CHANGELOG.
  - NITs fixed: the caching line (404, 422, 429, 5xx), `referencePriceSantim` required on `Product` too (always
    sent; only `DropDetail` uses `Product`), AIRTIME's note, the by-code path's `minLength`/`maxLength` dropped
    (any string; a non-code is 404), line wraps, TDD's `/drop?code=` example. NIT 7 (parse before the snapshot)
    is security NIT 1.
  - NITs left (follow-ups): the missing-size convention differs for B22's `MyDropRow` and B23's `Winner`
    (required and nullable there, left out here: 0.13.0's); `AdminDropRow` has no `code` (ask drop-frontend).
  - Merge preview with `task/B16d`: three easy conflicts (`info.version`, the CHANGELOG's order, both
    `test_no_b16d_mark_left` and `test_no_b19_mark_left`).
- **concurrency-clock:** no BLOCKER, no MAJOR. Fixed in `030c3bb`:
  - MINOR 1: admin create locks its product before inserting the drop, the reverse of 0015's `LOCK drops,
    products`: a create at the deploy's moment can deadlock with it, found within 1 s, and either side retries
    (said in the migration; the LOCK order is every reader's, so it stays).
  - MINOR 2: the bid path does pay a little: the bid's UPDATE changes `deadline_at` (in
    `drops_live_deadline_idx`), so it is never HOT and now adds an entry to `drops_code_uq` and checks
    `drops_code_valid`. A few µs against the 5 ms p95; `make perf AB=main` measures it (below). If it shows a
    step: the pattern check can move to an INSERT trigger.
  - MINOR 3: applying 0015 while a drop runs would hold every bid (and could refuse one as late under rule 2):
    0015 now refuses (55006) while a drop is LIVE or PAUSED, tested
    (`test_upgrade_refuses_while_a_drop_runs`). Deploy note: apply it between drops.
  - NIT 4: the unique index is built before the backfill (each draw an index probe). NIT 6: the plan's "2xx/304"
    is "200". NIT 5 (map a code collision to 503) left: the 500 rolls back and a same-key retry works.
  - Checked and fine: `_COLS` / `_LOCK_UPDATE` lock the same rows, `_LOCK_BID` and the engine's statements are
    unchanged, the DEFAULT runs on INSERT only, no `SELECT *` on the two tables, the migration's SQL compiles with
    no bind parameters, the by-code read, the header check's cost, B13a (no new clock or deadline).

## Deviations
- **The split** (the owner's D1): B19b's half of the spec (the result fields, the bid log's order) is not built;
  its marks carry `B19b` and its spec is written.
- **No gate:** `make gate` and `make perf AB=main` were not run, at the owner's word (above); the spec's "make
  verify" was read as `make gate` (D3) and that is owed too.
- **Beyond the spec:** 0015 refuses while a drop is LIVE or PAUSED (concurrency review MINOR 3), and the public
  ingress masks non-code by-code paths in its log (security review MINOR 1). The contract version reader moved
  out of `api.py` (BACKLOG §4 fold).
- **Admin create** keeps `productId` (the owner's D5): the spec's "admin create takes them" is met through the
  product the drop names; drop-frontend needs no product route before its F11 scope.

## Follow-ups
1. **B19b** (the rest of B19; its spec is written, `docs/tasks/B19b/spec.md`): `DropResult`'s seven fields (`endedAt` from `closed_at`, or the
   `drop.cancelled` audit row for a cancelled drop that had started: no migration) and the bid log's `order` /
   `beforeSeq`. Its marks carry `x-task: B19b`. It changes `modules/public_log` with no perf path, so BACKLOG §3's
   B13b row ("widen the perf paths to the bid transaction's code") is due before it.
2. **drop-frontend:** sync 0.13.7, paired with this deploy (the CHANGELOG's deploy order). Its answer on an admin
   product route (27 Nov 2026, its PM session): **not now**. V14 (its F11) waits until after F36, the V2
   acceptance pass; whether the console makes products (a product library, an evidence upload) is the owner's
   call at F11's scope, and would come as a contract request then. So there is no B19c now. (It first read admin
   create as taking the product fields inline, from my question's wording; corrected with it: `productId` only,
   the owner's D5.) At F11's scope, ask whether the console wants `code` on `AdminDropRow` (contract-keeper NIT 6).
3. **Staging:** `SHARE_URL_TEMPLATE` must change from `…/drop?id={drop_id}` to `…/drop?code={code}` with this
   deploy, or the API refuses to start.
4. Span attributes (`http.target`, `url.path`) keep a typed by-code path unredacted (`app/shared/observability.py`
   `scrub_span`); the ingress masks its own log, the app writes none. Running `redaction.scrub` over string span
   attributes is the security review's optional part of MINOR 1 — B12a (observability).
5. B22 / B23 plans: their `MyDropRow.product.imageSmall` and `Winner.imageSmall/imageMedium` are required and
   nullable (0.13.0), where `Product` and `DropSummary.product` leave a missing size out: align or say so
   (contract-keeper NIT 5).
6. Before any admin product route (F11's scope): a CDN host allowlist for the image URLs (security NIT 2).

## Board changes for the merge
For /pm to fold in (B16d keeps the board files in this parallel run):
- **README Next up:** B19a done; B19 split into B19a (done) and B19b (its spec written in this branch: `docs/tasks/B19b/spec.md`). B26 is
  next on M2's line (B19 → B26 → B20 → B21); B20, B22, B24 and B25 need B19a only, B23 needs B19b.
- **BACKLOG §4 "### B19":** "012: imageSmall / imageMedium" done (B19a); "`/drops/by-code/{code}` joins the
  anonymous cacheable reads … errors `no-store`" done (B19a); "017, part: `endedAt`" → B19b; "An admin product
  route if V14 needs …" closed: drop-frontend, 27 Nov 2026, not before its F11 scope (after F36); a contract
  request then if the owner wants products made from the console.
- **BACKLOG §4:** "Five specs' Gates still say `make verify`": B19's read as `make gate` (B19a's spec says so);
  four left (B16b, B20, B25, B26). "`contract_version()` lives in `app/entrypoints/api.py`": done (B19a, moved
  to `app/shared/contract_version.py`).
- **BACKLOG §3, owed at the owner's word** ("We will make any make runs, let move to other processes", 27 Nov
  2026, relayed by /pm and read as no long `make` runs): B19a's **`make gate`** (`DIFF=main..task/B19a`: 2,025 of
  2,181 slow tests, ~30 min) and **`make perf AB=main`** on all 18 perf tests (~15–20 min + settle; base
  `12a1bd2`, or main after B16d's merge), on AC power, alone on the machine. The perf run must quote
  `test_bid_tx_p95_under_5ms_at_200_per_s` and `test_bid_http_p95_reported` (concurrency review MINOR 2: the bid
  UPDATE's extra index entry and CHECK). B19a merged without them.
- **BACKLOG §3:** "B13d D2's cost … before B19's gate": the owner accepted it for 0015 at the plan gate (27 Nov
  2026, "Yes, run it"), then deferred the run (above); the row stays for the next migration on a core table.
- **BACKLOG §2:** drop-frontend: sync 0.13.7 with the deploy order (Follow-ups 2).
- **New rows:** Follow-ups 3 (staging's `SHARE_URL_TEMPLATE`, and apply 0015 between drops: it refuses while one
  is LIVE or PAUSED), 4 (span attributes, B12a), 5 (B22/B23 size convention), 6 (a CDN allowlist before any admin
  product route).
- Specs that name B19 as a dependency (B20, B21, B22, B23, B24, B25): B19a for all but B23 (B19b), so the board shows them waiting on the right part.
