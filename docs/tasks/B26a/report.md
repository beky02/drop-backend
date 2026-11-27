# B26a report — the clock without a hard stop, and "Last call" in the defaults

Branch `task/B26a` from main `820bbeb`, with main merged in three times (`0880ce6`: B19b, 0.13.9; `c73eab4`: B23a,
0.13.10; `1eb6b25`: main `cf43158`, B23a's board); contract 0.13.9 → **0.13.11** (B23a took 0.13.10 first),
migration head 0015 → **0016**; worktree `b26a-8ff4c7`. Chain mode, started by /pm, alongside B19b and then B23a
(both merged first). The owner answered the plan gate's two asks on 27 Nov 2026,
**"Yes A"**: the golden diff as shown, the hard-stop CHECK dropped, no replacement guard. Every other answer is the
recommended one, under the owner's standing approval (plan §6.2).

## 1. What changed

- **The clock (`app/core`, tests first):** `core.clock.hard_stop` and `DEFAULT_MAX_DURATION_S` are gone.
  `start_deadline(started, phases)` = the first reset; `new_deadline(…)` = `max(current, now + reset)` (`now <
  current` still a precondition: a late bid is TOO_LATE before it); `resume_deadline(…)` = `now + max(left, reset)`,
  uncapped; `next_phase_at(…)` = the next boundary, or None with no later phase. `core.lifecycle.phase_soon` /
  `phase_soon_due_at` and `core.live.snapshot_clock` take no `max_duration_s`, so a boundary past 3 h is announced
  and shown. `core.schedule.MIN_RESET_S` 30 → 10 (`validate_phases(…, max_duration_s | None)` unchanged; the
  rule's code keeps its name `RESET_BELOW_30S`).
- **The defaults:** `core.clock.DEFAULT_PHASES` and `app/shared/config.py`'s `DEFAULT_DROP_PHASES` end in Last
  call, `Phase(3600, 10)` / LAST, so `GET /config` `defaultDrop.phases` has five (checked at start-up as before).
- **The callers:** `lifecycle/service.py` (start, resume, `phase.soon`, the due-work sweep),
  `bids/service.py:269` (and line 8's comment: B16e security N1), `live/snapshot.py`, `tools/seed.py` (its three
  calls; its insert leaves `max_duration_s` to the column default), and one line of `drops/service.py` (the 422
  message "a reset must be at least 10 s"; B19b told first — it never touched that file).
- **Migration 0016** (`0016_no_hard_stop`): a `DO` block checks that `drops_check1` is 0001's hard-stop CHECK
  (Postgres's name for it, the second unnamed CHECK over several columns; it names `max_duration_s` and
  `deadline_at`), else refuses; then `ALTER TABLE drops DROP CONSTRAINT drops_check1`, and a comment on
  `drops.max_duration_s` (kept `NOT NULL DEFAULT 10800`, stored, unused). No dynamic SQL, so `tools/selection.py`
  reads it. It refuses while a drop is LIVE or PAUSED, both ways (as 0015). The downgrade refuses over a drop
  that ran past its old stop, then restores the CHECK under the same name, VALID. Deploy: between drops, the
  migration, then the code, with no mixed versions while a drop runs.
- **Golden (the owner's yes):** `tools/gen_golden.py` without the stop and with five default phases;
  `clock_cases.csv`, `phase_cases.csv`, `resume_cases.csv` regenerated. The hash cases keep their four phases
  (`HASH_CASE_PHASES`, and `tests/golden/_golden.py` for the backend's hash tests), so `hash_chain_cases.csv` and
  `daily_root_cases.csv` are byte-identical.
- **Contract 0.13.11 (patch):** the B26 `x-pending` on the lifecycle command (resume uncapped), `Config.defaultDrop`
  (five phases) and WS `resumed` removed; `Phase.resetS` "at least 10 s"; `AdminDropCreate`'s 10 s; the rest of B26's
  marks retagged **B26b** (`Phase.kind`, WS `phase.kind`, `DropDetail.maxDurationS`, `AdminDropCreate`,
  `AdminDropCreate.maxDurationS`); "until B26 / safety stop" wording gone from `paused`, `resumed` and the admin
  texts. CHANGELOG 0.13.11 with the drop-frontend sync (golden, the hash-chain pinning, marks), deploy order and
  marks. `test_b17_v2_contract.py` C14/C16 → B26b, `test_no_b26_mark_left`.
- **Docs:** specs for B26a and B26b (B26's spec: the split, Gates → `make gate`); PRD §1.1, §4.1 rule 5, §4.3
  (the table gains Last call; the safety stop and the 30 s minimum go), §8 and its status note; TDD §3.2, §4, §5.1,
  §5.3; ADR-020 "As built (B26a)"; ADR-008's note; the core, lifecycle and client_config READMEs.

## 2. Criteria ↔ evidence

Runs on 27 Nov 2026, this Mac: **on battery (35 %), load 10–15** (drop-frontend's Playwright run), 20 GiB free;
the slow files after the handshake with B23a (idle, no slow runs planned).

- **On the final code (`486945e`, after the review fixes and main `cf43158`):** `make check` **green** — ruff,
  format, mypy, `3394 passed, 1 skipped, 2370 deselected, 5 xfailed` (properties at 100 examples), import-linter 6
  kept; `make golden` clean; `python -m tools.contract_drift` OK (B26b 5 marks, no B26); `pytest tests/contract -m
  "not slow"` green; `tests/property` at 500 examples green; `test_b26_migration.py` + `test_migrations.py`
  **18 passed** (the new refusals included). The other nine slow files below weren't re-run after the review
  fixes: since that run only 0016, its test, the property test and text changed (no code they reach).
- Earlier, on `c8695f6`: `make check` green (3334 passed).
- `make golden`: **clean** (no diff after regenerating; `hash_chain_cases.csv`, `daily_root_cases.csv` and the
  other three CSVs untouched by the branch: `git diff main -- contracts/golden` lists only the three).
- Property tests at 500 examples (`uv run pytest tests/property`): **green**, 24 s.
- Slow files (Testcontainers, no coverage): `test_b26_migration`, `test_engine_lifecycle`, `test_bids_api`,
  `test_admin_drops_api`, `test_admin_lifecycle_api`, `test_b15_clock_step`, `test_ledger_constraints`,
  `test_migrations`, `test_drops_api`, contract `test_b07_…`, `test_b09_…`: **290 passed, 2 failed** in 4 min 17 s —
  both failures `test_b26_migration`'s clean-up (`TRUNCATE` hit the append-only trigger on `bids`; the bodies had
  passed), fixed with test_b19_migration's `replica` role (`c8695f6`) and the file re-run: **7 passed**.

| # | Criterion | Evidence |
|---|---|---|
| 1 | A bid's deadline is `max(current, now + reset)`, uncapped past the old 3 h | `test_clock.py::test_new_deadline_resets_and_extends`, `::test_no_hard_stop_past_three_hours`, `::test_no_hard_stop_left_in_core`; golden `clock_cases.csv` (`no_hard_stop`, `no_hard_stop_after_pause`: 10 805 000 / 11 405 000, past the old stops); `test_reference_parity.py::test_parity_new_deadline` (a day of live time) |
| 2 | A bid never shortens the clock (property) | `test_clock_props.py::test_deadline_never_decreases`, `::test_bid_buys_the_full_reset` (exactly `max(before, now + reset)`; labels "past the old 3 h stop"); `test_bidding_props.py` |
| 3 | Start = the first reset; resume = `now + max(left, reset)`, uncapped | `test_clock.py::test_start_deadline`, `::test_resume_is_not_capped_past_three_hours`, `::test_resume_keeps_a_long_time_left`; golden `resume_cases.csv` (`no_cap_at_old_stop` 10 910 000 > the old 10 905 000, `no_cap_after_earlier_pauses`, `last_call_full_reset`, `final_frozen_before_last_call`); `test_lifecycle_props.py::test_resume_never_loses_time` (exact, 6 h of live time); `test_admin_lifecycle_api.py` (the resume through two admins) |
| 4 | Every drop ends: core's refusals (NO_BIDS_LEFT, ALREADY_LEADING) end it within a step budget, ≤ 10 bids per registration however long they bid; live time at close ≤ (1 + bids + resumes) × longest reset; the deadline never decreases through bids and resumes; `close_check` CLOSE at the deadline | new `tests/property/test_b26_every_drop_ends.py` (500 examples, `hypothesis.target` on the live time, an `@example` of ~30 h; pauses on the first pass) |
| 5 | A phase past the old stop is announced and shown | `test_lifecycle.py::test_phase_soon_past_three_hours`, `::test_last_call_is_announced_and_then_nothing`; `test_live.py::test_next_phase_past_three_hours_is_shown`, `::test_live_in_the_final_phase_shows_last_call_next`; `test_lifecycle_props.py::test_phase_soon_announces_each_boundary_once_and_60s_ahead`; `test_engine_lifecycle.py::test_phase_soon_past_three_hours` (4 h boundary, `phase.soon` sent) |
| 6 | The engine doesn't close at the stored `max_duration_s` | `test_engine_lifecycle.py::test_no_close_at_max_duration` (3 s stored, 60 s reset: start + 60 s, the bid + 60 s, `close_due` NOT closed) |
| 7 | 10 s minimum reset: 9 refused, 10 accepted (core, admin create, start-up) | `test_schedule.py` (constants, `(0, 9)` refused, `(0, 10)` and a 10 s Last call OK), `test_schedule_props.py`; `test_client_config.py` (a 9 s default refused); `test_admin_drops_api.py::test_create_phase_rules_422[reset_below_10s]`, `::test_create_reset_minimum_is_10_s` (422 "a reset must be at least 10 s"; a 10 s Last call created, 201) |
| 8 | Five default phases (core, `/config`) | `test_clock.py::test_default_phases_end_in_last_call`; `test_client_config.py::test_defaults_are_todays_terms`; golden `test_phase_cases.py::test_declared_phases_are_the_core_defaults`; `test_reference_parity.py::test_core_defaults_match_reference` |
| 9 | 0016: a deadline past the old stop is stored; no CHECK names the stop; the column kept and commented; refuses unless `drops_check1` is the stop; refuses while a drop is LIVE or PAUSED, both ways; the downgrade refuses over a drop past its old stop and restores `drops_check1` VALID (new rows and updates checked); up again | `test_b26_migration.py` (9 tests); `test_migrations.py` (head, base, round trip); `test_ledger_constraints.py`'s old backstop test removed (its flip is `test_a_deadline_past_the_old_stop_is_stored`) |
| 10 | The bid path writes a deadline past the old stop | `test_bids_api.py::test_deadline_not_capped_past_three_hours` (a full 30 s at 179:55, past the stop, stored as sent) |
| 11 | Golden clean; hash cases unchanged | `make golden`; `test_hash_chain_cases.py`, `test_hashchain.py::test_canonical_strings_are_pinned`, `test_hashchain_verify.py` on `HASH_CASE_PHASES` |
| 12 | Contract: B26 marks built here removed, the rest B26b; CHANGELOG 0.13.11 | `test_b17_v2_contract.py` (C14, C16, `test_no_b26_mark_left`, `test_changelog_lists_every_mark`); `python -m tools.contract_drift`: OK (marks: B26b 5, no B26); `python -m tools.contract_marks` |

## 3. Reviews

Both on `abc2b3d` (before the merge of B23a), read-only; fixes in `c73eab4`, `29a567b`, `486945e`. No reviewer
re-read the fixes; the checks in §2 ran on them.

**contract-keeper: 0 BLOCKER, 1 MAJOR, 3 MINOR, 8 NIT** — the contract and the server agree, every mark is right,
the golden files are clean, a patch bump is right (0.13.0 announced all of it).
- **M1** drop-frontend's next sync (F23b, "to drop-backend's main") would pull the golden patch and fail outside its
  scope → **fixed**: the CHANGELOG says a sync that stops at 0.13.10 takes `b35ab73` (`CONTRACTS_SRC`), or ships
  with F37; drop-frontend told (§7).
- **m1** `contracts/README.md` said the hash case's phases are "the defaults" → **fixed** (the four it was hashed
  with). **m2** row counts, the `10000000` row's new values, the mocks fixture that appends LAST → **fixed** in the
  CHANGELOG. **m3** no rollback warning → **fixed** (don't roll back below 0.13.11 while a drop that ran past its
  old stop runs).
- NITs → **fixed**: "nothing caps" instead of "can point past it"; resets under 30 s in any phase, don't infer LAST
  from a short reset or index 4; "the clock ignores `maxDurationS`" (admin create still range-checks it); no
  deployed client clamps, so no `minAppBuild` bump; "if a test reads it"; F37 named; the B26b x-pending names the
  `fromS`/`resetS` caps. **Moved to B26b's spec:** the 422 messages that still name "the safety stop".

**concurrency-clock: 0 BLOCKER, 0 MAJOR in B26a's diff; 1 MAJOR for B20; 6 MINOR, 3 NIT** — locks, the single
`now`, the outbox and the guarded UPDATEs are unchanged; nothing used the stop to end a drop; no write can lower
`deadline_at`, and the old CHECK never guarded that, so "no replacement guard" gives up no "never decreases"
protection. ADR-020 §3's text is correct. It read 0.13.0's A3–A6, ADR-019 and ADR-020 (BACKLOG §4's B26 row).
- **MAJOR (B20 / ADR-019 / joint plan A4, not this diff):** live joins under `FOR SHARE` can hold off bids, the
  closer and the start: Postgres grants a new `FOR SHARE` ahead of a waiting `FOR UPDATE` (confirmed on PG16), so
  a stream of overlapping joins keeps bids waiting, and the wait comes out of the bidder's time (a 0:10 Last-call
  bid becomes TOO_LATE, or 503). Options: (a) live joins `FOR UPDATE`; (b) bids `FOR NO KEY UPDATE` and live joins
  `FOR KEY SHARE` (close, pause, cancel keep `FOR UPDATE`). `_PEEK` should refuse LIVE-past-deadline and PAUSED
  joins unlocked; a B20 perf case (a join burst against bid p99 in a 10 s phase) → **B20's plan** (§7).
- **MINOR 1** 0016 stalls bids while it waits for its lock → **fixed**: refuses while a drop is LIVE or PAUSED, as
  0015. **MINOR 2** a `NOT VALID` downgrade blocks every UPDATE of a drop past its stop → **fixed**: the downgrade
  refuses over such a drop and restores the CHECK VALID. **MINOR 3** mixed versions / rollback fail on a drop's own
  `maxDurationS` → **fixed** in 0016's docstring, ADR-020 and the CHANGELOG. **MINOR 4** the property test's
  termination checks were vacuous (it filtered bidders itself) → **fixed**: core's refusals are the only filter, a
  step budget fails the test if bids never run out, an `@example` of ~30 h, `hypothesis.target`. **MINOR 5**
  "every drop still ends" overstated with late joins → **fixed** (a bound in bids that late joiners raise) in
  `core.clock`, TDD §5.1, the contract and the CHANGELOG. **MINOR 6** `core.payments.in_final_phase` is "the last
  phase index": with Last call, top-ups now close only in LAST, not from FINAL (dormant while `TOPUP_ENABLED` is
  off) → **left** (§7: the owner's call, at the telebirr phase).
- **NIT 1** plan §4 stale → **fixed** (an as-built note). **NIT 2** (pre-existing since B15) a pause reads the raw
  clock while bids use the floor → **left** (§7). **NIT 3** a zero-cost guard (`AND deadline_at <= :dl` in
  `_RECORD_BID` and `_MARK_RESUMED`) → **left** as an option for B12c's optional row (§7).

## 4. Gates owed

- **`make gate`** (B13b), owed at the owner's word (27 Nov 2026: no `make gate` / `make perf` / `make verify` for
  now). `make gate DRY=1` on this branch: **113 of 146 slow files, 1,875 of 2,314 slow tests** (app/core, the bid
  path, the engine, the gateway's snapshot, `config.py`, a migration on `drops`), **perf: 18 tests** (every perf
  test: a migration on a table the bid transaction uses, B13d). On AC power, alone on the machine, after B19b's and
  with B23a's (BACKLOG §3).
- **`make perf AB=main`: required, owed** — the bid path (`bids/service.py`), the engine (`lifecycle/service.py`),
  the gateway's snapshot (`live/snapshot.py`) and migration 0016 on `drops`. Expectation: neutral or slightly better
  (the bid's UPDATE checks one CHECK fewer; the arithmetic loses a `min`); the numbers decide.

## 5. Decisions taken

- **The owner (27 Nov 2026, "Yes A"):** Q1 the golden diff (three CSVs, plan §6.1); Q2 0016 drops the hard-stop
  CHECK, **no replacement guard** (B12c's optional "`deadline_at` never decreases" stays optional; ten test files
  and the load scenario move `deadline_at` earlier to force a close).
- **Standing approval (plan §6.2):** D0 the split; D1 `max_duration_s` kept `NOT NULL DEFAULT 10800` (no B26b
  migration); D2 the hash cases pinned to four phases; D3 the one `drops/service.py` line, the code's old name kept
  until B26b; D4 PRD/TDD amended where ADR-020 lists B26; D5 the gates owed; D6 seed's calls in B26a.

## 6. Deviations

- **0016 names the CHECK** (`drops_check1`) instead of finding it by its definition with dynamic SQL (the plan's
  §4): `tools/selection.py` can't read an `EXECUTE`, and `tests/unit/test_selection.py` refuses an unread
  migration. The `DO` block still refuses unless `drops_check1` is that CHECK; the migration test pins the name on
  a fresh database. The downgrade restores the same name (the plan said `drops_deadline_within_hard_stop`).
- **0016 refuses while a drop runs, both ways, and its downgrade over a drop past its old stop** (concurrency
  review MINORs 1–2): the plan had no refusal and a `NOT VALID` downgrade. Apply it between drops, as 0015.
- **Seed's insert** drops `max_duration_s` (the column default) — the plan put seed's phase kinds in B26b, as
  done.
- The timing scan's three renamed tests (`tests/meta/timed_in_verify.py`): `test_deadline_not_capped_past_three_hours`
  carries its predecessor's numbers (the same setup); the two engine tests are races with no wait of their own
  (numbers from this run's junit call times, §2).

## 7. Follow-ups

1. **B20's plan** (concurrency-clock MAJOR): live joins' `FOR SHARE` against bids, the closer and the start; pick
   (a) or (b), `_PEEK`'s unlocked refusals, a perf case; amend ADR-019 / ADR-012 and the joint plan's A4.
2. **B26b** (`docs/tasks/B26b/spec.md`): admin create refuses `maxDurationS` and takes `kind`; `maxDurationS` null;
   the `fromS`/`resetS` caps; `RESET_BELOW_30S` renamed; the "safety stop" 422 messages; seed's kinds — with V14.
3. **The owner / PRD §7.2, at the telebirr phase** (concurrency MINOR 6): do FINAL and LAST both close top-ups?
   `in_final_phase` now means Last call only; use `kind` once B26b serves it.
4. **B12a, before B20 opens live joins:** the drop-length metric and alert (the mitigation for no hard stop; joins
   while LIVE raise the bound in bids).
5. **B12c's optional guard:** if wanted, the zero-cost form (`AND deadline_at <= :dl` in `_RECORD_BID`,
   `_MARK_RESUMED`) instead of a trigger (concurrency NIT 3); ten test files and the load scenario move
   `deadline_at` earlier, which a trigger would break.
6. **A pause on the floor** (concurrency NIT 2, pre-existing since B15): `paused_at = max(clock, last accepted_at)`.
7. **drop-frontend:** sync 0.13.11 with F37 (§1, CHANGELOG 0.13.11); told on 27 Nov 2026.

## Board changes for the merge

For /pm to apply at the merge (this session edits neither `docs/tasks/README.md` nor `BACKLOG.md`). The
project-lead's close (read-only, 27 Nov 2026), with the reviews on `abc2b3d`. `<B26a's merge>` and `<date>` are
/pm's to fill.

**BACKLOG §1, add:**
- [ ] **B26a** — reviews on `abc2b3d`: contract-keeper 0 BLOCKER, 1 MAJOR, 3 MINOR, 8 NIT; concurrency-clock 0, 0
  MAJOR in B26a's diff (1 MAJOR on B20's design: §4 B20), 6 MINOR, 3 NIT; ledger-money and security-privacy not run
  (no money, auth or personal data path changed). Fixes: contract-keeper's MAJOR, MINORs and NITs in `c73eab4` (the
  CHANGELOG's sync / `b35ab73` rule, `contracts/README.md`'s hash-case phases, row counts, the B26b `x-pending` for
  the caps); concurrency-clock MINORs 1, 2, 4 in `29a567b`, MINORs 3, 5 and NIT 1 in `486945e`. No reviewer re-read
  the fixes. On `486945e`: `make check` 3,394 passed; `make golden` clean; contract drift OK; `tests/contract -m
  "not slow"` and `tests/property` (500) green; `test_b26_migration` + `test_migrations` 18 passed. The other nine
  slow files ran on `c8695f6` (290 passed). `make gate` and perf owed (§3). No BLOCKER or MAJOR open in B26a's diff.
  Left: contract-keeper NIT "422s naming the safety stop" (B26b's Scope); concurrency-clock MINOR 6 (§4 B09f), NIT 2
  (§4 B21), NIT 3 (§4 B12c)

**BACKLOG §2:**
- The 0.13.10 row, append: "once B26a merges, a sync that stops at 0.13.10 takes drop-backend at `b35ab73`
  (CHANGELOG 0.13.11)".
- Add: [ ] drop-frontend syncs contract 0.13.11 in V5a's PR (its **F37**): `clock_cases.csv` (11 → 15 rows),
  `phase_cases.csv` (9 → 11; the `10000000` row now phase 4, 10 s), `resume_cases.csv` (8 → 10) regenerated,
  headers without `max_duration_s=`; `core-ts` drops `hardStop()` and the `min(…)`; the hash-chain and daily-root
  cases keep the four phases they were hashed with (`contracts/README.md`); the marks table loses three B26
  `x-pending`s, every other B26 mark becomes B26b; resets down to 10 s, five default phases (don't infer Last call
  from index 4 or a short reset: `kind` is B26b's); admin create's 9 s → 422 `guardrail.reset_below_30s`; a sync that
  must stop at 0.13.10 (F23b's) takes `b35ab73`, else it ships with F37; no `minAppBuild` bump. Told by B26a,
  27 Nov 2026 — B26a report §7, CHANGELOG 0.13.11 (contract-keeper MAJOR 1) — before F37 ships

**BACKLOG §3:**
- The owed `make gate` row (no new row): the task list "B16d, B19a, B27, B16e, B19b and B23a" → "… B23a and B26a",
  "all six" → "all seven"; `DIFF=12a1bd2..b35ab73` → `DIFF=12a1bd2..<B26a's merge>`, and "(B23a merged before B26a,
  which runs its own gate)" → "(B26a's gate falls inside it; its perf is the row below)". Add: "B26a's branch alone:
  113 of 146 slow files, 1,875 of 2,314 slow tests (`make gate DRY=1`): `make gate DIFF=cf43158..<B26a's merge>` if
  run on its own". Ran instead, add: "B26a's 11 slow files on `c8695f6`: 290 passed (2 clean-up failures fixed, the
  file re-run, 7 passed); after the review fixes `test_b26_migration` + `test_migrations` 18 passed on `486945e`;
  the other nine not re-run (only 0016, its test and the property test changed); `make check` 3,394 passed on
  `486945e`". Add B26a to the reports named.
- Add: [ ] B26a: `make perf AB=main`, **owed at the owner's word** (27 Nov 2026): all 18 perf tests (0016 on `drops`,
  a bid-transaction table, B13d; and `bids/service.py`, `lifecycle/service.py`, `live/snapshot.py`), ~15–20 min +
  up to 3 min settle, on AC power, alone on the machine; on main, `make perf AB=cf43158` (main before B26a's merge);
  quote `test_bid_tx_p95_under_5ms_at_200_per_s` and `test_bid_http_p95_reported`; expected neutral or slightly
  better (one CHECK and one `min` fewer), not measured — B26a report §4 — before B23b starts (its spec waits for
  B26a's gates) and before B20a's own A/B; the demo at the latest
- Add: [ ] B26a, at its first staging deploy: apply 0016 between drops (it refuses while one is LIVE or PAUSED, up
  and down); the migration, then the server, no mixed server versions while a drop runs; never roll the server
  back below 0.13.11 while a drop past its own old stop (`startedAt + pausedTotalMs + maxDurationS`) is LIVE or
  PAUSED (cancel it first; the downgrade refuses over such a drop); into `docs/runbooks/` with the owner's runbook
  review (B12 criterion 3) — CHANGELOG 0.13.11's deploy order, concurrency-clock MINORs 1–3 — before B26a reaches
  staging
- B13d D2's cost row, append: "B26a's 0016 (`drops`): every perf test, owed (the B26a perf row)".

**BACKLOG §4:**
- **Remove `### B26`** and its rows: the concurrency-clock re-read of 0.13.0's A3–A6, ADR-019, ADR-020 (done in B26a's
  review; its join finding is the B20 row below); `resume_cases.csv` regenerated (done); the "Last call" row (its
  first half done; its second half moves to B26b).
- **Add `### B26b`:** [ ] admin create: `validate_phase_kinds`, `validate_phases(…, None)` everywhere, an upper cap on
  `fromS` / `resetS`, the `RESET_BELOW_30S` rename and the 422s naming the safety stop; all in patches together with
  V14 (moved from B25's lockstep row) — B18 report Follow-ups, B17 contract-keeper, B26a contract-keeper NIT — B26b's
  spec Scope
- **B25, the lockstep row:** "B26 refuses `maxDurationS` … B26 first, then B25" → "B26b … B26b first, then B25".
- **B20:** remove the row "`app/modules/bids/service.py:8`'s 'handles never change'" (done by B26a, B16e security
  N1). Row "019": "(the phase kinds it relies on come from B26)" → "(the phase kinds are B26b's; B26a gave the clock
  and Last call)". Add: [ ] **Live joins under `FOR SHARE` can starve bids, the closer and the start:** Postgres
  grants a new `FOR SHARE` ahead of a waiting `FOR UPDATE`, so a join burst holds the drop row and a 0:10 Last-call
  bid ends TOO_LATE or 503. Option (a) live joins `FOR UPDATE`; (b) bids `FOR NO KEY UPDATE`, joins `FOR KEY SHARE`
  (closer, start, pause keep `FOR UPDATE`); either rewords CLAUDE.md rule 3 ("join: FOR SHARE") and ADR-019, the
  owner's call. Also `_PEEK` refuses LIVE-past-deadline and PAUSED joins before any lock, and a B20 perf case (a join
  burst against bid p99 in a 10 s phase); B20's Scope line "drop FOR SHARE" changes with it; the start half may
  apply to today's pre-start joins too (not checked) — B26a concurrency-clock MAJOR (on `abc2b3d`, not B26a's diff),
  report §3 — B20's plan gate, an owner D
- **B21, add:** [ ] a pause reads the raw `clock_timestamp()` while bids use `core.clock.bid_now`'s floor: after a
  clock step back, `paused_at` can be before the last bid, so a resume gives up to S extra and may use an earlier
  phase. Pre-existing since B15 — B26a concurrency-clock NIT 2 — B21 (the `paused` event's `pausedAt` /
  `remainingMs` read it), or the next task that changes lifecycle's pause
- **B12c, add:** [ ] the zero-cost form of the optional "`deadline_at` never decreases": `AND deadline_at <= :dl` in
  `_RECORD_BID` and `_MARK_RESUMED` instead of a 0005-style trigger (a perf path: `make perf AB=main`); the owner's
  Q2 = A gave B26a no guard — B26a concurrency-clock NIT 3 — with B12c's optional row
- **B09f (parked), add:** [ ] `core.payments.in_final_phase` reads the last phase index: with Last call appended,
  top-ups during a joined drop now close only from LAST (60:00), not from FINAL (45:00). Dormant while
  `TOPUP_ENABLED` is off. The owner's call (PRD §7.2): close by kind FINAL / LAST (kinds stored from B26b), or keep
  "the last phase" — B26a concurrency-clock MINOR 6 — at B09f's scope, before `TOPUP_ENABLED`
- **B12a, the drop-length row:** "(no hard stop, B26)" → "(no hard stop since B26a's 0016; pause and cancel are the
  only guard, CHANGELOG 0.13.11)".
- **B23d:** "after B26a's 0016" → "on head 0016; 0017 goes to whichever of B23d and B20's tick merges first".
- **No task yet:** "Seven specs' Gates (B16b, B20, B21, B22, B24, B25, B26; …)" → "Six … (B16b, B20, B21, B22, B24,
  B25; B16a's, B19's, B23's and B26's read as `make gate`; B19b's, B23a–e's, B26a's and B26b's specs say it)", and
  drop "(B26 drops off at B26a's merge …)". The `.env` row: drop "not beside B26a (…)".

**README "Next up"** (Parked and Owner's notes unchanged; add Parked lines "B26 — split into B26a (merged
`<B26a's merge>`) and B26b", as B19's):

```
Updated <date>, main `<B26a's merge>` (contract 0.13.11, migration head 0016). M1 left: B16b (the sender ID).
M2: B20 → B21 (B26b with V14). M3: B22 → B25; B23b–e; B24.

- **In flight:** none
- **Next:** [B20](B20/spec.md) part a (proposed B20a) — join while live: the lock, `joinOpen`, WS `registered`,
  `maxBids` (M, ~2 h + gates; perf required). B26a's merge cleared it; blocks B21, B22, B25; request 019.
- **Then:** B20's rest (proposed B20b: the entry-fee tick, 0017 on `users`; B20c: safer play off, the production
  guard); [B21](B21/spec.md) after B20a; [B23b](B23b/spec.md) after B26a's perf; [B23e](B23e/spec.md),
  [B23d](B23d/spec.md), [B23c](B23c/spec.md).
- **Alongside, own session:** [B24](B24/spec.md) — wallet only, no migration or perf path; shares only
  `openapi.yaml` / CHANGELOG with B20a: the first merged takes 0.13.12; gates one after the other.
- **Your asks:** Parked lines for B23 and B26 (split, like B19's); at B20's gate, the live-join lock (CLAUDE.md
  rule 3); B26a's `make perf AB=cf43158` on AC power (B23b waits); `.env`'s two empty lines, if still there.
- **Owed before launch:** BACKLOG §3 — demo: `make gate DIFF=12a1bd2..<B26a's merge>`, B16's, B16/B16c/B16a/B18a/
  B19a/B26a perf, a full `make verify`, rule 11; staging: B19a's and B26a's deploys; pilot: B18 A/B, B21 knee;
  launch: handles; B12.
- **Waiting on others:** drop-frontend's syncs 0.13.9, 0.13.10 (at `b35ab73`) and 0.13.11 with F37; V14 → B26b,
  B25; AfroMessage sender ID → B16b; request 021 (proposed) → B22.
```

**Drift for /pm at the merge:** B20's spec `**Depends on:** B19a, B26` → `B19a, B26a` (else the board keeps B20
waiting for B26); the board shows B26 and B23 as ready while both are split (the Parked lines above); B23b shows
ready once B26a merges, but its spec waits for B26a's gates (the §3 perf row).

**Next pick (the project-lead):** B20 part a (proposed B20a), join while live, M (~2 h + gates, perf required): M2's
critical path (B26a → B20 → B21), blocks B21, B22 and B25, answers request 019; its plan gate splits it (B20a the
live joins, the lock, `_PEEK`, `joinOpen`, WS `registered`, `maxBids`, the perf case; B20b the tick, 0017 on
`users`; B20c safer play off). Alongside: B24 (wallet only).
