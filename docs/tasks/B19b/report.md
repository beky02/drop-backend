# B19b report — results and the bid log's order

Branch `task/B19b` from main `820bbeb` (contract 0.13.8 → **0.13.9**, migration head 0015, no migration), worktree
`b19b-cee989`. Chain mode, started by /pm, alongside B26a (its own worktree; B26a takes 0.13.10 after this one).
The plan-gate answers are **the owner's standing approval (27 Nov 2026)** (§5).

## 1. What changed

- **Contract 0.13.9 (patch):** `GET /drops/{dropId}/bids` serves `order=asc|desc` and `beforeSeq` (exclusive,
  newest first); the description and the 422 text spell the mixing rule (any `afterSeq` with `order=desc`, even 0;
  `beforeSeq` without `order=desc`; `errors[].loc` names the parameter). `DropResult` serves `code` (with
  `DropSummary.code`'s pattern), `endedAt`, `winningBid {seq, handle, acceptedAt}`, `bidderCount`,
  `winnerBidsUsed`, `winnerSpentSantim`, `winnerPhoneMask`; all seven are now **required** (nullable where they
  can be absent), so `DropResult.required` = every property. CHANGELOG 0.13.9 with the frontend note. No B19b mark
  is left. Request 017 answered in part (`endedAt`; its receipts are B23's). No WS, `ErrorCode` or golden change.
- **`app/modules/public_log` only** (router, service, repo, README):
  - `router.list_bids`: `order` (`Literal["asc","desc"]`), `beforeSeq` (1 … 2^63−1), `afterSeq` now `int | None`
    so a sent `afterSeq=0` is told from an absent one; `_newest_first` answers a mix 422 `VALIDATION` before the
    in-flight slot or a connection is taken.
  - `service.bids_page(…, newest_first=, before_seq=)`: refuses a mix with `ValueError` (a caller bug); newest
    first reads `repo._BIDS_PAGE_DESC` (`seq <= :upto ORDER BY seq DESC LIMIT n`, `upto` = `beforeSeq − 1` or
    2^63−1), one fixed statement on `UNIQUE (drop_id, seq)`.
  - `service.result`: `PublicDrop.code` (from `_DROP`); `_AWARD` now joins the award's bid (`seq`, `accepted_at`)
    and LEFT JOINs the winner's registration (`bids_used`, `entry_fee_santim`, `spent_santim`);
    `repo.bidder_count` (`count(DISTINCT user_id)` over the drop's bids, only when `last_seq > 0`) and
    `repo.cancelled_at` (`min(audit_log.at)` of its `drop.cancelled` row, only for a drop cancelled after its
    start); `ended_at()` applies the daily roots' rule to drops with a chain (`closed_at` for AWARDED, NO_WINNER,
    FULFILLED, FORFEITED; the cancel time for CANCELLED; else None); the winner's mask is read now through
    `users.interface.public_identities`. `winnerSpentSantim` is gross: before any refund.
- **Unchanged:** `app/modules/drops` (the /pm hand-off's `drops/service.py:671` is `mark_cancelled`'s docstring
  only), every bid-transaction module, the engine, the gateway, `app/core`, settings, migrations, golden CSVs,
  `log.csv` and the log's hashes, `winnerHandle`, `closedAt`, `totalBids`, `finalHash`, `mine`, `refundedSantim`.

## 2. Criteria ↔ evidence

Runs on 27 Nov 2026, this Mac (on battery; B26a idle, its slow tests held for this run by the handshake).

| # | Criterion | Evidence |
|---|---|---|
| 1 | `order=desc`: the newest page, `beforeSeq` exclusive, paged with the last `seq`, a short page ends the log, the pages = the `asc` log reversed; a new bid on a LIVE drop heads the newest page and paging on from an older page has no gap; `asc` as today | `test_b19b_results_api.py::test_desc_newest_first_and_paged`, `test_desc_before_seq_bounds` (1 → [], 2, 5, 6, 99, 2^63−1, `limit=2`), `test_desc_on_a_drop_without_bids`; `test_public_log_api.py::test_bids_paged_by_after_seq` (unchanged) |
| 2 | 422 `VALIDATION` with `errors[].loc` for every mix and bad value | `test_order_mixing_422` ×12 (`afterSeq=0` and `3` with desc, both with desc, `beforeSeq` alone, with asc, with `afterSeq`, `order=up`, `order=DESC`, `beforeSeq` 0, −1, 2^63, `abc`), `test_order_422_echoes_nothing` (4 sentinels); `tests/unit/test_b19b_public_log_rules.py` (the router's rule, `loc`; the service's `ValueError` ×7) |
| 3 | `phoneMask` in `desc` as in `asc` | `test_desc_newest_first_and_paged` (opted-in bidders: the `desc` page equals the reversed `asc` page, masks included) |
| 4 | `code` = `DropSummary.code` | `test_awarded_result_fields` (= `GET /drops/{id}`'s `code` = `drops.code`), `test_no_winner_result_fields` (pattern) |
| 5 | `endedAt`: `closedAt` when closed; the cancel's audit time after a start, equal to the published daily root's `drops[].endedAt` whose day holds `finalHash`; null before a start and for POSTPONED | `test_awarded_result_fields`, `test_no_winner_result_fields`, `test_ended_at_is_the_daily_roots` (a closed and a cancelled drop, both rooted), `test_cancelled_before_start_ended_at_null` (audited, yet null), `test_postponed_ended_at_null`; unit `test_ended_at_*` (9, a closed drop without a chain included), `test_cancel_time_read_only_after_a_start` |
| 6 | `winningBid` = the award's bid (`seq` = `totalBids`, hashed handle = `winnerHandle`, `acceptedAt`), = the newest `desc` item; keeps the hashed handle after a handle change | `test_awarded_result_fields`, `test_winning_bid_keeps_the_hashed_handle` |
| 7 | `bidderCount` = distinct bidders | `test_awarded_result_fields` (3), `test_winner_spend_equals_ledger_without_entry_fee` (2), `test_ended_at_is_the_daily_roots` (cancelled: 3), NO_WINNER / POSTPONED / cancelled before start: 0 |
| 8 | `winnerBidsUsed` / `winnerSpentSantim` = the winner's registration = their `mine` = entry fee + the ladder's first N fees = their ledger debits (one BID_DEBIT a bid, none reversed); the same for any reader; null without a winner | `test_awarded_result_fields` (entry fee 1000; winner, loser and anonymous readers), `test_winner_spend_equals_ledger_without_entry_fee` (free entry), the null checks in 5's tests |
| 9 | `winnerPhoneMask` only on opt-in, current choice, never the full MSISDN | `test_awarded_result_fields` (opted in: the pattern, = the bid log's mask), `test_winner_mask_follows_current_choice` (off → on → off; neither the MSISDN nor its national part in the body) |
| 10 | Bodies match the contract (the seven required, `desc` pages and a 422) | `tests/contract/test_b11_responses_match_contract.py::test_b11_bodies_match_contract` |
| 11 | Contract: no B19b mark, C29/C31 built, `DropResult.required` = every property, 0.13.9, drift clean | `tests/contract/test_b17_v2_contract.py` (`test_no_b19b_mark_left`, `test_b19b_result_fields_required`, `test_item_is_in_the_contract[C29]`, `[C31]`), `test_contract_valid.py::test_app_version_matches_contract`; `python -m tools.contract_drift`: **OK**; `python -m tools.contract_marks`: no B19b |
| 12 | The service refuses a mixed page without a database | `tests/unit/test_b19b_public_log_rules.py::test_bids_page_refuses_a_mix` (7) |
| 13 | `make check` green; the slow files pass; `make gate` owed | below; §4 |

**Test runs** (on the final code, `153569d`):
- **`make check` → 3,315 passed**, 1 skipped, 6 xfailed (56 s); ruff, format, mypy on the changed files,
  import-linter 6 kept.
- **The slow files → 60 passed** (95 s): `tests/integration/test_b19b_results_api.py` (new, 24),
  `test_result_api.py` (12; `FIELDS` + the seven), `test_public_log_api.py` (22, unchanged), and
  `tests/contract/test_b11_responses_match_contract.py` (2; + `desc` pages and a mix 422). The same files had passed
  (59) before the review fixes. Each run held the slow-test slot by the handshake with B26a.
- **`tests/unit/test_b19b_public_log_rules.py` → 26 passed** (in `make check`).
- `python -m tools.contract_drift`: **OK**; `python -m tools.contract_marks`: no B19b mark (B20 15, B21 15, B22 17,
  B23 16, B24 7, B25 14, B26 8); `python -m tools.timing_scan`: clean (no new clock read or deadline: the tests
  compare stored times; `ran_drop`'s closer is the existing helper).
- On battery (54 %, load ~1–2): fine for these correctness files; the owed `make gate` wants AC power (§4).

**Not run (the owner's word, 27 Nov 2026):** `make gate`, `make perf`, `make verify` (§4).

## 3. Reviews

No BLOCKER; one MAJOR (contract-keeper), fixed. Reviews ran on `79201ba` (security also read the first fixes,
uncommitted then); the fixes `8fb3afc` and `153569d` were **not re-read** by their reviewers (their slow files and
`make check` ran green on them).

| Reviewer | BLOCKER | MAJOR | MINOR | NIT | Fixed | Left |
|---|---|---|---|---|---|---|
| contract-keeper | 0 | 1 | 2 | 3 | all | — |
| ledger-money | 0 | 0 | 2 | 3 | MINOR 1, 2; NIT 1; NIT 3 (as security NIT 1) | NIT 2 (§7) |
| security-privacy | 0 | 0 | 2 | 3 | MINOR 1 (its cheap half); NIT 1–3 | MINOR 1's cap, MINOR 2 (§7) |
| concurrency-clock | not run: no lock, no clock (the lead's panel) | | | | | |

**contract-keeper**
- **MAJOR 1** (fixed, `153569d`): the sync notes missed what breaks drop-frontend's 0.13.9 sync —
  `packages/api/src/implemented.test.ts`'s marked-query case is `GET /drops/{dropId}/bids?order` (its mark is
  gone), and every `DropResult` mock needs the seven fields (`winnerPhoneMask: null` too) or the typed fixtures
  and `mocks/contract.test.ts`'s `required` check fail; the bids mock ignores `order` / `beforeSeq`. All three are
  in the 0.13.9 entry now (checked in drop-frontend's files).
- MINOR 2 (fixed): **Retires** and **Deploy order** (server first: an older server ignores `order=desc` and
  answers oldest first). MINOR 3 (fixed): "`winnerHandle`" named as `DropResult.winnerHandle` (the hashed one), not
  `DropSummary.winnerHandle` (the current one since 0.13.8), in the CHANGELOG and `winningBid.handle`.
- NIT 4 (reflowed description), NIT 5 (`afterSeq`'s `default: 0` is for `asc`: never sent with `desc`), NIT 6
  (`DropResult.endedAt` ≠ `AdminDropReport.endedAt`, said in the admin line): fixed.

**ledger-money** — `entry_fee_santim + spent_santim` is exactly the winner's gross ENTRY_FEE_DEBIT + BID_DEBIT for
the drop (tied to the ledger by the invariants `registration_spent_mismatch`, `bid_debit_link`, `entry_fee_link`,
`entry_fee_wrong`); no cancel or postpone refund can reach a won drop (0005's guard, `NOT_CANCELLABLE`,
`refund_without_cancel`).
- MINOR 1 (fixed): the figure is gross — the contract and CHANGELOG say "before any refund (a later dispute refund
  isn't subtracted)", as `mine.spentSantim` and the admin report do. MINOR 2 (fixed): "a won drop is never
  refunded" was false (a DISPUTE_REFUND of a won drop's debit is allowed): the docstring and plan now say which
  refunds can't reach it.
- NIT 1 (fixed): `_assert_spend` checks the exact figure (entry fee + the ladder's first N fees), one BID_DEBIT a
  bid, none reversed. NIT 2 (left, §7): the entry-fee half is set by `tests/_bidders.register` on both sides (the
  invariant `entry_fee_link` covers the real join). NIT 3 (a winner with no registration leaves the figures null):
  left to the invariants `bid_without_registration` / `award_winner_wrong`, no log line (security NIT 1).

**security-privacy** — rule 11 clean (the mask through `public_identities` → `public_phone_mask`, fail closed,
current choice, never stored; no user row is ever deleted: RESTRICT FKs); spend + mask is A7's and derivable from
public data; the 422s echo nothing.
- MINOR 1 (fixed in part, `8fb3afc`): `/result` is uncapped — the bidder count now runs only for a drop with bids,
  the cancel time only for a drop cancelled after its start. The cap itself is a follow-up (§7): it needs a 503 in
  the contract first.
- MINOR 2 (pre-existing, §7): a CLOSED or SUSPENDED user's opt-in mask stays public (bid log, live view, now
  `winnerPhoneMask`) though they can't sign in to opt out.
- NIT 1 (no `log.error` on the uncapped read), NIT 2 (`ended_at` needs a chain for closed statuses too, exactly
  `_ENDED_IN`), NIT 3 (`test_order_422_echoes_nothing`): fixed.

## 4. Gates owed

- **`make gate`** (B13b), owed at the owner's word (27 Nov 2026: no `make gate` / `make perf` / `make verify` for
  now): `make gate` on `task/B19b`'s final commit against main `820bbeb`, or after the merge
  `make gate DIFF=820bbeb..<B19b's merge>`. `make gate DRY=1` on this branch: **62 of 145 slow files, 972 of 2,306
  slow tests** (the routes rule: every test that calls `/v1/drops/{dropId}/bids` or `/result`, directly or
  through `tests._public_log.ran_drop` / `tests._bidders`), **perf: no perf path changed**. No run of its own is
  needed: the owed replay `make gate DIFF=12a1bd2..<B19b's merge>` already selects every slow test (B27's
  `docker-compose.yml`), so B19b joins that one run (BACKLOG §3), on AC power, alone on the machine.
- **`make perf AB=main`: not required.** `public_log` is not in `tools/selection.py`'s `PERF_PATHS` or
  `HTTP_STACK`; nothing in `api.py`, its middlewares, `logging.py`, `ratelimit.py`, `json_body.py`, the bid
  transaction's modules, the engine, the gateway or the webhook changed; no migration.
- **B13b MAJOR 3 (kept for B19b, the owner's standing approval):** MAJOR 3's list is drops, wallet, limits,
  flags, free_tokens, users, `shared/db.py`, outbox, idempotency. The diff touches none of them
  (`git diff 820bbeb..task/B19b --stat -- app` lists only `app/modules/public_log/*`); it calls
  `users.interface.public_identities` and `wallet.interface.drop_refunds` unchanged, as before.

## 5. Decisions taken (the owner's standing approval, 27 Nov 2026)

- **D1:** all seven `DropResult` fields required (nullable where absent); `code` with `DropSummary.code`'s pattern.
- **D2:** any `afterSeq` with `order=desc` → 422, even `afterSeq=0`; `beforeSeq` without `order=desc` → 422.
- **D3:** `bidderCount` = `count(DISTINCT user_id)` from `bids` (handles can change: distinct handles wouldn't count
  accounts).
- **D4:** BACKLOG §3's B13b MAJOR 3 row kept for B19b (§4).
- **D5:** `winnerSpentSantim` = the winner's `entry_fee_santim + spent_santim`, as their own `mine.spentSantim`; null
  without an award (AWARDED, FULFILLED, FORFEITED have one).
- **Privacy (asked by /pm):** covered, not a new owner call — `docs/v2-joint-plan.md` A7 lists both on DropResult
  (the mask "only if the winner opted in"), B19's approved spec carries them, and rule 11's opt-in is enforced by
  `public_identities` (current choice) as on the public bid log.

## 6. Deviations

- **`app/modules/drops` untouched:** the /pm hand-off named `DropResult` in `drops/service.py` (~:671); that is
  `mark_cancelled`'s docstring. `code` comes from `public_log`'s own `_DROP` read.
- **Statements:** the plan had one statement for the bidder count and the cancel time; security MINOR 1 split them
  so each runs only when needed (`repo.bidder_count`, `repo.cancelled_at`).
- **`ended_at` needs a chain** for every status (security NIT 2), not only CANCELLED as the plan's table read: no
  difference today (a closed drop always has a genesis), and it is now exactly `_ENDED_IN`'s rule.
- **A winner with no registration** (a broken row) gets non-null `winningBid` and null `winnerBidsUsed` /
  `winnerSpentSantim` (LEFT JOIN, so `winnerHandle` never regresses), reported by the invariants, not logged.
- Criterion 8's "the same for any reader" adds a loser's and the winner's views to the anonymous one.

## 7. Follow-ups

1. **`/result` under a cap** (security MINOR 1, the rest): put `GET /drops/{dropId}/result` under
   `PUBLIC_LOG_MAX_IN_FLIGHT` or a cap of its own — contract first (a `503` + `Retry-After` it lacks) — and a B12
   load scenario for the rush of result reads when a drop ends; optionally a per-process cache of
   `(bidderCount, cancel time)` by drop id (safe: no result status takes more bids; never the mask). B12c, before
   the pilot.
2. **A closed or suspended account's mask** (security MINOR 2, pre-existing): `public_identities` /
   `_BID_IDENTITIES_SQL` publish an opted-in mask whatever the account's status, and a CLOSED or SUSPENDED user
   can't sign in to opt out. Null the mask unless `status = 'ACTIVE'`, or clear `show_masked_phone` when an account
   is closed — B12b, before the pilot and before any code writes those statuses (none does yet).
3. **B23:** carry "before any refund (a later dispute refund isn't subtracted)" to `Winner.winnerSpentSantim`
   (ledger-money MINOR 1); `Winner.winnerPhoneMask` / `winnerSpentSantim` read the same way as here
   (`public_identities` now; the registration's gross figure).
4. **Tests, optional** (ledger-money NIT 2): one winner who joins through `POST /drops/{id}/registrations` in the
   spend test, so the entry-fee half isn't set by the helper on both sides.
5. **drop-frontend:** sync 0.13.9 (the CHANGELOG's three bullets: the marked-query test case, the `DropResult`
   mocks, the bids mock), retire F10b's "the day's hash can't be shown" for a cancelled drop with `endedAt`, and
   request 017's status (part: `endedAt` in contract; the receipts are B23's).

## Board changes for the merge

For /pm to apply at the merge (this session edits neither `docs/tasks/README.md` nor `BACKLOG.md`). The
project-lead's close (read-only, 27 Nov 2026), with the reviews' commit confirmed (`79201ba`, HEAD when they
started).

**BACKLOG §1, add:**
- [ ] **B19b** — reviews on `79201ba`: ledger-money 0 BLOCKER, 0 MAJOR, 2 MINOR, 3 NIT; security-privacy 0, 0, 2
  MINOR, 3 NIT; contract-keeper 0, 1 MAJOR, 2 MINOR, 3 NIT; concurrency-clock not run (no lock, no clock). Fixes
  `8fb3afc` (money MINORs 1–2 and NIT 1; security MINOR 1 and NITs 1–3) and `153569d` (contract MAJOR 1, MINORs 2–3,
  NITs 4–6). No reviewer re-read them; `make check` and the four slow files (60) were green on `153569d`. Left:
  money NIT 2 and security MINOR 1's cap and MINOR 2 (§4). No BLOCKER or MAJOR open

**BACKLOG §2, add:**
- [ ] drop-frontend syncs contract 0.13.9. The marks table loses `bids?order` / `?beforeSeq` and the seven
  `DropResult` properties, so `implemented.test.ts`'s marked-query case needs another marked parameter (e.g.
  `GET /wallet/ledger?group`). Every `DropResult` mock carries all seven fields (`winnerPhoneMask: null` included).
  The bids mock serves `order=desc`, `beforeSeq` and the mix 422s. F10b reads a cancelled drop's day from
  `endedAt`. Newest-first reads only against a 0.13.9 server (deploy: server first). Request 017's `endedAt` half
  is in the contract. Told by /pm, <date> — B19b report §7, CHANGELOG 0.13.9 — before its result screen reads the
  seven fields

**BACKLOG §3, edit:**
- **The B13b MAJOR 3 row:** replace "asked again at B19b's gate (`modules/public_log`, no perf path: B19a report
  Follow-ups 1)" with "**kept** for B19b (the owner's standing approval, 27 Nov 2026, its D4:
  `app/modules/public_log` only, no perf path, quoted in its report §4)".
- **The owed `make gate` row** (no new row): "B16d, B19a, B27 and B16e" → "B16d, B19a, B27, B16e and B19b"; "all
  four" → "all five"; `DIFF=12a1bd2..<B16e's merge>` → `DIFF=12a1bd2..<B19b's merge>`; add "B19b's branch alone: 62
  of 145 slow files, 972 of 2,306 slow tests"; "B16d, B27 and B16e need none" → "B16d, B27, B16e and B19b need
  none"; Ran instead: add "B19b's four slow files (60 passed), `make check` 3,315 passed"; add B19b to the reports
  named. (B27's `docker-compose.yml` already makes the range select every slow test: B19b needs no run of its own.)

**BACKLOG §4:**
- Remove `### B19b` and its row (017's `endedAt`): built, criterion 5.
- **B23**, add: `Winner.winnerSpentSantim` says "before any refund" and reads the same figure as
  `DropResult.winnerSpentSantim` (0.13.9: the registration's `entry_fee_santim + spent_santim`), and `Winner`'s
  mask is read now through `public_identities` — B19b ledger-money MINOR 1, report Follow-ups 3 — B23's plan
- **B12c**, add: `/result` has no in-flight cap and runs more statements since 0.13.9: put it under
  `PUBLIC_LOG_MAX_IN_FLIGHT` or its own cap (a 503 + `Retry-After` in the contract first), add a B12 load scenario
  for the result rush at a drop's end, and optionally a per-process cache of (`bidderCount`, cancel time), never the
  mask — B19b security-privacy MINOR 1's follow-up, report Follow-ups 1 — before the pilot (assumed)
- **B12b**, add: a CLOSED or SUSPENDED user's opted-in mask stays published (bid log, live view, and since 0.13.9
  `winnerPhoneMask`) though they can't log in to opt out. Fix: null the mask unless `status = 'ACTIVE'` on every
  mask read, or clear `show_masked_phone` at close or suspend — B19b security-privacy MINOR 2 (pre-existing; B19b
  adds one more place it shows), report Follow-ups 2 — before the pilot (assumed), and before any code writes those
  statuses
- **No task yet**, add: the spend test's entry fee is set by `tests/_bidders.register` on both sides (the invariant
  `entry_fee_link` covers the real join); optionally add a case through the join route — B19b ledger-money NIT 2
  (left), report Follow-ups 4 — the next task that changes `test_b19b_results_api.py`
- The §4 row "Four specs' Gates still say `make verify`" misses B21, B22, B23 and B24: make it eight (the lead,
  in passing).

**README "Next up"** (Parked and Owner's notes unchanged):
- Header: "main `<B19b merge>` (contract 0.13.9, head 0015). M2: B23; B26a → B20 → B21, B22, B25; B26b."
- **In flight:** B26a — building, own worktree (0.13.10, migration 0016).
- **Next:** [B23](B23/spec.md) part a — `GET /winners` without photo or delivery status, plus `MyDropState.bids`
  (M, ~2 h + gates, assumed). Your order; B19b is merged.
- **Then:** [B20](B20/spec.md) once B26a merges; B26b with V14.
- **Alongside:** none (B26a is the second session).
- **Your asks:** B23's split at its gate; B26a's golden diff and the dropped CHECK; `.env`'s two empty lines.
- **Owed:** demo `make gate DIFF=12a1bd2..<B19b merge>`; the rest unchanged.
- **Waiting on others:** unchanged.

**Specs:** none needs a board edit (B23's `Depends on: B19b`; the board reads readiness from git). B19b's own spec
Status is updated on this branch. The README's Next line and B26b's spec (on `task/B26a`) name `drops/service.py`
as B19b's file: B19b didn't change it (only `app/modules/public_log`) — told to B26a's session.

**NEXT (the lead):** B23a — winners list and bid receipts · M (~2 h + gates) · why: the owner's order (B23 after
B19b), and B20 still waits on B26a · start: `/task B23`, with a split proposed at its plan gate (B23a winners and
receipts, B23b photo consent, B23c `recipientName`, B23d the share page and ingress). Its contract goes to 0.13.11
after B26a's 0.13.10; a migration would be 0017 after B26a's 0016.
