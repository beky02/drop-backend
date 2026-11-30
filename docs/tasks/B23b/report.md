# B23b report — my bid receipts (`MyDropState.bids`, request 017)

Branch `task/B23b` from main `4005a55` (contract 0.13.30, migration head 0022), in worktree `b23b-16847b`, started
by /pm in chain mode. Contract **0.13.31**; **no migration**, no WS, `ErrorCode` or golden change. Plan
auto-approved under **the owner's standing approval (27 Nov 2026)**; its one open product question (D1) took the
recommended answer. Not pushed, not merged.

## 1. What changed

- **`GET /drops/{dropId}/me` gains `bids`** (`MyDropState.bids`, required): the caller's own accepted bids in that
  drop, oldest first (`ORDER BY seq`), at most 10, each `MyBidReceipt {bidId, seq, bidNumber, feeSantim,
  paidWith, acceptedAt}` with the values the bid's 201 `BidAccepted` gave.
  - `registrations/repo.py` `my_bids`: `SELECT id, seq, bid_number, fee_santim, paid_with, accepted_at FROM bids
    WHERE drop_id = :d AND user_id = :u ORDER BY seq LIMIT 10`. It reads only the receipt's columns: never the
    handle, the hashes, the ledger id or the token id.
  - `registrations/service.py`:
    - `BidReceipt` and `MyDrop(state, bids)`;
    - `my_drop` calls `my_state` (an unknown or DRAFT drop is still 404, before any read). It reads the receipts
      only when `bids_used > 0`, so a stranger, a REFUNDED registration or a member before their first bid gets
      `[]` without a query.
  - `registrations/schemas.py`: `MyBidReceiptOut` (exact; `paidWith` a `Literal`) and `MyDropStateOut.bids`.
  - `registrations/router.py` calls `my_drop` on the route's one `snapshot()` (REPEATABLE READ, READ ONLY), so
    `len(bids) == bidsUsed` and `spentSantim == entryPaidSantim + Σ feeSantim of the BALANCE receipts` hold
    together.
  - The user id comes from the session (`CurrentUserDep`) only.
- **Untouched:**
  - `MyState`, `member_state`, `you_payload`, the WS `you` (it has no receipts), the bid transaction,
    `lock_for_bid`, `record_bid`.
  - No lock, no clock read, no flag, no write.
- **Contract 0.13.31** (patch, not breaking):
  - `MyDropState.bids` / `MyBidReceipt` are unmarked; `bids` is in `required`.
  - Descriptions:
    - "own", oldest first, `bidsUsed` items;
    - `[]` when not registered, after a cancel's refund and before the first bid;
    - the live room's `you` has none;
    - `feeSantim` is debited only when `paidWith` is BALANCE, with `minimum: 1`;
    - the receipt is the bid "as charged", and its refunds are in the wallet history.
  - `DropResult.mine.spentSantim`: the wording says it is gross for a cancelled drop too.
  - The CHANGELOG entry covers the frontend notes, sync, mocks, report-a-problem, a cancelled drop, the rollout
    fallback, and request 017 answered in full, with its front matter moving.
- **Tests:**
  - `tests/integration/test_b23b_bid_receipts.py` (7);
  - `tests/contract/test_b23b_responses_match_contract.py` (1);
  - `tests/unit/test_b23b_receipts_out.py` (5);
  - `test_b17_v2_contract.py`: the C30 rows are `here`, plus `test_no_b23b_mark_left`;
  - `test_drops_api.py`: `test_my_drop_state`'s exact bodies carry `bids: []`, and `/me` joins the DRAFT/unknown
    404 loop.
- **Docs:** the registrations README (the `/me` row, the task line), plan.md.

## 2. Criteria ↔ evidence (plan §5)

| # | Criterion | Evidence |
|---|---|---|
| 1 | The caller's accepted bids, oldest first, the six fields equal to each 201 | `test_b23b_bid_receipts.py::test_receipts_are_the_bids_201s_oldest_first` |
| 2 | Empty without a registration, before the first bid, for a REFUNDED one (D1) | `::test_empty_without_a_registration_or_a_bid`, `::test_a_refunded_registration_has_no_receipts` |
| 3 | Only the caller's own (another bidder in the drop; the caller in another drop) | `::test_only_my_bids_in_this_drop` (exact lists: a missing user filter or drop filter fails it) |
| 4 | One snapshot: `len == bidsUsed`, `spentSantim == entry + Σ BALANCE`, while bids land and after the end | `::test_a_full_ladder_read_while_bidding_agrees_every_time` (every `/me` read while 20 bids land, at least one mid-ladder), `::test_receipts_stay_after_the_drop_ends`; `_agrees` in each |
| 5 | At most 10, the 10th included | `::test_a_full_ladder_read_while_bidding_agrees_every_time` |
| 6 | An old FREE_TOKEN bid served as stored, adding no money | `::test_an_old_token_bid_is_served_as_stored`; `test_b23b_receipts_out.py::test_an_old_token_receipt_is_served_as_stored` |
| 7 | Bodies match the contract (`bids` required, exact receipts, ms UTC, integer santim) | `test_b23b_responses_match_contract.py::test_b23b_bodies_match_contract` (with receipts, none, a spectator, refunded); `test_b05_responses_match_contract.py` (`bids: []`); `test_b23b_receipts_out.py::test_santim_go_out_as_json_integers` |
| 8 | No B23b mark left; C30 rows built | `test_b17_v2_contract.py` (`test_no_b23b_mark_left`, C30) |
| 9 | The response model maps a `MyDrop` exactly | `test_b23b_receipts_out.py` (5 tests) |
| 10 | Drift | `make openapi`: "contract drift: OK" (B23b no longer in the marks per task) |
| — | Money: each receipt = its ledger debit, and its cancel refund the same amount back; invariants clean | `::test_a_refunded_registration_has_no_receipts` (each `BID_DEBIT` = −`feeSantim`, each `DROP_CANCEL_REFUND` = +`feeSantim` under the bid's reference, the entry fee both ways, `check_all` empty); `::test_a_full_ladder…` (`check_all` empty) |

## 3. Runs (at the owner's word, 30 Nov 2026: no `make gate`, `make perf` or `make verify`)

All runs were on battery (43%, load 2.5–5). The new tests have no timing guard of their own; `awarded_drop`'s 2 s
race is listed in `timed_in_verify`. `python -m tools.timing_scan` flags nothing new.

- **`make check`** on `06cd26a` (final code): **4,467 passed**, 1 skipped, 1 xfailed; ruff, mypy and
  import-linter all clean (6 kept, 0 broken). The first run on `0784a71` gave 4,466 passed.
- **New and changed slow files** on `06cd26a`, after every review fix: `test_b23b_bid_receipts.py` 7 passed,
  `test_b23b_responses_match_contract.py` 1 passed, `test_b23b_receipts_out.py` 5 passed.
- **The slow files that read `/me`:**
  - On `0784a71`: `test_b05_responses_match_contract.py` 4 passed; `test_drops_api.py` 55 passed and 1 failed
    (`test_my_drop_state`'s exact body had no `bids`).
  - Fixed in `7e85670`: `test_drops_api.py` then passed 56 of 56.
  - `::test_draft_and_unknown_404` with `/me` passed on `99f0e6b`.
- **Contract:**
  - `make openapi`: drift OK on `06cd26a`;
  - `python -m tools.contract_marks`: exit 0;
  - `test_b17_v2_contract.py` and `test_contract_valid.py` pass.
- **`make gate DRY=1`** on `06cd26a` (the selection only):
  - 13 changed paths;
  - slow tests: 78 of 180 files, 1,108 of 2,878 tests;
  - perf paths: `app/modules/registrations/{repo,router,schemas,service}.py`;
  - 19 perf tests.
- **Owed:**
  - **`make gate`** (the selection above);
  - **`make perf AB=main`** (the 19 perf tests). Expected neutral: no perf, load or chaos test calls
    `GET /drops/{id}/me`, and the bid path's functions are unchanged.

## 4. Reviews

Panel (the lead's scope): ledger-money, security-privacy, contract-keeper. concurrency-clock was not run: the read
sits in `GET /me`'s own read-only snapshot, away from the bid transaction, and `member_state`, `you_payload` and
`bids/service.py` are untouched (B22d's panel, same grounds). No reviewer asked for it.

- **security-privacy** (on `0784a71`, the working tree as it changed): 0 BLOCKER, 0 MAJOR, 1 MINOR, 4 NIT.
  - "Own receipts only" holds: the session's user id, both filters bound, the receipt's columns only, 404 before
    any read, `no-store`, nothing logged. `CurrentUserDep` (no consent gate) is right for a read of one's own data,
    as the rest of `/me`. A leaked `bidId` has no effect: support re-checks ownership with one 422 for both cases.
  - **Fixed:**
    - MINOR 1 (`test_my_drop_state` failed at that HEAD) in `7e85670`;
    - NIT 1 (`/me` in the DRAFT 404 test), NIT 2 (the plan's test names) and NIT 3 (a test comment) in `99f0e6b`.
  - **Left:** NIT 4, no per-user rate limit on `GET /drops/{id}/me`. It predates B23b, which adds at most one
    indexed read of ≤ 10 rows. A hardening row is in §7.
- **contract-keeper** (on `7e85670`): 0, 0, 1 MINOR, 5 NIT.
  - Drift OK; the generated schema agrees; the bump and CHANGELOG are right; `required` is non-breaking (as 0.13.30);
    the WS is rightly untouched; the descriptions match the code.
  - **Fixed in `7fcc336`:**
    - MINOR 1: 017's front matter `accepted` → `in-contract` → `synced`;
    - NIT 2: "not registered, zero counts", not "every field";
    - NIT 3: the Retires line;
    - NIT 4: the live room's `you` has no receipts (add each 201, or read `/me` again when `bidsUsed` is ahead);
    - NIT 5: "017's receipts; its other half, `endedAt`, since 0.13.9".
  - NIT 6 (the plan's test names) was already fixed in `99f0e6b`.
- **ledger-money** (on `7fcc336`): 0, 0, 2 MINOR, 5 NIT.
  - Integer santim end to end. `bids.fee_santim` and the `BID_DEBIT` come from one `slot.fee_santim` in one
    transaction, watched by `bid_debit_link`, `bid_fee_wrong`, `registration_spent_mismatch` and
    `bids_used_mismatch`. The cancel refunds mirror the debits. The wallet history's per-bid reference claim is true
    in code.
  - **Fixed in `06cd26a`:**
    - MINOR 1: the cancel test ties each receipt to its `BID_DEBIT` and `DROP_CANCEL_REFUND` and the entry fee
      both ways, and runs `check_all`; the full-ladder test runs it too.
    - MINOR 2: the CHANGELOG's report-a-problem line is for a drop that ended. A cancelled drop gets `dropId`
      plus the history's reference, and its result page shows the gross figures. Plan D1's reasoning is restated
      as consistency, not money.
    - NIT 1: `feeSantim` is debited only for BALANCE, `minimum: 1`.
    - NIT 2: `type(...) is int` checks, and `"feeSantim":200,` in the JSON text.
    - NIT 3: at least one read lands mid-ladder.
    - NIT 4: "as charged; refunds are in `GET /wallet/ledger`".
    - NIT 5, pre-existing: `DropResult.mine.spentSantim`'s wording.
  - No reviewer re-read the fixes.

**No BLOCKER or MAJOR open.**

## 5. Decisions (plan §2, the owner's standing approval)

- **D1 = A:** a REFUNDED registration gets `bids: []`, as `MyDropState`'s "not registered" answer. The wallet
  history keeps each bid's quotable `reference`, debit and refund alike (PRD §6 "Receipts" holds). B (receipts for
  a refunded registration) stays an additive patch if drop-frontend asks.
- **D2:** `bids` is required.
- **D3:** the read is in `registrations/repo.py`. `bids.interface` from the registrations service would be an
  import cycle.
- **D4:** one snapshot.
- **D5:** the WS `you` and `member_state` are untouched.
- **D6:** `ORDER BY seq LIMIT 10`.
- **D7:** `paidWith` and `feeSantim` are served as stored.
- **Doc conflicts** (plan §4), listed, not silently resolved:
  - PRD §6 / request 017's goal vs B22b D4 and the spec: settled by D1's recommendation (the history's references).
  - TDD line 645's `receiptAt` / `deadline` vs the contract's `acceptedAt` / `deadlineAt`: the contract wins (TDD
    v1.2 §0). Named only.
- **The spec's "Depends on: B26a's gates":** stale. B26a's perf ran on 28 Nov 2026 (neutral); its `make gate` is
  owed at the owner's word.

## 6. Deviations and follow-ups

- **Deviation:** `DropResult.mine.spentSantim`'s description was reworded in this patch (ledger-money NIT 5,
  pre-existing). It is description only, and the CHANGELOG says so.
- **Deviation:** `test_drops_api.py` (not in the plan's file list) changed: an exact body, and `/me` in the 404
  loop.
- **Follow-ups (rows in §7):**
  1. `make gate` and `make perf AB=main` (owed).
  2. Optional, if drop-frontend asks: receipts for a REFUNDED registration (D1's B).
  3. A per-user rate limit on `GET /drops/{id}/me` (security NIT 4, pre-existing; hardening).
  4. When a dispute refund of a single bid is built: decide how a receipt shows it (ledger-money NIT 4; today
     receipts are "as charged" and the wallet history carries refunds).
- **For drop-frontend (0.13.31):**
  - sync: `MyDropState.bids` is required, the two B23b marks go, and mocks need `bids`;
  - F10d prefills `bidIds`;
  - a cancelled drop gives `[]`: send the drop alone and quote the history's reference;
  - request 017 moves to `in-contract`, then `synced`.

## 7. Board changes for the merge (the project-lead's close, as text: /pm applies them)

From `project-lead` mode `close B23b` (read-only, 30 Nov 2026; nothing edited). `<merge>` is the merge commit. Line
numbers are `docs/tasks/BACKLOG.md` at main `4005a55` (the branch changes neither BACKLOG nor README): match on the
quoted strings and rewrap to 120 columns. The selection is §3's (`make gate DRY=1` on `06cd26a`: 13 changed paths,
this report a 14th, docs only; 78 of 180 slow files, 1,108 of 2,878 slow tests; perf paths
`app/modules/registrations/{repo,router,schemas,service}.py`: 19 perf tests).

**Merge message:**
`Merge task/B23b: my bid receipts on GET /drops/{dropId}/me (request 017 answered in full): MyDropState.bids required, the caller's own accepted bids oldest first (ORDER BY seq LIMIT 10), each MyBidReceipt {bidId, seq, bidNumber, feeSantim, paidWith, acceptedAt} as its 201 gave; read in /me's one REPEATABLE READ, READ ONLY snapshot (len == bidsUsed, spentSantim == entryPaidSantim + the BALANCE receipts' feeSantim) and only when bidsUsed > 0; [] when not registered, before the first bid and for a REFUNDED registration (D1 = A: the wallet history keeps each bid's reference); the user from the session only; no lock, clock read, flag or write; the WS you, member_state and the bid transaction untouched; contract 0.13.31 (patch, not breaking; no migration, ErrorCode, WS or golden change; feeSantim minimum 1; DropResult.mine.spentSantim's wording); review fixes (security-privacy MINOR 1, NITs 1-3; contract-keeper MINOR 1, NITs 2-6; ledger-money MINOR 1-2, NITs 1-5) (make gate and make perf AB=main owed at the owner's word, 30 Nov 2026)`

### BACKLOG §1 (append after B23c's row, which ends at line 446 "construction (§4 B23f, optional)", before "## 2." at line 447)
```
- [ ] **B23b** — reviews on `0784a71` (security-privacy, the working tree as it changed), `7e85670` (contract-keeper)
  and `7fcc336` (ledger-money): security-privacy 0 BLOCKER, 0 MAJOR, 1 MINOR, 4 NIT; contract-keeper 0, 0, 1 MINOR,
  5 NIT; ledger-money 0, 0, 2 MINOR, 5 NIT; concurrency-clock not on the panel (no lock, no clock: one read in
  `GET /me`'s read-only snapshot, the bid transaction untouched).
  - **Fix:** `7e85670` (security MINOR 1: `test_my_drop_state`'s exact bodies carry `bids: []`), `99f0e6b`
    (security NITs 1–3; contract NIT 6), `7fcc336` (contract MINOR 1: 017's front matter; NITs 2–5), `06cd26a`
    (money MINOR 1: each receipt tied to its `BID_DEBIT` and `DROP_CANCEL_REFUND`, the entry fee both ways,
    `check_all`; MINOR 2: the CHANGELOG's report-a-problem line, D1's reasoning; NITs 1–5). No reviewer re-read
    the fixes.
  - **Runs:** on `06cd26a`: `make check` 4,467 passed, 1 skipped, 1 xfailed; the three new files 13 passed; `make
    openapi` drift OK, `tools.contract_marks` exit 0. `test_drops_api.py` 56 passed on `7e85670` (its 404 test
    with `/me` on `99f0e6b`); `test_b05_responses_match_contract.py` 4 passed on `0784a71`. `make gate DRY=1` on
    `06cd26a`: 13 changed paths, 78 of 180 slow files, 1,108 of 2,878 slow tests, 19 perf tests. On battery; no
    timing judged.
  - Merged `<merge>`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
  - **Left:** security NIT 4 (no per-user rate limit on `GET /drops/{id}/me`, pre-existing: §4 B12b); money NIT 4's
    later half (how a receipt shows a dispute refund once one is booked: §4 No task yet); D1's B (a cancelled
    drop's receipts: §4 No task yet, if drop-frontend asks)
```

### BACKLOG §2 (new row right after the 0.13.30 sync row, which ends at line 813 "the Winners tab's pill reads the server", before the F12e row at line 814)
```
- [ ] drop-frontend syncs contract 0.13.31 (B23b, merged `<merge>`, after B23c's 0.13.30). Not breaking: one
  declared response field built and now always sent; no operation, request, `ErrorCode`, WS, migration or golden
  change. **Mini-app:** `GET /drops/{dropId}/me` → `MyDropState.bids` (required): the caller's own accepted bids
  in that drop, oldest first (by `seq`), at most 10, each `MyBidReceipt {bidId, seq, bidNumber, feeSantim,
  paidWith, acceptedAt}` as its 201 `BidAccepted` gave; one snapshot with the rest (`bidsUsed` items;
  `spentSantim` = `entryPaidSantim` + the BALANCE receipts' `feeSantim`); `[]` when not registered, before the
  first bid and after a cancel's refund (the answer is then "not registered"); kept after the drop ends. The live
  room's `you` has no receipts: add each 201, or read `/me` again when `you.bidsUsed` is ahead. F10d prefills
  `POST /support/cases` `bidIds` from `bids[].bidId`; for a cancelled drop it sends `dropId` alone and quotes the
  wallet history's per-bid `reference` (`DRP-XXXXX-B04`); a `FREE_TOKEN` receipt (test data before 0.13.2) moved
  no money. **Types and mocks:** `MyDropState.bids: MyBidReceipt[]` required; every mock, fixture and sample
  `MyDropState` needs `bids` (`[]` is fine); the marks table's two B23b rows go (`MyDropState.bids`,
  `MyBidReceipt`). **Admin:** nothing. **Requests:** 017 answered in full (the receipts here, `endedAt` since
  0.13.9): its front matter `accepted` → `in-contract`, then `synced` with this sync; if the report flow needs a
  cancelled drop's `bidId`s, a new request (an additive patch, §4 No task yet). **Retires** (once the server
  answers 0.13.31): F10d's fallback for a `MyDropState` without `bids`. **Deploy:** none (no migration); until
  every API runs 0.13.31 a `MyDropState` can come without `bids`: keep the fallback until then. Told by /pm, 30 Nov
  2026 — B23b report §6, CHANGELOG 0.13.31 — before F10d's report flow or the result screen reads the receipts
```
(Keep "Told by /pm" only if /pm tells drop-frontend at the merge; otherwise write "To tell" here, and "0.13.31 to
tell" in README's "Waiting on others".)

### BACKLOG §3 (two rows after B23c's two rows, which end at line 1286 "before the demo", before the ticked "Ran 28 Nov 2026 inside `AB=abbbabd`" B19a row at line 1287)
```
- [ ] **B23b** (merged `<merge>`): `make gate` owed at the owner's word (30 Nov 2026).
  - **Selection:** `make gate DRY=1` on `06cd26a` (13 changed paths; the report adds a 14th, docs only): 78 of 180
    slow files, 1,108 of 2,878 slow tests (assumed: `app/modules/registrations` reaches the rigs that join or read
    `/me`). No migration. Perf paths: `app/modules/registrations/{repo,router,schemas,service}.py`: the row below.
  - **Gate command:** `make gate DIFF=<merge>^1..<merge>`, or the combined `make gate DIFF=c6e974d..<merge>` (which
    also covers the rows from B21d's to B23c's and B27c's).
  - **Ran instead:** see B23b's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B23b report §3 — before the demo
- [ ] **B23b** (merged `<merge>`): `make perf AB=main` **required, owed** (the owner, 30 Nov 2026):
  `app/modules/registrations/{repo,router,schemas,service}.py` are perf paths (B13); 19 perf tests. Expected
  neutral: no perf, load or chaos test calls `GET /drops/{id}/me`, and `member_state`, `you_payload` and the bid
  transaction are unchanged (one read-only statement, at most 10 rows by `bids (drop_id, user_id)`, only for a
  registration with bids). It must show the bid's p95 and the join's drop hold in line with main. **Reusing the
  A/B:** the quiet slot's `make perf AB=788b43c` on main after `<merge>` measures B23b too, and a neutral result
  closes this row; otherwise `make perf AB=<merge>^1` (B23b alone; that is `4005a55` if main doesn't move before
  the merge). AC power, `make dev` stopped, alone, after the gate — B23b report §3 — before the demo
```
No staging row: no migration, and the deploy order is "none" (CHANGELOG 0.13.31).

### BACKLOG §4
**(a) Delete `### B23b`** (lines 1471–1474): the heading, its one row "017, part: bid receipts (`MyDropState.bids`)
— plan Appendix B — after B26a's gates" and the blank line after it (done by B23b), so `### B23f` follows
`### B21j`'s last row.

**(b) Append to `### B12b`** (after line 1629 "that changes `ClaimIn`", before `### B12c` at line 1631):
```
- [ ] A per-user rate limit on `GET /drops/{dropId}/me` (it has none; pre-existing; B23b adds at most one indexed
  read of ≤ 10 rows, only for a registration with bids) — B23b security-privacy NIT 4 (left), report §4 — B12b's
  rate-limit work, or the next task that changes `registrations/router.py`'s `/me` route
```
**(c) Append to `### No task yet`** (end of file, after line 1907):
```
- [ ] Optional, if drop-frontend asks (a new contract request): receipts for a REFUNDED registration, i.e. a
  cancelled drop's `MyDropState.bids` (today `[]`, the answer is "not registered"; a report sends `dropId` and
  quotes the wallet history's per-bid `reference`). An additive patch — B23b plan D1's B, report §5, CHANGELOG
  0.13.31 ("If the report flow needs a cancelled drop's `bidId`s, ask") — the task that answers that request
- [ ] When a dispute refund of one bid is first booked (`DISPUTE_REFUND` is a ledger type with its invariant today;
  no route writes one, assumed from a grep): decide how `MyBidReceipt` shows it (today a receipt is the bid "as
  charged" and refunds are in `GET /wallet/ledger`), with the same question B12c's spec asks for My Drops and the
  spend counters — B23b ledger-money NIT 4 (its description half fixed in `06cd26a`), report §6 — the task that
  books dispute refunds
```

### BACKLOG pointer fix
- Line 517 (§2, the 0.13.10 row): "017's receipts → B23b" → "017's receipts → B23b (served in 0.13.31, the row
  below)". Left on purpose: line 508 (the 0.13.9 row, a record of then) and line 1298 (the ticked B26a perf row's
  "before B23b starts").

### README — replace "## Next up" (up to "## Parked")
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 30 Nov 2026, main `<merge>` (contract 0.13.31, migration head 0022; next 0023, B25's). M1 built: the
owner's AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c (V14). M3: B25 (V14), B23f (the
photo). Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B25](B25/spec.md) — admin postpone, the funding gate removed (L, assumed: 0023, a two-admin command, the
  engine, WS, inbox; split at its scope, part 1 the postpone, ~2 h + gates). The owner's order; 0.13.31 is in.
- **Then:** B25 part 2 (the T−30 gate and its refunds removed: the engine, perf); [B21j](B21j/spec.md) later, with
  perf. One contract bump at a time.
- **Not to pick yet:** [B23f](B23f/spec.md) — the photo's publish (L, assumed: split at its scope), after the media
  answer; [B26c](B26c/spec.md) — with V14 (on hold); [B16f](B16f/spec.md) — when something reads delivery state.
- **Alongside, own session:** none beside B25: it adds 0023 and bumps the contract, as every other ready feature
  bumps it; B12a–c are hardening (later, the owner's order).
- **Your asks:** B25's gate: a cap on postpones or a refund window, and whether cancel's creator rule (D29) applies
  (§4 B25); where DROP's media lives (`MEDIA_HOST`, the public copy) → B23f and any staging deploy; `make sms-test
  STATUS_AFTER=20 LOCALE=am|om` (a Safaricom `07…` if any); the two SMS budgets and the staging token; one quiet
  slot: `make gate DIFF=c6e974d..<merge>`, then `make perf AB=788b43c` (B22g's, B23c's and B23b's too); B16b's M1;
  B21j's D1; wrong-try recount; rule 2, PRD; `endedAt`; join burst; KYC; `.env`; B23's Parked line (B23b's merge).
  FYI: `smsReminders` (§4).
- **Owed before launch:** §3 — demo: gates B21d…B23b and B27c, perf B20b…B20d, B26b, B22e, B16b, B22g, B23c and
  B23b, full verify, rule 2/11, PRD, B27b's `make dev`; hosted phone demo: B16b's am/om sends; staging: deploys,
  0017, 0020–0022 (`MEDIA_HOST`), break count; paid production: B20e, KYC; pilot: B18 A/B, B21a knee; launch: B12,
  B16b's M1 share.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.31 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.31 told, the last five 30 Nov 2026; 022 answered in 0.13.30, 017 in full in 0.13.31); V5 → B21's
  deploy; V14 → B26c, B25's admin create; AfroMessage's sender-name approval → production SMS; the media host
  (owner, ops) → B23f.
```

### Also for /pm
- **B23b's spec:** after its Status line, add (as B23c's): "Done: merged into main `<merge>` (30 Nov 2026). Its
  'Depends on: … B26a's gates' is history: B26a's perf ran 28 Nov 2026 (neutral), its `make gate` is owed (§3)."
- **README Parked's B23 line** (the owner's section) says "B23b" without its merge: the ask is "B23b (merged
  `<merge>`)".
- **The lead's next:** B25 (admin postpone, the T−30 funding gate removed; L, assumed; split proposal at its scope:
  part 1 the postpone command with 0023, the route, `lock_key_nowait`, WS, inbox, the reminder, ~2 h + gates; part 2
  the gate's removal, an engine perf path). Then B25 part 2, then B21j. Alongside: none.
- **Asks for the owner:** B25's policy call (a postpone cap or refund window; D29 for postpone) at B25's plan gate;
  where DROP's media lives (B23f); one quiet slot (`make gate DIFF=c6e974d..<merge>`, then `make perf AB=788b43c`);
  B21j's D1; the Parked B23 line.
- **Drift noted:** `make board` in this worktree prints "drop-frontend not found (set DROP_FRONTEND_DIR)"; request
  017's front matter (`status: accepted`) was read from its file directly.

## Next up

B25 (the owner's order, 30 Nov 2026: features first; 0.13.31 is in). `make gate` and `make perf AB=main` for B23b
are owed (§3 rows above).
