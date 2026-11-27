# B19b plan — results and the bid log's order

**auto-approved** (chain mode, started by /pm). The plan-gate answers in §6 are **the owner's standing approval
(27 Nov 2026)** ("Yeah lets accept there recommendations"): the recommended answer taken for each.

Branch `task/B19b` from main `820bbeb` (contract 0.13.8, migration head 0015), in worktree `b19b-cee989`.
Alongside: B26a (no hard stop, its own worktree; owns migration 0016 and contract 0.13.10, after this one). Shared
files with B26a: `contracts/openapi.yaml` (different sections), `info.version`, `contracts/CHANGELOG.md`,
`tests/contract/test_b17_v2_contract.py` (told before editing). Scope brief: the project-lead (`scope B19b`),
READY TO PLAN yes, M (~1.5–2 h + gates), no split.

The spec's "Read first" names contract 0.13.7; it is 0.13.8 now (stale, harmless). The spec has no acceptance
criteria: §2 writes them.

## 1. Design

Everything is in `app/modules/public_log` (router, service, repo, README). **`app/modules/drops` stays out of the
diff**: `public_log`'s own `_DROP` statement reads `drops` and gains `d.code` (NOT NULL since 0015). No migration,
no lock, no clock read, no new deadline, no flag, no money moved. Every read stays inside the route's existing
REPEATABLE READ, READ ONLY `snapshot()`.

### 1.1 The bid log's order (`GET /drops/{dropId}/bids`)
- New query parameters: `order` (`asc` | `desc`, default `asc`; anything else → 422 by FastAPI's own validation)
  and `beforeSeq` (1 … 2^63−1, exclusive). `afterSeq` becomes `int | None = None` in the router (the contract keeps
  `default: 0`), so "sent" is told from "absent" (D2).
- **Mixing → 422 `VALIDATION`** with `errors[].loc`, before any connection is taken:
  - `afterSeq` sent with `order=desc`, even `afterSeq=0` (`loc: [query, afterSeq]`);
  - `beforeSeq` sent without `order=desc` (absent or `asc`) (`loc: [query, beforeSeq]`).
- `asc` is today's read: `seq > afterSeq ORDER BY seq LIMIT n`.
- `desc`: one fixed statement `seq <= :upto ORDER BY seq DESC LIMIT n`, with `upto = beforeSeq − 1`, or 2^63−1 for
  the newest page (no `beforeSeq`). `UNIQUE (drop_id, seq)` serves it as a backward index scan. Paged on with the
  last item's `seq` as the next `beforeSeq`; fewer than `limit` items means the log's start was reached.
- `service.bids_page` takes the order and the bound; it raises `ValueError` on a mix (a caller bug: the router
  answers 422 first). The log's in-flight cap (`PUBLIC_LOG_MAX_IN_FLIGHT`) covers both orders as today.
- **No gap paging newest first on a LIVE drop:** a seq is given under the drop's `FOR UPDATE`, so bids commit in
  seq order; a snapshot sees a prefix of the log.

### 1.2 The result (`GET /drops/{dropId}/result`, `DropResult`)
| Field | Value |
|---|---|
| `code` | `drops.code` (as `DropSummary.code`) |
| `endedAt` | AWARDED, NO_WINNER, FULFILLED, FORFEITED: `closed_at`. CANCELLED with a chain (`genesis_hash` set: it had started): `min(audit_log.at)` of its `drop.cancelled` row, the daily roots' own rule (`repo._ENDED_IN`). Cancelled before the start, and POSTPONED: null. |
| `winningBid` | `{seq, handle, acceptedAt}` of the award's bid (`awards.winning_bid_id`): `handle` as hashed with the bid (= `winnerHandle`); null without an award. |
| `bidderCount` | `count(DISTINCT user_id)` from `bids` (D3; `bids_drop_user_idx`); 0 without bids. |
| `winnerBidsUsed` | the winner's `registrations.bids_used`; null without an award. |
| `winnerSpentSantim` | the winner's `entry_fee_santim + spent_santim` (D5): the same figure as their own `mine.spentSantim`, gross: before any refund (no cancel or postpone refund reaches a won drop; a later dispute refund isn't subtracted: money review MINOR 1, 2); null without an award. |
| `winnerPhoneMask` | `users.interface.public_identities([winner])` → `core.phone.public_phone_mask`: only if the winner opted in, their **current** choice (as `PublicBid.phoneMask`); null without an award. |

An award exists only for AWARDED, FULFILLED and FORFEITED (a CANCELLED drop is never awarded: `core.lifecycle`
cancels only SCHEDULED, LIVE, PAUSED), so the winner fields follow the award row, as `winnerHandle` does today.

**Statements** (the result read has no in-flight cap: keep it small). Today: the drop, the award, the caller's
registration and refunds. After: the drop (gains `code`); the award joined with its bid and the winner's
registration (one statement, replacing `_AWARD`); `bidderCount` only for a drop with bids and the cancel time only
for a drop cancelled after its start (security review MINOR 1); and `public_identities` only when there is a
winner. So two statements more for an anonymous read,
none of them a scan beyond one drop's bids (index-only on `bids_drop_user_idx`) or one drop's audit rows
(`audit_log_entity_idx`).

**Required (D1):** all seven join `DropResult.required` (request 017 asks "required, nullable"; `DropResult` is
exact; the marks rule: "a marked response property is optional until its task makes it required in a patch"). `code`
gets `DropSummary.code`'s pattern.

### 1.3 Contract 0.13.9 (patch), contract first
- `GET /drops/{dropId}/bids`: the marks go from `order` and `beforeSeq`; "(B19b)" / "B19b:" leave the description
  and the 422 text, which spells the mixing rule (any `afterSeq` with `desc`, even 0; `beforeSeq` without `desc`).
- `DropResult`: the seven marks go, the seven join `required`; descriptions say what each is (above).
- `CHANGELOG.md` 0.13.9 (frontend: sync 0.13.9; request 017 answered in part: `endedAt`; its receipts are B23's).
- No WS, `ErrorCode` or golden change.

## 2. Criteria → tests

New slow file `tests/integration/test_b19b_results_api.py` (real drops through the API, closed by B07's closer,
cancelled by two admins: `tests/_public_log.py`'s helpers), plus edits to existing tests.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | `order=desc` gives the newest page; `beforeSeq` is exclusive and pages on with the last `seq`; a page shorter than `limit` ends the log; all pages = the `asc` log reversed; `asc` as today (`afterSeq` default and explicit) | `test_desc_newest_first_and_paged`, `test_desc_before_seq_bounds`; existing `test_bids_paged_by_after_seq` |
| 2 | 422 `VALIDATION` with `errors[].loc` for `afterSeq` with `desc` (also `afterSeq=0`), `beforeSeq` without `desc` (absent or `asc`), a bad `order`, `beforeSeq` < 1 or > 2^63−1 or not an integer | `test_order_mixing_422` (parametrised); existing `test_bad_params_422` |
| 3 | `phoneMask` in a `desc` page as in `asc` (the bidder's current choice) | `test_desc_same_items_as_asc` |
| 4 | `code` = the drop's `DropSummary.code` (`GET /drops/{dropId}`) | `test_awarded_result_fields` |
| 5 | `endedAt` = `closedAt` for a closed drop (AWARDED, NO_WINNER); = the `drop.cancelled` audit time for a drop cancelled after its start, and both equal the published daily root's `drops[].endedAt` for that drop, whose day holds `finalHash`; null for a drop cancelled before its start and for POSTPONED | `test_awarded_result_fields`, `test_no_winner_result_fields`, `test_ended_at_is_the_daily_roots`, `test_cancelled_before_start_ended_at_null`, `test_postponed_ended_at_null` |
| 6 | `winningBid` = the award's bid (`seq` = `totalBids`, `handle` as hashed = `winnerHandle`, `acceptedAt` = the bid's) and = the newest item of `order=desc&limit=1`; it keeps the hashed handle after the winner's handle changes | `test_awarded_result_fields`, `test_winning_bid_keeps_the_hashed_handle` |
| 7 | `bidderCount` = distinct bidders (AWARDED 3; CANCELLED after start: its bidders; NO_WINNER, POSTPONED, cancelled before start: 0) | `test_awarded_result_fields`, `test_ended_at_is_the_daily_roots`, `test_no_winner_result_fields`, `test_postponed_ended_at_null`, `test_cancelled_before_start_ended_at_null` |
| 8 | `winnerBidsUsed` / `winnerSpentSantim` = the winner's registration, = the winner's own `mine.bidsUsed` / `mine.spentSantim`, = the sum of the winner's `ENTRY_FEE_DEBIT` + `BID_DEBIT` ledger rows for the drop; the same for an anonymous caller and a loser; null without a winner (NO_WINNER, CANCELLED, POSTPONED) | `test_awarded_result_fields`, `test_winner_spend_equals_ledger`, the null checks in 5's tests |
| 9 | `winnerPhoneMask` is null unless the winner opted in; follows a later opt-in and opt-out at once; never a full MSISDN anywhere in the body | `test_winner_mask_follows_current_choice`, `test_no_full_msisdn_in_result` |
| 10 | Every body matches the contract (the new required fields included, `desc` pages and their 422s) | `tests/contract/test_b11_responses_match_contract.py::test_b11_bodies_match_contract` (extended) |
| 11 | Contract: no B19b mark left; C29's `order`/`beforeSeq` and C31's seven fields are built (`here`); `DropResult.required` holds the seven; 0.13.9 in `info.version` and the CHANGELOG; drift clean | `tests/contract/test_b17_v2_contract.py` (`test_no_b19b_mark_left`, `test_item_is_in_the_contract[C29]`, `[C31]`, `test_b19b_result_fields_required`), the contract suite in `make check` |
| 12 | The service refuses a mixed page (caller bug) without a database | `tests/unit/test_b19b_bids_page_args.py` |
| 13 | `make check` green; the new and edited slow files pass; the owed `make gate` recorded for BACKLOG §3 | the report |

Edited existing tests: `tests/integration/test_result_api.py` (`FIELDS` gains the seven),
`tests/integration/test_public_log_api.py` (unchanged behaviour of `asc`; nothing to change unless a field set is
asserted), `tests/contract/test_b11_responses_match_contract.py` (desc calls).

## 3. Files
- `contracts/openapi.yaml`, `contracts/CHANGELOG.md` (0.13.9), `app` version if read from the contract (checked by
  `test_app_version_matches_contract`).
- `app/modules/public_log/router.py` (params, the 422 rule), `service.py` (`bids_page` order, `result` fields,
  `PublicDrop.code`), `repo.py` (`_DROP` + `code`, `_BIDS_PAGE_DESC`, `_AWARD` → the winner join, `_RESULT_COUNTS`),
  `README.md`.
- Tests above. `tests/contract/test_b17_v2_contract.py` is shared with B26a: told before the edit.
- `docs/tasks/B19b/plan.md`, `report.md`. Not `docs/tasks/README.md` or `BACKLOG.md` (/pm applies the report's
  "Board changes for the merge").

No dependency, no migration, no golden CSV, no `app/core` change.

## 4. Backlog, gates, reviews
**Backlog rows folded in:**
1. BACKLOG §3, B13b MAJOR 3 ("widen the perf paths to the bid transaction's code … asked again at B19b's gate
   (`modules/public_log`, no perf path: B19a report Follow-ups 1)"): **kept for B19b** (D4). `public_log` is not on
   MAJOR 3's list (drops, wallet, limits, flags, free_tokens, users, `shared/db.py`, outbox, idempotency); the diff
   stays out of every one of them (it calls `users.interface.public_identities`, unchanged). Quoted in the report §4.
2. BACKLOG §4 B19b ("017, part: `endedAt` on the result … `closed_at`, or the `drop.cancelled` audit row for a
   cancelled drop that had started"): built here (criterion 5).

**Gates (the owner, 27 Nov 2026: no `make gate` / `make perf` / `make verify` for now):** `make check`, the new
slow file and the edited slow files, run one session at a time with B26a (the run handshake). `make gate` (B13b) on
the final commit is **owed**: recorded in the report's "Board changes for the merge" for BACKLOG §3 with its
command and base. `make perf AB=main`: not required (`public_log` is not in `tools/selection.py`'s `PERF_PATHS` or
`HTTP_STACK`, and nothing in `api.py` or the bid transaction's modules changes). B13a: the tests compare stored
times only (no wait on a real deadline beyond `ran_drop`'s existing closer), so no `perf` mark and no
`timed_in_verify` entry.

**Review panel:** contract-keeper (the two operations, optional → required, the marks, 0.13.9), ledger-money
(`winnerSpentSantim`, `winnerBidsUsed`), security-privacy (`winnerPhoneMask` on an anonymous read, the extra
statements on the uncapped `/result`). concurrency-clock: not expected (no lock, no clock); `endedAt` is a stored
time.

## 5. Risks
- **Load:** `/result` has no in-flight cap and is read by everyone when a drop ends. Two statements more, both on
  one drop's index range. If the reviewers want it, the result can share the log's cap (a follow-up, not here).
- **Privacy:** the mask must never come from a stored copy (a copy would outlive an opt-out): it is read now
  through `public_identities`, as the bid log does. `winnerSpentSantim` is derivable today from public data (the
  entry fee, the ladder and the winner's `bidNumber`s in the public log).
- **endedAt drift from the daily roots:** the cancel time's statement mirrors `_ENDED_IN`'s subquery; criterion 5
  checks equality with a published root.
- **Parallel run:** B26a may reword `winningBid`'s "a drop ends when its clock runs out" (no hard stop). Different
  lines of the same schema: merge B19b first; B26a rebases.

## 6. Doc conflicts and decisions
**Conflicts (none without an answer):**
- Spec Gates ("`make gate` (B13b), on AC power") vs the owner's 27 Nov word ("no make gate / perf / verify for
  now"): the owner's later word wins; the gate is owed (§4).
- Request 017 asks `endedAt` "required and nullable"; 0.13.0's CHANGELOG "optional until built": the marks rule
  settles it (required in this patch, D1).
- TDD §7 (`GET /v1/drops/:id/bids?afterSeq=`) names only `afterSeq`: older and additive; the contract and the
  joint plan A6 (`order=asc|desc&afterSeq|beforeSeq`) are newer.
- The /pm hand-off points at `DropResult` in `app/modules/drops/service.py` (~:671): that is only
  `mark_cancelled`'s docstring naming `DropResult.cancelReason`; nothing there changes.

**Privacy check (asked by /pm):** publishing `winnerSpentSantim` and `winnerPhoneMask` on the public result is
covered, not a new owner call: `docs/v2-joint-plan.md` A7 lists both on DropResult, the mask "only if the winner
opted in"; B19's spec (approved at its plan gate) carries them; CLAUDE.md rule 11 allows a `phoneMask` on opt-in
only, which `public_identities` enforces (fail closed, current choice) as the public bid log already does.

**Decisions — the owner's standing approval (27 Nov 2026):**
- **D1:** all seven `DropResult` fields required (nullable where they can be absent); `code` with
  `DropSummary.code`'s pattern.
- **D2:** any `afterSeq` sent with `order=desc` → 422, even `afterSeq=0`; `beforeSeq` without `order=desc` → 422.
- **D3:** `bidderCount` = `count(DISTINCT user_id)` from `bids` (the log's own table; handles can change, so
  distinct handles would not count accounts).
- **D4:** BACKLOG §3's B13b MAJOR 3 row: kept for B19b (no bid-transaction code in the diff).
- **D5:** `winnerSpentSantim` = the winner's registration `entry_fee_santim + spent_santim`, as `mine.spentSantim`,
  null unless AWARDED, FULFILLED or FORFEITED (an award).
