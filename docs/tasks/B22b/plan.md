# B22b plan — part 1: `GET /me/drops` (My drops) with request 021

**auto-approved** (`/task B22b auto`, chain mode from /pm). The split and the D-answers below are the recommended
ones (the project-lead's scope brief), taken under **the owner's standing approval (27 Nov 2026)** ("Yeah lets
accept there recommendations"); none is a money rule, a golden file, a breaking contract change, a removed
protection or a long run.

Branch `task/B22b` from main `733b070` (contract 0.13.23, migration head 0020). No peer task runs.

## 1. What it builds
My drops from the server (joint plan A8; drop-frontend's F26a "Your drops" strip and F30 My drops):
`GET /me/drops?tab=active|finished&cursor` returns the caller's registrations as `MyDropRow`s, in pages of 20.
Request 021 (option (a), accepted 28 Nov 2026, BACKLOG §4 "### B22b" row 1): `MyDropRow.product` gains `image`, the
main photo, so a row whose `imageSmall` is null falls back to it. Contract **0.13.24**. No migration, no golden
file, no perf path.

## 2. The split (/pm's brief, standing approval)
B22b as written is L. **Part 1** (this task): the route above and request 021. **B22d** (spec written here,
`docs/tasks/B22d/spec.md`): Me's other fields (`phoneMaskedOwn`, `verification`, `stats`, `onboarding`,
`pendingClaim`, `handleChangeableAt`), `homeChecklistHidden`, `smsReminders`' default (O14), the preferences patch
that works without consent, the inbox's CLAIM_UPDATE and DEMO_CREDIT rows, and BACKLOG §4 "### B22b" row 2
(`AckTrue` → `app/shared/schemas.py`, a perf task). Every remaining `x-task: B22b` mark and B22b `x-pending` in the
contract is retagged B22d in this task's patch.

## 3. Decisions (recommended, standing approval)
- **D1 — where the code lives.** A read-only module file `app/modules/users/my_drops.py` (the SQL, the cursor,
  the rows), the route in `app/modules/users/router.py` with the other `/me/*` reads (no new router: `api.py` is
  the HTTP stack, a perf path). It reads `registrations`, `drops` and `products` directly, read-only, as
  `public_log/repo.py` and B22a's `inbox_repo.py` do. The claim status comes from a new
  `claims.interface.claim_statuses(conn, winner, drop_ids)` (claims' own rule, `_Locked.status`, shared, so the
  rule is written once; B22d's `pendingClaim` reuses it), which reads `awards` and `prize_claims.status` only,
  never a personal column. Not in `app/modules/registrations` (a perf path).
- **D2 — "live first":** LIVE and PAUSED rank first (both started), then SCHEDULED; within a rank the soonest
  `startAt`, then the drop id. A LIVE drop past its deadline stays active ("result coming") until the engine
  closes it: the tab is the drop's stored status, no clock read.
- **D3 — "newest end first":** the reports rule (`app/modules/reports/repo.py` `_ENDED`): `closed_at` for a drop
  the clock ended (AWARDED, NO_WINNER, FULFILLED, FORFEITED; CLOSED is reserved), the first `drop.cancelled`
  audit `at` for CANCELLED (`audit_log_entity_idx`), `funding_checked_at` for the old final POSTPONED; then the
  drop id, both descending. If a row has no such time (test data only: a cancel always writes its audit row), its
  `start_at` stands in, so the key is never null. All of them are millisecond-aligned (0001, 0003, 0005 CHECKs),
  so a cursor's ms is exact. The B21f `cancelledAt` question (BACKLOG §4, the public root-hashed rule) stays the
  owner's: My drops' order is not hashed, and switching it later is a one-line change.
- **D4 — a refunded row** (a cancel or the old postpone) keeps its stored figures: `mine.bidsUsed` and
  `mine.spentSantim` (entry + bid fees, gross: `spent_santim` never goes down) as they were, and
  `outcome.refundedSantim` = the registration's `entry_fee_santim + spent_santim` when it is REFUNDED, else 0
  (the projection: the cancel refunds the entry and every balance bid fee, which is exactly what `spent_santim`
  counts; FREE_TOKEN bids before B18a are in neither; the nightly invariants hold the projection to the ledger).
  `GET /drops/{id}/me` shows zeros for such a registration ("not registered"); the row's description says why the
  two differ. Ledger-money reviews it.
- **D5 — `mine.nextFeeSantim`:** `core.fees.next_fee(bidsUsed, ladder)` while the drop is in the active tab and
  the registration is ACTIVE; null with no bids left, on a finished drop, and for a refunded registration.
  `mine.isLeader` as `MyDropState.isLeader` (`registrations.service.my_state`): the drop's `leader_user_id` is
  the caller, never on CANCELLED. `mine.maxBids` = the ladder's length; `mine.maxSpendSantim` =
  `core.fees.max_spend(drop entry fee, ladder)`, as DropDetail's.
- **D6 — `postponedFromStartAt`** is required and always null until B25 (no column yet): an `x-pending` B25 mark
  ("set for a drop an admin postponed"), not `x-implemented: false` (that would take it out of `required`).
- **D7 — `leaderHandle`:** the current handle (`users.interface.handles_of`, as `DropSummary.winnerHandle`) of the
  drop's `leader_user_id`: the last bidder while LIVE or PAUSED, the winner on AWARDED, FULFILLED and FORFEITED;
  null before the first bid, on NO_WINNER, CANCELLED and POSTPONED (nobody wins those). A public handle only.
- **D8 — no index in part 1.** `registrations` has only its `(drop_id, user_id)` key, so `WHERE user_id = :u` is
  a sequential scan: fine at demo and pilot size (assumed, not measured). A `registrations (user_id)` index is a
  migration on a bid-transaction table (B13d: every perf test, `make perf AB=main`), so it goes to a BACKLOG §4 row
  under "### B22d" (its `stats` and `onboarding.dropJoined` read `registrations` by user too, and it runs perf
  anyway), before launch at the latest.
- **D9 — the image:** `product.image` = `products.images[1]` (the main photo), required, as `DropSummary.product`'s.
  Rows whose product has no image are hidden, as every public read hides them (`drops/repo.py` `_PUBLIC`: create
  and publish refuse such a product, only a pre-0003 dev row could), so `image` is never empty. `imageSmall` is
  null when the admin gave none (`imageSmall`'s description: "use `image`").
- **D10 — the tabs' statuses and the cursor.** Active: SCHEDULED, LIVE, PAUSED. Finished: POSTPONED, CLOSED,
  AWARDED, NO_WINNER, FULFILLED, FORFEITED, CANCELLED. DRAFT never (no registration can exist on one). Every
  registration of the caller is listed, ACTIVE or REFUNDED; a left one is deleted, so never listed. The cursor is
  opaque base64url JSON tied to its tab (`{t, m, i, r}` active: the tab's letter, start ms, id, rank; `{t, m, i}`
  finished: end ms, id; as built, security NIT-2), at most 200 characters; malformed, from the other tab, or out of range → 422 `VALIDATION` (as the inbox's
  and drops' cursors). A drop that changes tab or rank between two pages may be missed or shown twice: the
  description says so (as `/me/notifications`'s).
- **D11 — the read:** a session, no consent (a read, as `/me` and `/me/notifications`); one REPEATABLE READ
  snapshot (`snapshot`), so the rows, handles and claim statuses agree. No lock, no write, no clock read, no rate
  limit (as the other `/me` reads).

## 4. Doc conflicts (listed, not resolved silently; each has a recommended answer above)
1. Joint plan A8 gives `mine` without `maxBids` / `maxSpendSantim` and `product` without `image`; contract 0.13.23
   has the first two and request 021 adds the third. **The contract wins** (it is later and the source of truth for
   shapes).
2. "Newest end first" is undefined for CANCELLED and POSTPONED in `/me/drops`'s description; `DropAdmin.endedAt`'s
   words, `reports/repo.py` `_ENDED` and BACKLOG §4's `cancelledAt` row say three things. **D3** (the reports rule).
3. "Live first" leaves PAUSED open. **D2.**
4. A REFUNDED registration: `GET /drops/{id}/me` answers zeros, the stored row keeps `bids_used` / `spent_santim`.
   **D4** (My drops keeps the figures and says so).
5. `postponedFromStartAt` is marked B25 on `DropSummary` and unmarked on `MyDropRow`. **D6.**
6. B22b's spec Gates (`make gate` + `make perf AB=main`, for `AckTrue`) vs. the owner's 27 Nov testing word: after
   the split part 1 has no perf path; `make gate` is owed (§7 of the report).

## 5. Acceptance criteria → tests
New: `tests/integration/test_my_drops_api.py` (slow), `tests/unit/test_my_drops.py`.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | `tab=active`: the caller's SCHEDULED, LIVE and PAUSED drops, LIVE/PAUSED first, then soonest start, then id; a LIVE drop past its deadline stays | `test_active_lists_running_first_then_soonest_start`, `test_a_live_drop_past_its_deadline_stays_active` |
| 2 | `tab=finished`: the rest, newest end first (D3), then id | `test_finished_lists_newest_end_first` |
| 3 | Pages of 20; `nextCursor` null on the last page; each tab's cursor walks its own list | `test_pages_of_20_in_both_tabs` |
| 4 | Cursor opaque, tied to its tab, ≤ 200 chars; malformed / other tab / out of range / missing or unknown `tab` → 422 `VALIDATION` | unit `test_cursor_round_trips`, `test_a_bad_cursor_is_refused` (parametrized); `test_bad_tab_and_cursor_are_422` |
| 5 | A row as `MyDropRow` (the contract's validator) for each status; `product.image` = the main photo, `imageSmall` null when none (021) | `test_rows_match_the_contract`, `test_the_image_and_its_small_size` |
| 6 | `mine`: bidsUsed, maxBids, spentSantim (entry + bid fees), maxSpendSantim, isLeader (never on CANCELLED), nextFeeSantim (D5) | `test_mine_while_running`, `test_mine_on_finished_drops` |
| 7 | `leaderHandle` (D7) | `test_leader_handle_by_status` |
| 8 | `outcome`: null while active; `won`, `refundedSantim` (D4), `claimStatus` (UNCLAIMED, a claim's status, FORFEITED; null for a loser) | `test_outcome_of_a_won_drop_follows_the_claim`, `test_a_cancelled_drop_shows_its_refund`, unit `test_claim_status_rule` |
| 9 | Privacy: only the caller's rows; no phone, mask, name or claim contact in the body; another player shown by handle only | `test_only_the_callers_rows`, `test_no_personal_fields_in_rows` |
| 10 | A left registration is never listed | `test_a_left_drop_is_not_listed` |
| 11 | 401 without a session; a session without the current consent may read | `test_needs_a_session_not_consent` |
| 12 | Contract 0.13.24: the marks removed and retagged; C38 built; routes served | `tests/contract/test_b17_v2_contract.py` (C37, C38, C39, C41 rows), `tests/contract/test_routes_match_contract.py`, `tests/unit/test_contract_marks.py` (in `make check`) |
| 13 | B22d's spec exists before the retag | `docs/tasks/B22d/spec.md` (this commit) |
| 14 | No migration, no golden change, no perf path | `make gate DRY=1` (prints only) shows no perf path; `git diff --stat main` |

## 6. Files
- `contracts/openapi.yaml`, `contracts/CHANGELOG.md` (0.13.24, first).
- `app/modules/users/my_drops.py` (new), `app/modules/users/router.py`, `app/modules/users/schemas.py` (the bodies),
  `app/modules/users/README.md`.
- `app/modules/claims/service.py` (`claim_statuses`, the shared status rule), `claims/repo.py`, `claims/interface.py`,
  `claims/README.md`.
- `tests/contract/test_b17_v2_contract.py`, `tests/integration/test_my_drops_api.py`, `tests/unit/test_my_drops.py`.
- `docs/tasks/B22d/spec.md`; `docs/tdd.md` if it lists `/me/drops` as not built.

## 7. Backlog rows, gates, panel
- **Taken:** BACKLOG §4 "### B22b" row 1 (request 021). **Left:** row 2 (`AckTrue`), re-filed under "### B22d" at
  the close; the `cancelledAt` row (the owner's).
- **New at the close:** the `registrations (user_id)` index row (D8) under "### B22d".
- **Gates, at the owner's word (27 Nov):** `make check`, and the new and changed test files
  (`-o faulthandler_timeout=600`, output to a file). `make gate` is owed (§3 row at the close); no `make perf` (no
  perf path, D1; checked by `make gate DRY=1`).
- **Review panel:** contract-keeper (0.13.24, the marks, request 021, the B17 test rows, the B25 mark),
  security-privacy (a `/me` read next to `prize_claims`; whose data a row shows: only the caller's, others by handle),
  ledger-money (`spentSantim`, `maxSpendSantim`, `refundedSantim` from projections, integer santim).
  concurrency-clock not needed (no lock, no deadline, no clock).

## 8. Risks
- **Privacy:** `prize_claims` holds the recipient's name and phone: `claim_statuses` selects `status` only, for
  awards whose winner is the caller.
- **Money:** `refundedSantim` from the projection must match the ledger's refunds (D4; the invariants hold it
  nightly). Integer santim throughout.
- **Paging:** a keyset on computed keys; status changes between pages shift rows (said in the description).
- **Scale:** the sequential scan on `registrations` by user (D8), before launch.
- **Layering:** `users.my_drops` → `claims.interface` → `claims.service` → `users.interface`: import-linter's
  interface rule allows it; no import cycle at load (`users.service` imports nothing of claims).
