# B26a — The clock without a hard stop, and "Last call" in the defaults

**Status:** split from B26 at its plan gate (27 Nov 2026), on the project-lead's and /pm's proposal, under the
owner's standing approval (27 Nov 2026: "take the recommended plan answers, the split included"). B26b (admin create
and the views) follows after B19b. Approved at its plan gate (`docs/tasks/B26a/plan.md`).
**Depends on:** B17, B17a (ADR-020)
**Blocks:** B20 (join while live), B26b; drop-frontend's V5a (it syncs this patch's golden CSVs in the same PR)
**Read first:** `docs/tasks/B26/spec.md`, ADR-020, ADR-008, ADR-002, CLAUDE.md rules 2 and 8,
`docs/v2-joint-plan.md` §3.1 O4, §3.2 O18, §5 (B26); `app/core/clock.py`, `live.py`, `lifecycle.py`, `schedule.py`

## Goal
O4 in the server's clock: no hard stop. A bid sets `max(current, now + reset)`, a resume
`now + max(time left, reset)`, uncapped; a phase past the old 3 h is announced. The shortest reset is 10 s and the
default phases end in "Last call" (LAST 0:10 from 60 min). Every drop still ends: each player has at most 10 bids.

## Scope
- `app/core/clock.py`: `hard_stop` and `DEFAULT_MAX_DURATION_S` go; `start_deadline`, `new_deadline`,
  `resume_deadline` and `next_phase_at` lose `max_duration_s`. `DEFAULT_PHASES` gains `Phase(3600, 10)`.
- `app/core/lifecycle.py` (`phase_soon`, `phase_soon_due_at`) and `app/core/live.py` (`snapshot_clock`) lose it too.
- `app/core/schedule.py`: `MIN_RESET_S` 30 → 10. `validate_phases(…, max_duration_s | None)` stays as it is (admin
  create still checks `maxDurationS` until B26b). The rule's code keeps its name `RESET_BELOW_30S` (it is the API's
  `errors[].type` `guardrail.reset_below_30s`); B26b renames it with admin create's changes.
- The callers: `app/modules/lifecycle/service.py`, `app/modules/bids/service.py`, `app/modules/live/snapshot.py`,
  `tools/seed.py` (its calls; its insert leaves `max_duration_s` to the column default), and
  `app/shared/config.py` (`DEFAULT_DROP_PHASES` with LAST). One message line in `app/modules/drops/service.py`
  (`RESET_BELOW_30S`: "at least 10 s"), told to B19b, whose file it is.
- Migration `0016`: drop 0001's hard-stop CHECK on `drops`. `max_duration_s` stays `NOT NULL DEFAULT 10800`,
  stored and no longer enforced (a column comment says so).
- `tools/gen_golden.py`: no hard stop, five default phases; `clock_cases.csv`, `phase_cases.csv` and
  `resume_cases.csv` regenerated (never hand-edited). `hash_chain_cases.csv` and `daily_root_cases.csv` don't
  change: the hash cases keep their four phases (`HASH_CASE_PHASES`).
- Contract 0.13.x patch: `Config.defaultDrop`'s five phases (its B26 `x-pending` goes), WS `resumed`'s B26
  `x-pending` and the admin command's go, "until B26" wording in `paused`/`resumed`, `Phase.resetS` and
  `AdminDropCreate` ("at least 10"); the marks B26 doesn't build yet are retagged **B26b** (`Phase.kind`, WS
  `phase.kind`, `DropDetail.maxDurationS`, `AdminDropCreate`, `AdminDropCreate.maxDurationS`).
- Property tests: every drop ends (bounded by 10 bids per registration and the resumes), and a bid never shortens
  the clock.
- PRD §1.1 (Clock), §4.1 rule 5 and §4.3; TDD §3.2, §5.1 and §5.3's resume.

## Out of scope (B26b)
Admin create refusing `maxDurationS`, taking and validating phase kinds and storing them; `maxDurationS` null and
`kind` in the views and the WS snapshot; the `fromS` / `resetS` caps; the rule's code renamed.

## Gates
`make gate` (B13b) and `make perf AB=main` (the bid path, the engine, the gateway's snapshot, a migration on
`drops`: every perf test), owed in BACKLOG §3 at the owner's word (27 Nov 2026: `make check`, `make golden`, the
property tests and the new test files only for now). Reviews: concurrency-clock (with ADR-019, ADR-020 and 0.13.0's
A3–A6), contract-keeper. The owner sees the golden diff and the removed CHECK at the plan gate.
