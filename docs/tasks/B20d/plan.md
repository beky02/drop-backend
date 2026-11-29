# B20d plan — the production guard on the paid join and the bid (part 1)

**auto-approved** (chain mode, /pm). The recommended answers below are taken under **the owner's standing approval
(27 Nov 2026)**, "Yeah lets accept there recommendations", the split and the mechanism included (§6). Nothing here
needs the owner: no money policy (the paid webhook's credit-or-park is B20e's), no golden file, no contract change,
no protection removed or weakened, no long run.

Scope from the project-lead (`scope B20d`, 29 Nov 2026): READY TO PLAN yes once the split is written here (below).
M (~1.5–2 h + gates). Part 1 of the spec: the paid join (entry fee > 0) and the bid. **The top-up half is B20e**
(§1.7, its spec written here). No migration, no contract change, no new `ErrorCode`. Perf path (bids,
registrations, `app/entrypoints/api.py`): `make perf AB=main` required and owed.

## 1. What changes

### 1.1 The mechanism: in the process (D1 = (b))
The guard is a per-request check in the process that serves the request, on the process's own setting:

- `app/shared/config.py`: `paid_play_allowed(drop_env, *, safer_play_enabled) -> bool`, a pure function:
  `safer_play_enabled or drop_env in NOT_PRODUCTION`, with `NOT_PRODUCTION = ("dev", "test", "staging")`. Any other
  value is production (fail closed, as 0001's `TEST_CREDIT` guard). `Settings.paid_play_allowed` is that function on
  the process's `drop_env` and `safer_play_enabled`. `Settings.demo_money` uses the same `NOT_PRODUCTION` (same
  values, no behaviour change).
- The join's and the bid's routers pass `paid_play_allowed=settings_of(request).paid_play_allowed`, next to B20c's
  `safer_play=`.
- **The join** (`registrations.join(…, paid_play_allowed=)` → `_join_once`): False and a paid entry → 409
  `FLAG_OFF`, checked twice, as the paid flag is checked:
  - at the peek (step 1c), right after the paid-flag check, so `FLAG_OFF` keeps its place first in the 409 order
    and the refusal never touches the drop lock;
  - on the locked row's fee (`drop.entry_fee_santim`, right after `lock_for_registration`), the decider, so a fee
    that differs from the peek's can't slip through (no fee edit after publish exists today; the test makes the peek
    say 0).
  A free entry (fee 0) goes through: it moves no money and can't be bid on without paying (O36).
- **The bid** (`BidCommand.paid_play_allowed`): False → `FLAG_OFF` at the existing paid-flag pre-check (step 1),
  before any transaction: the missing or DRAFT drop's 404 first, then the rejection recorded under the key, exactly
  as a flag-off bid is today.
- **Both orders hold** because the check runs on every request and reads neither the flag row nor its cache: the
  setting off at the start and a paid flag switched on later by the migrator, and the flags on and a restart with
  the setting off.
- **The services' default is `True`** (allowed), with a structural test instead of a required keyword (D8): every
  `BidCommand(` and every `join(` call in `app/` must pass `paid_play_allowed=`, the readers of
  `PAID_BIDDING_ENABLED` in `app/modules` (outside `flags/` and `client_config/`) are pinned to the join and the bid,
  and so are the callers of `wallet.spend` (the only function that books `ENTRY_FEE_DEBIT` / `BID_DEBIT`). A new paid
  path fails that test until its author wires the guard.
  **After the security review (MAJOR 1):** the two spend sites refuse too (`_pay_entry`'s `paid_play_allowed` has no
  default; `_accept` re-checks the command), and the structural test works per function by AST: every function
  calling `spend` or reading `PAID_BIDDING_ENABLED` refuses unless allowed, and a `join` call is any that passes
  `may_retry=` (its required keyword).

**Why (b), not (a) or (c)** (the lead's recommendation, taken):
- The input is the process's own setting. Under (a) the database would only know it from that process's claim
  (spec scope 2's own words): it adds a second reader of the same fact, not a second source.
- Start-up already binds `DROP_ENV` to the `deployment` row: all four entrypoints call `assert_deployment_env` and
  refuse a missing row or a mismatch (`tests/integration/test_api_startup.py`). So a running process's `drop_env`
  is the row's.
- (a) costs migration 0021 on `ledger_entries`, new SQL text in the drop-locked transactions (`tx()`'s first
  statement or the bid's `_FIND`), a concurrency-clock review and every perf test at the gate (B13d), for a state
  production can't reach today (no money reaches production: `TEST_CREDIT` is refused there, top-ups are OFF).
- (c) adds (a)'s cost to (b) for the forgetting path, which the structural test closes for code in `app/`.
- **(a) is written down as the hardening a later task may take** (§5 risk 1): a per-transaction `set_config(…, true)`
  from the paid paths and a 0021 trigger refusing `BID_DEBIT` / `ENTRY_FEE_DEBIT` in production unless it says on.

### 1.2 Where the guard sits against replays (D4)
- **Join:** after the gate, the key lock and the key's replay (step 1) and after `ALREADY_JOINED` (1b). A stored
  201 replays (it moves nothing), an ACTIVE registration still answers 200 `ALREADY_JOINED`, a refused join stores
  nothing (no key, no registration, no ledger row, no counter, no outbox event), so a retry once safer play is on
  joins.
- **Bid:** at the paid-flag pre-check, before the key's lookup, as today's `FLAG_OFF`. `_record_rejection` stores
  `FLAG_OFF` under the key, or returns that key's stored decision if it has one (`ON CONFLICT DO NOTHING`, then the
  stored answer): a stored 201 replays, a stored `FLAG_OFF` stays that key's answer (a key's first decision is final,
  B06 D1). Nothing moves: no bid, no ledger row, no counter; the REJECTED `bid_attempts` row is written, as for a
  flag-off bid.

### 1.3 `/config` (D2): unchanged
`flags.paidBidding` / `flags.topup` keep reporting the rows. ADR-021 §1 and its Rejected list ("the guard written
into `/config`") decide it, and the contract already says "a write that a flag refuses answers 409 `FLAG_OFF`
whatever this says". The effective value would be a contract patch and an ADR change. **No contract change**
(0.13.23 stays); the join's and the bid's 409 `FLAG_OFF` are declared already.

### 1.4 The admin flag route (D3): none exists
No `PUT /admin/flags/{key}` exists (ADR-009's B18a amendment; flags switch only as the migrator, `tools/dev_flags.py`
dev/test only). Nothing to refuse. A §4 "No task yet" row (report §7): when TDD §11.2's two-admin flag route is
built, refuse a paid flag ON in production while safer play is off (a courtesy: the property rests on this guard),
409 `FLAG_OFF`.

### 1.5 Ops (D5)
- **At API start**, a process with `paid_play_allowed` False logs one WARNING `paid_play.off_at_start` (what it
  means: paid joins and bids answer 409 `FLAG_OFF`, ADR-021 §4), after `api_started` (`app/entrypoints/api.py`'s
  lifespan); not an admin-surface process, which serves no join or bid (security review m2). Not a refusal to start: production with safer play off and free-entry drops only is a valid state.
- **On each refusal by the guard** (the paid flag on, the guard refusing: the misconfiguration), one WARNING
  `paid_play.guard_refused` with `route` (`join` / `bid`) and `drop_id`. No user id, phone, key or token (rule 11).
  With the flag off the flag answers and nothing is logged (nothing is misconfigured).
- **Runbook** `docs/runbooks/paid-flags.md` (new, linked from the runbooks README): before a paid flag goes on in
  production, `SAFER_PLAY_ENABLED=true` on every API process and a restart (check each instance's start-up log for
  `paid_play.off_at_start`), then the flag; turning them off, the flag first. How you notice: the two log lines.

### 1.6 Docs
- ADR-021: an amendment "B20d: the guard's mechanism (29 Nov 2026)" (§1.1's answer and why, the replays, B20e).
- TDD §11.2: "B20d builds that guard" → what it does, B20e for the top-up half.
- READMEs: registrations, bids, flags (the guard next to the flag checks). `app/shared/config.py`'s comment on the
  setting. The services' docstrings (the join's steps 1c and 2, the bid's pre-check 1).

### 1.7 The split: B20e (D6)
`docs/tasks/B20e/spec.md` (written here), held with phase 2's top-ups: a new top-up order refused in production
while safer play is off; a replayed sheet (R9) never "allowed now" there; a webhook for an order telebirr has
already paid never refused (credit it or park it, the owner's money decision, B20e's); the spec's criterion 5 and the
top-up half of criterion 1. Until B20e, the property doesn't hold for top-ups: `TOPUP_ENABLED` stays OFF (phase 2),
and the BACKLOG §3 row becomes "B20e before `TOPUP_ENABLED` in production" (report §7).

## 2. Criteria → tests

The spec's criteria, its top-up parts moved to B20e.

| # | Criterion | Test(s) |
|---|---|---|
| C1 | Production, safer play off: a paid join and a bid answer 409 `FLAG_OFF` and leave no registration, ledger row, counter, bid, stored join key or outbox event (the bid's REJECTED attempt as for a flag-off bid), **in both orders** | `tests/integration/test_paid_play_guard.py::test_off_from_the_start_then_the_flag_switched_on`, `::test_flags_on_then_a_restart_with_safer_play_off` |
| C2 | Production, safer play on: unchanged (a paid join and a bid go through) | `::test_flags_on_then_a_restart_with_safer_play_off` (its first process), `::test_paid_play_goes_through[production-on]` |
| C3 | Staging and dev, safer play off, paid flags on: paid joins and bids work (the demo) | `::test_paid_play_goes_through[dev-off, staging-off]`; `tests/integration/test_safer_play_off.py` (test env, unchanged) |
| C4 | Unknown or unset counts as production; a process whose `DROP_ENV` disagrees with the row doesn't run | unit `tests/unit/test_b20d_paid_play_guard.py::test_production_fails_closed`, `::test_settings_property`, `::test_not_production_is_0001s_list`; `::test_startup_refuses_a_missing_or_disagreeing_deployment[missing, production]` (integration); `tests/integration/test_api_startup.py::test_refuses_db_of_another_env` (existing) |
| C5 | A free-entry join goes through in production while off | `::test_free_entry_join_goes_through` |
| C6 | Replays (D4): a join's stored 201 replays and `ALREADY_JOINED` answers; a bid's stored 201 and stored `FLAG_OFF` replay | `::test_flags_on_then_a_restart_with_safer_play_off`, `::test_a_refused_bid_key_keeps_its_answer` |
| C7 | The join's locked fee decides (a peek that says free can't let a paid entry through) | `::test_the_locked_fee_decides` |
| C8 | App code can't skip the guard (D8) | unit `::test_every_paid_call_in_app_passes_the_guard`, `::test_paid_readers_are_pinned` |
| C9 | Ops (D5): the start-up warning and the refusal line, with no personal data | `::test_refusal_logs_route_and_drop_only[flag_on, flag_off]`; unit `tests/unit/test_api_surface.py::test_a_process_warns_at_start_when_it_takes_no_paid_play` |
| C10 | Docs: ADR-021 amendment, TDD §11.2, runbook, READMEs; B20e's spec | the documents (report) |
| — | `make gate` and `make perf AB=main` | **owed** at the owner's word (report §5, §7) |

Integration tests run a production process as the test rig does (resources injected, so start-up's
`assert_deployment_env` isn't run there; C4 tests it on its own): the rig's validated test settings copied with
`drop_env` production (or staging/dev), `api_surface` public and the safer-play setting under test
(`Settings.model_copy`; a validated production `Settings` needs a real telebirr, an SMS gateway and production keys).
Players are made and funded in the database first (`tests/_bidders.make_bidders`), as the join and bid suites do.

## 3. Backlog rows (lead's TAKE)
- §4 `### B20d` row (the guard): this task; its top-up half → B20e (report §7).
- §3 "B20d before any production deploy with `PAID_BIDDING_ENABLED` or `TOPUP_ENABLED` on": done for
  `PAID_BIDDING_ENABLED`; the rest becomes "B20e before `TOPUP_ENABLED` in production" (report §7).
- §1 B20c row (fix `de5bfc9`, "No reviewer re-read it"): ledger-money and security-privacy re-read `de5bfc9` in this
  task's pass (D7, same files).
- Left: §3 B20c's owed `make gate DIFF=c6e974d..36af30a` / `make perf AB=788b43c`; §3 "Safer play decided again"
  (its "(B20d's guard …)" reads "B20d's and B20e's" at close); KYC; §4 B21h rows.

## 4. Gates and review panel
- At the owner's word (27 Nov): `make check` and the new and changed test files (`-o faulthandler_timeout=600`,
  output to a file). **Owed** (BACKLOG §3, report §7): `make gate` and `make perf AB=main` (the bid and join paths,
  the API's lifespan: one comparison and a boolean per request, no SQL, statement or round trip added).
- No new clock read or deadline in the tests (drops made by the helpers as the join and bid suites make them), so no
  `perf` mark and no `timed_in_verify` entry.
- Reviewers: **ledger-money** (nothing moves on a refusal, the order of `FLAG_OFF`, the locked fee; re-read
  `de5bfc9`), **security-privacy** (fail closed, both orders, the forgetting path and D8, the log lines; re-read
  `de5bfc9`). Not concurrency-clock: no lock, statement, transaction setting or clock change (the locked-fee check is
  a boolean on the row the join already holds). Not contract-keeper: no contract change.

## 5. Risks and doc conflicts
1. **No database backstop for this property under (b).** A future paid path that skips the guard would take money in
   production. Closed for `app/` code by C8's structural tests (the readers of the paid flag and the callers of
   `wallet.spend` are pinned). Hardening for later: §1.1's (a).
2. **The row is checked at start only.** A `deployment` row changed by the migrator under running processes isn't
   seen until they restart. That change is migrator-only and abnormal (the row is written once by 0001); (a) would
   see it.
3. **Until B20e, top-ups are outside the property.** `TOPUP_ENABLED` stays OFF in phase 2's hold; §3's row says so.
4. **Conflict 1 — the admin flag route.** Spec scope 1 and 4 and TDD §11.2 name a two-admin flag route; ADR-009's
   B18a amendment says none exists, and the code has none. Taken: nothing to refuse (§1.4), a §4 row for when it is
   built.
5. **Conflict 2 — the runbook.** Spec scope 5 says "the runbook says a production deploy needs safer play on before
   the paid flags (ADR-021 §5)"; no runbook says it, and ADR-021 Decision 5 is "decided again before real money".
   Taken: the runbook is written here (§1.5).
6. **Conflict 3 — "production wins when the two disagree"** (spec scope 1). A disagreement already stops start-up in
   all four entrypoints, which is stronger than a runtime preference; C4 rests on that check and its tests, not on
   new code. Within a running process `drop_env` is the row's (risk 2 aside).
7. **The services' default (D8)** differs from the lead's "required keyword, no default": a required keyword would
   change about 18 direct calls in 12 test files (the bid perf test and the join and bid concurrency suites among
   them) for the same protection in `app/` the structural test gives.

## 6. Decisions (the owner's standing approval, 27 Nov 2026: recommended answers taken)
| # | Decision | Answer |
|---|---|---|
| D1 | The mechanism | **(b) in the process** (§1.1); (a) written down as later hardening |
| D2 | `/config`'s paid flags in production while off | **The rows, unchanged** (ADR-021 §1); no contract change |
| D3 | The admin flag route's courtesy refusal | **None: no route exists**; a §4 row for when it is built (409 `FLAG_OFF`) |
| D4 | Where the guard sits against replays | **Join: after the key's replay and `ALREADY_JOINED`; bid: at the flag pre-check, the key's stored decision final** (§1.2) |
| D5 | Ops | **A start-up WARNING `paid_play.off_at_start`, a per-refusal WARNING `paid_play.guard_refused` (route, drop id), the runbook** (§1.5) |
| D6 | The split | **B20d: the join and the bid; B20e: the top-up half**, held with phase 2 (§1.7) |
| D7 | Fold B20c's §1 row (re-read `de5bfc9`) | **Yes**, in this task's ledger-money and security-privacy pass |
| D8 | The services' `paid_play_allowed` default | **`True`, with the structural test** (§1.1, risk 7) |
