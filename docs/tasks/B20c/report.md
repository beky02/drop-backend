# B20c report — safer play off (part 1)

Branch `task/B20c` from main `1f667b9` (contract 0.13.22 → **0.13.23**; no migration), in its own worktree alongside
B21i (merged first as `d0ecb7e`: `app/modules/invariants` and three test files, none of this branch's; no rebase
needed). Plan: `docs/tasks/B20c/plan.md` (auto-approved; the recommended answers under **the owner's standing
approval (27 Nov 2026)**, the split included). **The owner answered D1–D3 at the gate in this session (29 Nov 2026),
each with the recommended option.** Spec: `docs/tasks/B20c/spec.md`. Part 2, the production guard, is **B20d**
(`docs/tasks/B20d/spec.md`, written here).

## 1. What changed
- **The switch** (plan D5). `Settings.safer_play_enabled` (`SAFER_PLAY_ENABLED`, default off) is read by the
  routers with `settings_of(request)` and passed down as `safer_play`, default **True** below them (the protective
  side): `limits.assert_can_play`, `BidLimits.check_play`, `limits.charge_counters`, `wallet.spend`,
  `registrations.join` (→ `_join_once`, `_pay_entry`, both of which require it) and `BidCommand.safer_play`.
  Nothing in `app/` sets it to False (a test says so); the top-up's play gate keeps the default (D4).
- **While off** (`app/modules/limits/service.py`): `_check_play` answers `EXCLUDED` first, always, and `ON_BREAK`
  only while on. `charge_counters` charges the day and month rows exactly as before and runs `limit_check` (its input
  checks included); only its verdict waits for safer play, so nothing is given back and `LIMIT_REACHED_*` is never
  raised. The limits are still read (the snapshot), so **no round trip is added or removed** on the join or the bid.
- **The join and the bid** pass the setting to both join gates (1d and step 5), the bid's `check_play` and both
  `wallet.spend` calls. The bidder's own `you` now carries a break still running (`BidLimits.break_at`, plan D8; it was
  always null there), as `/me` and every other `you` do.
- **`PUT /me/limits` and `POST /me/break`** (`app/modules/limits/router.py`): while off, the rate limit → the key's
  lock (`lock_key_nowait`, 503 if busy) → a stored response replays (rule 5) → else **409 `FLAG_OFF`** ("safer play is
  switched off"). It never reaches `lock_limits` (which creates the `user_limits` row): nothing is written, stored or
  audited, and no row lock is taken. While on, today's order exactly.
- **Contract 0.13.23** (a patch: 0.13.0 announced it; contract-keeper confirmed). The six B20c marks go (the two 409s'
  `x-implemented: false` and the four `x-pending` entries); "Until B20c it is always on" goes; `/me/break`,
  `Me.breakUntil`, the bid's 409, `Config.flags.saferPlay`, the spend fields of `Limits` and `Wallet` ("may be above the
  limit while off"), the compliance pack's `responsible_play` rows and WS `you.breakUntil` say what holds while it is
  off (descriptions only: no shape, field or `ErrorCode` change). CHANGELOG with the frontend note (mocks included).
- **Docs:** TDD §11.2 gains the setting (what it turns off, what stays, its polarity, B20d), §5.2/§5.5's pseudo-code
  note it; PRD §7.2 ("Responsible play (off in phase 1)") and S7 take **the owner's draft A**, the status note a line;
  the limits (BACKLOG §4 B20c row 3's wording too), registrations, bids and wallet READMEs; `config.py`'s comment.
- **Tests:** the API test rig (`tests/_api.py` `api_settings`) runs with safer play **on** (plan D7: the limits,
  breaks, join and bid suites keep checking P5's rules); phase 1's off is tested where a test passes it. The two B22c
  break tests in `test_inbox_notices.py` run with both settings (D2).

## 2. Criteria ↔ evidence
| # | Criterion | Evidence |
|---|---|---|
| C1 | Off: a join on a break, and one over the daily limit, registers (201), is counted on the day and month, and books one `ENTRY_FEE_DEBIT` (a same-key replay books nothing more) | `test_safer_play_off.py::test_join_on_a_break_registers_and_counts[safer_off]`, `::test_join_over_the_limit_registers_and_counts[safer_off]`; `[safer_on]` shows `ON_BREAK` / `LIMIT_REACHED_DAILY` and nothing charged |
| C2 | The same for a bid; the bidder's `you` keeps its limit fields (spend above the limit shown as stored) and carries the running break, equal to `/me`'s | `::test_bid_on_a_break_is_accepted_and_counts`, `::test_bid_over_the_limit_is_accepted_and_counts` (both settings) |
| C3 | Off: `EXCLUDED` on the un-ticked join (1d), the locked join (step 5) and the bid; an un-ticked join on a break gets the tick's 409; `INSUFFICIENT_FUNDS` unchanged; a new top-up keeps `ON_BREAK` and `EXCLUDED` (D4) | `::test_excluded_still_answers_while_off`, `::test_an_unticked_join_on_a_break_asks_for_the_tick_while_off`, `::test_insufficient_funds_still_answers_while_off`; `test_topups_api.py::test_break_and_excluded_409_while_safer_play_off`; unit `test_b20c_safer_play.py` (5 tests) |
| C4 | Off: both routes answer 409 `FLAG_OFF` (`Problem`), nothing written (no `user_limits` row, key or audit; with it on the same queries find 1, 1, 1); a response stored while on replays, a new key gets the 409, a reused key with another body 422 | `::test_settings_routes_answer_flag_off_and_write_nothing` (both), `::test_a_response_stored_while_on_replays_while_off`; `tests/contract/test_b04_responses_match_contract.py::test_safer_play_off_bodies_match_contract` |
| C5 | On: nothing changes | the existing suites on the rig (now explicitly on), §3's runs; `test_inbox_notices.py` break tests `[safer_off]`/`[safer_on]` (D2) |
| C6 | Off: spend counted gives back whole: `charge_counters` over the limit charges both rows, raises nothing; each `give_back_counters` takes back its own charge, no clip or missing-row warning; a two-admin cancel refunds every debit exactly, the balance whole, the counters 0 | `::test_counters_count_over_the_limit_and_give_back_while_off`, `::test_a_cancel_gives_everything_back_while_off` |
| C7 | Contract 0.13.23, no B20c mark | `tools.contract_marks` (no B20c row), `test_b17_v2_contract.py::test_no_b20c_mark_left` and the updated C21/C28/C44 rows, `make check`'s drift |
| C8 | Only `/config` and the three routers read the setting; nothing sets `safer_play=False` | `test_client_config.py::test_who_reads_safer_play`, `::test_nothing_turns_safer_play_off_by_hand`; `test_config_api.py::test_config_says_safer_play_is_off_in_phase_1` (the deployment default over HTTP) |
| C9 | TDD §11.2 (+ §5.2/§5.5), PRD §7.2/S7 (D1), READMEs, row 3's wording, B20d's spec | the documents |

## 3. Runs
All on this worktree, `-o faulthandler_timeout=600`, outputs in the session's scratchpad; slow runs after the
handshake with B21i (and /pm's `make check` on main).
- `make check` on `60f6058` (the code): **3,963 passed**, 1 skipped, 3 xfailed (80 s); import-linter 6 kept.
- Slow batch 1 on `60f6058`, 11 files (`test_safer_play_off`, `test_inbox_notices`, `test_limits_api`,
  `test_break_api`, `test_limits`, `test_join_api`, `test_bids_api`, `test_join_tick`, `test_key_in_progress`,
  `test_consent_gate`, `test_idempotency`): **241 passed** (241 collected), exit 0.
- After the review fixes (`de5bfc9`): `make check` **3,964 passed**, 1 skipped, 3 xfailed (86 s), import-linter 6 kept; slow batch 2, 9 files (`test_safer_play_off`,
  `test_config_api`, `test_topups_api`, `test_b04_responses_match_contract`, `test_limits`, `test_limits_api`,
  `test_break_api`, `test_wallet_api`, `test_b09_responses_match_contract`): **153 passed** (153 collected), exit 0.
- `tools.timing_scan`: the new tests add no clock read or deadline of their own (no `perf` mark, no
  `timed_in_verify.py` entry).
- Machine: on AC power for the runs (8–16 %, charging); disk 19 GiB free (96 %). No timing judged.

## 4. Reviews
On `d4f12d6` (the docs commit; the code as at `60f6058`). Fixes in `de5bfc9`; no reviewer re-read them.
- **ledger-money:** 0 BLOCKER, 0 MAJOR, 3 MINOR, 7 NIT. Fixed: MINOR 1 (give-back clip detectable: the first
  give-back is checked, warnings captured), MINOR 2 (a two-admin cancel's refunds with the setting off), MINOR 3 (the
  off tests check the ledger rows and the balance); NIT 4 (`limit_check` always runs), 5 (the on branch shows the
  queries find 1/1/1), 6 (same-key replays while off), 8 (= contract MINOR 1), 9 (the spend fields may exceed the
  limit), 10 (plan's test file name, the README signature). Left: NIT 7 (`tools/seed.py` and `seed_drop.py` keep the
  default, so `make seed-drop` checks limits while the dev API doesn't: intended, plan D5).
- **contract-keeper:** 0, 0, 2 MINOR, 9 NIT; patch confirmed (0.13.0's breaking list announced it; precedents
  0.13.13–0.13.20). Fixed: MINOR 1 ("break or self-exclusion", ADR-021 §6, in `/me/break` and the CHANGELOG), MINOR 2
  (the off 409 checked against `Problem`); NITs 1 (the bidder's `you.breakUntil`, a WS description), 2 (a bid's stored
  decision replays), 3 (`Wallet`'s spend fields), 4 (the mocks' line), 5 ("Until B20c" asserted gone), 6 (the bid's
  409), 7 (`Config.flags.saferPlay`), 8 (the compliance pack's rows are 0 while off). Left: NIT 9 in part — the off
  path's 422 for a reused key is now tested; its 503 `KeyBusy` isn't (the key lock is the same first statement as on,
  which `test_key_in_progress` covers).
- **security-privacy:** 0 BLOCKER, **1 MAJOR**, 5 MINOR, 5 NIT. Fixed: **MAJOR 1** (`test_config_api.py` asserted
  `saferPlay: false` from the rig, which is now on: it follows the rig, and a new test pins `/config`'s phase-1
  default, off, over HTTP); m2 (the top-up's `ON_BREAK` with the setting off is tested; a structural test forbids
  `safer_play=False` in `app/`); m3, m4, m5 (the B20d spec: which source says production, with `drop_env`'s `"dev"`
  default; a per-transaction `SET LOCAL` only, never a session setting behind a pooler; replayed sheets, paid webhooks
  and replays); NIT 3 in part (the reused-key 422). Left: **m1** (until B20d, a production process with the setting
  off takes paid joins and bids with no limits or breaks; before B20c it enforced them): not taken as code — the
  owner's D3 (29 Nov 2026) holds production deploys with paid flags until B20d, money can't reach production today
  (`TEST_CREDIT` is refused there, top-ups are off), and the suggested stopgap (`safer_play or not demo_money`) would
  make production disagree with its own `/config` and contract; the blocker goes to BACKLOG §3 (§7). NIT 1 (count the
  breaks running on staging and dev before B20c reaches them, ADR-021 §6: §7, the owner's call), NIT 2 (no tooling sets
  `excluded_until`: §7 row), NIT 4 (`INSUFFICIENT_FUNDS` while off: now tested), NIT 5 (perf measures the on path:
  §5).
- No BLOCKER or MAJOR open.

## 5. Gates not run, owed
- **`make gate`** (at the owner's word, 27 Nov 2026): not run. `tests/_api.py` changed, so it will reach most slow
  tests through `ApiRig` (as B21e's did).
- **`make perf AB=main`** (required: the bid and join paths changed): not run. Python only: no SQL, statement or round
  trip added or removed on either path (the off path skips a comparison and the break branch). `test_bid_perf.py`
  builds `BidCommand` with the default (on), so perf measures the on path; phase 1 runs off, whose SQL is the same.
- `make verify`: at the owner's word only.

## 6. Deviations and follow-ups
- Beyond the scope's file list: `app/modules/wallet/service.py` (`spend(safer_play=)`, the lead's gap), `bids/you.py`
  (D8), `app/shared/config.py` (comment), `tests/_api.py` (D7), and tests outside the new files (§1).
- The contract also gained descriptions outside the six marks (§1), all wording.
- Follow-ups: B20d (the guard, a blocker before production with paid flags); the read-once nudge fix stays with
  BACKLOG §4 B20c row 2 for P5 (no break can start while off); an ops path to set `excluded_until` (§7).

## 7. Board changes for the merge
The project-lead's close (mode `close B20c`), returned as text against main `cf8ca01`: /pm applies it after the merge
(`<M>` = B20c's merge commit). It edited no file; the branch changes neither `BACKLOG.md` nor `README.md`. Totals:
BACKLOG +8 rows (§1 +1; §2 +1, the 0.13.23 sync; §3 +3; §4 +3: `### No task yet` ×2, `### B21h` ×1); `### B20c`'s
row 1 moves to a new `### B20d`, rows 2 and 3 removed (3 done here; 2 decided by D2, its rest a No-task-yet row);
4 rows edited (§1 B22c, §3 safer play, §3 B20b + B21g perf, §4 `ApiRig`). No new task (B20d's spec was written here).

**The dev database's running breaks** (security NIT 1, the lead's first ask): counted here on 29 Nov 2026, read-only
on the owner's `make dev` database (`drop`): **0 breaks and 0 exclusions running**. Staging's count stays for its
deploy (§3 row 4 below).

**Merge message:** `Merge task/B20c: safer play off (SAFER_PLAY_ENABLED, default off): a join and a bid check no
limit or break (EXCLUDED stays, spend still counted), PUT /me/limits and POST /me/break answer 409 FLAG_OFF and write
nothing; contract 0.13.23 (the six B20c marks gone), no migration; B20d's spec (the production guard) (make gate and
make perf AB=main owed at the owner's word)`

**BACKLOG §1.** Append after B21i's row, the last in §1:
```
- [ ] **B20c** — reviews on `d4f12d6` (the code as at `60f6058`): ledger-money 0 BLOCKER, 0 MAJOR, 3 MINOR, 7 NIT;
  contract-keeper 0, 0, 2 MINOR, 9 NIT (patch confirmed); security-privacy 0, 1 MAJOR, 5 MINOR, 5 NIT;
  concurrency-clock not on the panel (plan §4: no lock or clock change; the off branch of the settings routes takes
  fewer locks).
  - **Fix:** `de5bfc9`: ledger MINOR 1–3, NITs 4–6, 8–10; contract MINOR 1–2, NITs 1–8, NIT 9 in part (the
    reused-key 422); security MAJOR 1 (`test_config_api.py` followed the rig, now on; a new test pins `/config`'s
    phase-1 off over HTTP), MINOR 2–5 (3–5 written into B20d's spec), NIT 3 in part, NIT 4. No reviewer re-read it.
  - **Runs:** `make check` 3,963 passed on `60f6058`; slow batch 1 (11 files) 241 passed on `60f6058`; on `de5bfc9`
    `make check` 3,964 passed, slow batch 2 (9 files) 153 passed; `timing_scan`: no new clock read. No timing judged.
  - Merged `<M>`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
  - **Left:** security MINOR 1, the window until B20d (§3, the owner's D3); NIT 1, the running breaks (§3; dev: 0);
    NIT 2, no tool sets `excluded_until` (§4 No task yet); NIT 5, perf times the on path (§3's B20c row); contract
    NIT 9's rest with security NIT 3's, the off path's 503 (§4 B21h); ledger NIT 7, `tools/seed.py` and
    `seed_drop.py` keep the default (on), so `make seed-drop` checks limits while the dev API doesn't: intended
    (plan D5), no row
```
Edit in §1, the B22c row's tail: "Left: security MINOR 2 and concurrency NIT 3 = security NIT 6 (§4 B20c), concurrency
NIT 4 (§3), NIT 5 (§4 B20c)" → "Left: security MINOR 2 and concurrency NIT 3 = security NIT 6 (decided at B20c's gate,
D2: the read-once fix in §4 No task yet, P5), concurrency NIT 4 (§3), NIT 5 (done in B20c, `<M>`)".

**BACKLOG §2.** Append after the 0.13.22 row, the last in §2:
```
- [ ] drop-frontend syncs contract 0.13.23 (B20c, merged `<M>`, after B21e's 0.13.22; B21i changed no contract).
  Descriptions only: no field, shape, `ErrorCode` or golden change. **Mini-app**, while `flags.saferPlay` is false
  (everywhere today): `PUT /me/limits` and `POST /me/break` answer 409 `FLAG_OFF` and change nothing (a response
  stored with that key while it was on replays); a join and a bid never answer `ON_BREAK` or `LIMIT_REACHED_*` (a
  bid's stored decision still replays); `EXCLUDED` still answers. Spend is still counted: `Me.limits`', `Wallet`'s
  and `you`'s spend fields may be above the limit (don't show them while off; clamp a meter if you do). A break or
  self-exclusion taken while it was on no longer stops a join or a bid, and the bidder's `you` can carry
  `breakUntil`; a new top-up still answers `ON_BREAK` until it ends. Nothing to build (the screens wait behind
  `flags.saferPlay`, V11 with P5). **Mocks:** the two routes answer 409 `FLAG_OFF` while `flags.saferPlay` is
  false. Marks table: the six B20c rows go (two 409s, four pendings); no B20c mark left. Admin: none. No request
  answered. Deploy: the API alone, no migration; no production deploy with paid flags on until B20d (§3). Not told
  yet: /pm tells drop-frontend — B20c report §1, CHANGELOG 0.13.23 — before its mocks of the two routes are next
  used (assumed)
```

**BACKLOG §3.**
1. Append after B21i's row (the one starting "**B21i** (merged `d0ecb7e`)"):
```
- [ ] **B20c** (merged `<M>`): `make gate` and `make perf AB=main` owed at the owner's word (27 Nov 2026).
  - **Selection:** not counted (`make gate DRY=1` not run). Expected wide: `tests/_api.py`'s `api_settings` changed,
    so most slow tests are reached through `ApiRig` (as B21e's 146 of 166 files). Perf paths changed
    (`app/modules/bids`, `app/modules/registrations`); no migration.
  - **Gate command:** `make gate DIFF=<M>^1..<M>`, or the combined `make gate DIFF=c6e974d..<M>` (which also covers
    the rows from B21d's to B21i's).
  - **Perf is required** (the bid and join paths, B13): the perf tests the change reaches. Quote
    `test_bid_tx_p95_under_5ms_at_200_per_s`, `test_bid_http_p95_reported` and `test_join_wallet_wait.py`. It is
    Python only, with no statement or round trip added or removed on either path. Expected neutral, not measured.
    `test_bid_perf.py` builds `BidCommand` with the default (on), so it times the on path; phase 1 runs off on the
    same SQL (security-privacy NIT 5). The B20b + B21g row's `make perf AB=788b43c` on main after `<M>` measures
    B20c too (a neutral result closes this row); otherwise `make perf AB=<M>^1`.
  - **Ran instead:** see B20c's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, gate first and perf after, never side by side — B20c report
    §3, §5 — before the demo (assumed, as B21c's)
```
2. Append after the "Safer play decided again" row:
```
- [ ] **B20d before any production deploy with `PAID_BIDDING_ENABLED` or `TOPUP_ENABLED` on** (the owner, 29 Nov
  2026, B20c plan D3). Since B20c (`<M>`), a process with `SAFER_PLAY_ENABLED` off (the default) checks no limit or
  break on a paid join or bid (`EXCLUDED` only), and nothing refuses the paid flags in production until B20d's
  guard; before B20c, production enforced them. No money can reach production today (`TEST_CREDIT` is refused
  there, ADR-018; top-ups OFF, phase 2) — B20c security-privacy MINOR 1 (left), report §4 — before that deploy
```
3. Edit the "Safer play decided again" row: "(B20c's guard refuses the paid flags in production while it is off)" →
   "(B20d's guard refuses the paid flags in production while it is off)".
4. Append after the "**B21f, at its first staging deploy:**" row, before "B23e: the share previews":
```
- [ ] **B20c, before it reaches staging** (dev counted at B20c's close, 29 Nov 2026: 0 breaks, 0 exclusions
  running): `SELECT count(*) FROM user_limits WHERE break_until > now()` on staging before its deploy. If it isn't
  zero, tell the owner: with safer play off those breaks stop holding joins and bids (ADR-021 §6; nudges stay
  silent, plan D2) — B20c security-privacy NIT 1, report §4 — before B20c's first staging deploy
```
5. Edit the B20b + B21g perf row: after "otherwise `make perf AB=e1ad723^1` isolates it", add "; on main after `<M>`
   it measures B20c's join and bid change too (B20c's row below)".

**BACKLOG §4.**
1. Replace `### B20c` and its three rows with this, in the same place (after `### tools/selection.py`, before
   `### B21h`):
```
### B20d

- [ ] The safer-play guard, **production only** (the owner, 25 Nov 2026): production refuses `PAID_BIDDING_ENABLED`
  / `TOPUP_ENABLED` while safer play is off; staging keeps the paid flags on with demo money. It must hold a
  property: in production (fail closed: a deployment not known to be dev, test or staging), a process whose setting
  is off takes no entry fee, bid or top-up, whatever the flag rows say and whichever changed first; a check at
  startup alone or at the flag switch alone doesn't hold it (B20d's plan picks the mechanism, its spec scope 2);
  tests for both orders — B17 plan D4, ADR-021 Decision 4, B17a security-privacy, plan §5 conflict 13; B20c plan
  D3 and D10, security-privacy MINOR 1 (left), MINOR 3–5 in the spec — B20d (`docs/tasks/B20d/spec.md`)
```
2. Under `### No task yet`, append after the "015: the reality-check flag" row:
```
- [ ] When safer play comes back on (P5): read the restricted set once per reminder chunk and pass it to
  `service.queue` (today `inbox.nudge_recipients` and `queue` each read it; a break between the two reads gives
  DROP_STARTING with no SMS). Not reachable while it is off: no break can start (`POST /me/break` answers 409
  `FLAG_OFF`). Nudges stay silent on a break or an exclusion whatever the setting (the owner, 29 Nov 2026, B20c
  plan D2) — B22c security-privacy MINOR 2, concurrency-clock NIT 3 / security NIT 6; B20c plan §3 — with P5,
  before safer play is turned on (§3)
- [ ] No tool sets `user_limits.excluded_until` (`app/modules/limits/README.md`: ops-imposed, no endpoint sets it).
  Since B20c an exclusion is the only thing that stops a player's joins and bids while safer play is off (phase 1),
  so a request to stop a player has no path but hand SQL. The owner's call: a runbook SQL (who runs it, its audit
  row) or a two-admin route (V14, a contract change) — B20c security-privacy NIT 2 (left), report §6 — before the
  pilot (assumed: real players)
```
3. Under `### B21h`, append:
```
- [ ] With safer play off, a same-key repeat on `PUT /me/limits` or `POST /me/break` while the first holds its key
  answers 503 `KeyBusy` (the key lock is the off branch's first statement, as when on): untested. Add an off case
  to `tests/concurrency/test_key_in_progress.py` beside B21h's new cases — B20c contract-keeper NIT 9 and
  security-privacy NIT 3 (left in part) — optional, with B21h
```
4. Edit the `### tools/selection.py` `ApiRig` row: at its end, after `B16a report "Gates")`, add "; B20c changed
   `tests/_api.py`'s `api_settings`: its owed gate (§3) will show the reach".

**README "## Next up"** (replaces main's section):
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 29 Nov 2026, main `<M>` (contract 0.13.23, migration head 0020; next 0021). M1 left: B16b (the sender
ID). M2: B26b (V14). M3: B22b, B25 (V14); B23b, B23c. Before production with paid flags: B20d.

- **In flight:** none
- **Next:** [B20d](B20d/spec.md) part 1 — the production guard on the paid join and the bid (M, ~2 h + gates; perf,
  every perf test if 0021). L as written: its `scope` splits off the top-up half (B20e, held with phase 2).
- **Then:** [B22b](B22b/spec.md) — Me, My drops, request 021 (L: split at its scope; perf); [B21h](B21h/spec.md) —
  020 in full (auth now; the leave after the perf on main; the top-up after D1).
- **Alongside, own session:** none. B20d may take 0021 and patch `/config`; B21h shares the join's file; B22b and
  B21h change the contract; B16b waits on the sender ID.
- **Your asks:** one quiet slot: `make gate DIFF=c6e974d..<M>`, then `make perf AB=788b43c` (B20c's perf inside;
  B21h's leave waits on it); B20d's split and plan; B21h's D1; rule 2, PRD wording; `endedAt`; join burst; KYC; `.env`.
- **Owed before launch:** §3 — demo: gates B21d…B20c, perf B20b…B20c, full verify, rule 2/11, PRD, B27b's `make
  dev`; staging: deploys, 0017, 0020, break count; paid production: B20d; pilot: B18 A/B, B21a knee, KYC; launch: B12.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.23 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22 the 503 at once; 0.13.23 the mocks); V5 → B21's deploy; V14 → B26b, B25; sender ID → B16b; 022 → B23c.
```

**Drift the close found:** B20c's spec read "Proposed; its plan gate is to come" (fixed in this commit: its status
line says part 1 is built here); §3's safer-play row and §1's B22c row (fixed by the block above). `make board`
couldn't read drop-frontend's contract requests from this worktree (`DROP_FRONTEND_DIR` unset).

## Next up
**Next:** B20d part 1, the production guard on the paid join and the bid (M if the plan keeps it in the process; L
with migration 0021), `/task B20d`. **Then:** B22b (request 021), B21h (020 in full).
