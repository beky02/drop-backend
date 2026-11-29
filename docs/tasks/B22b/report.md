# B22b report — part 1: `GET /me/drops` (My drops) with request 021

Chain mode (/pm), auto-approved under **the owner's standing approval (27 Nov 2026)**: the split and every plan
answer are the recommended ones (plan §2, §3 D1–D11). Spec: `docs/tasks/B22b/spec.md`; plan:
`docs/tasks/B22b/plan.md`. The rest of B22b is **B22d** (`docs/tasks/B22d/spec.md`, written here). Contract
**0.13.24**; no migration (head stays 0020), no golden change, no new `ErrorCode`, no WS change, no perf path.

## 1. What changed

- **Contract 0.13.24** (`contracts/openapi.yaml`, `CHANGELOG.md`): `GET /me/drops` and `MyDropRow` lose their
  `x-implemented: false` / `x-task: B22b` marks; request 021's `MyDropRow.product.image` (required URI, the main
  photo, as `DropSummary.product.image`); the route's description states both orders (LIVE and PAUSED first, the
  end times), what a row is (refunded ones included, a left one not), the paging caveat and the gate (a session, not
  consent); `MyDropRow`'s fields gain descriptions (`spentSantim` gross, `nextFeeSantim` null when finished,
  `isLeader`, `leaderHandle` by status, `refundedSantim`, `claimStatus`); `postponedFromStartAt` stays required and
  null with an `x-pending` B25. Every other B22b mark (10 field and value marks, 3 pendings) and the three
  descriptions that named B22b now read B22d.
- **`app/modules/users/my_drops.py`** (new): the read. Four fixed statements (two tabs × first page / after a
  cursor) over `registrations` ⋈ `drops` ⋈ `products` for the caller, keyset on (rank, start, id) for Active and
  (end, id) descending for Finished, the end by the reports rule (`closed_at`; a cancel's first `drop.cancelled`
  audit time; `funding_checked_at`). The cursor (base64url JSON, the tab's letter, ≤ 200 characters, strict
  decode → 422). Rows built from the registration as stored; `handles_of` for `leaderHandle`;
  `claims.interface.claim_statuses` for `won` / `claimStatus`.
- **`app/modules/users/router.py`**: `GET /me/drops` (session, `snapshot`), with the other `/me/*` reads, so
  `api.py` (the HTTP stack) doesn't change. **`users/schemas.py`**: the five bodies.
- **`app/modules/claims`**: `claim_status(stored, fulfilment_status)`, `Claim.status`'s one rule, now used by the
  claim's own view and lock (`_Locked.status`, `_view`: same behaviour) and by My drops; `claim_statuses(conn,
  winner, drop_ids)` with `repo._WON_STATUSES` (the award's winner and the claim's `status` only).
- **Docs**: TDD §7.1's v1.1 table, the users and claims READMEs, `docs/tasks/B22d/spec.md`.
- **Review fixes** (`92277f5`, §4): `core.fees.gross_spend` (moved from `public_log`, now shared with My drops),
  `drops.interface.WINNER_STATUSES` (one winner rule), the refund only on CANCELLED/POSTPONED, the cursor decoded
  in the router before the snapshot; the contract tightened while unserved (§4); B22d's spec takes the index.
- **Tests**: `tests/integration/test_my_drops_api.py` (new, 20), `tests/unit/test_my_drops.py` (new, 27),
  `tests/unit/core/test_fees.py` (`test_gross_spend`),
  `tests/contract/test_b17_v2_contract.py` (C37–C41, `test_no_b22b_mark_left`), `tests/unit/test_contract_drift_cli.py`
  (its "declared, not served, not marked" example is now B23c's photo consent).

## 2. Criteria ↔ evidence (plan §5)

| # | Criterion | Evidence |
|---|---|---|
| 1 | Active: SCHEDULED, LIVE, PAUSED; running first, then soonest start; a LIVE drop past its deadline stays | `test_active_lists_running_first_then_soonest_start`, `test_a_live_drop_past_its_deadline_stays_active`: passed (a real pause, an engine close, another user's drop) |
| 2 | Finished: newest end first | `test_finished_lists_newest_end_first`: passed (two engine closes, the funding gate's POSTPONED, an admin cancel with its audit row) |
| 3 | Pages of 20, `nextCursor` | `test_pages_of_20_in_both_tabs` (25 active, 21 finished; each tab's cursor refused by the other), `test_ties_page_by_drop_id` (25 at one start after a LIVE drop, 25 at one end: the id breaks ties across the page boundary, and page 2 starts at rank 1): passed |
| 4 | The cursor and `tab` → 422 `VALIDATION` | unit `test_cursor_round_trips` (3), `test_a_bad_cursor_is_refused` (19); `test_bad_tab_and_cursor_are_422` (6): passed |
| 5 | A row as `MyDropRow`; 021's `image` | every response in the integration file validated by `test_b05…::check` against the implemented contract; `test_the_image_and_its_small_size`: passed |
| 6 | `mine` | `test_mine_while_running`, `test_a_cancelled_drop_shows_its_refund`, `test_mine_on_a_drop_nobody_won`: passed (bids through the API, entry fee 10 ETB) |
| 7 | `leaderHandle` | the same three and `test_outcome_of_a_won_drop_follows_the_claim`: passed |
| 8 | `outcome` | `test_outcome_of_a_won_drop_follows_the_claim` (UNCLAIMED → DETAILS_CONFIRMED by a real claim; FORFEITED by the 14-day job; the loser null), `test_a_cancelled_drop_shows_its_refund` (per user and drop, paid and free entries, a cancel with bids and the funding gate: equal to the ledger's refund rows and to `GET /drops/{id}/result`'s `refundedSantim`), unit `test_claim_status_rule` (5): passed |
| 9 | Privacy | `test_only_the_callers_rows`, `test_no_personal_fields_in_rows` (both opted in to the mask: no digits, mask, `+251` or name in the body), and the claim's own number and typed name never in the winner's or the loser's page (`test_outcome_of_a_won_drop_follows_the_claim`): passed |
| 10 | A left registration | `test_a_left_drop_is_not_listed` (the leave route): passed |
| 11 | Session, not consent | `test_needs_a_session_not_consent` (401 without; an outdated consent still reads): passed |
| 12 | Contract 0.13.24 | `test_b17_v2_contract.py`, `test_routes_match_contract.py`, `test_contract_marks.py`, `test_contract_drift_cli.py` in `make check`: passed; `python -m tools.contract_marks` exit 0 |
| 13 | B22d's spec before the retag | `b47cc70` (the plan commit), before the contract's `8163708` |
| 14 | No migration, golden or perf path | `make gate DRY=1`: "perf: no perf path changed"; `git diff --stat main` names no migration or `contracts/golden/` file |

## 3. Runs (at the owner's word, 27 Nov 2026: no `make gate`, `make perf` or `make verify`)

All with `-o faulthandler_timeout=600`, output to a file; no other pytest running when each slow run started; the
Mac on battery.
- **`make check`**: on `03f39ff`'s tree ruff, ruff format, mypy (strict, changed files), import-linter (6 contracts
  kept), **4,040 passed**, 1 skipped, 2 xfailed (83 s; the xfails are the two routes still marked, B23c and B25).
  **After the review fixes (`92277f5`'s tree): 4,041 passed**, 1 skipped, 2 xfailed (79 s).
- **New slow file** `tests/integration/test_my_drops_api.py`: **19 passed** (26 s) on `03f39ff`; again with
  `tests/meta/test_b13_gate.py` (B13a's list of timed tests against `timing_scan`): **78 passed** (19 + 59). After
  the fixes, with the result and winner suites `gross_spend` now serves (`test_b19b_results_api.py`,
  `test_b23a_winners_api.py`, `test_public_log_api.py`, `test_result_api.py`): **99 passed** (20 + 79; 2 min 42 s).
- **The claims suites** (the shared status rule touches the claim's view and lock): `test_claims_api.py`,
  `test_admin_claims_api.py`, `test_b23d_claim_name.py`, `test_claim_jobs.py`: **118 passed** (5 min 49 s, on
  `03f39ff`; the fixes don't touch claims).
- **The other `/me` suites** (the users router changed): `test_users.py`, `test_preferences_api.py`,
  `test_inbox_api.py`, `test_handle_rename_api.py`: **79 passed** (44 s, on `03f39ff`).
- `bandit -c pyproject.toml` on `users`, `claims`, `public_log` and `core/fees.py`: no issue (the SQL keywords stay
  in plain constants, as `drops/repo.py`).
- **`python -m tools.timing_scan`**: no entry for the new tests (no new clock read or deadline; the awards come from
  the listed `tests/_claims.py::awarded_drop`).
- **`make gate DRY=1`** (prints only), on `92277f5`'s tree: 27 changed paths; slow tests **140 of 170 files, 2,235
  of 2,743 tests** (most rigs call `/v1/me` through `tests._api.ApiRig`, so `users/router.py` reaches them);
  **perf: no perf path changed** (the two README notes in `lifecycle/` and `registrations/` are not code).
- No timing judged anywhere (B13).

## 4. Reviews

On `03f39ff`; panel as the plan (§7): contract-keeper, security-privacy, ledger-money. concurrency-clock not on it
(no lock, no deadline, no clock read, no write). **No BLOCKER or MAJOR from any.** Fixed in `92277f5`; no reviewer
re-read the fixes.

| Reviewer | B / M / m / n | Fixed | Left |
|---|---|---|---|
| contract-keeper | 0 / 0 / 4 / 9 | MINOR 1 (CHANGELOG: mocks need `image`, Retires reworded), 2 (`claimStatus` takes `Claim.status`'s enum, while unserved), 3 (ties and the rank boundary across pages: `test_ties_page_by_drop_id`), 4 (`nextFeeSantim` past the deadline: "result coming", not "bid back"); NITs 1 (the 422 cases), 2 (order directions), 3 (deploy order), 4 (021 → in-contract), 5 (`leaderHandle` before the first bid), 6 (`code` and `imageSmall` patterns), 7 (the plan's cursor fields), 8 (notifications' comment → B22d), 9 (the drift-CLI test picks the first marked operation) | MINOR 2's optional Python `Literal` for `claim_status` (the contract's enum is checked by every response test; the value comes from `prize_claims`' CHECK) |
| security-privacy | 0 / 0 / 2 / 5 | MINOR-1 (the index in B22d's scope and criteria, with an `EXPLAIN (ANALYZE, BUFFERS)` plan and an in-flight cap if it slips; the §4 row is a launch blocker, §7), MINOR-2 (the claim's own number and typed name absent from both players' pages); NITs 1 (the cursor decoded before the snapshot), 2 (plan text), 3 (the enum, with contract MINOR 2), 4 (`WINNER_STATUSES` from `drops.interface`), 5 (ties) | its note that the consent-free opt-out stays B22d's (scope 4 there) |
| ledger-money | 0 / 0 / 3 / 6 | MINOR 1 (per user and drop, paid and free entries, against the ledger and `DropResult.refundedSantim`), 2 (`refundedSantim`'s words, the same figure as `DropResult`'s and the notice's), 3 (the dependency written next to the refund path: the lifecycle and registrations READMEs and B12c's batched-cancel scope); NITs 1 (`spentSantim` as `DropResult.mine`'s), 2 (the postpone in the row's description), 3 (`_santim` names; `drop_entry_fee_santim`), 4 (`gross_spend` in `app/core/fees.py`, shared by `public_log` and My drops), 5 (the refund only on CANCELLED/POSTPONED), 6 (`MyDropRow.mine.maxSpendSantim` minimum 1) | MINOR 3 as READMEs, not the docstring and SQL comment it named (`lifecycle/service.py`, `registrations/repo.py` are perf paths: a comment there would make perf owed); NIT 4's two inline copies in `registrations/service.py` `my_state` / `member_state` (perf path: §4 B22d row, §7); NIT 6's `DropDetail.maxSpendSantim` (a served shape; no row) |

The ledger review found that the projection equals the ledger on every write path today (the only path to REFUNDED
is all or nothing, in one transaction; the 0003 guard pins the entry fee; FREE_TOKEN bids are in neither figure) and
did not require reading the ledger; it noted, pre-existing and out of scope, that a dispute refund of a debit would
make a later cancel fail on `UNIQUE (reverses_entry_id)` (now in B12c's spec beside the batched cancel).

## 5. Gates not run, owed

- **`make gate`** (the owner's word, 27 Nov 2026): 140 of 170 slow files. `make gate DIFF=<merge>^1..<merge>`.
- **No `make perf`**: no perf path (`make gate DRY=1`).
- `make verify`: at the owner's word, as always.

## 6. Deviations and follow-ups

- **No deviation from the plan** in the code; the review fixes add `core.fees.gross_spend` and export
  `drops.interface.WINNER_STATUSES` (§1). The plan's file list named `docs/tdd.md` (one row added).
- **Follow-ups** (in §7's board changes): the `registrations (user_id, drop_id)` index (plan D8, security MINOR-1:
  before B22d's Me stats ship, before launch) and `my_state`'s two inline gross formulas, both under "### B22d"
  (perf); BACKLOG §4 "### B22b" row 2 (`AckTrue`) moves to "### B22d". The project-lead proposes splitting B22d at
  its scope (B22d: the read fields and the consent-free patch; B22e: the `users` migration, the index, `AckTrue`;
  B22f: the two inbox types).
- **Left as is:** `GET /drops/{id}/me` still answers zeros for a refunded registration (plan D4; the contract's
  `MyDropRow` description says why the two differ).
- **Hand-over** for B22d / B25 / drop-frontend: `side-session-notes/…/B22b-handover.md`.

## 7. Board changes for the merge (the project-lead's close, as text: /pm applies them)

From `project-lead` mode `close B22b` (read-only, 29 Nov 2026), with the review results filled in. `<merge>` is the
merge commit. `make board` (with `DROP_FRONTEND_DIR=/Users/bereketchane/Downloads/drop-frontend`): B22b finished,
B22d waits for B22b only (ready at the merge, worked out from git); request 021 shows `accepted` until drop-frontend
sets `in-contract` (`tools/board.py` reads their front matter).

**Merge message:**
`Merge task/B22b: part 1, GET /me/drops (My drops: the active and finished tabs, LIVE and PAUSED first then the soonest start, newest end first, pages of 20 on a cursor tied to its tab; MyDropRow from the stored registration, refunded rows kept with refundedSantim, leaderHandle by handle, claimStatus by claims' shared status rule), request 021 (MyDropRow.product.image); contract 0.13.24 (every other B22b mark retagged B22d; postponedFromStartAt x-pending B25), no migration (head 0020), no golden, no perf path; review fixes (core.fees.gross_spend shared with public_log); B22d's spec (the rest, with the registrations index) (make gate owed at the owner's word)`

**BACKLOG.md**
- **§1, a new B22b row** (after the B20d row):
  ```
  - [ ] **B22b** — reviews on `03f39ff`: contract-keeper 0 BLOCKER, 0 MAJOR, 4 MINOR, 9 NIT; security-privacy 0, 0,
    2, 5; ledger-money 0, 0, 3, 6; concurrency-clock not on the panel (plan §7: no lock, no deadline, no clock read,
    no write; one REPEATABLE READ snapshot).
    - **Fix:** `92277f5`: contract MINOR 1–4, NITs 1–9; security MINOR-1 (the index into B22d's scope, a launch
      blocker, §4 B22d), MINOR-2, NITs 1–5; ledger MINOR 1–3, NITs 1–6 (NIT 4 and NIT 6 in part). No reviewer
      re-read the fixes.
    - **Runs:** see B22b's report §3 (`make check` 4,040 passed on `03f39ff`, 4,041 on `92277f5`, 1 skipped, 2
      xfailed; `test_my_drops_api.py` 19 then 20 passed, with the result and winner suites 99 on `92277f5`; the claims
      suites 118 and the other `/me` suites 79 on `03f39ff`; `tests/meta/test_b13_gate.py` 59; `timing_scan`: no new
      clock read). No timing judged.
    - Merged `<merge>`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open.
    - **Left:** ledger MINOR 3 written in the lifecycle and registrations READMEs and B12c's spec, not in
      `lifecycle/service.py` / `registrations/repo.py` (perf paths); ledger NIT 4's two inline gross formulas in
      `registrations/service.py` (§4 B22d); ledger NIT 6's `DropDetail.maxSpendSantim` minimum (a served shape, no
      row); contract MINOR 2's optional Python `Literal` (no row); security's note that the consent-free opt-out stays
      B22d scope 4 (no row); plan D4, `GET /drops/{dropId}/me` answering zeros for a refunded registration
      (intended: `MyDropRow`'s description says why the two differ), no row
  ```
- **§1, drift (the B20b row, line 157):** "`isAdult`'s `Literal[True]` (pre-existing, §4 B22b)" → "`isAdult`'s
  `Literal[True]` (pre-existing, §4 B22d)".
- **§2, a new row after the 0.13.23 row (line 491):**
  ```
  - [ ] drop-frontend syncs contract 0.13.24 (B22b part 1, merged `<merge>`, after B20c's 0.13.23; B20d changed no
    contract). Additive: no field or `ErrorCode` goes, no WS or golden change. **Mini-app:** `GET /me/drops?tab=active|finished&cursor`
    is served: pages of 20, `nextCursor` back as `cursor` with the same `tab` (another tab's cursor, a malformed one,
    one over 200 characters, or a missing or unknown `tab` is 422 `VALIDATION`); a session, not the current consent.
    Every drop joined and not left, refunded ones included. Active: SCHEDULED, LIVE, PAUSED, LIVE and PAUSED first,
    then the soonest `startAt`, then `dropId`; a LIVE drop past its `deadlineAt` stays until its result ("result
    coming", no "bid back": its `nextFeeSantim` is still set). Finished: the rest, newest end first, `dropId`
    descending. A drop that starts or ends between two pages may be missed or shown twice: reload from the first page
    on focus. Request 021: `MyDropRow.product.image` (required, the main photo): show `imageSmall` when not null, else
    `image`. A cancelled row keeps `mine.spentSantim` (entry + bid fees, gross, as `DropResult.mine.spentSantim`) and
    shows `outcome.refundedSantim` (the same figure as `DropResult.refundedSantim` and the DROP_CANCELLED notice's
    `amountSantim`), where `GET /drops/{dropId}/me` answers as not registered; `mine.nextFeeSantim` null when
    finished; `mine.isLeader` never on CANCELLED; `leaderHandle` the last bidder, then the winner (null before the
    first bid, on NO_WINNER, CANCELLED, POSTPONED); `outcome` null while Active, `outcome.claimStatus` your claim's
    `Claim.status` (its enum, or null). `postponedFromStartAt` always null until B25. **Mocks:** the route and
    `MyDropRow` with `image` (required, `additionalProperties: false`: a mock row without it fails their type check
    and F30b's ajv check); drop any rows put together from other routes. Marks table: the B22b rows for
    `GET /me/drops` and `MyDropRow` go; every other B22b row now reads B22d; one B25 pending row comes
    (`MyDropRow.postponedFromStartAt`). Admin: none. Request 021 is in the contract (0.13.24): their front matter moves
    `accepted` → `in-contract`, then `synced`. Deploy: the API alone, no migration; a 0.13.23 API answers 404 on the
    route, so the synced mini-app ships with the API or after it. Told by /pm, ⟨date told⟩ — B22b report §1,
    CHANGELOG 0.13.24 — before F26a's "Your drops" strip or F30 My drops uses the server (assumed)
  ```
- **§2, optional drift (the 0.13.19 row, line 437):** "Request 021 stays `accepted` (B22b)." → "Request 021 stays
  `accepted` (B22b; answered in 0.13.24)."
- **§3, a new row after the B20d owed-run row:**
  ```
  - [ ] **B22b** (merged `<merge>`): `make gate` owed at the owner's word (27 Nov 2026).
    - **Selection:** `make gate DRY=1` on `92277f5`'s tree (27 changed paths): 140 of 170 slow files, 2,235 of 2,743
      slow tests. Wide because most rigs call `/v1/me` through `tests._api.ApiRig`, so `app/modules/users/router.py`
      reaches them (and `public_log`'s `gross_spend` moved to `app/core/fees.py`). "perf: no perf path changed"; no
      migration.
    - **Gate command:** `make gate DIFF=<merge>^1..<merge>`, or the combined `make gate DIFF=c6e974d..<merge>` (which
      also covers the rows from B21d's to B20d's).
    - **No perf row:** no perf path (the route sits in the users router; `api.py`, `app/modules/registrations` and
      `app/modules/lifecycle` code are unchanged, only two READMEs there). The read scans `registrations` by user
      without a lock (plan D8; the index is §4 B22d). That this is harmless beside a running drop is reasoned, not
      measured.
    - **Ran instead:** see B22b's §1 row.
    - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B22b report §3, §5 — before the
      demo (assumed, as B22a's)
  ```
- **§4: remove** `### B22b` and both its rows (lines 949–962): row 1 (request 021) is done here; row 2 moves to
  `### B22d`.
- **§4: add** `### B22d` in the same place (after `### B21h`):
  ```
  ### B22d

  - [ ] **A launch blocker:** a `registrations (user_id, drop_id)` index. `GET /me/drops`
    (`app/modules/users/my_drops.py`) reads the caller's registrations by `user_id`, and `registrations` has only its
    `(drop_id, user_id)` key (Postgres 16: no skip scan), so every page is a sequential scan whose Finished cost grows
    with all history (fine at demo and pilot size: assumed, not measured). B22d's `stats` and `onboarding.dropJoined`
    would put the same lookup on `GET /me`, on every app open. A migration on a table the bid transaction uses (B13d:
    every perf test, `make perf AB=main`); the plan says how it is built on a live table (a plain `CREATE INDEX` holds
    off joins while it runs; `CONCURRENTLY` needs its own autocommit block) and shows `EXPLAIN (ANALYZE, BUFFERS)` of
    both tabs and the stats read, before and after, on a launch-size table; if it slips past launch, an in-flight cap
    on the route as `public_log_in_flight` — B22b plan D8, security-privacy MINOR-1, report §4 — B22d (scope 6),
    before B22d's Me stats ship and before launch at the latest
  - [ ] `registrations/service.py` `my_state` and `member_state` still write the gross formula inline
    (`entry + spent_santim`); use `core.fees.gross_spend` (B22b moved it there from `public_log`; My drops and
    `DropResult` use it) — B22b ledger-money NIT 4 (in part), report §4 — B22d (it changes `app/modules/registrations`
    for `AckTrue`, a perf task anyway)
  - [ ] `POST /me/consent`'s and `POST /auth/signup`'s `isAdult` are `Literal[True]` (`app/modules/users/schemas.py`,
    `app/modules/auth/schemas.py:69`), which takes `1` and `1.0` (they equal True in Python) where the contract says a
    wrong JSON type is 422. Move B20b's `AckTrue` (`app/modules/registrations/schemas.py:23`: a `StrictBool` that must
    be true, schema `const: true`) to `app/shared/schemas.py` and use it in all three and in place of B22a's
    `_StrictTrue` (`app/modules/notifications/schemas.py:33`, the read body's `all`), with a test per route for `1`,
    `1.0` and `"true"`; review: contract-keeper, security-privacy (the 18+ tick) — B20b's tests (pre-existing, left),
    report §7; moved from "### B22b" at B22b's split (B22b plan §2) — B22d scope 7 (a perf task:
    `registrations/schemas.py`), or the next task that changes either schema first
  ```
- **§4 "No task yet", the `endedAt` row (line 1300):** "…This is a public, root-hashed rule and needs a contract note —
  B21f plan D3, report §8.2 — the owner's call (assumed: before the pilot)" → "…This is a public, root-hashed rule and
  needs a contract note. My drops' Finished order (`app/modules/users/my_drops.py`, B22b plan D3) reads the same `at`,
  unhashed: switch it with the rest, one line — B21f plan D3, report §8.2; B22b plan D3 — the owner's call (assumed:
  before the pilot)".

**README.md "## Next up"** (the complete section):
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 29 Nov 2026, main `<merge>` (contract 0.13.24, migration head 0020; next 0021). M1 left: B16b (the sender
ID). M2: B26b (V14). M3: B22d, B25 (V14); B23b, B23c. Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B21h](B21h/spec.md) part A — auth's verify and sign-up (scope 2: a code check, a same-key test each,
  their 503s' wording) (S, ~1 h + gates; assumed). The leave waits on the perf on main, the top-up on D1 (phase 2).
- **Then:** [B22d](B22d/spec.md) part 1 — Me's read fields and the consent-free patch (M; L as written, its `scope`
  splits off the `users` migration and the `registrations` index with `AckTrue` (perf) and the two inbox types);
  B21h's leave, after the perf on main.
- **Alongside, own session:** none. B21h and B22d both bump the contract; B16b waits on the sender ID; B20e is
  held with phase 2.
- **Your asks:** one quiet slot: `make gate DIFF=c6e974d..<merge>`, then `make perf AB=788b43c` (B21h's leave waits
  on it); B21h's D1, or its top-up held with phase 2; rule 2, PRD; `endedAt`; join burst; KYC; `.env`.
- **Owed before launch:** §3 — demo: gates B21d…B22b, perf B20b…B20d, full verify, rule 2/11, PRD, B27b's `make dev`;
  staging: deploys, 0017, 0020, break count; paid production: B20e, KYC; pilot: B18 A/B, B21a knee; launch: B12, the
  `registrations` index (B22d).
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.24 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.24 told 29 Nov 2026); V5 → B21's deploy; V14 → B26b, B25; sender ID → B16b; 022 → B23c.
```
("0.13.24 told 29 Nov 2026" assumes /pm tells drop-frontend on the merge day. No Owner's notes today, so that heading
is left out.)

**The lead's close report:** BACKLOG +6 rows (§1 B22b; §2 the 0.13.24 sync; §3 B22b's `make gate`; §4 B22d: the
index, the inline gross formulas, `AckTrue` moved), 0 ticked, 1 removed (§4 B22b row 1) with its heading; drift: §1
line 157, the §4 `endedAt` note (§2 line 437 optional). **New tasks:** none; every follow-up folds into B22d, whose
split the lead proposes at its scope (B22d: `phoneMaskedOwn`, `verification`, `stats`, `pendingClaim`,
`handleChangeableAt` and the consent-free patch, M, no migration; B22e: `homeChecklistHidden`, `onboarding`, the
`smsReminders` default (a backfill is the owner's call), the index and `AckTrue`, one migration 0021, M, perf; B22f:
CLAIM_UPDATE and DEMO_CREDIT, M). **Parked drift** (the owner's section): the B22 line doesn't name B22d (optional).

## Next up

The project-lead's pick: **B21h part A** — auth's `POST /auth/otp/verify` and `POST /auth/signup` same-key repeat
check and their 503s' wording (S, ~1 h + gates; no migration, no perf path). Why: the order as written (B21h, then
B22d) and its ready part (the leave waits on the perf on main, the top-up on D1, phase 2). Then B22d part 1 (M).
