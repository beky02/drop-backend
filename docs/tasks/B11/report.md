# B11 — Public log, daily hash, verifier, support, reports — report

**Date:** 24 Nov 2026 · **Branch:** `task/B11` from `main` ef90861 · **Contract** 0.11.0 → **0.12.0** ·
**Migration** 0012 · **Golden CSVs:** one new file, `daily_root_cases.csv` (tell drop-frontend) · **No new
dependency** · **No PR:** the repository has no remote.

**Status: done, waiting for your review.** All three criteria are met. The plan was approved as written (D1–D13 = A).
The four reviews found no High. Their Medium and Low findings are fixed and tested, except the ones listed as
follow-ups (§7), each with its reason. `make verify` after the fixes, at def6133: exit 0, all 8 steps green, 3,918 passed, `app/core` 100 %. `make perf` was not run:
B11 changes no bid path, engine, gateway or webhook code (§5).

## In plain words
- **Anyone can check a drop.** `GET /public/drops/{id}/log.csv` is the drop's whole bid log with its hash chain
  (row 0 is the genesis). `tools/verify_hash_chain.py` (one file, standard library, Python 3.8+) recomputes it
  from the drop's published terms and names the first row that doesn't hold. It also checks two rules every real
  log keeps: each person's bids are numbered 1, 2, 3 …, and no bid is before the start. With `--final` it also
  checks that the log is the one that was published.
- **Every day is sealed.** From 00:05 Addis the worker publishes the previous day's root: one hash over the final
  hashes of every drop that ended that day (closed, or cancelled after its start). It waits while anything could
  still end into that day. It checks every chain before sealing, and a sealed day can never change (the database
  refuses). `GET /public/hash/daily/{date}` shows it; `tools/verify_daily_root.py` recomputes it.
- **The result screen** (`GET /drops/{id}/result`) is live: winner, final hash, cancel reason, and for the caller
  what they spent and what came back.
- **Report a problem** (`POST /support/cases`) with your own bid receipts. Nobody can probe someone else's
  receipts. The message is kept for the support team only. It is never logged, audited, published or readable by
  the reporting role. Support and Ops see the list.
- **Reports for ops and the regulator:**
  - a per-drop report: fees from the ledger, net of every refund; cost; net; funding ratio; winner; delivery;
  - the month's drops as CSV;
  - a monthly compliance CSV: ledger totals by type, responsible-play numbers, top-spender shares, funding,
    winners, support cases and the month's daily roots. It says whether the month is complete.

## What changed
| Area | Files |
|---|---|
| Contract | `contracts/openapi.yaml` 0.12.0: `PublicBid` (+`bidNumber`, `prevHash`), `DropResult` exact, `log.csv`, daily root (+`publishedAt`, `status`, `endedAt`), `POST /support/cases` exact, `GET /admin/reports/drops/{id}`, `/admin/reports/drops`, `/admin/reports/compliance`, `GET /admin/support/cases`. `contracts/README.md` (chain, CSV, daily root, verifiers), `contracts/CHANGELOG.md` |
| Core (pure, 100 %) | `app/core/hashchain.py`: `verify_chain`, `daily_root`, `EMPTY_DAY_ROOT`. `app/core/reports.py`: `share_bp`, `top_share_bp`, `funding_ratio_x10000` (moved from `admin/schemas.py`), Addis day and month bounds |
| Golden | `tools/gen_golden.py` (+ daily root cases only; the rest kept byte-for-byte), `contracts/golden/daily_root_cases.csv` |
| Migration | `0012_public_log_support.py`: `daily_roots`, `daily_root_drops` (append-only for the owner too; a drop in one day only, the Addis day it ended in), `support_cases` (app INSERT/SELECT; read-only role can't read `message`) |
| Public log | `app/modules/public_log/` (router, repo, service, interface, README): paged bids, `log.csv`, result, daily root, the publisher |
| Support | `app/modules/support/`, `app/modules/admin/support_router.py` |
| Reports | `app/modules/reports/` |
| Invariants | `genesis_mismatch`, `daily_root_mismatch`, `daily_root_overdue`, `cancel_unaudited`, `ledger_time_backwards` (warning) |
| Worker | `publish_daily_roots` every 5 minutes (second 10), own connection |
| Config | `RATE_LIMIT_SUPPORT_*` (5 an hour), `PUBLIC_LOG_MAX_IN_FLIGHT` (4) |
| Tools | `tools/verify_hash_chain.py`, `tools/verify_daily_root.py` |
| Docs | module READMEs, `app/core/README.md`, `app/modules/admin/README.md`, `infra/README.md` (dump note) |

## Criteria ↔ evidence
| # | Criterion | Evidence | Result |
|---|---|---|---|
| 1 | Verifier passes on a real closed drop and fails if any row is edited | `tests/integration/test_public_log_api.py::test_verifier_passes_on_real_closed_drop`: 3 bidders, 9 bids incl. free-token bids, closed by B07's closer. The tool runs as `python -I` from a directory holding only the CSV, and prints `OK 9 bids, final <h>` with h = result `finalHash` = `drops.last_bid_hash`. `::test_verifier_fails_if_any_row_is_edited`: 42 cell edits (every row incl. the genesis × every column), 7 deletions, 7 duplicates, 6 swaps, a forged appended bid, a time edit with every later hash recomputed, header only, and 4 wrong terms. Every one exits 1 with `FAIL row`, and cell edits fail without `--final` too. Property: `tests/property/test_verifier_props.py` (500 examples each: any single cell edit or row delete/duplicate/swap fails or changes the head; the copy's `h0`/`hn`/`daily_root` equal core's). Golden: the tool verifies `hash_chain_cases.csv` as it is. Meta: the tool imports only the standard library and runs isolated | Met |
| 2 | Daily root reproducible from the per-drop final hashes | `tests/integration/test_daily_root.py::test_root_reproducible_from_final_hashes`: a day with an AWARDED, a NO_WINNER and a cancelled-after-start drop (a POSTPONED one and one that ended at 00:00:00.000 the next day are left out). (a) `rootHash` recomputes from the listed hashes; (b) each equals the drop's result `finalHash` and the last row of its `log.csv`; (c) `verify_daily_root.py` → OK, and one edited hash → FAIL. Also `::test_midnight_boundary` (20:59:59.999 / 21:00:00.000 UTC), the overdue-LIVE wait, once and append-only, broken chain not published, empty day = `sha256("")`, open-transaction barrier, lock, hourly alert. Golden `daily_root_cases.csv` + parity property with the generator. Invariants `daily_root_mismatch` (5 tamper kinds) and `daily_root_overdue` | Met |
| 3 | Report totals equal ledger sums for the period | `tests/integration/test_reports.py::test_compliance_totals_equal_ledger_sums_for_the_month`: count and Σ of **every** ledger type for the Addis month, against SQL of the test's own. The period is written out by hand. The edge entries are 1 ms before the start, at the start, at the last ms and at the end, inserted as the migrator; the previous and next months' packs show 1 each. Fee refunds, net, spenders, top-1/5 % shares and funding are checked too. `::test_drop_report_equals_ledger`: a second drop with fees and refunds sits in the same DB. Figures come from the ledger's own refs and from the scenario (4 entry fees, Σ balance bid fees, a bid-fee and an entry-fee dispute refund); the other drop's money stays its own. `::test_cancelled_drop_report_nets_to_zero`, `::test_drops_csv_rows_equal_drop_reports` | Met |

Spec scope beyond the criteria: paged bids (`test_bids_paged_by_after_seq`, phone mask by the current opt-in, 404/422,
no full MSISDN, the cap), the result (`tests/integration/test_result_api.py`: 12 tests, refunds = what was spent = Σ
of the reversals), support cases (`tests/integration/test_support_api.py`: 37 tests incl. the same 422 for others'
receipts, no message in logs, audit, outbox or the idempotency copy, rate limit, access log), DB guards
(`test_b11_db_guards.py`), every new response against the contract (`tests/contract/test_b11_responses_match_contract.py`).

## Verify
`make verify` at def6133 (`build/b11_verify3.log`):

| Step | Result | Time |
|---|---|---|
| ruff | ok | 0.0 s |
| format | ok | 0.0 s |
| mypy | ok | 0.3 s |
| pytest | ok: 3,918 passed, 1 skipped, 15 deselected; `app/core` 100.00 % | 1,627.5 s |
| contract drift | ok | 0.9 s |
| import-linter | ok | 0.1 s |
| bandit | ok | 1.0 s |
| pip-audit | ok (no known vulnerabilities) | 45.0 s |

Earlier runs, for the record:
- **Run 1** (before the review fixes, at 130e6dc): 3,888 passed, 1 failed:
  `tests/integration/test_b09d_socket.py::test_cut_body_closes_the_socket[too_large-h11]` (a connection reset
  while reading, in a 1.5 s window, at load ~3.8). B11 doesn't touch the webhook. It passed 3 of 3 alone. It is a
  timing test B13's scan doesn't see (B13a M1): follow-up 12.
- **Run 2** (after the fixes, at 2ddb7b0): 3,912 passed, 5 failed. Four were B11's own, all in tests, fixed in
  def6133:
  - `test_cancel_concurrency.py` ×2: its cancel helper skipped the admin route's audit row, which the new
    `cancel_unaudited` check flags (the coupling the concurrency reviewer named in C9);
  - `test_b11_db_guards.py::test_a_drop_is_in_one_root_only`: its row broke the new same-day CHECK;
  - `test_every_sql_check_has_a_detection_test`: it didn't list the two new SQL checks.

  The fifth, `test_no_pii_in_logs.py::test_auth_flow_logs_contain_no_pii`, was a random session UUID containing
  `9` plus 8 digits, which the test's MSISDN pattern matches. That's a pre-existing flake in B04's test; it passed
  on the rerun (follow-up 13).

## 5. `make perf`
Not required. `git diff main...task/B11` is empty for `app/modules/bids`, `app/modules/registrations`,
`app/modules/lifecycle`, `app/entrypoints/engine.py`, `app/entrypoints/gateway.py`, `app/modules/live`,
`app/modules/topups` and `app/modules/wallet`. The API process gains routers and a cap on public log reads only.
No index or trigger was added to a table the bid writes (plan R5; review M2 below).

## 6. Reviews (one pass each, 24 Nov 2026, on `main...task/B11`) and what was done
No reviewer found a High.

| Reviewer | Finding | Sev. | Done |
|---|---|---|---|
| ledger-money | M1 the per-drop test's "independent" SQL restated the code; one drop per DB | Medium | **Fixed**: second drop in the same DB, figures from the scenario, entry-fee dispute refund, funding rows; the code now reaches debits through the bid/registration links, so the test's ref-based SQL is a different path |
| ledger-money | M2 `ledger_entries.created_at` decides the month, and the app role can set it | Medium | **Partly**: edge rows now inserted as the migrator; new `ledger_time_backwards` warning invariant. A trigger forcing `clock_timestamp()` touches every bid's ledger insert → follow-up 1 (needs `make perf AB=main`) |
| ledger-money | L3 top-share denominator ≠ `fees.net_santim` (also contract-keeper M1) | Low | **Fixed**: contract wording + `people.spenders_net_santim` |
| ledger-money | L4 an unfinished month has no marker | Low | **Fixed**: `meta.complete` |
| ledger-money | L5 `refundedSantim` test restated the code | Low | **Fixed**: equals `mine.spentSantim` and Σ reversals via `reverses_entry_id` |
| ledger-money | L6 month edges checked with the code's own bounds | Low | **Fixed**: hand-written bounds, neighbouring months' packs |
| ledger-money | I7 product cost not frozen per drop | Info | Follow-up 7 (A1) |
| ledger-money | I8 `_FEES` scanned the ledger by `ref_id` | Info | **Fixed**: through the UNIQUE links, refs as filters |
| ledger-money | I9 float ratio oracle | Info | **Fixed** |
| security-privacy | S1 unthrottled public reads could starve the bid path | Medium | **Fixed**: per-process cap (4, 503 beyond), CSV built in a thread after the connection is released. Caching / per-IP limits: follow-up 4 (B12) |
| security-privacy | S2 support message reads leave no trail | Low | **Fixed**: `admin.support_cases_read` log line (ids, counts) |
| security-privacy | S3 formula injection in the admin drops CSV | Low | **Fixed**: `'` before text cells that start like a formula |
| security-privacy | S4 the verifier fails on Python ≤ 3.10 | Low | **Fixed**: `strptime`, version check, 3.8+ |
| security-privacy | S5 OK without an anchor proves nothing | Low | **Fixed**: "not anchored" note, README tells people to pass `--final` |
| security-privacy | S6 tracebacks on hostile input | Info | **Fixed**: exit 1/2 cleanly (tests) |
| security-privacy | S7 rule checks missing (duplicate bid numbers, > 10 bids, before the start) | Info | **Fixed** in the tool and in `core.verify_chain` |
| security-privacy | S8 bidi controls accepted in messages | Info | **Fixed**: refused (U+200D kept) |
| security-privacy | S9 messages can't expire; dump note | Info | Dump note **fixed**; retention follow-up 5 |
| security-privacy | S10 phone mask of suspended/closed users | Info | Follow-up 6 |
| security-privacy | S11 cursor wording / S12 blocked day silent | Info | **Fixed** (wording; S12 with C2) |
| concurrency-clock | C1 a transaction that read its clock inside the day and commits after 00:05 could end a drop into a sealed day | Medium | **Fixed**: the day waits while an app-role transaction older than its end is open (`pg_stat_activity`, no locks). Idle-in-transaction timeouts for API/engine pools: follow-up 2 |
| concurrency-clock | C2 publishing can stop silently | Medium | **Fixed**: warning every run with the drop ids, hourly alert, nightly `daily_root_overdue`. Runbook: follow-up 3 |
| concurrency-clock | C3 lock session without keepalives | Low | **Fixed**: transaction advisory lock, one connection |
| concurrency-clock | C4/C5 a heavy day or a busy row makes the run fail | Low | **Fixed**: chains read one drop at a time; 57014/55P03 are a wait |
| concurrency-clock | C6 tests depend on the time of day | Low | **Fixed**: drops pinned to fixed days; new tests for the DB clock, the lock, the barrier |
| concurrency-clock | C7 cron by the worker's clock | Info | **Fixed**: second 10 |
| concurrency-clock | C8 a CHECK on the Addis day | Info | **Fixed** in 0012 (INTERVAL form) |
| concurrency-clock | C9 a cancel without its audit row is in no root | Info | **Fixed**: `cancel_unaudited` |
| concurrency-clock | C10 CLOSED not counted as overdue | Info | **Fixed** |
| contract-keeper | M1 top-share wording | Medium | **Fixed** (above) |
| contract-keeper | L2–L8 verifier command needs conversion; where to get the tools; cursor; CHANGELOG wording; missing statuses; `mine.won` on FORFEITED; golden `#` line | Low | **Fixed**, except where the tools are hosted for the public: follow-up 9 |
| contract-keeper | I9–I13 metric names, `drops[].status` enum, refunded 0, golden rule, UUID case | Info | **Fixed** (I13 left: a repeated id in another letter case gets 422, as it should) |
| contract-keeper | I14 no response models | Info | Deviation 1 |

The concurrency reviewer's in-flight race (C1) is covered by
`test_daily_root.py::test_an_open_transaction_from_the_day_holds_it`.

## Deviations from the plan
1. Plan §3.3 listed `public_log/schemas.py`, `reports/schemas.py`, `reports/csv.py`. The routes build their JSON as
   dicts (as B10's claims routes do), so FastAPI's generated schema has no response models. Response drift is
   guarded by `tests/contract/test_b11_responses_match_contract.py`.
2. Criterion 1's "row × column" test is one test that loops over every edit of one real drop (a drop per parameter
   would cost a closed drop each), and it reports every edit that passed.
3. D2 grew after the reviews:
   - an open-transaction barrier;
   - a transaction lock instead of a session lock;
   - the cron at second 10;
   - hourly alerts;
   - three more invariants;
   - the per-handle and before-start rules in `core.verify_chain` (also used by the publisher).
4. Migration 0012 was edited after its first commit (a CHECK on `daily_root_drops`). It is not on `main`. A dev
   database that ran the first version needs `alembic downgrade 0011_claims_notifications` then `make migrate`.
5. New behaviour beyond the plan:
   - `PUBLIC_LOG_MAX_IN_FLIGHT` (503 beyond 4 concurrent public log reads per process);
   - `--terms drop.json` in the verifier;
   - `meta.complete` and `people.spenders_net_santim` in the compliance CSV.
6. `tools/gen_golden.py` was reformatted by mistake in the core commit and restored byte-for-byte (ce02db9). Only
   the daily root cases are added. The regenerated CSVs are unchanged.
7. Two existing tests now expect one more invariant each, because the new checks catch what they tamper with: the
   ladder edit also breaks the genesis (`test_detects_bid_fee_off_the_ladder`); the SQL cancel has no audit row
   (`test_detects_cancel_without_refunds`).

## 7. Follow-ups (not in B11)
1. **Guard `ledger_entries.created_at`** with a trigger (`clock_timestamp()`) so no writer can date an entry into
   another month (money M2). It touches every bid's ledger insert, so it needs `make perf AB=main`.
2. **`idle_in_transaction_session_timeout` and keepalives for the API and engine pools** (C1, second layer). This
   bounds how long a stalled transaction can hold a day. It is engine and API config, so it needs `make perf`.
3. **Runbook:** a drop stuck LIVE past its deadline, or a chain that doesn't verify, holds every later day. Both
   now alert hourly; the fix is manual (C2).
4. **Caching and per-IP limits for public reads** (B12; S1): a final drop's log and a sealed root never change.
5. **Support case handling** (status changes, replies) and **how long a message is kept**: nothing specifies
   either (A1; S9). The A1 console must render messages as text, never HTML.
6. **Phone masks of suspended or closed accounts** in past logs: clear `show_masked_phone` at closure, or mask
   only ACTIVE users (S10).
7. **Freeze the product cost on the drop** before A1's products API can edit it (money I7). **Delivery cost** in
   reports (D7).
8. **The B07 items (D13):**
   - the ledger adjustment API (A1);
   - a per-day adjustment cap;
   - dispute refunds against running drops;
   - a trigger tying a spend refund's ref to its debit's.
9. **Where the public gets the verifiers.** TDD §12 has a `verify-hash-chain/` folder; today they are
   `tools/*.py` in this repo, and `contracts/` sync doesn't carry them (contract L3). A product decision.
10. **Emailing the root to Ethio Telecom** (TDD §8.1 "optionally"); the **staff/supplier winner audit** (D8, needs
    a staff list).
11. **TDD §12 wording** (C2 of the plan). `tools/gen_golden.py`'s docstring still lists only clock and fee cases for
    the frontend: it is kept as given, so the README rule ("reproduce every row") is what counts.
12. **`test_b09d_socket.py::test_cut_body_closes_the_socket`** treats a reset as an error. A reset means the socket
    closed, which is what it asserts. Fold into B13a.
13. **`test_no_pii_in_logs.py`** scans logs for `9\d{8}` after removing only the user id: any other UUID in the
    log (a session or request id) can hold such a run (about 1 run in tens). Remove every UUID before the scan.

## For drop-frontend (CLAUDE.md rule 8)
`contracts/golden/daily_root_cases.csv` is new (generated by `tools/gen_golden.py`). Sync 0.12.0: the CHANGELOG
lists every **Frontend** item. The most visible ones:
- `GET /drops/{id}/result` answers 409 before a drop is over;
- `mine.won` is true on FORFEITED too;
- the support body is exact;
- the fairness page should tell people to verify with `--final`.
