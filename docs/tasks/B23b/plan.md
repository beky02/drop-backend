# B23b plan — my bid receipts (`MyDropState.bids`, request 017)

**auto-approved** (`/task B23b auto`, started by /pm in chain mode, 30 Nov 2026). The D-answers below are the
recommended ones, taken under **the owner's standing approval (27 Nov 2026)**: "Yeah lets accept there
recommendations". None is money policy, a golden file, a breaking contract change or a removed protection: the
change is one read of the caller's own rows and one added response field.

Branch `task/B23b` from `main` `4005a55` (contract 0.13.30, migration head 0022). Contract **0.13.31** (patch).
No migration, no WS change, no `ErrorCode`, no golden file.

**The spec's "Depends on: B26a's gates"** doesn't block: B26a's `make perf` ran on 28 Nov 2026 inside
`AB=abbbabd` (neutral, BACKLOG §3); its `make gate` is owed at the owner's word (30 Nov 2026: features and
integration first, perf and hardening later, BACKLOG §3). The spec line is stale in that sense; left as written
(the spec isn't this task's to edit).

## 1. What it does
`GET /drops/{dropId}/me` gains `bids`: the caller's own accepted bids in that drop, oldest first (by `seq`), at
most 10, each `{bidId, seq, bidNumber, feeSantim, paidWith, acceptedAt}`, the values its `BidAccepted` gave.
Empty when the caller isn't registered (a REFUNDED registration counts as not registered, as for every other
field: D1) and before their first bid. Always sent (`required`, D2).

- **The read:** `SELECT id, seq, bid_number, fee_santim, paid_with, accepted_at FROM bids WHERE drop_id = :d
  AND user_id = :u ORDER BY seq LIMIT 10` (`registrations/repo.py`, D3), served by `bids_drop_user_idx (drop_id,
  user_id)` or `UNIQUE (drop_id, user_id, bid_number)`: at most 10 heap rows (CHECK `bid_number BETWEEN 1 AND 10`
  and that UNIQUE). Never `handle`, `hash`, `prev_hash`, `ledger_entry_id`, `free_token_id`, `deadline_after`.
- **Only when it can find rows:** read only when the registration is ACTIVE with `bids_used > 0`; otherwise `[]`
  without a query (most calls: a spectator, a SCHEDULED drop, a member before their first bid).
- **One snapshot (D4):** inside the route's `snapshot()` (REPEATABLE READ, READ ONLY) with the drop and the
  registration, so the bid's one transaction (`bids` INSERT + `registrations.bids_used/spent_santim`) is seen
  whole: `len(bids) == bidsUsed` and `spentSantim == entryPaidSantim + Σ feeSantim of the BALANCE receipts`.
- **Only the caller's own:** the user id comes from the session (`CurrentUserDep`), never from the request; the
  drop id from the path (an unknown or DRAFT drop is still 404 through `drops.get_public`, before any bids read).

## 2. Decisions (recommended answers, the owner's standing approval)
| # | Question | Answer |
|---|---|---|
| D1 | A REFUNDED registration (a drop cancelled after the caller's bids) | **A: `bids` is empty**, as every other field of `MyDropState` (`isRegistered: false`, zeros: B22b plan D4) and the spec's words ("empty without a registration"). Not B (receipts listed while `isRegistered` is false): `MyDropState` would then say "not registered, spent 0" next to three priced receipts, one answer contradicting itself (`len(bids) == bidsUsed` would no longer hold); `GET /drops/{id}/result`'s `mine` is where a cancelled drop shows its gross figures, beside `refundedSantim` (the ledger-money review's MINOR 2: that page already shows a cancelled drop's bids, so the receipts' absence on `/me` is a choice of consistency, not of money). Nothing is lost to support: the wallet history (B24, `GET /wallet/ledger`) keeps each bid's `BID_DEBIT` and its `DROP_CANCEL_REFUND`, each with the bid's quotable `reference` (`DRP-XXXXX-B04`), which names one bid of one user (`UNIQUE (drop_id, user_id, bid_number)`), so the PRD's "every bid has a receipt id the user can see in history and quote to support" holds after a cancel too (§4, conflict 1). B is a later patch if drop-frontend asks (additive: the list only grows). |
| D2 | `bids` in `MyDropState.required` | **Yes**: always sent (`[]` when there are none), so the frontend needs no "missing" case. A response field becoming guaranteed is a patch, not breaking (as B23c's `Claim.showDeliveryPhoto`, 0.13.30). Request 017 left `required` alone ("optional is fine too"). |
| D3 | Where the read lives | **`registrations/repo.py`** (`my_bids`), called from `registrations.service.my_drop`. Precedent: `support/repo.py` (`own_bids`), `public_log/repo.py` and `notifications/inbox_repo.py` read `bids` in their own repo (only `bids` writes it). Not `bids.interface` from `registrations.service`: `bids.interface` → `bids.you` → `registrations.interface` → a half-loaded `registrations.service`, a runtime import cycle. |
| D4 | Same snapshot as the rest of `MyDropState`? | **Yes**: `service.my_drop(conn, …)` reads the state and the receipts on the router's one `snapshot()` connection. A second transaction could show 3 used and 4 receipts. |
| D5 | The WS `you` / `member_state` | **Untouched.** The WS `you` has no `bids` (schema unchanged); `member_state` / `you_payload` run after a bid commits and in the gateway's snapshot (perf paths), so no query is added there. `MyState` stays as is; the receipts ride a new `MyDrop(state, bids)` that only `GET /drops/{id}/me` builds. |
| D6 | Order and cap | `ORDER BY seq` ("oldest first"; one user's `bid_number` rises with `seq`, so it is also bid 1 first). `LIMIT 10` (`core.fees.MAX_BIDS`) as a belt: at most 10 rows can exist. |
| D7 | `paidWith` | As stored: `BALANCE`, or `FREE_TOKEN` for a bid made before 0.13.2 (test data only; ADR-009, nothing grants or spends a token). `feeSantim` is the ladder fee as stored (`bids.fee_santim`, bigint → `int`, never float), also for an old token bid, as `BidAccepted.feeSantim` said. |

## 3. Contract (first): 0.13.31, patch, additive
- `MyDropState.bids`: marks off (`x-implemented: false`, `x-task: B23b`), into `required`; the description says
  "your own", oldest first by `seq`, `bidsUsed` items (one read), empty when not registered (a refunded
  registration too) and before your first bid, quote a `bidId` in `POST /support/cases` `bidIds`.
- `MyBidReceipt`: marks off; descriptions tie each value to `BidAccepted`'s.
- There is no B23b `x-pending` (grep: only those two marks).
- `info.version` 0.13.31; CHANGELOG 0.13.31: the frontend notes (sync; the marks table loses the two B23b marks;
  the `GET /drops/{id}/me` mock serves `bids`; F10d can prefill `bidIds`; a refunded registration's receipts stay
  in the wallet history's references), request 017 answered in full (with `endedAt`, 0.13.9).

## 4. Doc conflicts (listed, not resolved silently)
1. **PRD §6 "Receipts: every bid has a receipt id the user can see in history and quote to support"** and request
   017's goal ("report a problem … from the result screen") vs **B22b plan D4** (`GET /drops/{id}/me` answers as
   not registered for a refunded registration) and **the spec** ("empty without a registration"). With D1 = A a
   cancelled drop's `bidId`s are not on `/me`. Recommendation (taken, the standing approval): A, because the
   PRD's "history" is met by the wallet history's per-bid `reference` (B24), which a cancel keeps (the debit and
   its refund, each with the bid's reference). Not a conflict this task must settle further; B stays open as an
   additive patch if drop-frontend asks.
2. **TDD line 645** names the bid's 201 `{bidId, seq, receiptAt, deadline}`; the contract's `BidAccepted` and
   `MyBidReceipt` say `acceptedAt` / `deadlineAt`. An older section's wording (TDD v1.2 §0 and the contract win);
   the receipts follow the contract. Named only; predates B23b.

## 5. Acceptance criteria → tests
| # | Criterion | Test(s) |
|---|---|---|
| 1 | `bids` lists the caller's accepted bids, oldest first, with the six fields equal to each bid's `BidAccepted` | `tests/integration/test_b23b_bid_receipts.py::test_receipts_are_the_bids_201s_oldest_first` |
| 2 | Empty without a registration (a spectator, a stranger), before the first bid, and for a REFUNDED registration (D1) | `…::test_empty_without_a_registration_or_a_bid`, `…::test_a_refunded_registration_has_no_receipts` |
| 3 | Only the caller's own: another bidder's bids in the same drop and the caller's bids in another drop never show | `…::test_only_my_bids_in_this_drop` |
| 4 | One snapshot: `len(bids) == bidsUsed`, `spentSantim == entryPaidSantim + Σ BALANCE fees` (with an entry fee), also while bids land and after the drop ends (the winner's and a loser's) | `…::test_a_full_ladder_read_while_bidding_agrees_every_time` (every answer read while 20 bids land), `…::test_receipts_stay_after_the_drop_ends`; `_agrees` in every receipts test |
| 5 | At most 10, the 10th included (a full ladder) | `…::test_a_full_ladder_read_while_bidding_agrees_every_time` |
| 6 | An old `FREE_TOKEN` bid (test data) is served as stored | `…::test_an_old_token_bid_is_served_as_stored` |
| 7 | The bodies match the contract (implemented view; `bids` required, `MyBidReceipt` exact, ms UTC times) | `tests/contract/test_b23b_responses_match_contract.py::test_b23b_bodies_match_contract`; the existing `test_b05_responses_match_contract.py` (`bids: []`) |
| 8 | No B23b mark left; `MyDropState.bids` required; C30 rows `here` | `tests/contract/test_b17_v2_contract.py` (C30 → `_here`, `test_no_b23b_mark_left`) |
| 9 | The response model maps a `MyDrop` exactly (camelCase, `[]` default never omitted) | `tests/unit/test_b23b_receipts_out.py` |
| 10 | Drift: FastAPI's schema vs the contract | `make openapi`, `make check` (contract drift) |

## 6. Files
- `contracts/openapi.yaml`, `contracts/CHANGELOG.md` (0.13.31).
- `app/modules/registrations/repo.py` (`my_bids`), `service.py` (`BidReceipt`, `MyDrop`, `my_drop`),
  `schemas.py` (`MyBidReceiptOut`, `MyDropStateOut.bids`), `router.py` (calls `my_drop`), `interface.py`
  (nothing new: no other module needs it), `README.md` (the `/me` row).
- Tests: §5; `tests/contract/test_b17_v2_contract.py` C30 rows.
- `docs/tasks/B23b/plan.md`, `report.md`.

## 7. Gates and review panel (the lead's scope)
- **At the owner's word (30 Nov 2026):** `make check` and the new and changed test files
  (`-o faulthandler_timeout=600`, output to a file). **Owed (report §7, BACKLOG §3):** `make gate`, and
  `make perf AB=main` (`app/modules/registrations` is a perf path; no perf, load or chaos test calls
  `GET /drops/{id}/me`, and `member_state` / `lock_for_bid` / `record_bid` are untouched: expected neutral).
- No new clock read or deadline in tests (order by `seq`, no time bounds): no `perf` mark, no `timed_in_verify`
  entry.
- **Reviewers:** ledger-money (`feeSantim`, `paidWith`, Σ BALANCE fees = `spentSantim − entryPaidSantim`),
  security-privacy (the caller's own only, the path's drop, no handle/hash/ledger ids), contract-keeper (marks,
  `required`, descriptions, CHANGELOG, request 017). concurrency-clock: the read sits in `GET /me`'s own
  read-only snapshot, not in or near the bid transaction, and `member_state` / `you_payload` / `bids/service.py`
  are untouched (B22d's panel left it off on the same grounds): **not run**, unless a reviewer finds otherwise.

## 8. Backlog rows taken
- §4 "### B23b": "017, part: bid receipts (`MyDropState.bids`) — plan Appendix B — after B26a's gates": the task
  itself. After the merge request 017 is answered in full (`endedAt` 0.13.9, B19b; receipts 0.13.31): its status
  goes `accepted` → `in-contract`, then `synced` after drop-frontend's 0.13.31 sync (drop-frontend's file).

## 9. Risks
- Consistency: a receipts read outside `GET /me`'s snapshot would break `len == bidsUsed` (D4; criterion 4).
- Timing: a read added to `member_state` would put a query on the `you` and gateway paths (D5: not done).
- Import cycle if `registrations.service` imported `bids.interface` (D3: not done).
- Money, clock and lock risks: none (read only, no lock, no clock read).
