# B26a plan — the clock without a hard stop, and "Last call" in the defaults

**auto-approved** (chain mode, started by /pm), except **two owner asks** (§6.1): the golden diff (CLAUDE.md
rule 8) and the removed protection (0016 drops the database's hard-stop CHECK). **The owner answered both on
27 Nov 2026: "Yes A"** — the golden diff as shown, the CHECK dropped, no replacement guard (B12c's optional row
stays optional). Every other plan-gate answer is the recommended one, taken under **the owner's standing approval
(27 Nov 2026)** and listed in §6.2.

Branch `task/B26a` from main `820bbeb` (contract 0.13.8, migration head 0015), in its own worktree. Alongside:
**B19b** (its own worktree; contract 0.13.9, merges first; /pm's brief kept B26a out of
`app/modules/drops/service.py` for it, though B19b changed only `app/modules/public_log`). Scope brief: the
project-lead (`scope B26`, as B26a), READY TO PLAN yes, M at the top end (~2–2.5 h + gates). Specs:
`docs/tasks/B26a/spec.md` (this task) and `docs/tasks/B26b/spec.md` (the rest of B26, after B19b).

## 1. Design

**The rule** (ADR-020 §1, §3): only the `min(…, hard_stop)` goes. Everything that makes the clock fair stays:
- a bid: `new = max(current, now + reset)` (never shortens; `now < current` is still a precondition, else the bid
  is TOO_LATE and refused before);
- the start: `started_at + phases[0].reset`;
- a resume: `total = paused_total + (now − paused_at)`, `new = now + max(time left at the pause, reset of the
  phase paused in)`, never earlier than the old deadline, at least the time that was left;
- `next_phase_at`: the next boundary, or None when no later phase exists (no "before the stop" filter), so a phase
  that starts past 3 h live is announced (`phase.soon`).

**`app/core`** (pure, tests first):
- `clock.py`: `hard_stop` and `DEFAULT_MAX_DURATION_S` removed; `start_deadline(started_at, phases)`,
  `new_deadline(started_at, paused_total_ms, current_deadline, now, phases)`,
  `resume_deadline(started_at, paused_total_ms, paused_at, deadline_at, now, phases)`,
  `next_phase_at(started_at, paused_total_ms, now, phases)`. `DEFAULT_PHASES` gains `Phase(3600, 10)` (Last
  call). Preconditions stay ValueErrors (`now < current_deadline`; `started_at <= paused_at <= now`).
- `lifecycle.py`: `phase_soon`, `phase_soon_due_at` (and `_next_boundary`) lose `max_duration_s`.
- `live.py`: `snapshot_clock` loses `max_duration_s`.
- `schedule.py`: `MIN_RESET_S = 10`. `validate_phases(…, max_duration_s | None)` unchanged (admin create still
  checks `maxDurationS` until B26b). The code keeps its name `RESET_BELOW_30S` (§6.2 D4).

**Callers:** `lifecycle/service.py` (start, resume, `phase.soon`, the sweeper's due work), `bids/service.py:269`
(and line 8's comment: B16e N1), `live/snapshot.py:77`, `tools/seed.py` (its three calls; its insert leaves
`max_duration_s` to the column default), `app/shared/config.py` (`_TODAYS_KINDS` + `LAST`, so
`DEFAULT_DROP_PHASES` and `GET /config` `defaultDrop` have five phases, checked at start-up as today with
`validate_phases(…, None)` and `validate_phase_kinds`). `app/modules/drops/service.py:362`: the message "a reset
must be at least 10 s" (one line, B19b told first; §6.2 D3). The drops DTOs, `drops/repo.py` and `public_log` keep
reading `max_duration_s`; nothing reads it for the clock any more.

**Migration `0016_no_hard_stop`** (§4): drops the hard-stop CHECK, comments the column. No trigger, no data.

**Locking and clock:** unchanged. The bid, the start, the resume and `phase.soon` take the same locks in the same
order and read `now` once after the drop lock (rule 2, `bid_now` for bids); only the arithmetic after `now` loses
its `min`. The bid's UPDATE loses one CHECK evaluation.

## 2. Criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| 1 | A bid's deadline is `max(current, now + reset)`, uncapped past the old 3 h | `tests/unit/core/test_clock.py` (`test_new_deadline_*`, `test_no_hard_stop_past_three_hours`); golden `clock_cases.csv` rows `no_hard_stop*` via `tests/golden/test_clock_cases.py` |
| 2 | A bid never shortens the clock (property) | `tests/property/test_clock_props.py::test_deadline_never_decreases`, `::test_bid_buys_the_full_reset` |
| 3 | The start deadline is the first reset; a resume is `now + max(left, reset)`, uncapped | `test_clock.py::test_start_deadline_*`, `::test_resume_*`; golden `resume_cases.csv` (`no_cap_*`, `last_call_*`, `final_frozen_before_last_call`) |
| 4 | Every drop ends: with at most 10 bids per registration, the live time from start to close is at most (bids + resumes + 1) × the longest reset; the deadline never decreases through bids and resumes | new `tests/property/test_b26_every_drop_ends.py` |
| 5 | A phase past the old stop is announced (`phase.soon`, `nextPhaseAt`) | `tests/unit/core/test_lifecycle.py`, `test_live.py`, `tests/property/test_lifecycle_props.py`; `tests/integration/test_engine_lifecycle.py::test_phase_soon_past_three_hours` (was `test_no_phase_soon_past_the_safety_stop`) |
| 6 | The engine doesn't close a drop at its stored `max_duration_s` | `test_engine_lifecycle.py::test_no_close_at_max_duration` (was `test_close_at_safety_stop`; no real-clock wait) |
| 7 | 10 s is the minimum reset: 9 refused, 10 accepted (core, admin create, start-up) | `tests/unit/core/test_schedule.py`, `tests/property/test_schedule_props.py`, `tests/unit/test_client_config.py`, `tests/integration/test_admin_drops_api.py` (`reset_below_10s`: 9 → 422 "at least 10 s") |
| 8 | Five default phases, Last call LAST 0:10 from 60 min (`DEFAULT_PHASES`, `DEFAULT_DROP_PHASES`, `GET /config`) | `test_clock.py::test_default_phases_end_in_last_call`, `tests/unit/test_client_config.py`, golden `phase_cases.csv` |
| 9 | 0016: a deadline past `started_at + max_duration_s + paused` is stored; no CHECK on `drops` names `max_duration_s`; downgrade re-adds it NOT VALID; up again | new `tests/integration/test_b26_migration.py`; `tests/integration/test_ledger_constraints.py` (the old backstop test flipped) |
| 10 | The bid path writes a deadline past the old stop | `tests/integration/test_bids_api.py::test_deadline_not_capped_past_three_hours` (was `test_deadline_capped_at_safety_stop`) |
| 11 | Golden: `make golden` clean; `hash_chain_cases.csv` and `daily_root_cases.csv` byte-identical | `make golden`; `tests/golden/test_hash_chain_cases.py` on the pinned four phases |
| 12 | Contract: the B26 `x-pending`s built here go, the rest retagged B26b; CHANGELOG 0.13.x | `make check` (contract drift, marks), `tests/contract/test_b17_v2_contract.py` |

## 3. Files

- **core:** `app/core/clock.py`, `lifecycle.py`, `live.py`, `schedule.py`, `app/core/README.md`.
- **modules:** `app/modules/lifecycle/service.py`, `bids/service.py`, `live/snapshot.py`, their READMEs;
  `app/modules/drops/service.py` (one message line); `app/shared/config.py`.
- **migration:** `migrations/versions/0016_no_hard_stop.py`.
- **golden:** `tools/gen_golden.py`; `contracts/golden/clock_cases.csv`, `phase_cases.csv`, `resume_cases.csv`
  (regenerated).
- **contract:** `contracts/openapi.yaml`, `contracts/ws-events.schema.json`, `contracts/CHANGELOG.md`.
- **tools:** `tools/seed.py`.
- **docs:** PRD §1.1, §4.1 rule 5, §4.3; TDD §3.2, §4 (`max_duration_s`), §5.1, §5.3; ADR-020 "As built (B26a)";
  `docs/tasks/B26/spec.md` (split, Gates), `B26a/spec.md`, `B26b/spec.md`.
- **tests (changed):** golden (`test_clock_cases`, `test_resume_cases`, `test_phase_cases`, `test_hash_chain_cases`),
  `tests/unit/core/test_clock.py`, `test_lifecycle.py`, `test_live.py`, `test_schedule.py`, `test_hashchain*.py`
  (if they import the defaults), `tests/unit/live/*`, `tests/unit/test_client_config.py`, the property tests
  (`test_clock_props`, `test_lifecycle_props`, `test_live_view_props`, `test_reference_parity`,
  `test_schedule_props`, `test_bidding_props`), the integration tests named in §2 and any other caller the type
  checker finds (`test_b15_clock_step.py`, `tests/_drops.py`, `tests/_bidders.py`, the contract tests b07/b09).
- **tests (new):** `tests/property/test_b26_every_drop_ends.py`, `tests/integration/test_b26_migration.py`.

## 4. Migration 0016

`0016_no_hard_stop`, revises `0015_drop_codes_catalogue`, as `drop_migrator`, statements one by one:
1. `SET LOCAL lock_timeout = '2s'`.
2. A `DO` block finds 0001's unnamed CHECK by its definition (`pg_get_constraintdef` names `max_duration_s` and
   `deadline_at`), asserts exactly one, and drops it (`ALTER TABLE public.drops DROP CONSTRAINT %I`). Postgres
   named it (`drops_check<n>`), so the name is read, not assumed; the migration test asserts the outcome.
3. `COMMENT ON COLUMN drops.max_duration_s IS 'unused since 0016 (B26, ADR-020): no hard stop'`.

No refusal while a drop is LIVE: dropping a CHECK is a catalogue change (a brief ACCESS EXCLUSIVE lock, bounded
by the 2 s `lock_timeout`), and both the old and the new code are valid against the new schema (the old code still
clamps). **Deploy order:** migrate first, then the code (the new code against the old schema would 500 a bid whose
deadline passes the old stop). Downgrade: re-add the CHECK by name (`drops_deadline_within_hard_stop`) `NOT VALID`
(drops that ran past the old stop would fail validation), drop the comment.

**As built (report §6):** 0016 names the CHECK (`drops_check1`, checked first, no dynamic SQL: `tools/selection.py`
can't read an `EXECUTE`), refuses while a drop is LIVE or PAUSED, both ways (concurrency review MINOR 1), and the
downgrade refuses over a drop past its old stop and restores the CHECK VALID under the same name (MINOR 2).

`max_duration_s` stays `NOT NULL DEFAULT 10800` (§6.2 D1): the five `int(row.max_duration_s)` reads in
`drops/service.py` stay safe, 0003's `guard_drop_terms` (`<>`) stays right, and B26b needs no migration.

## 5. Contract (0.13.x patch, non-breaking: 0.13.0 announced these shapes)

- `Config.defaultDrop`: five phases; its B26 `x-pending` removed; the description and `/config`'s text updated.
- `POST /admin/drops/{dropId}/{command}`: the resume text uncapped, its B26 `x-pending` removed; "safety stop"
  wording removed from pause/resume.
- `Phase.resetS`: "at least 10 s". `AdminDropCreate`: resetS at least 10; its B26 `x-pending` reworded to the kind
  half and retagged B26b; `AdminDropCreate.maxDurationS`'s retagged B26b. `DropDetail.maxDurationS`: "the stored
  value, not enforced since B26a; null from B26b", `x-pending` retagged B26b. `Phase.kind` and WS `phase.kind`:
  `x-task` B26 → B26b (kinds are stored and served by B26b). The "until B26" notes on admin create and publish
  retagged B26b.
- WS: `paused` loses "(until B26 also the safety stop)"; `resumed` loses its cap clause and its B26 `x-pending`.
- Golden: `clock_cases.csv`, `phase_cases.csv`, `resume_cases.csv` (§6.1 Q1). CHANGELOG "0.13.x (B26a)", 0.13.10
  after B19b's 0.13.9 merges. drop-frontend's V5a removes its `hardStop()` clamp and syncs the three CSVs in the
  same PR; told before the merge, with the hash-chain note (§7 conflict 1).

## 6. Decisions

### 6.1 For the owner (outside the standing approval) — asked at this gate

**Q1. The golden diff** (CLAUDE.md rule 8). `tools/gen_golden.py`: no hard stop, Last call in the default phases,
the hash cases pinned to their four phases. Three CSVs change (one more than B26's spec names: `resume_cases.csv`,
whose header and two rows encode the stop):

```diff
--- clock_cases.csv
-# phases=[(0,300),(1200,180),(2100,60),(2700,30)] max_duration_s=10800; new=min(max(cur,now+reset),hard_stop)
+# phases=[(0,300),(1200,180),(2100,60),(2700,30),(3600,10)] no hard stop; new=max(cur,now+reset)
-final_late,0,0,7000000,6999000,30,7029000,phase 4 later in drop
+final_late,0,0,3610000,3599999,30,3629999,still phase 4 at 59:59.999
+last_call_boundary,0,0,3620000,3600000,10,3620000,phase 5 starts exactly at 60:00; current deadline later so kept
+last_call_reset,0,0,3610000,3605000,10,3615000,phase 5 (Last call) reset 0:10
+last_call_late,0,0,7000000,6999000,10,7009000,phase 5 later in drop
+paused_delays_last_call,0,300000,3860000,3850000,30,3880000,5 min paused: elapsed 59:10 -> still phase 4
-hard_stop_caps,0,0,10790000,10785000,30,10800000,near 3h safety stop: capped at 10_800_000
-hard_stop_with_pause,0,600000,11390000,11385000,30,11400000,pause extends hard stop by 10 min
+no_hard_stop,0,0,10799000,10795000,10,10805000,"5 s before the old 3h stop: a full 0:10, past it (O4)"
+no_hard_stop_after_pause,0,600000,11399000,11395000,10,11405000,"10 min paused, 5 s before the old stop: past it"
--- phase_cases.csv
-# phase index and reset by elapsed ms (pauses already excluded)
+# phases=[(0,300),(1200,180),(2100,60),(2700,30),(3600,10)] phase index and reset by elapsed ms (pauses already excluded)
-10000000,3,30
+3599999,3,30
+3600000,4,10
+10000000,4,10
--- resume_cases.csv
-# phases=[…4 phases…] max_duration_s=10800; total=paused_total+(now-paused_at); new=min(now+max(deadline-paused_at,reset_at_pause),hard_stop(total))
+# phases=[(0,300),(1200,180),(2100,60),(2700,30),(3600,10)] no hard stop; total=paused_total+(now-paused_at); new=now+max(deadline-paused_at,reset_at_pause)
-capped_at_hard_stop,0,0,10790000,10795000,10800000,10000,10810000,10 s of live time before the safety stop: capped
-capped_after_earlier_pauses,0,600000,11380000,11390000,11500000,720000,11520000,pauses push the stop: capped at it
+last_call_full_reset,0,0,3650000,3655000,3700000,50000,3710000,"Last call, 5 s left: resume gives a full 0:10"
+final_frozen_before_last_call,0,0,3599000,3605000,3700000,101000,3730000,paused 1 s before Last call: the final 0:30 applies
+no_cap_at_old_stop,0,0,10795000,10800000,10900000,105000,10910000,"paused 5 s before the old 3h stop: uncapped, 0:10 (O4)"
+no_cap_after_earlier_pauses,0,600000,11395000,11400000,11500000,705000,11510000,10 min already paused: uncapped too
```
Every other row, every column name, and the other five CSVs are unchanged. **Recommended: yes.**

**Q2. The removed protection.** 0016 drops `drops`' hard-stop CHECK (0001, "the safety stop always wins"), the
database's only upper bound on `deadline_at`; O4 ("no safety stop at all") implies it, B26's spec doesn't name it.
**And a replacement guard?**
- **(A) None in 0016; B12c's optional "`deadline_at` never decreases" row stays optional there** — recommended.
  ADR-020 rejects a stop of any length; the code and `core.clock` keep "never decreases" (properties, golden, the
  B06 soak's invariant); the mitigations are pause and cancel (two admins) and B12a's drop-length alert (before the
  pilot). A trigger would cost every bid's UPDATE a little, and ten test files and the load scenario move
  `deadline_at` earlier to force a close (they would need the migrator role or a rewrite).
- (B) The "never decreases" trigger in 0016 (`BEFORE UPDATE OF deadline_at … WHEN (NEW.deadline_at <
  OLD.deadline_at)`), with those tests rewritten: it guards against a shortened clock, not a long one.

### 6.2 Taken under the standing approval (recommended answers)

- **D0 — the split** B26a / B26b as /pm and the project-lead proposed (§ specs). If B26a runs over, the PRD/TDD
  wording moves to B26b.
- **D1 — `max_duration_s` stays `NOT NULL DEFAULT 10800`**, stored and no longer enforced (a column comment);
  B26b serves null in the views and lets inserts take the default (no migration, no `guard_drop_terms` rewrite).
- **D2 — `hash_chain_cases.csv` stays byte-identical:** its drop keeps the four phases it was hashed with
  (`HASH_CASE_PHASES` in the generator; `test_hash_chain_cases.py` pins the same list).
- **D3 — one line in `drops/service.py`** (the 422 message "at least 10 s"), B19b told before the edit; the code
  `RESET_BELOW_30S` / `guardrail.reset_below_30s` keeps its name until B26b (undocumented in the contract; a rename
  is a change for the admin console, so it goes with V14).
- **D4 — PRD and TDD amended where ADR-020 lists B26** (PRD §1.1, §4.1 rule 5, §4.3; TDD §3.2, §4, §5.1, §5.3),
  not just "the PRD line"; PRD §4.3's admin scheduler line (§8 "safety stop") with them. §9/§10.2 stay B25's.
- **D5 — gates owed** (the owner, 27 Nov 2026): `make check`, `make golden`, the property tests and the new test
  files run here; `make gate` and `make perf AB=main` (every perf test) owed in BACKLOG §3.
- **D6 — `seed.py`'s calls move into B26a** (they break with the signatures); its insert drops `max_duration_s` (the
  column default). Phase kinds in seed stay B26b.

## 7. Doc conflicts (listed, not resolved silently)

1. ADR-020 §2: "`hash_chain_cases.csv` stays as it is", but the generator hashes the hash cases with the default
   phases, which gain Last call → D2 pins them; drop-frontend is told its hash-chain test must pin them too.
2. B26's spec, the joint plan §5 and CHANGELOG 0.13.0 name `clock_cases`/`phase_cases`; ADR-020 Consequences and
   BACKLOG §4 add `resume_cases` → regenerated, in Q1.
3. B26's Gates said `make verify`; CLAUDE.md (B13b) says `make gate` → reworded (BACKLOG §4 "Four specs' Gates").
4. PRD §4.3 (the 3 h stop, the 30 s minimum, four phases, "30 sec" in the announcement), §4.1 rule 5, §1.1, §8's
   scheduler → D4.
5. TDD §3.2 (`safety stop ► CLOSED`), §4 (`max_duration_s`), §5.1 (`hard_stop`, `min`), §5.3 (resume capped) → D4.
6. ADR-008 cites the hard stop in its "Why"; its decision (ms) stands → a one-line note there.
7. ADR-020 says ADR-012 "says otherwise"; ADR-012 has no hard-stop text (its funding-gate text is B25's) → no edit.
8. B26's spec: "`maxDurationS` removed (null)"; B26a still serves the stored 10800, unenforced, until B26b → the
   contract's description says so.
9. The joint plan: B26 never alongside a bid-path or engine task. B19b is neither (`public_log`, drops views); the
   two gates (owed) run one after the other.

## 8. Backlog rows

**Taken:** §4 B26 "concurrency-clock didn't read 0.13.0's A3–A6, ADR-019, ADR-020" (this review reads them);
§4 B26 "Last call into `DEFAULT_DROP_PHASES`, `Config.defaultDrop`'s `x-pending` removed" (the first half);
§4 B26 "`resume_cases.csv` regenerated too"; §4 "Four specs' Gates still say `make verify`" (B26's part); B16e
report "next bids task: `bids/service.py:8`'s 'handles never change'" (security N1).
**Left:** the Last-call row's second half (`validate_phase_kinds` into admin create, `validate_phases(…, None)`
everywhere, the `fromS`/`resetS` cap) → B26b; "admin create's request changes land with V14" → B26b; B12a's
drop-length alert; B12c's optional "never decreases" (per Q2); "the tests read the developer's `.env`" (not beside
B26a).

## 9. Gates, reviews, risks

- **Run here:** `make check`, `make golden`, the property tests (500 examples as verify runs them), the new test
  files, and the integration files §2 names (one slow run, after the "starting X now" handshake with B19b).
- **Owed (BACKLOG §3):** `make gate` (the diff reaches app/core, the bid path, the engine, the gateway's snapshot,
  `config.py` and a migration on `drops`: most slow tests), `make perf AB=main` (every perf test: a migration on a
  table the bid transaction uses), on AC power, after B19b's.
- **Reviews:** concurrency-clock (clock maths, the bid deadline, start/resume/`phase.soon`, the dropped CHECK; with
  ADR-019, ADR-020, 0.13.0's A3–A6), contract-keeper (descriptions, marks, golden, CHANGELOG, the lockstep).
  Not ledger-money (no money path changes) or security-privacy (no auth or personal data).
- **Risks:** a bug writing a far-future deadline keeps a drop LIVE until two admins act (pause, cancel; B12a's
  alert). A client still clamping at the old stop shows 0:00 at 3 h live while the drop runs on: V5a lands with
  this patch. A downgrade after long drops can't validate the CHECK (hence NOT VALID). Timing: one CHECK fewer on
  the bid's UPDATE (perf decides, owed). Coordination: the one `drops/service.py` line in B19b's file.
