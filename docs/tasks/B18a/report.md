# B18a report — paid bids only (request 018), contract 0.13.2

**Branch:** `task/B18a` from main `abbbabd`. **Gate:** the owner, 26 Nov 2026, in this session: "Except long
testing all approved" — S one task, D1 A, D2 A, D3 B, D4 A, rule 9's text, the PRD/TDD notes (N1) and the M9 rule
as the plan recommended; the ~35–55 min `make gate` and `make perf AB=main` not run (plan §5a). **Contract:**
0.13.1 → **0.13.2** (patch, nothing breaking). **Golden:** unchanged. **Migration:** `0013_paid_bids_only`.
**New dependency:** none.

## What changed

- **Contract 0.13.2** (first): the eight B18a marks gone. `BidRequest.required` is `[expectedBidNumber]`;
  `useFreeToken` deprecated since 0.13.0, ignored since 0.13.2 (if sent, a boolean). `BidAccepted.paidWith`
  "always BALANCE" (the enum keeps `FREE_TOKEN`, never sent). `Me.freeTokens`, `Wallet.freeTokens`, WS
  `you.freeTokens`, `AdminDropReport.tokenBids` and `.tokenFaceValueSantim` deprecated, "always 0 (0.13.2)". The bid
  operation, its 409 FLAG_OFF text, the admin cancel and WS `cancelled` without tokens; the compliance CSV's
  `free_tokens` rows "stay, always 0" (D3 = B). CHANGELOG 0.13.2 answers 018 with item 7's mini-app and admin notes.
  `app.version` 0.13.2.
- **Migration 0013** (D1 = A, D2 = A): `FREE_TOKENS_ENABLED` set OFF, then `feature_flags_free_tokens_locked`
  (`CHECK (key <> 'FREE_TOKENS_ENABLED' OR NOT enabled)`): not even the migrator turns it on. Every unused token
  voided (`PAID_BIDS_ONLY`); used ones and their bids untouched. Downgrade drops the constraint only.
- **The bid path** (`app/modules/bids`): every bid's pre-check is `PAID_BIDDING_ENABLED` (5 s cache); the token
  count before the lock and the token branch in the transaction are gone (one statement fewer per bid: 14 → 13);
  `spend(BID_DEBIT)` for every bid, `paid_with` BALANCE, no `free_token_id`. `useFreeToken` optional (default false,
  strict boolean); the request hash takes it as `false`, so true, false and absent with one key are one request
  (and attempts stored before 0.13.2 with `false` still match). `bid_attempts.client_meta` still records what was
  sent. Lock order and the clock (`bid_now`) unchanged.
- **No grants, no give-back** (D4 = A): `app/modules/free_tokens/` deleted, with the worker's `grant_free_tokens`
  job and its advisory lock, `users.active_consented_user_ids` and `core.lifecycle.RESTORED_TOKEN_VALIDITY_MS` (used
  only by it). The cancel skips a `FREE_TOKEN` bid (only in data from before 0.13.2: it moved no money) and its
  audit row no longer carries `tokensRestored`; `_refund_drop` loses its unused `now`. The invariant
  `cancel_refund_missing` loses its token clause; `free_token_link` and `restored_token_link` stay (history).
- **Fixed zeros:** `GET /me`, `GET /wallet`, both `you` builders: `freeTokens: 0` with no read; the drop report's
  `tokenBids` / `tokenFaceValueSantim` 0 (its query loses the two token sums); the compliance CSV's three
  `free_tokens` rows 0 (its query loses three subqueries and the `:now` bind).
- **Flags:** `FlagKey.FREE_TOKENS_ENABLED` gone; `tools/dev_flags.py` refuses the key by name ("locked OFF for
  good"), so `make flags-on` switches the other three (Makefile help says so).
- **Docs:** ADR-009's amendment (and a pointer from its Consequences line); CLAUDE.md rule 9 in the owner's
  words; dated notes atop `docs/prd.md` and `docs/tdd.md` (N1); the bids, flags, lifecycle, invariants and users
  READMEs.

## Criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| AC1 | `useFreeToken` true/false/absent → a paid bid; a held token is never spent; one key = one request | `test_bids_api.py::test_use_free_token_is_ignored[True/False/None]` (one `BID_DEBIT` of `LADDER[0]`, BALANCE, counters +fee ×2, `free_token_id` NULL, both token rows untouched, `client_meta` as sent, invariants clean), `::test_use_free_token_does_not_change_the_request`; `test_b06_responses_match_contract.py::test_bid_request_schema_matches_code` (absent valid, `"false"` 422) |
| AC2 | paid flag OFF → FLAG_OFF for every bid; the DB refuses the debit and any FREE_TOKEN bid | `test_bids_api.py::test_paid_flag_off_refuses_every_bid[True/False/None]`, `::test_flag_off_between_precheck_and_debit_db_refuses`; `test_b06_db_guards.py::test_free_token_bid_always_refused` (migrator: the flag UPDATE refused by the CHECK, the bid by 0004's trigger), `::test_free_token_bid_refused_while_flag_off`; `test_flags_in_db.py` |
| AC3 | no path grants a token; the flag can't be switched on | `tests/unit/test_b18a_paid_bids_only.py::test_worker_has_no_grant_job`, `::test_the_flag_is_not_a_key`; `test_paid_bids_only.py::test_flag_cannot_be_turned_on[UPDATE/UPSERT]`, `::test_dev_flags_refuses_the_key`, `::test_flags_on_switches_the_other_three`; `test_cancel_refunds.py::test_cancel_live_drop_50_bidders_refunds_everything` (150 bids, 20 % sent `true`: all BALANCE; 30 held tokens untouched, none restored, no `tokensRestored`), `::test_cancel_gives_no_token_back_for_a_token_bid_of_history`; `test_b18a_migration.py` (up: flag OFF, unused voided, used and earlier-voided kept; down: lock gone, nothing handed back) |
| AC4 | `freeTokens` 0 on Me, Wallet, `you`; report fields and CSV rows 0; nothing reads `free_tokens` | `test_paid_bids_only.py::test_me_wallet_and_you_say_zero` (the bidder's and the outbid user's `you`), `::test_compliance_csv_token_rows_stay_zero`; `test_reports.py` (`tokenBids`, `tokenFaceValueSantim` 0, `balanceBids` = `bids`); `test_wallet_api.py::test_wallet_fields` (2 token rows → 0); `test_auth_api.py`; `tests/unit/test_b18a_paid_bids_only.py::test_nothing_reads_free_tokens` (only `invariants/service.py` touches the table) |
| AC5 | contract 0.13.2 | `tests/contract/test_b18a_contract.py` (6 tests: marks gone, `useFreeToken` optional, the fixed zeros, `paidWith`, no give-back, CHANGELOG answers 018), `test_b17_v2_contract.py` (C27, C45 now "built"), `::test_changelog_lists_every_mark`, `::test_no_stray_keys`; `test_contract_valid.py::test_app_version_matches_contract`; `make openapi`: drift OK |
| AC6 | ADR-009, rule 9, the notes | the diff of `docs/decisions/ADR-009-flags-enforced-in-db.md`, `CLAUDE.md`, `docs/prd.md`, `docs/tdd.md` |

## What ran (plan §5a, the owner's "except long testing")

On battery (73 %, `make perf` refuses there), load 3.5–19 (another session's headless Chrome), 26 Nov 2026:

| Step | Result | Time |
|---|---|---|
| ruff, format, mypy strict (app, tools, tests: 501 files), import-linter (6 kept) | ok | ~30 s |
| contract drift (`make openapi`) | OK (B16 29 … B26 8 marks; no B18a) | 2 s |
| `make golden` | no change | 1 s |
| bandit, pip-audit | ok (exit 0) | ~40 s |
| `tools.timing_scan` | exit 0 (no new clock read or deadline in a test) | 5 s |
| fast tests (gate's command: `not slow and not perf and not load and not chaos`, 500 property examples, `--cov-fail-under=100`) | first run: 4 failed (the commit allow-list's grant-job entry; `test_api_surface` pinned 0.13.1), fixed in `722e6ca`, then green; app/core 100 % | 2 min 43 s |
| slow tests of the files this task changes (24 files, 390 tests: the plan §5a list plus `test_public_log_api`, `test_no_pii_in_logs`, `test_engine_lifecycle`, `test_b09e_schema`, `test_bid_concurrency`) | 389 passed, 1 failed (`test_body_not_exact_422[body0]`: `{"expectedBidNumber": 1}` is valid now), removed in `4957436`, re-run green | 4 min 38 s |
| `make perf` (bid perf test, once) | **not run**: on battery | — |

Total about 9 minutes of test time.

## Reviews

REVIEWS_PLACEHOLDER

## Deviations from the plan

- Removed as dead with the module (not listed in the plan): `users.active_consented_user_ids` (+ its repo query)
  and `core.lifecycle.RESTORED_TOKEN_VALIDITY_MS` (+ its unit assertion); `bids.repo.insert_accepted` and
  `BidForRefund` lose `free_token_id` (always NULL).
- `tests/unit/test_api_surface.py` reads the version from the contract instead of a literal (it pinned 0.13.1);
  `tests/meta/test_commits_go_through_tx.py` drops the grant job's lock-session `.commit()` from its list.
- `tests/concurrency/test_bid_concurrency.py::test_two_token_bids_one_token` deleted (its race no longer exists);
  `_public_log.RanDrop` loses `token_bids`.

## Not run (owed)

- **The full `make gate` selection** (1,881 of 1,883 slow tests: the migration selects every one) and **`make perf
  AB=main`** (all 18 perf tests): at the owner's word, and the laptop was on battery (`make perf` refuses). Owed
  in BACKLOG §3, before the demo's full verify. The bid path only lost a statement (13, measured by
  `test_bid_round_trips`), so no slowdown is expected; that is an expectation, not a measurement.

## Follow-ups

- drop-frontend: sync 0.13.2; request 018's front matter → `in-contract` (their file).
- The token fields and `FREE_TOKEN` in the enums go in the next major version (018); the `free_tokens` table and
  `bids.paid_with = 'FREE_TOKEN'` stay as history.
