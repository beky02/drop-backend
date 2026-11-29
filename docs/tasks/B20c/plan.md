# B20c plan — safer play off (part 1)

**auto-approved** (chain mode, /pm). The recommended answers below are taken under **the owner's standing approval
(27 Nov 2026)**, "Yeah lets accept there recommendations", the split included. **D1, D2 and D3 are the owner's**,
asked at this gate in this session: **answered 29 Nov 2026, each with the recommended option** (§6).

Scope from the project-lead (`scope B20c`, 29 Nov 2026): READY TO PLAN yes, M (~2 h + gates). Part 1 of 2: the
setting's effects (ADR-021 §3). Part 2 is **B20d**, the production guard (ADR-021 §4), its spec written here
(`docs/tasks/B20d/spec.md`). No migration, no golden change, no new `ErrorCode`. Contract: patch **0.13.23** (after
B21e's 0.13.22). Perf path (bids, registrations): `make perf AB=main` owed. Parallel with B21i (its own worktree:
`app/modules/invariants/` and its tests); no file shared but `tests/meta/timed_in_verify.py`, which this task
doesn't touch.

The spec has no numbered criteria; §2 writes them from its Scope bullets 1 and 3 (the lead's draft, refined).

## 1. What changes

### 1.1 Where the switch lives (D5)
`SAFER_PLAY_ENABLED` is `Settings.safer_play_enabled` (a deployment setting, default false, ADR-021 §1): no
`feature_flags` row, no database refusal. The routers read it with `settings_of(request)` and pass it down, as every
other per-deployment value is passed (never `get_settings()`: tests build their own `Settings`). Below the routers
it is a keyword `safer_play: bool`, **default `True`** (the protective side: limits and breaks checked) on
`limits.assert_can_play`, `BidLimits.check_play`, `limits.charge_counters`, `wallet.spend`, `registrations.join`
and `BidCommand`. So the top-up's `assert_can_play` call stays as it is (D4), `tools/seed.py` and the tests that call
the services directly keep today's behaviour, and the API's routers are the only places that turn it off.

### 1.2 The checks while off (spec scope 1; criteria 1–3)
`app/modules/limits/service.py`:
- `_check_play(…, *, safer_play)`: `EXCLUDED` first, always; `ON_BREAK` only when `safer_play`.
- `assert_can_play(conn, user_id, now, *, safer_play=True)` and `BidLimits.check_play(now, *, safer_play=True)`
  pass it on. New `BidLimits.break_at(now)`: the break still running at `now` (None if none), for the bidder's `you`
  (D8).
- `charge_counters(…, *, limits=None, safer_play=True)`: **the same charge either way** (one statement locks or
  creates the day and month rows and adds the amount, ADR-021 §3: spend is still counted); only the verdict is
  skipped while off, so it never gives the charge back and never raises `LIMIT_REACHED_*`. The limits are still read
  (the snapshot carries them for the bid's `you`): no round trip is added or removed on either path.
- `restricted_user_ids`' docstring (BACKLOG §4 B20c row 3): who is on a break or excluded, for the incentives and
  nudges that stop then (the free-token grant, B10 marketing, and since B22c the T−15 reminder, DROP_STARTING and
  OUTBID), **whatever the safer-play setting says** (D2).

`app/modules/wallet/service.py`: `spend(…, *, safer_play=True)` passes it to `charge_counters`. Nothing else in the
wallet changes (the ledger row, the balance, the savepoint and the refusal order are as they are).

`app/modules/registrations/service.py`: `join(…, safer_play=True)` → `_join_once` → both `assert_can_play` calls
(the pre-lock 1d check and step 5) and `_pay_entry`'s `spend`. `router.py` passes
`settings_of(request).safer_play_enabled`.

`app/modules/bids/service.py`: `BidCommand.safer_play: bool = True` (a field with a default, after `sent_hash`);
`limits.check_play(now, safer_play=cmd.safer_play)`; `_accept` passes it to `spend` and the break still running to
`bidder_you` (D8). `router.py` sets it from the settings. `bids/you.py`: `bidder_you(…, break_until)`.

### 1.3 The two settings routes while off (spec scope 1; criterion 4; D6)
`app/modules/limits/router.py`, `PUT /me/limits` and `POST /me/break`:
- Off: rate limit (as today) → transaction → `lock_key_nowait` (B21e) → **the replay** (a response stored while the
  setting was on replays, rule 5) → **409 `FLAG_OFF`** ("safer play is switched off"). It never reaches
  `lock_limits`, which creates the `user_limits` row when it is missing: a refused request writes nothing (no
  `user_limits` row, no stored key, no audit row) and takes no row lock.
- On: today's order exactly (key → `lock_limits` → replay → change → store → audit). One private helper,
  `_switched_off(conn, user_id, key, req_hash)`, holds the off branch for both routes.
- The 422 for a bad body or a missing key and the 401/403 come first, as today (FastAPI's dependencies and the
  body's validation run before the handler).

### 1.4 The contract (spec scope 3; criterion 6; D11) → 0.13.23, a patch
The contract's own rule ("each task removes its marks in a patch bump"), the 409s already declared, `FLAG_OFF` an
existing code, and the precedents 0.13.18 and 0.13.20 (contract-keeper to confirm). **Six** marks go:
`x-implemented: false` + `x-task: B20c` on the 409s of `PUT /me/limits` and `POST /me/break`, and the four
`x-pending` B20c entries (the two routes, the join, the bid). Also: "Until B20c it is always on." (twice) goes; the
break's "While it lasts, join, bid and a new top-up return 409 `ON_BREAK`" and `Me.breakUntil` say that join and bid
don't while safer play is off (a new top-up still does, D4); the 409s' descriptions say a response stored while it
was on still replays. `contracts/CHANGELOG.md` 0.13.23 with the frontend note (the screens are hidden already, V11;
sync 0.13.23: the B20c rows leave the marks table). WS: none (the `you` description already says "The limit fields
stay while safer play is off").

### 1.5 Docs (criterion 7)
- TDD §11.2 gains the setting (a paragraph after the phone login's: what it turns off, what stays, its polarity,
  B20d's guard). §5.2 and §5.5's pseudo-code get "(not while `SAFER_PLAY_ENABLED` is off: EXCLUDED only; spend still
  counted)" on their limit and break lines (conflict 3).
- PRD §7.2 and S7: **the owner's wording** (D1); the PRD's status note gains a line.
- READMEs: limits (the switch, row 3's wording at line 25), registrations, bids, wallet. `app/shared/config.py`'s
  comment on the setting. `docs/v2-joint-plan.md` isn't changed (its text is the agreement).

### 1.6 Tests (criterion 5; D7)
- **The API test rig runs with safer play on** (`tests/_api.py` `api_settings`: `safer_play_enabled=True` unless a
  test passes it): the existing limit, break, join and bid suites (about 20 files) check P5's behaviour, as they did,
  and stay meaningful; a phase-1 test passes `safer_play_enabled=False`. The processes started from the environment
  (`tests/_stack.py`) keep the deployment default, off.
- `tests/integration/test_inbox_notices.py::test_no_reminder_on_a_break_or_an_exclusion` asserts the rig is off
  today; it becomes parametrised over both settings (D2's answer, if yes).
- `tests/unit/test_client_config.py::test_only_config_reads_safer_play` becomes `test_who_reads_safer_play`: the
  config, the limits, registrations and bids routers, and `app/shared/config.py`.
- `tests/contract/test_b17_v2_contract.py`: its B20c expectations (lines 136, 159, 278–281, 487, 511) follow the
  marks' removal.

## 2. Criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| C1 | While off, a join by a player on a break, and a join that takes today's spend over the daily limit, registers (201), and its fee is counted on the Addis day and month | `tests/integration/test_safer_play_off.py::test_join_on_a_break_registers_and_counts`, `::test_join_over_the_limit_registers_and_counts` |
| C2 | The same for a bid (201, counted); the bidder's `you` keeps its limit fields and shows the break still running | `::test_bid_on_a_break_is_accepted_and_counts`, `::test_bid_over_the_limit_is_accepted_and_counts` |
| C3 | While off, `EXCLUDED` still answers on join (both checks: an un-ticked join and the locked one) and bid | `::test_excluded_still_answers_while_off`; unit `tests/unit/test_b20c_safer_play.py::test_play_gate_keeps_the_exclusion_while_off` |
| C4 | While off, `PUT /me/limits` and `POST /me/break` answer 409 `FLAG_OFF` (problem+json) and write nothing: no `user_limits` row, no stored key, no audit row; a response stored while it was on replays | `::test_settings_routes_answer_flag_off_and_write_nothing`, `::test_a_response_stored_while_on_replays_while_off` |
| C5 | While on, nothing changes | the existing suites on the rig (now explicitly on): `test_limits.py`, `test_limits_api.py`, `test_break_api.py`, `test_join_api.py`, `test_bids_api.py`, `test_join_tick.py`, `test_key_in_progress.py`, …; unit `test_b20c_safer_play.py::test_play_gate_checks_the_break_while_on`; `test_inbox_notices.py::test_no_reminder_on_a_break_or_an_exclusion[on/off]` |
| C6 | Spend counted while off gives back on a refund: `charge_counters(safer_play=False)` over the limit charges both rows in full, raises nothing, and `give_back_counters` takes it back to 0 (no `give_back_missing_counter`, no clip) | `::test_counters_count_over_the_limit_and_give_back_while_off` |
| C7 | Contract 0.13.23, CHANGELOG, no B20c mark left (`tools.contract_marks`) | `tests/contract/test_b17_v2_contract.py` (updated), `tests/unit/test_contract_marks.py`, `make check`'s drift |
| C8 | Only the routers read the setting below `/config` | `tests/unit/test_client_config.py::test_who_reads_safer_play` |
| C9 | TDD §11.2 (+ §5.2/§5.5 notes), PRD §7.2/S7 (D1), READMEs, row 3's wording; B20d's spec | documents (report) |

## 3. Backlog rows (lead's TAKE)
- §4 B20c row 2 (nudges and breaks while off): D2, the owner's. If yes (recommended): no notifications code; the
  read-once-per-chunk fix stays with the row for P5 (while off no break can start, so no break can come between the
  two reads).
- §4 B20c row 3 (`restricted_user_ids`' docstring, limits README:25): done here.
- Left: §4 B20c row 1 (the guard) → B20d; request 015 (reality check) stays parked with P5.

## 4. Gates and review panel
- At the owner's word (27 Nov): `make check` and the new and changed test files
  (`-o faulthandler_timeout=600`, output to a file), slow runs one session at a time with B21i (the handshake).
  **Owed** (BACKLOG §3, in the report's board changes): `make gate` and `make perf AB=main` (the bid and join paths:
  Python-only, no SQL or round trip added).
- Reviewers: **ledger-money** (spend still counted, give-back, `wallet.spend`'s keyword), **contract-keeper**
  (0.13.23, six marks, CHANGELOG), **security-privacy** (a setting that turns protections off, the 409 order, the
  window before B20d). Not concurrency-clock: no lock or clock changes (the off branch of the settings routes takes
  fewer locks; the on branch is unchanged).

## 5. Risks and doc conflicts
1. **PRD §7.2 "(on by default)" and S7 vs ADR-021 §3** (off in phase 1). ADR-021 says it replaces them until B20
   rewrites them; the wording is the owner's (D1).
2. **Top-ups and an older break while off.** ADR-021 §3 names joins and bids only; the contract (`/me/break`,
   `Me.breakUntil`, the top-up's 409) says a new top-up answers `ON_BREAK`, and no B20c mark is on the top-up.
   Kept (D4): the contract text says so.
3. **TDD §5.2/§5.5 pseudo-code** always checks limits and breaks; ADR-021 §3 (the owner's, accepted) says not while
   off. Resolved by a note in each, not a rewrite.
4. **The window before B20d** (security): once this merges, a production process with safer play off has no limits
   or breaks, and nothing refuses the paid flags until B20d. Before B20c, the code ignored the setting, so production
   enforced them. D3 (the owner's).
5. Money: skipping `charge_counters` while off (instead of its verdict) would lose the spend history and make
   refunds clip; C6 and the counters in C1/C2 hold it.
6. A refused settings request must not create the `user_limits` row (§1.3; C4 checks the table).

## 6. Decisions
| # | Decision | Answer |
|---|---|---|
| D1 | PRD §7.2 and S7's wording | **The owner (29 Nov 2026): draft A as written.** §7.2 is retitled "Responsible play (off in phase 1)" and gains the phase-1 paragraph (what's off, spend still counted, back before real money or when Ethio Telecom asks, what stays on); the limits, reality-check and break bullets say "(when safer play is on)"; S7 says "(hidden while safer play is off, phase 1)" |
| D2 | Nudges (T−15 reminder, DROP_STARTING, OUTBID) stay withheld from a player on a break while safer play is off? | **The owner (29 Nov 2026): yes, they stay silent.** No notifications code; the reminder test runs with both settings; §4 B20c row 2's read-once fix stays for P5 |
| D3 | No production deploy with paid flags on between B20c and B20d? | **The owner (29 Nov 2026): confirmed, B20d first.** A BACKLOG §3 row records B20d as a blocker before any production deploy (the report's board changes) |
| D4 | A new top-up still answers `ON_BREAK` for an older break while off | Recommended, taken: unchanged (the contract says so; top-ups are phase 2) |
| D5 | The switch from the routers, protective default `True` below | Recommended, taken (§1.1) |
| D6 | Settings routes while off: key → replay → 409, never `lock_limits` | Recommended, taken (§1.3) |
| D7 | The API test rig runs with safer play on; phase-1 tests pass off | Recommended, taken (§1.6) |
| D8 | The bidder's `you` shows a break still running (as the other `you`s do) | Recommended, taken |
| D9 | Spend counted the same while off; the limits still read (no round-trip change) | Recommended, taken |
| D10 | The split: the production guard is B20d (spec written here) | Recommended, taken (the pick) |
| D11 | Contract patch 0.13.23 | Recommended, taken (§1.4) |
