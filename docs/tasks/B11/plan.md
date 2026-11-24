# B11 — Public log, daily hash, verifier, support, reports — plan

**Branch:** `task/B11` (from `main` ef90861) · **Status:** approved 24 Nov 2026 as written (recommended option A for D1–D13).
**Sources:** `spec.md` (scope, criteria, the B05 and B07 hand-offs); TDD §0 rows 6 and 12, §3.2, §3.4, §4 (`drops`,
`bids`, `ledger_entries`, nightly invariants), §7.1, §7.3, §7.4, §8.1, §8.2, §12; PRD §6 (refunds, receipts), §7.1–7.2,
§8 (reports, roles), §9 (funding ratio), §11 (KPIs, "the daily hash verifies"); CLAUDE.md rules 1–11; ADR-002 (B15),
ADR-005, ADR-010, ADR-011; B02 report (C5, C9 hand-offs to B11), B05 report (money M2), B07 plan/report (D1–D4
hand-off, D18); `contracts/openapi.yaml` 0.11.0; `contracts/golden/hash_chain_cases.csv`.
**Golden CSVs:** one new file, `daily_root_cases.csv`, from `tools/gen_golden.py` (D12). Existing files unchanged.
**New dependencies:** none (`csv`, `hashlib`, `json`, `argparse`: standard library).
**`make perf`:** not required with D5 = A. B11 changes no bid path, engine, gateway or webhook code: the new reads live
in the new modules, `app/modules/bids` and `app/modules/registrations` are not edited, and the new worker job runs in
the worker. The report will show `git diff main -- app/modules/bids app/modules/registrations app/modules/lifecycle
app/entrypoints/engine.py app/entrypoints/gateway.py app/modules/live app/modules/topups/webhooks.py` is empty.

## 1. Acceptance criteria → tests

DB tests are `@pytest.mark.slow` (Testcontainers Postgres + Redis); API calls go through the real app in-process
(`httpx.ASGITransport`), as in B05–B10. Closed drops are real: a LIVE drop on the DB clock (`tests/_drops.py`), bids
through `POST /drops/{id}/bids` (balance and token bids), closed by `lifecycle.close_due`. No timing assertions (B13).

| # | Criterion | Test(s) |
|---|---|---|
| 1 | Verifier passes on a real closed drop and fails if any row is edited | **Core, tests first:** `tests/unit/core/test_hashchain_verify.py`: `::test_golden_chain_verifies` (the golden rows through `core.hashchain.verify_chain`), `::test_each_edit_reported[...]` (seq gap, seq repeat, wrong genesis, broken link, a hash that doesn't recompute, `accepted_at` going down, non-canonical handle / time / hex, wrong terms) with the row and reason. **Tool:** `tests/integration/test_public_log_api.py::test_verifier_passes_on_real_closed_drop` (3 bidders, ≥ 8 bids incl. a token bid, closed → AWARDED; `GET /public/drops/{id}/log.csv`; the terms from `GET /drops/{id}`; `python -I tools/verify_hash_chain.py` as a subprocess from an empty temp dir → exit 0; its printed final hash = `GET /drops/{id}/result` `finalHash` = `drops.last_bid_hash`). `::test_verifier_fails_if_any_row_is_edited[row × column]`: every row (genesis included) × every column changed minimally (one hex digit, +1 ms, ±1, one letter of the handle), plus a deleted row, two rows swapped, a row duplicated, a row added at the end, and a wrong `--drop`/`--start`/`--ladder`/`--phases` → exit 1 naming the row. `::test_no_winner_log_is_genesis_only` (final = genesis), `::test_cancelled_live_drop_log_verifies`. **Property:** `tests/property/test_verifier_props.py::test_any_single_edit_fails` (Hypothesis: random chains of 0–30 bids built with `core.hashchain`; one random edit of one cell, or a row deleted / swapped / duplicated → the tool's `verify` returns a failure), `::test_standalone_copy_matches_core` (the tool's `h0`/`hn` = core's on random canonical inputs). **Golden:** `tests/golden/test_verifier_on_golden.py` (the tool on `contracts/golden/hash_chain_cases.csv` → OK). **Meta:** `tests/meta/test_verifier_standalone.py` (AST: the tool imports only the standard library; it runs with `python -I` outside the repo). |
| 2 | Daily root reproducible from the per-drop final hashes | **Core:** `tests/unit/core/test_daily_root.py` (`daily_root` = sha256 of the sorted lowercase hex hashes joined by `\|`; order-independent; empty day = sha256 of the empty string; refuses upper-case, non-hex, duplicates). **Golden:** `daily_root_cases.csv` + `tests/golden/test_daily_root_cases.py` (D12). **Integration** `tests/integration/test_daily_root.py::test_root_reproducible_from_final_hashes`: one Addis day with an AWARDED drop, a NO_WINNER drop and a drop cancelled after its start (D1), plus a POSTPONED one and a drop that closed 1 ms after Addis midnight (both left out) → `publish_daily_roots` → `GET /public/hash/daily/{date}`: (a) `rootHash` recomputes from the listed `finalHash`es; (b) each `finalHash` = that drop's `GET /drops/{id}/result` `finalHash` = the last row of its `log.csv`; (c) `python -I tools/verify_daily_root.py root.json` → exit 0, and with one hash edited → exit 1. `::test_midnight_boundary` (closed at 20:59:59.999 UTC → that day; 21:00:00.000 UTC → the next), `::test_publish_waits_for_an_overdue_live_drop` (a LIVE drop whose deadline is before the day's end blocks the day; once closed, the day is published with it), `::test_publish_is_once_and_append_only` (a second run changes nothing; `UPDATE`/`DELETE` as `drop_app` refused), `::test_broken_chain_is_not_published` (a bid hash corrupted as the migrator → the day stays unpublished, one error log line with ids only, retried next run), `::test_unpublished_day_404`, `::test_empty_day_root`, `::test_days_published_in_order_after_downtime`. `tests/unit/test_worker_schedule.py::test_daily_root_cron` (every 5 min, first eligible run 21:05 UTC = 00:05 Addis). **Invariants:** `tests/integration/test_invariants_b11.py::test_daily_root_mismatch_detected`, `::test_genesis_mismatch_detected`. |
| 3 | Report totals equal ledger sums for the period | `tests/integration/test_reports.py::test_drop_report_equals_ledger`: a drop with an entry fee, balance and token bids from 4 users, one `DISPUTE_REFUND` of a bid fee booked through `wallet.refund_spend` (no API books one yet), closed → `GET /admin/reports/drops/{id}`: `feesCollectedSantim` = an independent SQL sum over `ledger_entries` (that drop's debits minus the reversals pointing at them), and gross / refunded likewise; registrations, active bidders, bids, tokens, winner, delivery status checked against the tables. `::test_cancelled_drop_report_nets_to_zero`. `::test_compliance_totals_equal_ledger_sums_for_the_month`: entries inside the Addis month and on both sides of its edges (inserted with explicit `created_at` as the migrator, on users with their own consistent chains) → `GET /admin/reports/compliance?month=` → for **every** ledger type, count and Σ santim = SQL over `[month start, next month start)` Addis; fees net, top-5 % share and the other metrics against independent SQL. `::test_drops_csv_rows_equal_drop_reports` (each row of `GET /admin/reports/drops?month=` = that drop's JSON report). `::test_report_roles[...]` (403 for the roles in D6, 401 for a user token). **Core:** `tests/unit/core/test_reports.py` (top-share in basis points from integers, ties, empty; funding ratio half-up) and `tests/property/test_reports_props.py::test_top_share_bounds`. |

**Spec scope beyond the three criteria**

| Scope item | Test(s) |
|---|---|
| `GET /drops/{dropId}/bids` (paged) | `test_public_log_api.py::test_bids_paged_by_after_seq` (`afterSeq` exclusive, `limit` 1–500, ordered by seq; the pages join up to the whole log), `::test_phone_mask_only_if_opted_in` (current opt-in, as the live snapshot), `::test_live_drop_log_so_far`, `::test_unknown_or_draft_404`, `::test_bad_params_422[afterSeq=-1\|limit=0\|limit=501\|not-a-uuid]`, `::test_no_full_msisdn_anywhere` |
| `GET /public/drops/{dropId}/log.csv` | `::test_csv_columns_and_genesis_row` (D3), `::test_scheduled_drop_header_only`, `::test_csv_content_type_and_no_store`, `::test_csv_equals_paged_json` |
| `GET /drops/{dropId}/result` (D1–D4, from B07) | `tests/integration/test_result_api.py::test_awarded_mine_won`, `::test_loser_mine`, `::test_no_winner_final_hash_is_genesis`, `::test_cancelled_reason_and_refunds_equal_ledger` (`refundedSantim` = the caller's `ENTRY_FEE_REFUND` + `DROP_CANCEL_REFUND` rows), `::test_postponed_refund`, `::test_not_final_409[SCHEDULED\|LIVE\|PAUSED]` (D4), `::test_anonymous_has_no_mine`, `::test_bad_token_401`, `::test_unknown_or_draft_404` |
| Worker publishes the daily root at 00:05 Addis | Criterion 2 |
| `tools/verify_hash_chain.py` (standalone copy) | Criterion 1 |
| `POST /support/cases` | `tests/integration/test_support_api.py::test_create_case_201`, `::test_bid_ids_must_be_the_callers` (another user's bid and an unknown id → the same 422), `::test_drop_must_match_the_bids`, `::test_at_most_10_unique_bid_ids`, `::test_message_rules` (1–2000 characters; control characters other than newline/tab → 422), `::test_same_key_replays`, `::test_other_body_same_key_422`, `::test_consent_required_403`, `::test_suspended_403`, `::test_rate_limited_429`, `::test_message_never_logged_or_audited` (DEBUG logs, audit, outbox: no message text, no phone number in it), `tests/integration/test_b11_db_guards.py::test_readonly_cannot_read_support_message`; meta tests `test_write_routes_gated.py` / `test_write_routes_rate_limited.py` pick the route up |
| `GET /admin/support/cases` (D11 = A) | `test_support_api.py::test_admin_list_newest_first_paged`, `::test_admin_list_roles[SUPPORT\|OPS → 200; ADMIN\|FINANCE\|COMPLIANCE → 403]`, `::test_admin_list_has_no_msisdn` |
| Admin reports | Criterion 3 |
| Contract | `tests/contract/test_b11_responses_match_contract.py` (every new JSON response validates against the schema; the CSV headers equal the documented columns); `test_routes_match_contract.py`'s five B11 xfails turn into passes, and the three new admin routes pass |

## 2. Design

### 2.1 The public log (`modules/public_log`, new)
- **Paged JSON** `GET /drops/{dropId}/bids?afterSeq=&limit=`: one REPEATABLE READ, READ ONLY snapshot; bids with
  `seq > afterSeq` in seq order on the UNIQUE `(drop_id, seq)` index. `PublicBid` = `seq`, `handle` (the snapshot that
  was hashed), `bidNumber`, `acceptedAt` (`iso_ms`), `prevHash`, `hash` (lowercase hex), `phoneMask` (the bidder's
  **current** opt-in, via `users.public_identities`). 404 for unknown/DRAFT.
- **CSV** `GET /public/drops/{dropId}/log.csv`: `text/csv; charset=utf-8`, header
  `seq,handle,bid_number,accepted_at,prev_hash,hash`, then row 0 = the genesis (`0,,,,,<genesis_hash>`), then every
  bid. Before the start (no genesis yet) the header alone. Handles start with a letter (`core.handles`), so no cell
  can start with `= + - @` (no spreadsheet formula injection). The layout is the golden file's (D3).
- **Result** `GET /drops/{dropId}/result` (optional bearer, like `GET /drops`): `finalHash` = `last_bid_hash`, else
  `genesis_hash`, else null; `winnerHandle` = the winning bid's hashed handle; `cancelReason` = `drops.cancel_reason`;
  for the caller `refundedSantim` (CANCELLED / POSTPONED: `wallet.drop_refunds`) and `mine`
  `{won, bidsUsed, spentSantim}` (spent = entry fee + balance bid fees, as `MyDropState`). Final statuses only (D4).

### 2.2 The daily root (`modules/public_log`, worker job `publish_daily_roots`)
- `core.hashchain.daily_root(final_hashes)` = `sha256("|".join(sorted(h)))`, `h` lowercase hex, UTF-8; an empty day is
  `sha256("")` (D2).
- **Which drops (D1 = A):** every drop that **ended** in that Addis day and has a genesis hash: AWARDED, NO_WINNER,
  FULFILLED, FORFEITED by `closed_at` (= the deadline), and CANCELLED drops that had started by the time of their
  `drop.cancelled` audit row (written in the cancel's own transaction). POSTPONED drops and drops cancelled before the
  start have no log and are in no root. A drop is in exactly one root (UNIQUE `drop_id`).
- **When (D2 = A):** cron every 5 minutes. A run publishes each past Addis day not yet published, oldest first, from
  the day of the first ended drop, once the DB clock is ≥ the day's end + 5 min **and** no LIVE drop has a deadline
  before the day's end (it would close into that day after the root is out). Before inserting, it recomputes each
  drop's chain from its bids (`core.hashchain.verify_chain`: h0 from the frozen terms, every `hn`, links, seq,
  non-decreasing times) and checks the head equals `last_bid_hash`. A failure logs ids only, alerts Sentry and stops
  at that day (retried next run). An advisory lock keeps runs from overlapping; `ON CONFLICT DO NOTHING` backs it.
- `GET /public/hash/daily/{date}` reads the stored row: `{date, rootHash, publishedAt, drops: [{dropId, finalHash,
  status, endedAt}]}` sorted by `finalHash` (the order hashed). 404 while unpublished (today, the future, before the
  first day).
- **Invariants** (nightly, `drop_readonly`): `daily_root_mismatch` (a stored root recomputes from its stored hashes;
  each stored hash is still its drop's head; every drop that ended in a published day is listed) and
  `genesis_mismatch` (`genesis_hash` = `h0` of the drop's frozen terms; today nothing checks that).

### 2.3 The verifier (`tools/verify_hash_chain.py`, standalone)
`python tools/verify_hash_chain.py log.csv --drop ID --start 2026-12-01T17:00:00.000Z --ladder 200,300,…
--phases '[[0,300],[1200,180],…]' [--final HASH]`. Standard library only, the canonical form copied from
`app/core/hashchain.py` (drop id lowercased, B02 hand-off). Checks: the header (also accepts the golden file's
`expected_hash` column and its `#` comment line), row 0 = h0 of the terms, seq 1..n contiguous, each `prev_hash` = the
previous hash, each hash recomputes, `accepted_at` non-decreasing and canonical, handles canonical. Exit 0 with
`OK <n> bids, final <hash>`; exit 1 with `FAIL row <k>: <reason>`; exit 2 for bad arguments. Companion
`tools/verify_daily_root.py root.json` recomputes a daily root (exit 0/1). Both documented in `contracts/README.md`.

### 2.4 Support cases (`modules/support`, new)
`POST /support/cases` `{category, dropId?, bidIds?, message}` (exact) + `Idempotency-Key` (global rule,
`idempotency_keys`), consent-gated, rate-limited per user (new `support` policy, default 5 per hour). `bidIds`: at most
10, unique, each one of the **caller's** bids (an unknown or foreign id is the same 422, so no one can probe others'
receipts); with `dropId`, every bid must be in that drop; `dropId` alone must be a public drop. `message` 1–2000
characters. Stored in `support_cases` (status OPEN). The message is personal data: never logged, never in audit rows
or the outbox, and `drop_readonly` can't read that column. 201 `{caseId, createdAt}`. Admin read: D11.

### 2.5 Reports (`modules/reports`, new; read-only, like `modules/invariants`)
Every report runs in one REPEATABLE READ, READ ONLY snapshot. Months and days are Africa/Addis_Ababa
(`core.limits.ADDIS_ABABA`); money is integer santim; ratios are computed from integers.
- **Per drop** `GET /admin/reports/drops/{dropId}` → `AdminDropReport` (D7): registrations (all, active, refunded),
  active bidders, bids (balance, token), fees from the ledger (gross = entry + bid debits of the drop; refunded = the
  reversals pointing at them, by type; net = gross − refunded), free tokens used (count, and their face value, not
  money), product cost, cost counted, net, funding ratio, winner handle, delivery status, final hash.
- **Monthly** `GET /admin/reports/drops?month=YYYY-MM` → `text/csv`, one row per drop that ended in that month, the
  same columns. `GET /admin/reports/compliance?month=YYYY-MM` → `text/csv` `section,metric,value` (D8).
- Ledger sums: by `created_at` in the period; a drop's own fees: all its debits and reversals whatever their date (a
  Nov entry fee for a Dec drop counts in the Dec drop's row and in the Nov ledger totals). Both bases are named in the
  CSV and the contract.

## 3. Files

### 3.1 Contract first (`contracts/openapi.yaml` 0.11.0 → **0.12.0**, CHANGELOG with **Frontend** notes)
- `GET /drops/{dropId}/bids`: description, 404/422; `PublicBid` exact, adds required `bidNumber`, `prevHash`; `hash`
  becomes required.
- `GET /drops/{dropId}/result`: optional bearer (`[{bearer: []}, {}]`), 401/404/409/422; `DropResult` exact, every
  field required (nullable where it can be null), `mine`'s fields required.
- `GET /public/drops/{dropId}/log.csv`: the columns, the genesis row, header-only before the start, 404/422.
- `GET /public/hash/daily/{date}`: the formula, `publishedAt`, `drops[].status`, `drops[].endedAt`, the order, 404/422.
- `POST /support/cases`: exact body, `message` minLength 1, `bidIds` maxItems 10 + uniqueItems, `caseId` a uuid,
  `createdAt`, 401/403/422/429/503; added to the rate-limited routes in `info.description`.
- New: `GET /admin/reports/drops/{dropId}` (`AdminDropReport`), `GET /admin/reports/drops`,
  `GET /admin/reports/compliance` (text/csv), roles in `info.description`. With D11 = A also
  `GET /admin/support/cases` (`AdminSupportCase[]`, cursor).
- `contracts/README.md`: the daily root in full, the CSV layout, the verifier commands.

### 3.2 Migration `0012_public_log_support.py` (new; 0001–0011 untouched)
- `daily_roots (day date PK, root_hash bytea(32), drop_count int, published_at timestamptz DEFAULT clock_timestamp())`
  and `daily_root_drops (day → daily_roots, drop_id → drops UNIQUE, final_hash bytea(32), status, ended_at;
  PK (day, drop_id))`: append-only (`forbid_mutation` on UPDATE/DELETE/TRUNCATE). App: SELECT, INSERT. Read-only:
  SELECT.
- `support_cases (id uuid PK, user_id → users, category CHECK, drop_id → drops NULL, bid_ids uuid[] ≤ 10, message
  text 1–2000, status 'OPEN', created_at DEFAULT clock_timestamp())`, index `(user_id, created_at)`. App: SELECT,
  INSERT (no UPDATE/DELETE until a task handles cases). Read-only: SELECT on every column but `message`.
- No index on `ledger_entries (created_at)`: it would add write cost to every bid; a month scan is fine at pilot
  scale (risk R5).

### 3.3 Code
- `app/core/hashchain.py`: `daily_root`, `verify_chain` (+ `ChainRow`, `ChainCheck`). `app/core/reports.py`:
  `top_share_bp`, `funding_ratio_x10000` (moved from `admin/schemas.py`, re-exported there). 100 % coverage.
- `app/modules/public_log/`: `router.py` (bids, log.csv, result, daily), `repo.py`, `service.py` (incl.
  `publish_daily_roots`), `schemas.py`, `interface.py`, `README.md`.
- `app/modules/support/`: `router.py`, `repo.py`, `service.py`, `schemas.py`, `interface.py`, `README.md`.
- `app/modules/reports/`: `router.py` (admin), `repo.py`, `service.py`, `csv.py`, `schemas.py`, `interface.py`,
  `README.md`.
- `app/modules/invariants/service.py` + README: the two new checks.
- `app/entrypoints/api.py` (routers), `app/entrypoints/worker.py` (`publish_daily_roots`, cron every 5 min),
  `app/shared/config.py` + `ratelimit.py` (the `support` policy), `.env.example`.
- `tools/verify_hash_chain.py`, `tools/verify_daily_root.py`, `tools/gen_golden.py` (daily root cases) →
  `contracts/golden/daily_root_cases.csv`.
- Tests as in §1; `tests/meta` roles/grants test learns the three new tables.

## 4. Decisions (recommended option first; approving the plan as written means the first option)

| # | Question | A (recommended) | Other options |
|---|---|---|---|
| D1 | Which drops a daily root covers | Drops that **ended** that Addis day with a genesis: closed ones by `closed_at`, and CANCELLED-after-start ones by their `drop.cancelled` audit time. A live-cancelled drop's bids are a public log too (PRD §7.1: "a daily hash of all bid logs") | **B:** `closed_at` only (the contract's word "closed"): a cancelled live drop's log is never anchored. **C:** a new `drops.cancelled_at` set by the cancel: touches `modules/lifecycle` (engine code) → `make perf AB=main` (~19 min) |
| D2 | When a day is published, and empty days | Every 5 min, past days oldest first, once day end + 5 min has passed and no LIVE drop is overdue into that day; chains verified first; from the first ended drop's day; empty days published as `sha256("")` | **B:** once at 00:05 whatever the state: a drop the engine closes late (engine down at midnight) is in no root, forever |
| D3 | `log.csv` layout | The golden file's columns (`hash` for `expected_hash`) with the genesis as row 0: the verifier runs on both, and a NO_WINNER log still carries its final hash | **B:** bids only, the genesis in a `#` comment line |
| D4 | `GET /drops/{id}/result` before the drop is final | 409 `INVALID_STATE` (SCHEDULED, LIVE, PAUSED) | **B:** 200 with `status` and nulls |
| D5 | Where the B11 reads live | The new modules read the tables with fixed SQL, read-only, like `modules/invariants` (the ownership rule is about writes); `bids`, `registrations`, `wallet` unchanged except calls to existing interfaces (`users.public_identities`, `wallet.drop_refunds`). No `make perf` | **B:** read helpers added to `bids`, `registrations`, `wallet` interfaces: cleaner ownership, but `app/modules/bids` changes → `make perf AB=main` by the CLAUDE.md rule |
| D6 | Report endpoints and roles | `GET /admin/reports/drops/{id}` (JSON) and `GET /admin/reports/drops?month=` (CSV): ADMIN, OPS, FINANCE, COMPLIANCE. `GET /admin/reports/compliance?month=` (CSV): ADMIN, FINANCE, COMPLIANCE. SUPPORT none. No `/reports/finance` (not in the spec; the ledger totals by type are in the compliance CSV) | **B:** one ZIP "pack" of several CSVs. **C:** also a `/reports/finance` |
| D7 | Per-drop money rules | Fees net from the ledger (gross − reversals pointing at the drop's debits). The product cost counts only for AWARDED and FULFILLED (NO_WINNER, FORFEITED, CANCELLED, POSTPONED keep the product). Net = fees − cost counted. Funding ratio = net fees ÷ product cost (PRD §9, null when the cost is 0). **Delivery cost isn't modelled** (no column, no products API before A1): left out and listed as a follow-up | **B:** add `products.delivery_cost_santim` now (0012), set only by SQL until A1 |
| D8 | What the compliance CSV holds | `meta` (period, generated at, contract version); `drops` (started, ended by status); `people` (new users, users who joined, distinct bidders); `ledger` (count and Σ per type for the period; fees net); `free_tokens` (granted, used, expired); `responsible_play` (users refused by the daily / monthly limit and their share of bidders; breaks and self-exclusions started, from `limits.break_started` audit rows; top 1 % spenders count; share of fees from the top 5 % spenders, PRD §7.2); `funding` (Σ fees ÷ Σ cost of drops ended in the month); `winners` (awarded, delivered, forfeited); `support` (cases opened by category); `fairness` (each day's root hash) | Edit the list. The staff/supplier winner audit (PRD §8.3) needs a staff list the system doesn't have: follow-up |
| D9 | `AdminDropRow.feesCollectedSantim` (B05 M2) | Unchanged (gross, from projections): no task books dispute refunds yet, and the reports already use the ledger net | **B:** switch the admin row to the ledger net now |
| D10 | Support case rules | §2.4: own bids only, ≤ 10, the drop must match; 5 per hour per user; no audit row (the row is the record); the message never in logs, audit or outbox | Other limits |
| D11 | Who can read support cases | A minimal `GET /admin/support/cases?cursor=` (SUPPORT, OPS; newest first, 100 a page; handle, category, drop, bid ids, message, created): otherwise nobody can act on a case | **B:** none in B11; the admin console's case handling (A1) adds it |
| D12 | A golden file for the daily root | `daily_root_cases.csv` (empty day, one drop, several unsorted): the frontend's fairness page can check roots the same way. Changes the generator, adds a file: you tell drop-frontend | **B:** core unit tests only |
| D13 | The B07 items in the spec (adjustment API on `approvals`, a per-day adjustment cap, dispute refunds vs running drops, a DB trigger tying a spend refund's ref to its debit's) | Not in B11: none is in the scope list or the criteria. They stay follow-ups (A1 for the adjustment API; a task for dispute handling with the trigger) | **B:** name the ones to do here |

## 5. Conflicts between docs (none resolved silently)

| # | Conflict | Proposal |
|---|---|---|
| C1 | TDD §7.3 lists `/admin/v1/reports/{drop,finance,compliance}`; the spec lists per-drop and a monthly compliance pack, no finance | D6 |
| C2 | TDD §12's tree has a `verify-hash-chain/` folder; the spec says `tools/verify_hash_chain.py` | The spec (the task is newer). TDD §12 to be updated |
| C3 | The contract and `contracts/README.md` say "drops closed that day"; CANCELLED drops have no `closed_at`; PRD §7.1 says "all bid logs"; the B07 hand-off adds NO_WINNER genesis hashes | D1 (README and contract reworded to "ended") |
| C4 | PRD §8 reports "product and delivery cost"; the spec says "cost"; the schema has only `products.cost_santim` | D7 |
| C5 | TDD §7.4 says the CSV has "handle, seq, server time, hash"; the chain also hashes `bid_number` (B02 C9 hand-off: add `bidNumber`/`prevHash`) | The B02 hand-off: without `bid_number` nobody can recompute a hash |
| C6 | PRD §6: disputes reviewed in 48 h and a fee refunded when the system was at fault; B11's scope only records cases | D11, D13 |
| C7 | The contract's `Cache-Control: no-store` rule covers the public log and roots too, though a final drop's log and a published root never change | Keep `no-store` (no contract change); caching is B12's load work |

## 6. Risks

- **R1 · A published root is permanent.** A wrong membership rule or a late close can't be fixed (append-only, one row
  per day). Mitigations: the overdue-LIVE wait, the chain check before publishing, the midnight-boundary tests, the
  nightly `daily_root_mismatch`.
- **R2 · Public endpoints at load.** `log.csv` and the paged log are unauthenticated and uncached: a 20k-viewer drop
  could hammer them. Pages ≤ 500 rows on the `(drop_id, seq)` index; a drop has at most 10 × registrants bids. Rate
  limits or caching for them are B12's.
- **R3 · Privacy.** The log carries handles only; `phoneMask` follows the current opt-in; support messages may hold
  phone numbers and are kept out of logs, audit, outbox and the read-only role. Reports hold handles, never MSISDNs.
- **R4 · Report consistency.** One snapshot per report; the two money bases (period vs drop) are labelled, else
  someone will "reconcile" them and find a difference.
- **R5 · Month scans.** The compliance CSV scans `ledger_entries` and `bid_attempts` for a month without a
  `created_at` index (an index would slow every bid). Fine at pilot scale; B12 can add a replica or a partial index.
- **R6 · The standalone copy drifts from core.** The property test compares them on random inputs, and the golden
  test runs the tool on the golden file.

## 7. Follow-ups (not in B11)

- Delivery cost in reports (D7), staff/supplier winner audit (D8), support case handling and message retention (how
  long a case's text is kept: not specified anywhere), the B07 items (D13), caching and rate limits for public reads
  (B12), emailing the daily root to Ethio Telecom (TDD §8.1 "optionally"), TDD §12 tree wording (C2).

## 8. Commit plan

1. Contract 0.12.0, README, CHANGELOG. 2. Core (tests first): `verify_chain`, `daily_root`, `reports`; golden
generator + `daily_root_cases.csv`. 3. Migration 0012 + grants tests. 4. `public_log`: paged bids, CSV, result.
5. Daily roots: publisher, worker cron, endpoint, invariants. 6. The two standalone tools + tests. 7. `support`.
8. `reports`. 9. READMEs, `make verify`, reviews (`ledger-money`, `security-privacy`, `contract-keeper`;
`concurrency-clock` for the publisher's clock and lock), `report.md`, PR `B11: Public log, daily hash, verifier,
support, reports`.
