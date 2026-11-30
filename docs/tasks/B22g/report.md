# B22g report: `AckTrue` on the four `true` fields, `gross_spend` on every `MyDropState` / `you`

Branch `task/B22g`, cut from `main` at `b1b932d` (contract 0.13.29, migration head 0021). Chain mode (/pm, `/task B22g
auto`), the owner's standing approval (27 Nov 2026) for the plan's answers. Plan: [plan.md](plan.md). No contract
change, no migration, no golden change, no new dependency.

## 1. What changed

- **The 18+ tick is a JSON `true`.** `POST /me/consent`'s and `POST /auth/signup`'s `isAdult` were `Literal[True]`,
  which pydantic matches for `1` and `1.0` (even `1e0`) on a strict model, because they equal `True` in Python. Both now
  take `AckTrue`: a `StrictBool` that must be `true`. `1`, `1.0` and `"true"` are 422 `VALIDATION`, with nothing
  written. A generated client sends `true`: drop-frontend has nothing to do.
- **`AckTrue` lives in `app/shared/schemas.py`** (B20b's, unchanged), used by all four request fields the contract
  types `{type: boolean, const: true}` and that must be true: the join's `acknowledgeNonRefundable`
  (`registrations/schemas.py`), the two `isAdult`s, and the read body's `all` (`notifications/schemas.py`, in place of
  B22a's `_StrictTrue`, whose stale "B22d moves both" comment goes too).
- **One gross-spend formula.** `registrations/service.py` `my_state` (`GET /drops/{id}/me`) and `member_state` (the
  outbid player's `you`, the gateway snapshot's `you`) and, after the ledger-money review, `bids/you.py` `bidder_you`
  (the bidder's own `you`, in the bid transaction) use `core.fees.gross_spend` instead of `entry + spent` inline. Same
  integer santim. `gross_spend`'s docstring and the registrations README say so.
- **A guard** (`tests/unit/test_ack_true.py::test_no_request_body_takes_literal_true`): no `ApiInput` model under
  `app.modules` may carry a bool or int `Literal`, nested or not (it found both `isAdult`s on `main`).
- **Error details:** a 422's `errors[].type` / `msg` for `isAdult` change from `literal_error` "Input should be True"
  to `value_error` "Value error, must be true" (`false`) and `bool_type` (`"true"`). The contract types `errors[].type`
  as a free string: not breaking (contract review NIT 4).

**Not breaking.** `contracts/openapi.yaml` `info.description` (lines 36–37) says a wrong JSON type, "`1` for a
boolean", is 422 `VALIDATION`; CHANGELOG 0.2.0 announced it as Breaking, naming `/me/consent`. The server was out of
step with its contract on `isAdult` and now conforms.

Commits: `8f89013` plan · `0c5e89e` `AckTrue` · `97e854c` `gross_spend` · `03eca94` contract and ledger fixes ·
`e9651f0` security fixes · this report.

## 2. Criteria ↔ evidence

| Criterion | Evidence |
|---|---|
| `1`, `1.0`, `"true"` → 422 for the four fields | `tests/unit/test_ack_true.py::test_only_a_json_true_is_taken` (4 models × 8 values, Python and JSON mode, the field named in the error's `loc`); red on `main` for the two `isAdult` × `1` / `1.0` (4 failures) and the guard |
| per route, nothing written | `test_consent_gate.py::test_consent_wrong_body_422` (+`1`, `1.0`; snapshot counts unchanged, then the same key takes a good body: 204); `test_signup_api.py::test_bad_body_is_422_validation` (+`1`, `1.0`, `"true"`; token unused, no account); `test_join_tick.py::test_the_body_is_exact` (+`1.0`; snapshot counts, no tick); `test_inbox_api.py::test_a_true_must_be_a_json_true` (new; the row stays unread, then the same key with `true`: 204) |
| the generated schema is unchanged, the contract's `{type: boolean, const: true}` | `test_ack_true.py::test_the_schema_is_the_contracts` (each field against `contracts/openapi.yaml`); contract-keeper: `main`'s and the branch's generated OpenAPI are byte-identical; `make openapi`: drift OK (routes only) |
| `GET /drops/{id}/me` and `you` give the same figures | `test_drops_api.py` (`my_state`, exact figures), `test_bids_api.py::test_you_events_for_bidder_and_previous_leader` (the bidder's and now the outbid player's `spentSantim`), `test_gateway_live.py` (snapshot `you` = `GET /me`), `test_join_live.py`, `test_join_api.py`, `tests/contract/test_b06_responses_match_contract.py` |

## 3. Runs (at the owner's word, 30 Nov 2026: no `make gate`, `make perf` or `make verify`)

On battery, load average about 23–35 (B23c and the reviewers running): no timing judged.

- `make check` on `97e854c`: green, **4,371 passed**, 1 skipped, 2 xfailed (3 m 26 s); import-linter 6 kept, 0
  broken. Its mypy step saw no uncommitted file, so mypy ran by hand on the 12 changed files: clean.
- The slow suites, on `97e854c` (the four changed files, `test_drops_api.py`, `test_bids_api.py`,
  `test_gateway_live.py`, `test_join_live.py`, `test_join_api.py`, `tests/contract/test_b06_responses_match_contract.py`):
  **326 passed** in 6 m 10 s.
- `make openapi`: drift OK. `tests/unit/test_ack_true.py` 49 + 8 passed; `tests/unit/core/test_fees.py`,
  `tests/unit/live`: passed.
- Reviewers' own runs: contract-keeper 38 integration cases passed; ledger-money `make invariants` OK, 44 integration
  passed; concurrency `test_bid_concurrency`, `test_join_concurrency`, `test_inbox_races`, `test_signup_races` 38
  passed, **2 failed**: `test_join_concurrency::test_join_between_check_and_insert_holds_off_the_start` (TimeoutError)
  and `::test_joins_racing_the_start_land_before_it_or_live` (start 675 ms after `start_at`, bound 500 ms). Both are
  timed tests (`tests/meta/timed_in_verify.py`), run on battery at load 27–35; B22g changes no lock or timing (only the
  join body's type, checked before the handler). Not judged; re-run with the owed gate on AC power.

### 3a. Final runs, on `e9651f0` (all review fixes; the report adds no code)

- The slow tests the fixes changed, re-run: `test_consent_gate.py`, `test_signup_api.py`, `test_inbox_api.py`,
  `test_join_tick.py`, `test_bids_api.py::test_you_events_for_bidder_and_previous_leader`, `test_drops_api.py`,
  `test_gateway_live.py`: **216 passed** in 4 m 47 s.
- `make check`: green, **4,379 passed**, 1 skipped, 2 xfailed (1 m 17 s); ruff and format clean; import-linter 6
  kept, 0 broken. mypy on the changed files (by hand, the fix commits): clean.

## 4. Reviews

| Reviewer | BLOCKER / MAJOR / MINOR / NIT | Fixed | Left |
|---|---|---|---|
| contract-keeper (`97e854c`) | 0 / 0 / 2 / 4 | MINOR 1 (CHANGELOG 0.2.0, not 0.1.3), 2 (the schema test reads `contracts/openapi.yaml`; the "unchanged" claim rests on the byte-identical comparison), NITs 5 ("the four fields", not "every"), 6 (no account after sign-up's 422) | NIT 3 (`/me/consent`'s 422 description doesn't list a non-exact body: not newly wrong, `info.description` covers it; next patch touching the route), NIT 4 (error `type` text, §1) |
| security-privacy (`97e854c`) | 0 / 0 / 0 / 8 | NITs 1 (the guard: any bool or int `Literal`, nested), 2 (app models only), 3 (the field named in the error), 4 (consent: snapshot counts and the same key), 5 (the read body: the same key), 6 (no account) | NIT 7 (`ProofIn.id_checked`, §6), NIT 8 (= contract NIT 3); info: schema 422s on sign-up and consent come before `enforce`, so bad bodies aren't rate-limited (pre-existing, they write nothing) |
| ledger-money (`97e854c`) | 0 / 0 / 1 / 2 | MINOR (`bidder_you` uses `gross_spend`), NITs 1 (plan §6: `member_state` is not in the bid transaction; `bidder_you` is), 2 (the outbid `you`'s figures asserted) | — |

No reviewer re-read the fixes. Security confirmed: consent is written only by `POST /me/consent` and sign-up, both
after the schema check; every route body (25 models) is a strict `ApiInput`; a 422's body carries only `loc`, `msg`,
`type`, never the input; nothing logs a `RequestValidationError`.

## 5. Gates not run, owed

- **`make gate`** (B13b), at the owner's word (30 Nov 2026).
- **`make perf AB=main`** (B13): `app/modules/registrations` (the join's body type, `my_state`, `member_state`) and
  `app/modules/bids/you.py` (`bidder_you`, in the bid transaction) are perf paths. The change there is one function
  call per `you` / `MyDropState`, and a schema type on the join.
- The two join concurrency timing tests (§3), on AC power with the gate.

## 6. Deviations and follow-ups

- **Deviation:** `bids/you.py` `bidder_you` was not in the spec (scope 2 named `my_state` / `member_state`); added
  after the ledger-money review so the goal "one formula" holds for every `you`. It makes the bid's perf owed as well
  as the join's.
- **Follow-up (no task):** `ProofIn.id_checked` (`app/modules/claims/schemas.py:115`, `PATCH /admin/claims`) is a
  plain `bool`: its behaviour is right (strict, and a model validator refuses `false`), but it serves
  `{type: boolean}` where the contract says `{type: boolean, const: true}` (`openapi.yaml:2807`), a drift `make
  openapi` can't see (routes only). Use `AckTrue` there — `claims/` is B23c's area, so after B23c. Row in §7.
- **Follow-up (no task):** `make openapi` / `tools/contract_drift.py` compares routes only, not field schemas
  (contract-keeper MINOR 2). A schema-level comparison would have caught `id_checked`. Row in §7.

## 7. Board changes for the merge (the project-lead's close, as text: /pm applies them)

From `project-lead` mode `close B22g` (read-only, 30 Nov 2026; it ran only `make gate DRY=1`). `<merge>` is the merge
commit; main before it is `b1b932d`. Nothing was edited.

**Merge message:**
`Merge task/B22g: AckTrue on the four true fields (B20b's strict boolean that must be true, moved to app/shared/schemas.py: POST /me/consent's and POST /auth/signup's isAdult, which took 1 and 1.0 as Literal[True], now 422 VALIDATION with nothing written; the join's acknowledgeNonRefundable; the read body's all in place of B22a's _StrictTrue; a guard that no request model carries a bool or int Literal) and one gross-spend formula (core.fees.gross_spend in my_state, member_state and bidder_you, same santim); no contract change (the server now matches info.description's rule; a 422's errors[].type text changes for isAdult), no migration, no golden; review fixes (contract-keeper MINOR 1, 2, NITs 5, 6; ledger-money MINOR, NITs 1, 2; security-privacy NITs 1-6) (make gate and make perf AB=main owed at the owner's word, 30 Nov 2026)`

**BACKLOG.md**

- **§1, a new B22g row** (after the B16b row, the last in §1):
  ```
  - [ ] **B22g** — reviews on `97e854c`: contract-keeper 0 BLOCKER, 0 MAJOR, 2 MINOR, 4 NIT; security-privacy 0, 0,
    0, 8; ledger-money 0, 0, 1, 2; concurrency-clock not on the panel (plan §8: no lock, lock order or clock change).
    - **Fix:** `03eca94`: contract MINOR 1 (CHANGELOG 0.2.0, not 0.1.3), MINOR 2 (the schema test reads
      `contracts/openapi.yaml`), NITs 5, 6; ledger MINOR (`bids/you.py` `bidder_you` uses `gross_spend`, in the bid
      transaction: a deviation from the spec), NITs 1, 2. `e9651f0`: security NITs 1–6 (the guard: any bool or int
      `Literal`, nested, app models only; the field named in the error; consent's and the read body's same key; no
      account after sign-up's 422). No reviewer re-read the fixes.
    - **Runs:** see B22g's report §3 and §3a (`make check` 4,371 passed on `97e854c`, 1 skipped, 2 xfailed; mypy
      on the 12 changed files clean; the slow suites 326 passed on `97e854c`; `test_ack_true.py` 49 + 8; `make
      openapi` drift OK; the reviewers' runs: contract-keeper 38 integration, ledger-money `make invariants` OK and
      44 integration, the bid, join, inbox and sign-up concurrency suites 38 passed, 2 failed (the join timing
      tests, on battery at load 27–35, §3); the final `make check` 4,379 passed and the changed slow tests 216
      passed on `e9651f0`, §3a; `make gate DRY=1`
      on `e9651f0` plus the report, 17 paths: 152 of 175 slow files, 2,539 of 2,844 slow tests, 19 perf tests). On
      battery; no timing judged.
    - Merged `<merge>`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
    - **Left:** contract NIT 3 = security NIT 8 (`/me/consent`'s 422 text, §4 No task yet); contract NIT 4 (the
      422's `errors[].type` text for `isAdult`: a free string, not breaking, no row); security NIT 7
      (`ProofIn.id_checked`, §4 B23c); the info note (sign-up's and consent's schema 422s come before the rate
      limit: pre-existing, they write nothing, no row)
  ```
- **§1 pointer fixes:**
  - B20b row: "`isAdult`'s `Literal[True]` (pre-existing, §4 B22g)" → "(pre-existing, done in B22g, `<merge>`)".
  - B22b row, "**Left:**": "ledger NIT 4's two inline gross formulas in `registrations/service.py` (§4 B22g)" →
    "(done in B22g, `<merge>`)".
  - B22e row, optional: "`AckTrue` and `gross_spend` split off as B22g)." → "split off as B22g, merged `<merge>`)."
- **§2:** none. drop-frontend has nothing to do: a generated client already sends `true`, and `errors[].type` is a
  free string in the contract (§1).
- **§3, three new rows** (after the "B16b security-privacy M1's residual" row, before the ticked 28 Nov rows):
  ```
  - [ ] **B22g** (merged `<merge>`): `make gate` owed at the owner's word (30 Nov 2026).
    - **Selection:** `make gate DRY=1` on `e9651f0` plus the report (17 changed paths, run at the close): 152 of 175
      slow files, 2,539 of 2,844 slow tests. Wide because `registrations/service.py`, `bids/you.py` and the users /
      auth schemas reach every rig that joins, bids or signs up. No migration. Perf paths: the row below.
    - **Gate command:** `make gate DIFF=<merge>^1..<merge>`, or the combined `make gate DIFF=c6e974d..<merge>`
      (which also covers the rows from B21d's to B16b's and B27c's).
    - **Ran instead:** see B22g's §1 row.
    - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B22g report §3, §5 — before the
      demo (assumed, as B16b's)
  - [ ] **B22g** (merged `<merge>`): `make perf AB=main` owed at the owner's word: `app/modules/registrations` (the
    join body's type, `my_state`, `member_state`) and `app/modules/bids/you.py` (`bidder_you`, one `gross_spend`
    call in the bid transaction) are perf paths; 19 perf tests (`test_bid_perf.py` ×3, `test_bid_wallet_wait.py`
    ×4, `test_join_wallet_wait.py` ×3, `test_engine_close_latency.py` ×2, `test_gateway_fanout_load.py`,
    `test_b09d_flood.py` ×2, `test_wallet_wait.py` ×2, `test_b09b_reconcile.py` ×2). It must show the bid's p95
    and the join's drop hold in line with main. **Reusing the A/B:** the quiet slot's `make perf AB=788b43c` on
    main after `<merge>` measures B22g too, and a neutral result closes this row; otherwise `make perf AB=b1b932d`
    (`<merge>^1`, B22g alone) — B22g report §5 — after the gate above, before the demo (assumed)
  - [ ] **B22g** (merged `<merge>`): re-run the two join timing tests that failed in a reviewer's run on battery at
    load 27–35: `tests/concurrency/test_join_concurrency.py::test_join_between_check_and_insert_holds_off_the_start`
    (TimeoutError; guard 2 s) and `::test_joins_racing_the_start_land_before_it_or_live` (start 675 ms after
    `start_at`, bound 500 ms). Both are in `tests/meta/timed_in_verify.py`; B22g changes no lock or timing. The owed
    gate runs them (`test_join_concurrency.py` is in its selection). Green on AC power closes this row; a failure
    there, or on main too, goes to the B20a re-measure row (the race test: 818 ms already seen under load ~50) —
    B22g report §3, §5 — with the gate above, before the demo (assumed)
  ```
  Optional: append to the existing "B20a, B13a: re-measure … `test_joins_racing_the_start_land_before_it_or_live`"
  row: "; 675 ms in B22g's reviewer run, on battery at load 27–35 (B22g's §3 row)".
- **§4: remove `### B22g` with both of its rows** (scope 1, `AckTrue`, and scope 2, `gross_spend`, are done).
- **§4 `### B23c`, one new optional row** at the end (fold, don't spawn: B23c's plan already edits
  `claims/schemas.py`; if /pm prefers "after B23c", put the same row under No task yet with the "else" trigger):
  ```
  - [ ] Optional: `ProofIn.id_checked` (`app/modules/claims/schemas.py:115`, `PATCH /admin/claims`) is a plain
    `bool`. Its behaviour is right (strict, and a model validator refuses `false`), but its generated schema is
    `{type: boolean}` where the contract says `{type: boolean, const: true}` (`openapi.yaml:2807`), a drift
    `make openapi` can't see. Use `AckTrue` (`app/shared/schemas.py`, B22g) and add the field to
    `tests/unit/test_ack_true.py`'s cases — B22g security-privacy NIT 7, report §6 — B23c if its branch takes main
    after `<merge>` (it changes the same claim-status body: `publicPhotoUrl` beside `proof`, its plan D3), else the
    next task that changes `app/modules/claims/schemas.py` (B23f, assumed)
  ```
- **§4 `### No task yet`, two new rows:**
  ```
  - [ ] `tools/contract_drift.py` (`make openapi`) compares routes only, not field schemas: `ProofIn.id_checked`'s
    `{type: boolean}` against the contract's `const: true` (the row in ### B23c) passes it. Add a field-level
    comparison of the generated request and response schemas with `contracts/openapi.yaml` (`type`, `const`,
    `enum`, `required`, bounds, `pattern`; descriptions and `x-` marks left out), with an allow-list for known
    differences (size unknown, assumed M) — B22g contract-keeper MINOR 2, report §6 — the next task that changes
    `tools/contract_drift.py`; before launch (assumed)
  - [ ] Optional: `POST /me/consent`'s 422 response description doesn't name a non-exact body (`1`, `"true"` for
    `isAdult`); `info.description` covers it — B22g contract-keeper NIT 3 = security-privacy NIT 8 (left), report §4
    — the next contract patch that touches `/me/consent` (docs only)
  ```

**README.md "## Next up"** (the whole section):
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 30 Nov 2026, main `<merge>` (contract 0.13.29, migration head 0021; next 0022, B23c's). M1 built: the
owner's AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c (V14). M3: B23b, B23c, B25 (V14).
Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** [B23c](B23c/spec.md) — implementing, own session (0022 on `awards`, contract 0.13.30, 022's files).
- **Next:** [B23b](B23b/spec.md) — bid receipts, `MyDropState.bids` (S, ~1 h + gates, assumed: one field already in
  the contract, one read, no migration; a perf path). The owner's order; its code after B23c merges (both bump the
  contract), its plan before.
- **Then:** [B25](B25/spec.md) — admin postpone (a migration after 0022; its admin-create change after B26c's);
  [B21j](B21j/spec.md) later, with perf. One contract bump at a time.
- **Not to pick yet:** [B26c](B26c/spec.md) — with drop-frontend's V14 (on hold); [B16f](B16f/spec.md) — the
  AfroMessage delivery callback, when something reads delivery state.
- **Alongside, own session:** none beside B23c: every ready feature bumps the contract (B25 adds a migration too);
  B12a–c are hardening (later, the owner's order).
- **Your asks:** `make sms-test STATUS_AFTER=20 LOCALE=am|om` in the main checkout (a Safaricom `07…` if any); the
  two hourly SMS budgets and the staging token, for a hosted phone demo; B16b's M1 residual (before launch); 022 at
  B23c's plan gate; one quiet slot, deferred: `make gate DIFF=c6e974d..<merge>` (it re-runs B22g's two join timing
  tests), then `make perf AB=788b43c` (B22g's too); B21j's D1 or its top-up held; verify's wrong-try recount; rule
  2, PRD; `endedAt`; join burst; KYC; `.env` (`ADMIN_JWT_PUBLIC_KEY_PATH`). FYI: `smsReminders`' wider scope (§4).
- **Owed before launch:** §3 — demo: gates B21d…B22g and B27c, perf B20b…B20d, B26b, B22e, B16b and B22g, full
  verify, rule 2/11, PRD, B27b's `make dev`, B27c's wss room; hosted phone demo: B16b's am/om sends; staging:
  deploys, 0017, 0020, 0021, break count; paid production: B20e, KYC; pilot: B18 A/B, B21a knee; launch: B12,
  B16b's M1 share.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.29 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.29 told, the last three 30 Nov 2026); F12e's wss room on the `DEV_TLS=1` stack → drop-frontend;
  V5 → B21's deploy; V14 → B26c, B25's admin create; AfroMessage's sender-name approval → production SMS.
```

**Notes for /pm (after the merge):**
- Tell B23c's session that `AckTrue` is on main in `app/shared/schemas.py` (B23c was told at implementation time);
  B22g's guard `test_no_request_body_takes_literal_true` checks B23c's new request models once B23c takes main (its
  consent body is `StrictBool`, which passes); the optional `ProofIn.id_checked` row is B23c's call.
- B22g bumps no version: B23c keeps 0.13.30. No dev-database step (no migration). No drop-frontend note.
- Drift the lead saw: README's asks still listed `en` for `make sms-test` though §3's B16b row records English done
  (the new section drops it); `make board` from this worktree couldn't read drop-frontend's requests
  (`DROP_FRONTEND_DIR` unset).

**Summary:** BACKLOG +7 rows (§1: 1; §3: 3; §4: 3, two optional), 2 removed (§4 `### B22g`), 2 pointer fixes + 1
optional. New tasks: none. **Next:** B23b, bid receipts (S, ~1 h + gates): its code after B23c merges (both bump the
contract), its plan before. **Then:** B25 (after 0022 and B26c's admin-create change), B21j later with perf.
**Alongside:** none beside B23c. **Owner:** nothing new.
