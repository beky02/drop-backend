# B26b report — part 1: phase kinds stored and served

This ran in chain mode (/pm) and was auto-approved under **the owner's standing approval (27 Nov 2026)**: every plan
answer is the recommended one (plan §5 D0–D5, the project-lead's scope brief of 30 Nov 2026; D3 is mine, see §6).
Nothing here is a money rule, a golden file, a breaking contract change, a removed protection or a change to what
existing players receive. Spec: `docs/tasks/B26b/spec.md` (now part 1; the rest is `docs/tasks/B26c/spec.md`).
Plan: `docs/tasks/B26b/plan.md`. Branch `task/B26b` from main `f2e9fb6`, worktree `b26b-f885c1`. Contract
**0.13.28** (patch). No migration (head stays 0020; B22e keeps 0021), no golden change, no new `ErrorCode`, no flag.
**Perf path: yes** (`app/modules/live`: the snapshot and the lobby), perf owed at the owner's word.

## 1. What changed

- **The rule (`app/core/schedule.py`, tests first):** `PhaseKind` (the Literal), `PHASE_KINDS` typed with it,
  `default_kinds(count)` (5 → WARMUP, HEATING, HOT, FINAL, LAST; 1–4 → the first n−1 of WARMUP, HEATING, HOT, then
  FINAL; else None), `phase_kinds(stored)` (the stored kinds when every phase has one and they pass
  `validate_phase_kinds`, else `default_kinds` of the count) and `kind_at(kinds, index)` (None for a drop without
  kinds). Every non-None result passes `validate_phase_kinds` (ADR-020 §2's rule).
- **Stored:** `tools/seed.py` writes the five default phases with their kinds (`make seed`, `make seed-drop`).
  Admin create still writes `{from_s, reset_s}` (its request has no `kind` until B26c). Nothing hashes `kind`:
  `core.clock.Phase` stays a 2-tuple, so `hash_0`, the clock, the invariants' genesis check and the public log read
  only `from_s` / `reset_s`.
- **Read once per row (`app/modules/drops/service.py`):** `DropView.phase_kinds` and `LiveDrop.phase_kinds`
  (`_kinds(row.phases)`); `_view` reads its phases through `_phases` as the other readers do. Untouched:
  `lock_for_bid` / `DropForBid`, `lock_for_lifecycle`, `RunningDrop`, `due_work`, admin create and publish.
- **Served:** `PhaseOut.kind` (`DropDetail.phases[]`, by id and by code), the WS snapshot's `phases[i].kind`
  (`live/snapshot.py`) and the lobby's `phase.kind` = `kind_at(view.phase_kinds, clock.phase_index)` at build time
  (`live/lobby.py`). `messages.PHASE_FIELDS` and `LOBBY_PHASE_FIELDS` gain `kind`. Always sent, null only for a
  drop of 6–8 phases.
- **Contract 0.13.28 (patch):** `Phase.kind`, WS `phase.kind` and `lobbyFields.phase.kind` lose their B26b marks
  and are required and nullable. Admin create's phases are a new **`AdminPhase`** (`{fromS, resetS}`, `kind` marked
  B26c). Every other B26b mark and prose line retagged **B26c** (`DropDetail.maxDurationS`, `AdminDropCreate`,
  `AdminDropCreate.maxDurationS`, the `/config`, admin create and publish texts). CHANGELOG 0.13.28: what
  drop-frontend does, the server's `kind` as the authority (against 0.13.11's "kind comes with B26b"), the marks.
  `test_b17_v2_contract.py`: C14 and C25 built, C16 and the `maxDurationS` pending B26c, `AdminPhase.kind` new,
  `test_no_b26b_mark_left`.
- **Docs:** B26b's spec (Status: split, part 1; the moved items marked B26c), **`docs/tasks/B26c/spec.md`** (the
  rest, timed with V14), ADR-020 "As built (B26b part 1)", TDD §3's `phases jsonb` comment, the core and drops
  READMEs, and the code comments that named B26b for B26c's work (`core.schedule`, `drops/service.py`, four test
  comments).

## 2. Criteria ↔ evidence (plan §2)

| # | Criterion | Evidence |
|---|---|---|
| 1 | The rule: stored kinds win when whole and valid; by count anchored at the end (1–5); none for 0 and 6–8 | `tests/unit/core/test_schedule.py::test_default_kinds_by_count` (5), `::test_default_kinds_pass_the_kind_rule` (5), `::test_no_kinds_past_five_phases` (4), `::test_stored_kinds_win` (4), `::test_incomplete_or_invalid_stored_kinds_fall_back` (8: one missing, the last not ending, out of order, unknown, lower case, a number, six), `::test_kind_at`; `app/core/schedule.py` 100 % (92 statements, 50 branches) |
| 2 | Any stored list → None or a valid naming of exactly that many phases; a whole valid stored list is kept (property) | `tests/property/test_schedule_props.py::test_served_kinds_are_valid_or_none` (500 examples; events "stored", "the rule", "none") |
| 3 | `DropDetail.phases[].kind`: stored kinds win; the rule for a drop without (4 old defaults → WARMUP…FINAL, the five → …LAST, 1 → FINAL, 2 → WARMUP, FINAL); null on all six of a 6-phase drop | `tests/integration/test_drops_api.py::test_detail_fields` (an admin-created drop of the five: the five kinds), `::test_detail_phase_kinds_stored_win`, `::test_detail_phase_kinds_by_the_rule` (4), `::test_detail_phase_kinds_null_past_five` |
| 4 | The snapshot's `phases[i].kind`, schema-valid with `kind` required; null past five | `tests/unit/live/test_snapshot_build.py::test_phases_carry_their_kinds`, `::test_kinds_null_past_five_phases`, `::test_live_clock_fields`, `::test_every_status_validates` (13 statuses) |
| 5 | The lobby's `phase.kind` = the kind at its index at build time; Last call named; null past five; valid | `tests/unit/live/test_lobby.py::test_live_lobby`, `::test_the_phase_is_at_build_time_not_read_time` (HEATING after a boundary the read didn't see), `::test_last_call_in_the_lobby` (index 4, LAST, 0:10, equal to the snapshot's), `::test_lobby_kind_null_past_five_phases`; `tests/unit/live/test_hub_modes.py::test_lobby_is_the_cards_clock_only`, `::test_a_phase_boundary_ticks_with_no_bid` (the tick carries the new kind); `tests/integration/test_gateway_live.py::test_snapshot_by_status[LIVE,PAUSED]` (a real lobby, 4 phases stored without kinds → WARMUP) |
| 6 | `PHASE_FIELDS` / `LOBBY_PHASE_FIELDS` equal the schema; `trim` keeps `kind` and drops strays | `tests/unit/live/test_messages.py::test_allowed_fields_are_the_schemas`, `::test_trim_keeps_only_schema_fields` |
| 7 | Every produced WS message validates with `kind` required | `tests/contract/test_b08_ws_messages_match_schema.py` |
| 8 | `kind` never reaches `hash_0`; the B11 invariant sees no violation over seeded drops with stored kinds | `tests/integration/test_invariants.py::test_seeded_drops_store_kinds_and_keep_their_genesis` (every seeded drop's jsonb holds the five kinds; each started drop's `genesis_hash` = `h0` of `[[fromS,resetS],…]`; the live view serves the stored kinds), `::test_seeded_db_has_zero_violations` |
| 9 | `tools/seed.py` writes the kinds | the same test |
| 10 | Contract 0.13.28: marks, `required`, `AdminPhase`, B26c retags, CHANGELOG | `tests/contract/test_b17_v2_contract.py` (C14, C16, C25, `::test_no_b26b_mark_left`, `::test_changelog_lists_every_mark`); `python -m tools.contract_drift`: OK (marks: B21h 1, B22e 5, B23b 2, B23c 4, B25 16, **B26c 4**, no B26b); `python -m tools.contract_marks` |
| 11 | `DropDetail` responses match the contract | `tests/contract/test_b05_responses_match_contract.py` |

## 3. Runs (at the owner's word, 27 and 30 Nov 2026: no `make gate`, `make perf` or `make verify`)

Every pytest run used `-o faulthandler_timeout=600` with output to a file. No other pytest was running when the
slow run started (`ps`). **The Mac was on battery (50 %), load ~5, 26 GiB free: nothing here is timed.**
- **`make check`** on `284d6f1`'s tree: ruff, ruff format, mypy (strict, 18 changed files: no issue),
  import-linter (6 kept). **4,191 passed**, 1 skipped, 2,841 deselected, 2 xfailed (74 s). The first try stopped at
  ruff (21 long lines and format in my edits; fixed, then green). **On the final code (`1530203`, after the review
  fixes): 4,193 passed**, 1 skipped, 2 xfailed (72 s), import-linter 6 kept; strict mypy on all 23 changed `.py`
  files: no issue.
- **The new and changed slow files** (Testcontainers, no coverage): `test_drops_api.py`, `test_invariants.py`,
  `test_gateway_live.py`, contract `test_b05_responses_match_contract.py` and `test_b08_ws_messages_match_schema.py`:
  **138 passed**, first run.
- `tests/property/test_schedule_props.py` + `tests/unit/core/test_schedule.py` at **500 examples**: 129 passed;
  `app/core/schedule.py` **100 %** statements and branches.
- `tests/contract -m "not slow"`: passed, again after the contract-keeper fixes; `python -m tools.contract_drift`:
  OK; `python -m tools.contract_marks`: exit 0. The new `tests/unit/test_admin_create_phases.py`: 2 passed.
- **After the reviews' fixes** (`3b533a9`, `1530203`): `tests/unit/core/test_schedule.py` and `tests/unit/live`
  passed; the slow files above were **not re-run** (the fixes after them: the jsonb parsed once in `_view` /
  `live_view`, `kind_at`'s negative index, descriptions, docs and a fast test).
- `bandit -c pyproject.toml` on the seven changed app and tool files: no issue. `python -m tools.timing_scan`: exit
  0 (no new clock read or deadline: the lobby and snapshot tests are pure, with fixed times).
- **`make gate DRY=1`** (prints only), on `9425aa0`: slow tests **114 of 172 files, 1,959 of 2,810 tests** (wide:
  `tests/_drops.py`'s `insert_drop` and `app/modules/drops/service.py` reach most rigs); **perf paths:
  `app/modules/live/lobby.py`, `messages.py`, `snapshot.py`; perf tests: 19**.

## 4. Reviews

Both read-only, on `be23bd0` (the code as in `284d6f1` plus a comment tidy). No reviewer re-read the fixes; the runs
in §3 cover them.

**concurrency-clock: 0 BLOCKER, 0 MAJOR, 0 MINOR, 3 NIT.** Every claim confirmed: no lock, lock order, transaction
scope, DB clock, deadline, outbox or bid-path change (`_view`'s work inside admin create and publish is pure CPU
after the lock); every `h0` caller passes the 2-tuple `Phase` (bids, lifecycle, seed, invariants, public log,
`tools/verify_hash_chain.py --from-detail` reads only `fromS` / `resetS`); 0003's `guard_drop_terms` still freezes
the jsonb, kinds included, once published; the lobby's kind is `snapshot.phases[index].kind` at build time (the
same tuple, so no `IndexError`), frozen with the index while PAUSED; no extra read or tick (a published drop's
kinds are fixed, so the kind changes only with the index; `changes_at` unchanged). It ran the unit, property,
golden and contract files it needed, ruff, mypy, lint-imports and `timing_scan`.
- **NIT 1** `row.phases` parsed twice per read → **fixed** in `3b533a9` (parsed once in `_view` and `live_view`;
  the list rows still work the kinds out, microseconds, unused there).
- **NIT 2** `kind_at` took a negative index (the last phase) → **fixed** in `3b533a9` (IndexError, a unit case).
- **NIT 3** two `PhaseKind` Literals (`app/shared/config.py` keeps its own, `_DEFAULT_KINDS` duplicates
  `PHASE_KINDS`; start-up validation keeps the values equal) → **left** for B26c: `app/shared/config.py` is
  imported by every process, so touching it here would widen the owed gate for a type-only cleanup; B26c changes
  admin create's terms next to it.

**contract-keeper: 0 BLOCKER, 0 MAJOR, 5 MINOR, 3 NIT.** The contract and the server agree; a patch bump is right
(`kind` was marked and never sent; only output is added; 0.13.7's precedent); required-and-nullable beats optional;
**D3's `AdminPhase` split beats a note** (a shared schema would make the request require a `kind` the server
refuses); the marks, C14 / C16 / C25 and `test_no_b26b_mark_left` are right; no golden change. It compiled the WS
schema with drop-frontend's own Ajv settings (2020, strict): `kind: null` and `"LAST"` pass, a missing or unknown
`kind` fails. It ran `make openapi` (drift OK), `tools.contract_marks`, the fast contract tests and the slow
contract files b05, b07, b08, b09 and b19a (**27 passed**, admin create's 201 and the WS messages with `kind`
required). All fixed in `1530203`:
- **MINOR 1** "Deploy order: any" → the API and the gateways first, or together; until all run 0.13.28 a phase can
  arrive without `kind`: treat a missing `kind` like null.
- **MINOR 2** "Nothing on the wire changes" for admin → the request is unchanged; the 201 (`DropDetail`) now carries
  `kind` by the rule; a replay of a pre-0.13.28 create returns its stored 201 without it (read the drop again).
- **MINOR 3** "show those by index, as today" (CHANGELOG, `Phase.kind`, both WS descriptions) → a null `kind` has
  no phase word and no FINAL / LAST red: a neutral phase (its number), never an index-based name; today's
  `assertPhase` throws past five phases.
- **MINOR 4** nothing tested `AdminPhase`'s 422 for `kind` → `tests/unit/test_admin_create_phases.py` (a phase
  without `kind` is taken; with one, `extra_forbidden` at `phases.0.kind`).
- **MINOR 5** B26c's spec didn't say what publish does with a DRAFT stored without kinds → a plan question there.
- **NIT 1** B26c's spec names the "until B26c" prose to rewrite, and says `DropDetail` (admin create's 201), not
  "the admin views". **NIT 2** "Marks moved to B26c" → "Marks for B26c". **NIT 3** B26b's spec notes D1 / D2 by
  its "by index from the defaults, or none".

ledger-money and security-privacy: not on the panel (no money, auth or personal data path).

## 5. Gates not run, owed

- **`make gate`** (B13b), owed at the owner's word: 114 of 172 slow files, 1,959 of 2,810 slow tests, then the 19
  perf tests (§3). `make gate DIFF=<merge>^1..<merge>` on main, on AC power, alone on the machine.
- **`make perf AB=main`: required, owed** (the owner, 30 Nov 2026: features and integration first, perf and
  hardening later): the gateway's snapshot and lobby (`app/modules/live`), 19 perf tests. Expected neutral: the
  kinds are read once per snapshot read (a five-item jsonb walk the row already carries), the lobby indexes a tuple
  per build, and the snapshot grows by five short strings. Not measured.

## 6. Deviations and decisions

- **D3 is mine, not the project-lead's:** the lead suggested a note on `AdminDropCreate`; I split admin create's
  phase into `AdminPhase`, because a required-and-nullable `kind` on output can't share a schema with an input
  that refuses `kind` today and will require a non-null one from B26c. Nothing on the wire changes.
- **D1 (the lead's A) over the spec's "by index from the defaults":** by index leaves a 1–3-phase drop without
  FINAL or LAST (ADR-020 §2); anchored at the end names the pre-B26a four and the five exactly as by index does.
- **`tests/_drops.py`'s `insert_drop` takes `kinds`** (optional, default None: the old jsonb). It widens `make
  gate`'s selection, though `drops/service.py` alone already reaches most rigs.
- **The four test comments retagged B26c** (`test_client_config.py`, `test_schedule.py`, `test_admin_drops_api.py`,
  `test_b26_migration.py`): comments only, not re-run (the last two are slow files; `make gate` runs them).
