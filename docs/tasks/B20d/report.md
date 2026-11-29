# B20d report — the production guard on the paid join and the bid (part 1)

Chain mode (/pm), auto-approved under **the owner's standing approval (27 Nov 2026)**: every plan answer is the
recommended one (plan §6, D1–D8). Spec: `docs/tasks/B20d/spec.md`; plan: `docs/tasks/B20d/plan.md`. The top-up half
is **B20e** (`docs/tasks/B20e/spec.md`, written here), held with phase 2's top-ups. No migration, no contract change
(0.13.23 stays), no golden change, no new `ErrorCode`.

## 1. What changed

- **`app/shared/config.py`**: `NOT_PRODUCTION = ("dev", "test", "staging")` (0001's `TEST_CREDIT` list; `demo_money`
  now uses it) and the pure `paid_play_allowed(drop_env, *, safer_play_enabled)`: safer play on, or a deployment
  known not to be production. Anything else is production (fail closed). `Settings.paid_play_allowed` applies it to
  the process.
- **The join** (`registrations/service.py`, `router.py`): `join(…, paid_play_allowed=)`, passed by the router from
  the settings on each request. False and a paid entry → 409 `FLAG_OFF` at the unlocked pre-check (right after the
  paid flag's check, so `FLAG_OFF` stays first and the drop lock is never touched) and again on the locked row's fee
  (the decider), and the spend site `_pay_entry` refuses too (its `paid_play_allowed` has no default). After the
  key's replay and `ALREADY_JOINED`; nothing written. A free entry goes through. The detail is the flag's own ("paid
  entry is switched off", now `PAID_ENTRY_OFF`): the guard isn't something the app shows.
- **The bid** (`bids/service.py`, `router.py`): `BidCommand.paid_play_allowed`, from the router. False → `FLAG_OFF`
  at the flag pre-check, before any transaction (404 for a missing drop first), recorded under the key as a
  flag-off bid's refusal is; the spend site `_accept` re-checks it.
- **Ops**: `paid_play.guard_refused` (WARNING; `route`, `drop_id` only) on each refusal by the guard while the paid
  flag is on; `paid_play.off_at_start` (WARNING; `surface`, `reason`) once at the start of a public or `all` API
  process that takes no paid play (`app/entrypoints/api.py`). New runbook `docs/runbooks/paid-flags.md` (linked from
  the runbooks README).
- **Docs**: ADR-021's B20d amendment (the mechanism, why not the database, replays, `/config`, B20e); TDD §11.2;
  the bids, registrations and flags READMEs; `config.py`'s comment on the setting; `test_who_reads_safer_play`'s
  docstring.
- **Tests**: `tests/unit/test_b20d_paid_play_guard.py` (new), `tests/integration/test_paid_play_guard.py` (new),
  `tests/unit/test_api_surface.py` (the start-up warning).

## 2. Criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| C1 | Production, off: paid join and bid → 409 `FLAG_OFF`, nothing moves, both orders | `test_off_from_the_start_then_the_flag_switched_on`, `test_flags_on_then_a_restart_with_safer_play_off`: passed. Mutation (property forced to True): both fail |
| C2 | Production, on: unchanged | `test_flags_on_then_a_restart_with_safer_play_off` (first process), `test_paid_play_goes_through[production-on]`: passed |
| C3 | Staging and dev, off, flags on: the demo works | `test_paid_play_goes_through[dev-off, staging-off]`: passed; `test_safer_play_off.py` (test env): passed |
| C4 | Unknown/unset is production; a disagreeing process doesn't start | unit `test_production_fails_closed` (8 strings), `test_settings_property`, `test_not_production_is_0001s_list`; `test_startup_refuses_a_missing_or_disagreeing_deployment[missing, production]`; existing `test_api_startup.py::test_refuses_db_of_another_env`: passed |
| C5 | A free entry joins | `test_free_entry_join_goes_through`: passed |
| C6 | Replays | `test_flags_on_then_a_restart_with_safer_play_off` (stored 201s, `ALREADY_JOINED`), `test_a_refused_bid_key_keeps_its_answer`: passed |
| C7 | The locked fee decides | `test_the_locked_fee_decides`: passed. Mutation (the locked check removed): it fails |
| C8 | No paid path in `app/` skips the guard | unit `test_every_paid_call_in_app_passes_the_guard`, `test_every_spend_site_refuses_unless_allowed`, `test_paid_readers_are_pinned` (per function, by AST, after security MAJOR 1): passed. Planted paths (a new spend function; a `join(…, may_retry=None)`): each fails a test |
| C9 | Ops lines, nothing personal | `test_refusal_logs_route_and_drop_only[flag_on, flag_off]`; unit `test_a_process_warns_at_start_when_it_takes_no_paid_play` (5 cases, the admin surface among them): passed |
| C10 | Docs; B20e's spec | §1 |

## 3. Runs (at the owner's word, 27 Nov 2026: no `make gate`, `make perf` or `make verify`)

All with `-o faulthandler_timeout=600`, output to a file. On AC power at the time; no other pytest running.
- **`make check`** on `f3b0580`'s tree: ruff, ruff format, mypy (strict, changed files), import-linter (6 contracts
  kept), **4,009 passed**, 1 skipped, 3 xfailed (143 s). After the review fixes (`0dfbc24`'s tree): **4,011
  passed**, 1 skipped, 3 xfailed (75 s); again on the committed `0dfbc24`: **4,011 passed**, 1 skipped, 3 xfailed
  (78 s).
- **New slow file**: `tests/integration/test_paid_play_guard.py` **12 passed**, with `test_api_startup.py` (the API's
  lifespan, which this task touches): 15 passed on `f3b0580`. After the fixes, with `test_join_api.py` and
  `test_bids_api.py`: **101 passed** on `0dfbc24`'s tree.
- **The changed services' own suites** (not changed files, run because the join and the bid changed):
  `test_join_api.py`, `test_bids_api.py`, `test_safer_play_off.py`, `test_flags_in_db.py`, `test_join_tick.py`:
  **170 passed**, on the code before the line-length rewrap (which changed comments and docstrings, and one line of
  `api.py`, re-run above).
- `test_bid_round_trips.py` (B09c: an accepted bid's statements counted at the driver, no round trip gained) and
  `test_join_live.py` (the join service called directly, with the default): **22 passed** on the final code.
- **Mutation checks** (reverted at once, never committed): `Settings.paid_play_allowed` forced to True → 6 of the 12
  integration tests fail (every refusal test; the pass-through, start-up and flag-off cases pass, as they should);
  the join's locked-fee check removed → `test_the_locked_fee_decides` fails; after the fixes, a planted spend
  function and a planted `join(…, may_retry=None)` each fail a structural test.
- **`python -m tools.timing_scan`**: no entry for the new or changed tests (no new clock read or deadline).
- No timing judged anywhere (B13): perf is owed (§5).

## 4. Reviews

Both on `f3b0580`, each also re-reading B20c's `de5bfc9` (plan D7). Not on the panel: concurrency-clock (no lock,
statement, transaction setting or clock change), contract-keeper (no contract change).

- **ledger-money:** 0 BLOCKER, 0 MAJOR, 1 MINOR, 3 NIT. "A refused paid join or bid moves nothing, in both orders."
  - **MINOR 1** (the structural test found a `join(…)` only with both `may_retry=` and `acknowledge=`; an aliased
    `spend` import escaped): fixed, with security MAJOR 1 below.
  - NIT 2 (the restart test's refused bid came from the leader, which would have been `ALREADY_LEADING` anyway):
    fixed: a second bidder whose bid 1 would be accepted but for the guard.
  - NIT 3 (the runbook's step 3 named a two-admin route that doesn't exist): fixed: "as the migrator (two people)".
  - NIT 4 (an unset `DROP_ENV` is `dev`; the guard rests on `assert_deployment_env`): fixed: said in ADR-021's
    amendment.
  - `de5bfc9`: ledger MINOR 1–3 and NITs 4–6, 8–10 hold.
- **security-privacy:** 0 BLOCKER, **1 MAJOR**, 2 MINOR, 2 NIT. Fail closed, both orders, the 409 and the log lines
  hold.
  - **MAJOR 1** (the structural tests could be passed by a path that forgets: the `join` match needed
    `acknowledge=`, and the checks were by file, so a new function in a file already listed, or a comment, passed):
    **fixed.** The two spend sites refuse too: `_pay_entry`'s `paid_play_allowed` is keyword-only with no default,
    and `_accept` re-checks the command. The structural tests work per function by AST: every function in `app/`
    that calls `wallet.spend` (by name, alias or attribute) or reads `PAID_BIDDING_ENABLED` must refuse unless paid
    play is allowed (`not …paid_play_allowed` in its own code; a comment doesn't count), a parameter of that name
    must be keyword-only with no default, and a `join` call is any that passes `may_retry=`. **Probed:** a planted
    `_sneaky` spend in `registrations/service.py` and a planted `service.join(…, may_retry=None)` in the router
    each fail a test (files restored).
  - MINOR 2 (the start-up warning fired on admin-surface processes too, so the runbook's step 2 couldn't pass):
    fixed: an admin process doesn't log it, the line carries `surface`, and the runbook says which processes.
  - MINOR 3 (the runbook's step 2 checked `/config` through the load balancer): fixed: each instance's start-up log
    or its deployed environment.
  - NIT 1 (the locked-fee refusal logs `guard_refused` even with the paid flag off): left: unreachable today (no fee
    edit after publish), and the docstring says the line means the misconfiguration at the peek.
  - NIT 2 (the two event names had no shared prefix): fixed: `paid_play.off_at_start` and `paid_play.guard_refused`.
  - B20e's spec: its three gaps (the worker's setting if a paid webhook is parked, the start-up line's wording, the
    per-function structural test) are B20e scope 5–7.
  - `de5bfc9`: security MAJOR 1 and MINOR 2 hold.
- **The fixes' re-read:** security-privacy re-read `0dfbc24`: **MAJOR 1, MINOR 2 and MINOR 3 closed** (and its NIT 2),
  nothing new above NIT. Three new NITs, left: A, the AST test can't see `spend` passed by value (`partial`,
  `getattr`, a callback) or a `not paid_play_allowed` that doesn't raise (none of these happens by forgetting);
  B, `_pay_entry`'s refusal logs `guard_refused` even with the flag off (its NIT 1 again, unreachable); C,
  `_accept`'s re-check runs after the slot and deadline checks, so if it were ever reached `TOO_LATE` and the others
  would answer before `FLAG_OFF` (unreachable: the pre-check answers first). Ledger-money's fixes (MINOR 1, NITs
  2–4) weren't re-read by ledger-money; MINOR 1's fix is the one security re-read.
- **No BLOCKER or MAJOR open.**

## 5. Gates not run, owed
- **`make gate`** (at the owner's word): not run. The diff reaches the bid and join paths (`app/modules/bids`,
  `app/modules/registrations`) and `app/entrypoints/api.py`, so the gate's selection takes their slow tests.
- **`make perf AB=main`** (required: the bid and join paths, the API's lifespan): not run. Per request the change is
  one boolean read from the settings and two boolean checks on each path (the pre-check and the spend site), plus a
  log call only on a refusal; no SQL, statement, lock or round trip added or removed (`test_bid_round_trips.py`
  passed). The start-up line runs once.
- No new clock read or deadline in the tests (drops made by the helpers), so no `perf` mark or `timed_in_verify` entry.

## 6. Deviations and follow-ups
- **D8 — the services' default is `True`** (the lead asked for a required keyword with no default): a required
  keyword would change about 18 direct calls in 12 test files (the bid perf test and the join and bid concurrency
  suites among them). The structural tests (C8) hold the same line for `app/` code.
- **The rewrap**: line-length fixes were made by a script and then checked by hand; the code lines it merged were
  restored before any commit (`make check` and the integration runs above are on the restored code).
- **The spend-site checks** (security MAJOR 1) go beyond the plan's §1.1: a third check on the join (`_pay_entry`)
  and a second on the bid (`_accept`). Neither is reachable through today's routes; they make the money's own
  call sites refuse.
- Follow-ups (§7): B20e; the database backstop (ADR-021's B20d amendment, "Rejected for now") as optional hardening;
  the admin flag route's courtesy refusal, when that route is built.

## 7. Board changes for the merge (the project-lead's close, as text: /pm applies them)

From `project-lead` mode `close B20d` (read-only, 29 Nov 2026), with the review results filled in. `<merge>` is the
merge commit. `make board` couldn't see drop-frontend from the worktree (`DROP_FRONTEND_DIR` unset), so its
contract-request line wasn't checked; no contract change here, so none is answered.

**Merge message:**
`Merge task/B20d: the production guard on the paid join and the bid, in the process (Settings.paid_play_allowed: a deployment not known to be dev, test or staging with SAFER_PLAY_ENABLED off answers a paid join and a bid 409 FLAG_OFF, nothing written; the spend sites refuse too; ops lines paid_play.off_at_start and paid_play.guard_refused, runbook paid-flags.md, ADR-021 amendment), no contract change (0.13.23), no migration; B20e's spec (the top-up half, held with phase 2) (make gate and make perf AB=main owed at the owner's word)`

**BACKLOG.md**
- **§1, the B20c row:** in its **Fix** bullet, "No reviewer re-read it." → "Re-read on `f3b0580` by B20d's
  ledger-money (ledger MINOR 1–3, NITs 4–6, 8–10 hold) and security-privacy (MAJOR 1, MINOR 2 hold) (B20d plan D7).
  Contract-keeper's half (contract MINOR 1–2, NITs 1–8, NIT 9 in part) was not re-read by its reviewer." In its
  **Left** bullet, "security MINOR 1, the window until B20d (§3, the owner's D3)" → "security MINOR 1, the window:
  closed by B20d for the paid join and the bid, top-ups with B20e (§3, the owner's D3)".
- **§1, a new B20d row:**
  ```
  - [ ] **B20d** — reviews on `f3b0580`: ledger-money 0 BLOCKER, 0 MAJOR, 1 MINOR, 3 NIT; security-privacy 0, 1 MAJOR,
    2 MINOR, 2 NIT (each also re-reading B20c's `de5bfc9`, plan D7); concurrency-clock and contract-keeper not on the
    panel (plan §4: no lock, statement, transaction setting or clock change; no contract change).
    - **Fix:** `0dfbc24`: security MAJOR 1 with ledger MINOR 1 (the spend sites refuse; the structural tests per function
      by AST), MINOR 2–3, NIT 2; ledger NITs 2–4. Security-privacy re-read `0dfbc24`: all closed; NITs A–C new,
      left (unreachable or not by forgetting). Ledger-money didn't re-read its NITs' fixes (tests and docs only).
    - **Runs:** see B20d's report §3 (`make check` 4,011 passed on `0dfbc24`; `test_paid_play_guard.py` and the join, bid
      and start-up suites passed; mutants and planted paths caught; `timing_scan`: no new clock read). No timing judged.
    - Merged `<merge>`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
    - **Left:** security NIT 1 / B (the guard's log line with the flag off on the locked fee or the spend site:
      unreachable today), NITs A and C (the AST test's blind spots by value; `_accept`'s re-check order); the top-up
      half (B20e, §3); the database backstop (§4 B20e, optional); the admin flag route's refusal (§4 No task yet)
  ```
- **§3, rewrite** "B20d before any production deploy with `PAID_BIDDING_ENABLED` or `TOPUP_ENABLED` on" as:
  ```
  - [ ] **B20e before any production deploy with `TOPUP_ENABLED` on** (the owner, 29 Nov 2026, B20c plan D3; B20d
    plan D6). B20d (merged `<merge>`) holds ADR-021 §4's property for the paid join and the bid: a production process
    (any deployment not known to be dev, test or staging) with `SAFER_PLAY_ENABLED` off answers them 409 `FLAG_OFF`,
    whatever the flag rows say (`docs/runbooks/paid-flags.md`). No new top-up is guarded until B20e, and a paid
    webhook's credit-or-park is the owner's money decision (B20e scope 3); `TOPUP_ENABLED` stays OFF (phase 2) — B20c
    security-privacy MINOR 1, B20d report §6 — before `TOPUP_ENABLED` in production
  ```
- **§3, "Safer play decided again":** "(B20d's guard refuses the paid flags in production while it is off)" → "(B20d's
  and B20e's guards refuse paid play in production while it is off: B20d the join and the bid, B20e top-ups)";
  "turning it on lifts the guard" → "turning it on lifts the guards".
- **§3, a new row after the B20c owed-run row:**
  ```
  - [ ] **B20d** (merged `<merge>`): `make gate` and `make perf AB=main` owed at the owner's word (27 Nov 2026).
    - **Selection:** not counted (`make gate DRY=1` not run). Expected wide: `app/shared/config.py` is imported by
      most modules and the rigs. Perf paths changed (`app/modules/bids`, `app/modules/registrations`,
      `app/entrypoints/api.py`'s lifespan); no migration.
    - **Gate command:** `make gate DIFF=<merge>^1..<merge>`, or the combined `make gate DIFF=c6e974d..<merge>` (which
      also covers the rows from B21d's to B20c's).
    - **Perf is required** (the bid and join paths, the HTTP stack, B13). Quote `test_bid_tx_p95_under_5ms_at_200_per_s`,
      `test_bid_http_p95_reported` and `test_join_wallet_wait.py`. Each request adds one settings read and two
      boolean checks per path (the pre-check and the spend site); no SQL, statement, lock or round trip
      (`test_bid_round_trips.py` passed); the start-up line runs once. Expected neutral, not measured.
      `test_bid_perf.py`'s `BidCommand` takes the default (allowed, D8). The B20b + B21g row's `make perf AB=788b43c`
      on main after `<merge>` measures B20d too (a neutral result closes this row); otherwise `make perf AB=<merge>^1`.
    - **Ran instead:** B20d's report §3.
    - **Conditions:** AC power, `make dev` stopped, alone, gate first and perf after, never side by side — B20d report
      §3, §5 — before the demo (assumed, as B20c's)
  ```
- **§4: remove** `### B20d` and its one row (done here; the top-up half is B20e).
- **§4: add** `### B20e (held with phase 2's top-ups)` with:
  ```
  - [ ] Optional hardening: the database as a second check of ADR-021 §4's property (a per-transaction
    `set_config('drop.safer_play', …, true)` from the paid paths and a trigger refusing `BID_DEBIT` / `ENTRY_FEE_DEBIT`
    in production unless it says on). It needs a migration on `ledger_entries` and new SQL in the drop-locked
    transactions, so every perf test. It would also see a `deployment` row the migrator changes under running
    processes (B20d plan §5 risk 2). Rejected for now — ADR-021's B20d amendment, B20d plan D1, §5 risks 1–2 — the
    owner's call at B20e's plan gate, else before real money
  ```
- **§4 "No task yet": add**
  ```
  - [ ] When TDD §11.2's two-admin flag route is built (`PUT /admin/flags/{key}`; none exists, ADR-009's B18a
    amendment): switching `PAID_BIDDING_ENABLED` or `TOPUP_ENABLED` on in production while the process's safer play is
    off answers 409 `FLAG_OFF`, as a courtesy (B20d's guard holds without it) — B20d plan D3, §5 conflict 1 — the task
    that builds the route
  ```
- **Drift (optional):** §2's 0.13.23 row, "no production deploy with paid flags on until B20d (§3)" → "…until B20d
  (top-ups: B20e) (§3)".

**README.md "## Next up"** (complete section):
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 29 Nov 2026, main `<merge>` (contract 0.13.23, migration head 0020; next 0021). M1 left: B16b (the sender
ID). M2: B26b (V14). M3: B22b, B25 (V14); B23b, B23c. Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B22b](B22b/spec.md) part 1 — `GET /me/drops` with request 021 (M, ~2 h + gates; assumed). L as
  written: its `scope` splits off Me's other fields, the two inbox types and `AckTrue` (B22d, perf).
- **Then:** [B21h](B21h/spec.md) — 020's auth half now (the leave after the perf on main, the top-up after D1);
  B22d — Me's other fields, CLAIM_UPDATE / DEMO_CREDIT, `AckTrue` (perf: `registrations/schemas.py`).
- **Alongside, own session:** none. B22b and B21h both bump the contract; B16b waits on the sender ID; B20e is
  held with phase 2.
- **Your asks:** one quiet slot: `make gate DIFF=c6e974d..<merge>`, then `make perf AB=788b43c` (B20c's and B20d's
  perf inside; B21h's leave waits on it); B20e to Parked; B21h's D1; rule 2, PRD; `endedAt`; join burst; KYC; `.env`.
- **Owed before launch:** §3 — demo: gates B21d…B20d, perf B20b…B20d, full verify, rule 2/11, PRD, B27b's `make dev`;
  staging: deploys, 0017, 0020, break count; paid production: B20e, KYC; pilot: B18 A/B, B21a knee; launch: B12.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.23 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.23 told 29 Nov 2026); V5 → B21's deploy; V14 → B26b, B25; sender ID → B16b; 022 → B23c.
```

**Parked (the lead's ask):** add "- [B20e](B20e/spec.md) — deferred: held with phase 2's top-ups (`TOPUP_ENABLED`
OFF), B20d plan D6, 29 Nov 2026", or the board shows B20e "ready" once B20d merges.

**Next (the lead's pick):** B22b part 1 — `GET /me/drops` with request 021 · M (~2 h + gates, assumed) · `/task B22b`.
