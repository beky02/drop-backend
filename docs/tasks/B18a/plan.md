# B18a plan — paid bids only (request 018), contract 0.13.2

**Approved by the owner, 26 Nov 2026, in this session:** "Except long testing all approved". Every recommendation in
§1 stands: **S** one task, **D1** A, **D2** A, **D3** B, **D4** A, **R9** the text below, **N1** the notes, **M9**
the rule below. **Except long testing:** the ~35–55 min `make gate` and `make perf AB=main` of §5 don't run. They
are replaced by §5a (the static steps, the fast tests, the slow tests of the files this task changes, one short
`make perf` of the bid perf test); the report says what didn't run, and BACKLOG §3 carries it as owed.

(The gate as it was asked:) the spec has four open decisions (D1–D4) and asks for the owner's words for CLAUDE.md
rule 9, and §6 lists doc conflicts. Each D below has my recommendation; the design in §3 is written for the
recommended answers, and §3.6 says what changes for the others.

**The lead's scope** (project-lead, mode scope): READY TO PLAN yes; size **L, ~3 h + gates**; a split proposed (S
below); review panel ledger-money, contract-keeper, and concurrency-clock if the cancel's give-back goes here
(`app/modules/lifecycle` is an engine perf path); backlog rows taken: 018 (§4 B18a, this task), rule 9's wording
(§3), and `slow` on `tests/integration/test_bid_round_trips.py` (§4 "No task yet", B13b Follow-ups 2: "the next
task that changes either file"; this one changes its statement count, 14 → 13).

## 1. The gate (the owner's)

| # | Question | Recommendation | Why |
|---|---|---|---|
| S | One task, or the lead's split: **B18a** = contract 0.13.2 and the behaviour (criteria 1, 2, 4, 5, the worker job), **B18b** = the lock and the removal (migration 0013, D1, D2, D4, ADR-009, rule 9) | **One task** (the lead recommends the split, as your rule is short tasks, and calls one task defensible) | Each part needs a near-full `make gate` plus all 18 perf tests (§5): split, it is two runs of ~35–55 min instead of one. Between the two, `make flags-on` could still turn the flag on in dev and test |
| D1 | What "refuses `FREE_TOKENS_ENABLED`" means (no admin flags route exists) | **A**: migration `0013_paid_bids_only` sets the row OFF, then adds `CHECK (key <> 'FREE_TOKENS_ENABLED' OR NOT enabled)` on `feature_flags`; `tools/dev_flags.py` drops it from `FLAG_KEYS`; `FlagKey.FREE_TOKENS_ENABLED` goes (no code reads it) | The database decides, as rule 9 and ADR-009 want: even the migrator needs a new migration to turn it on. The row stays, so 0004's `bids_free_token_flag` keeps refusing every `FREE_TOKEN` bid, and any flags view shows it OFF rather than missing. B is close, but a missing row can be put back by the migrator with no constraint in the way; C leaves the database willing |
| D2 | The tokens already granted (018: "voided") | **A**: the same migration voids every unused token: `voided_reason = 'PAID_BIDS_ONLY'` where `used_at IS NULL AND voided_reason IS NULL` | 018 says "voided"; the rows then say what is true (nothing usable), at the cost of one statement in a migration D1 already needs. Used tokens and their bids keep their history |
| D3 | The compliance CSV's `free_tokens` rows | **B**: kept, always `0`, without reading `free_tokens` | Contract 0.13.0 already says "the rows stay, always 0 once B18a lands" (§6, conflict 2); a regulator's parser that expects the rows doesn't break in a patch; removing them goes with the other token fields in the later major version (018) |
| D4 | The token code | **A**: delete `app/modules/free_tokens/` (grant, count, use, give-back), the worker's `grant_free_tokens` job, the bid path's token branch and the cancel's give-back. The table, its rows and the invariants that check that history stay | B would leave a live path: the cancel gives a new token back for any `FREE_TOKEN` bid (`restore_for_bid` reads no flag), which is a grant. A is the smaller system to keep correct; it also takes one query off every bid (the token count before the lock) |
| R9 | CLAUDE.md rule 9's text | "9. **Feature flags are enforced server-side**, default OFF (`TOPUP_ENABLED`, `PAID_BIDDING_ENABLED`, `PRIZE_FULFILLMENT_ENABLED`). With paid flags off, no ETB can move, even via direct API calls. **No free bids** (O36): every bid is paid from the balance; `FREE_TOKENS_ENABLED` is locked OFF in the database and no code grants or spends a token (ADR-009)." | O36's words (the lead's text, which I share); under D1 = B: "`FREE_TOKENS_ENABLED` is gone (a missing flag counts as OFF)"; under D1 = C: "`FREE_TOKENS_ENABLED` is never read" |
| N1 | §6 conflicts 1 and 3: the PRD and TDD still describe free tokens | A dated note at the top of each (as the 22 Nov ones): "paid bids only (O36, ADR-F09, 26 Nov 2026): no free bid tokens; where a section below mentions them, this wins". No rewrite of the sections | The backend's PRD is v2.0 (drop-frontend's was updated on 24 Nov); the notes stop the docs contradicting the code without a rewrite here |
| M9 | B13b MINOR 9 (BACKLOG §3, due before this chain-mode merge): what perf result blocks a chain-mode merge | **Chain mode stops for you when a perf test is red or a metric is worse than `main` beyond the A/B's spread; otherwise it merges and the report carries the numbers** | Today nothing reads the numbers before a merge. This keeps your rule (green gate, perf run) and adds the one check that needs no new tool: I read the A/B table before merging and stop on a regression |

**D1 = A or B, or D2 = A, adds a migration**, and a change under `migrations/` makes `make gate` run **every** slow
test (B13b's rule). That costs nothing here: without it the diff already selects 1,881 of the 1,883 slow tests
(the lead's simulation). §5 has the minutes.

## 2. Acceptance criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| AC1 | A bid with `useFreeToken` true, false or absent is a paid bid: one `BID_DEBIT`, `paidWith: BALANCE`, the ladder's fee, the spend counters charged; a user holding an unused token row pays from the balance all the same and the row is untouched. True, false and absent with one key are the same request (a replay, not a 422) | `tests/integration/test_bids_api.py::test_use_free_token_is_ignored` (parametrized true / false / absent), `::test_a_held_token_is_never_spent`, `::test_use_free_token_does_not_change_the_request`; `tests/contract/test_b06_responses_match_contract.py` (bodies without `useFreeToken` valid, a non-boolean still 422) |
| AC2 | With `PAID_BIDDING_ENABLED` OFF a bid with `useFreeToken: true` answers `FLAG_OFF` and writes nothing but its attempt; a direct `BID_DEBIT` insert is refused by the database (ADR-009); a `FREE_TOKEN` bid insert is refused by `bids_free_token_flag`, as the app role and as the migrator | `test_bids_api.py::test_paid_flag_off_refuses_every_bid` (parametrized on `useFreeToken`), the existing `::test_flag_off_between_precheck_and_debit_db_refuses`; `tests/integration/test_b06_db_guards.py::test_free_token_bid_always_refused` (replaces `…_allowed_when_flag_on`); `tests/integration/test_flags_in_db.py` (the BID_DEBIT trigger, unchanged) |
| AC3 | No path grants a token: with every switchable flag ON, the worker has no grant job and a cancel of a drop with bids inserts no `free_tokens` row; `FREE_TOKENS_ENABLED` can't be switched on: the database refuses `enabled = true` for it (as the migrator; D1 = A), `tools/dev_flags.py` refuses the key, `make flags-on` switches the other three | `tests/integration/test_paid_bids_only.py::test_flag_cannot_be_turned_on` (migrator UPDATE and INSERT … ON CONFLICT → check violation), `::test_dev_flags_refuses_the_key`, `::test_flags_on_switches_three`, `::test_worker_has_no_grant_job`, `::test_cancel_grants_no_token`; `tests/integration/test_migrations.py` (0013 up and down, the row forced OFF, unused tokens voided, used ones untouched: D2 = A) |
| AC4 | `GET /me`, `GET /wallet` and WS `you` (the bidder's, the outbid user's, the snapshot's) carry `freeTokens: 0` while the user holds an unused token row; the admin drop report `tokenBids: 0`, `tokenFaceValueSantim: 0`; the compliance CSV's three `free_tokens` rows `0` (D3 = B). None of them reads `free_tokens` | `test_paid_bids_only.py::test_me_wallet_and_you_say_zero`; `tests/integration/test_reports.py` (the token fields and rows 0 with a token row and a historic `FREE_TOKEN` bid present); `tests/contract/test_b06_responses_match_contract.py`, `test_b04_…`, `test_b08_ws_messages_match_schema.py` against 0.13.2; a grep test `::test_nothing_reads_free_tokens` (only migrations, invariants and tests name the table) |
| AC5 | Contract 0.13.2: the eight B18a marks gone; `useFreeToken` optional, `deprecated`, ignored; `paidWith` always `BALANCE` (enum kept, `FREE_TOKEN` "never sent"); the `freeTokens` fields and the two report fields `deprecated`, always 0; the WS `cancelled` and the admin cancel text without token give-back; the CSV rows "always 0"; CHANGELOG 0.13.2 answers 018 with item 7's mini-app and admin notes; `app.version` 0.13.2; drift and `make openapi` green | `tests/contract/test_b17_v2_contract.py` (the B18a rows moved to "done"), `::test_changelog_lists_every_mark`; `tests/contract/test_b18_responses_match_contract.py::test_b18as_marks_are_gone` (new, like `test_b18s_marks_are_gone`); `test_contract_valid.py::test_app_version_matches_contract`; `make openapi` |
| AC6 | ADR-009's amendment written (FREE_TOKENS_ENABLED locked off, O36; 0004's trigger stays); CLAUDE.md rule 9 in the owner's words; the PRD and TDD notes (N1) | review: the diff of `docs/decisions/ADR-009-flags-enforced-in-db.md`, `CLAUDE.md`, `docs/prd.md`, `docs/tdd.md` |

## 3. Design (for D1 = A, D2 = A, D3 = B, D4 = A)

### 3.1 Contract first (0.13.2, patch, nothing breaking)
- `POST /drops/{dropId}/bids`: "Paid bids only (request 018): every bid is paid from the balance; `useFreeToken` is
  ignored (send `false` or leave it out)"; the "Until B18a" sentences, the token `FLAG_OFF` case and the B18a
  `x-pending` go.
- `BidRequest`: `required: [expectedBidNumber]`; `useFreeToken` `deprecated: true`, "Deprecated since 0.13.0,
  ignored since 0.13.2 (paid bids only): send `false` or leave it out". `BidAccepted.paidWith`: "Always BALANCE since 0.13.2; FREE_TOKEN is never sent (kept in the enum for
  clients' generated types)"; the token words in `feeSantim` and `balanceAfterSantim` go.
- `Me.freeTokens`, `Wallet.freeTokens`, WS `you.freeTokens`, `AdminDropReport.tokenBids`, `.tokenFaceValueSantim`:
  `deprecated: true`, "always 0 (paid bids only, 0.13.2)", `x-pending` gone. WS `you`'s description: `spentSantim`
  without "token bids cost nothing".
- WS `cancelled` and `POST /admin/drops/{dropId}/{action}`'s cancel: no token give-back.
- Compliance CSV: "`free_tokens`: `granted`, `used`, `expired`. Deprecated (paid bids only): the rows stay, always
  0." `MyBidReceipt.paidWith` (B23-marked): "FREE_TOKEN only for bids made before 0.13.2".
- `info.version` 0.13.2; CHANGELOG 0.13.2: the marks removed (B18a, all eight), 018 answered, the **Frontend
  (mini-app)** and **Frontend (admin)** notes of 018 item 7. `app.version` 0.13.2 (`app/entrypoints/api.py`).
- 018's front matter (drop-frontend's file) is theirs to move to `in-contract`; the CHANGELOG says 018 is answered.

### 3.2 The bid path (`app/modules/bids/`)
- `BidIn.use_free_token: bool = False` (still strict: a non-boolean is 422). The request hash is taken over
  `{"expectedBidNumber": n, "useFreeToken": false}` whatever was sent, so true, false and absent with one key are
  one request (and every attempt stored before 0.13.2 with `false` still matches). `bid_attempts.client_meta` keeps
  recording what the client sent (support can see old clients); nothing reads it.
- Pre-check: `PAID_BIDDING_ENABLED` (5 s cache) for every bid. The token count before the lock goes (one query
  fewer per bid). In the transaction: no token branch; `spend(BID_DEBIT, …)` as today; `paid_with` is `BALANCE`;
  `free_token_id` NULL. Lock order unchanged (drop → registration → wallet → spend_counters); the clock (`bid_now`)
  unchanged; the trigger mapping (DRF01 → FLAG_OFF) unchanged.
- `you.bidder_you` / `you_payload`: `freeTokens: 0`, no read. `bids/lifecycle.BidForRefund` keeps `paid_with`
  (history), drops nothing else.

### 3.3 No grants, the cancel, the reads
- `app/modules/free_tokens/` deleted; `app/entrypoints/worker.py` loses `grant_free_tokens`, its cron and its
  advisory lock key.
- `lifecycle._refund_drop`: a `FREE_TOKEN` bid (only in data from before 0.13.2) is skipped: it moved no money, and
  there is no token to give back. The cancel audit row drops `tokensRestored`. The invariant `cancel_refund_missing`
  loses its third clause (a token bid of a cancelled drop needs a restored token): drops cancelled before 0.13.2 kept
  theirs; after, none is due. `free_token_link` and `restored_token_link` stay (they check the history).
- `users/router.py` (`GET /me`), `wallet/router.py` (`GET /wallet`): `free_tokens=0`, no read in the snapshot.
- `reports`: `tokenBids` and `tokenFaceValueSantim` are `0`; the `_BIDS` query loses the two token sums; the
  compliance CSV's three rows are `0` and `_COUNTS` loses its three `free_tokens` subqueries.
- `flags`: `FlagKey.FREE_TOKENS_ENABLED` goes; the flags README and docstring say why (locked off, O36).
- `app/entrypoints/gateway.py` names `free_tokens` among the tables its role must not be able to write (line 86):
  kept, unchanged (the table stays, and the gateway's role still mustn't write it).

### 3.4 Migration `0013_paid_bids_only` (as the migrator)
1. `UPDATE feature_flags SET enabled = false, clearance_ref = NULL, changed_at = clock_timestamp() WHERE key =
   'FREE_TOKENS_ENABLED' AND enabled` (a dev database after `make flags-on` holds it ON).
2. `ALTER TABLE feature_flags ADD CONSTRAINT feature_flags_free_tokens_locked CHECK (key <> 'FREE_TOKENS_ENABLED'
   OR NOT enabled)`.
3. `UPDATE free_tokens SET voided_reason = 'PAID_BIDS_ONLY' WHERE used_at IS NULL AND voided_reason IS NULL` (D2).
4. Downgrade: drops the constraint; the voided tokens stay voided (a downgrade never hands tokens back).
`bids` and `ledger_entries` untouched; 0004's trigger untouched.

### 3.5 Tests
Tests of the removed behaviour go: `tests/integration/test_free_tokens.py`; the token tests of `test_bids_api.py`
(`test_free_token_bid`, `…_fallback_…`, `…_none_usable_…`, `test_token_bid_flag_off_409`,
`test_token_flag_off_after_precheck_…`), of `test_cancel_refunds.py` (the mixed cancel keeps its BALANCE half;
`test_restored_tokens_ignore_the_3_held_cap` goes), of `test_b07_db_guards.py` (the restore trigger's tests stay,
with the token bid inserted under `session_replication_role = replica` as the superuser, since no flag lets it in
any more); `tests/_bidders.grant_tokens` stays as test data for AC1/AC4. Every test that sets
`FREE_TOKENS_ENABLED=True` changes (with D1 = A the CHECK refuses it). Tests that send `useFreeToken: false` keep
working unchanged. `tests/integration/test_bid_round_trips.py`: an accepted bid's statements 14 → 13 (the token
count before the lock goes) and the `slow` mark it lacks (backlog row). `tests/meta/timed_in_verify.py` loses the
entry of the deleted `test_free_tokens.py::test_cap_of_three_and_expired_or_used_dont_count`; a migration test
that reads the clock is marked as B13a asks.

### 3.6 If the owner answers otherwise
- S = split: this task keeps §3.1, §3.2, the worker job and the reads of §3.3 (Me, Wallet, `you`, reports), with
  no migration; the lead writes B18b's spec at the close: §3.4, the `free_tokens` module and the cancel's give-back,
  `FlagKey` and `dev_flags`, the invariant, ADR-009, rule 9 and N1. Between the two, `make flags-on` still turns
  the flag on in dev and test, but no code reads it.
- D1 = B: 0013 deletes the row instead of the CHECK; the test fixture's flag reset (`tests/_db.py`) stops inserting
  it; AC3's test asserts the row is missing and a FREE_TOKEN bid is still refused. D1 = C: no constraint; AC3 tests
  `dev_flags` only.
- D2 = B: step 3 goes; with D1 = C as well there is no migration at all (and `make gate` doesn't run every slow test).
- D3 = A: the three rows go from the CSV and from the contract text (removing rows is a change to a regulator's
  file: CHANGELOG says so).
- D4 = B: the module stays; the bid path, `/me`, `/wallet`, `you` and reports still stop calling it; the cancel
  still stops giving tokens back (or it grants); the worker job is unregistered. The token tests stay, unreachable
  through the API.

## 4. Files
Contract: `contracts/openapi.yaml`, `contracts/ws-events.schema.json`, `contracts/CHANGELOG.md`. Code:
`app/modules/bids/{service,schemas,router,repo,you,lifecycle,README}.py|md`, `app/modules/free_tokens/` (deleted),
`app/entrypoints/worker.py`, `app/entrypoints/api.py` (version), `app/modules/lifecycle/{service,README}`,
`app/modules/invariants/{service,README}`, `app/modules/users/{router,README}`, `app/modules/wallet/router.py`,
`app/modules/reports/{repo,service}.py`, `app/modules/flags/{service,README}`, `tools/dev_flags.py`,
`migrations/versions/0013_paid_bids_only.py`. Docs: ADR-009, CLAUDE.md rule 9, `docs/prd.md` and `docs/tdd.md`
notes (N1). Tests as §3.5, new `tests/integration/test_paid_bids_only.py`. No golden CSV (018: none). No new
dependency.

## 5. Gates, reviews, timing
- `make gate` on the final commit, on AC power, nothing else running. The lead simulated the selection on the
  likely files: 1,881 of 1,883 slow tests even without the migration (`tools/dev_flags.py` alone reaches 110
  files, `users/router.py` 91), and every one with 0013; all 18 perf tests (the bid path reaches every perf file
  through `app.entrypoints.api`; the version bump in `api.py` adds the HTTP ones). So the scoped gate saves
  nothing here over a full verify plus perf.

  | Step | Expected | Basis |
  |---|---|---|
  | static (ruff, mypy, import-linter, drift, golden, bandit, pip-audit) | ~5 s | B13b's runs |
  | fast tests | ~2.5 min | 147–154 s in B13b's runs |
  | slow tests (all ~1,883) | ~16 min quiet, ~29 min at load 4–8 | 0.52 s/test (B18) to 0.93 s/test (B09l) |
  | `make perf AB=main` (18 tests, 2 rounds a side, settle) | ~15–20 min | B13b's estimate; B15's A/B of 15 tests: 3 min 20 s a run |
  | **total** | **~35 min quiet, ~55 min loaded** | |

  `DRY=1` first prints the selection; I give its minutes before the run.
- Reviews (before or after the gate, never alongside): **ledger-money** (every bid a `BID_DEBIT`, the token paths
  removed, the cancel, the flag lock, the void, the report and CSV zeros), **contract-keeper** (0.13.2, the eight
  marks, the deprecations, CHANGELOG answering 018), **concurrency-clock** (the cancel transaction in
  `app/modules/lifecycle` loses its token rows; the bid's lock set only shrinks).
- Merge (chain mode, B13b): a green `make gate`, `make perf AB=main` run, no open BLOCKER or MAJOR, and M9's rule.

## 5a. What runs instead (the owner's "except long testing")
- The static steps of `make gate` (ruff, format, mypy strict, import-linter, contract drift, `make openapi`,
  golden, bandit, pip-audit) and the fast tests (`make check`'s unit, golden, contract-static ones): ~3 min.
- The slow tests of the files this task changes or adds, named in the report: `test_bids_api.py`,
  `test_paid_bids_only.py`, `test_cancel_refunds.py`, `test_b06_db_guards.py`, `test_b07_db_guards.py`,
  `test_migrations.py`, `test_reports.py`, `test_wallet_api.py`, `test_invariants.py`, `test_bid_round_trips.py`,
  `test_flags_in_db.py`, `test_auth_api.py` (`/me`), `test_gateway_live.py` (`you`), the contract tests that call
  the API (`test_b04`, `test_b06`, `test_b07`, `test_b08_ws`, `test_b17`, `test_b18`): ~8–12 min.
- `make perf` on `tests/concurrency/test_bid_perf.py` once (no A/B): ~1–3 min.
- Not run, owed (BACKLOG §3): the full `make gate` selection (1,881 slow tests) and `make perf AB=main`.
- Merge: these green and no open BLOCKER or MAJOR, at the owner's word (as B18 merged without its A/B).

## 6. Conflicts between docs (none resolved silently)
1. **`docs/prd.md` (v2.0) and `docs/tdd.md` still describe free tokens** (PRD §1.1 "Free bids", §4.6 "free
   tokens are restored", §7.3, §10.1's flag table, §11.2; TDD §5.2's token pre-check and branch, §5.3's restore on
   cancel), while the joint plan's O36 (the owner, 25 Nov), drop-frontend's PRD (24 Nov) and request 018 say none.
   O36 is the newest and the owner's; **N1** asks to say so in a dated note in each, as the 22 Nov notes did.
2. **D3 is open in the spec, but contract 0.13.0 already says** "the rows stay, always 0 once B18a lands". The
   recommendation (B) is what the contract says; A would change the contract text too.
3. **`tokenBids` "always 0" and the history:** a drop with a `FREE_TOKEN` bid from before 0.13.2 (test or staging
   data only) then shows `bids` > `balanceBids + tokenBids`. The contract says "always 0"; the plan follows it.
4. **The spec's Gates say "`make perf AB=main` with `make verify`"**, then that `make gate` replaces it once B13b is
   merged (it is): `make gate`; the full `make verify` only at the owner's word.
5. **ADR-009's Consequences** (lines 38–39) say free tokens "stay app-enforced"; its 21 Nov amendment gates token
   bids in the database; O36 locks the flag off. The new amendment settles it (the lock is the database's, D1).
6. **Request 018's sample text says "Ignored since 0.13.0"**, but the server ignores it from 0.13.2: the contract
   says "deprecated since 0.13.0, ignored since 0.13.2".

## 7. Risks
- A token test that silently keeps the old path alive: AC4's grep test fails on any read of `free_tokens` outside
  migrations, invariants and tests.
- A replay of an attempt stored before 0.13.2 with `useFreeToken: true` now hashes differently → 422 (test or
  staging data only; a client retrying across the deploy with `true`).
- A dev database with `FREE_TOKENS_ENABLED` ON: 0013 turns it OFF before adding the constraint, so the migration
  can't fail on it.
- Perf: the bid path loses a query; the A/B should show it no slower. `api.py` changes only its version string.
