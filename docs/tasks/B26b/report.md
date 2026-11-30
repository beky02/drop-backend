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

## 7. Board changes for the merge (the project-lead's close, as text: /pm applies them)

From `project-lead` mode `close B26b` (read-only, 30 Nov 2026). `<merge>` is the merge commit. The branch was cut
from main `f2e9fb6`, and main is still there (`git merge-base`; `git merge-tree`: clean), so the `--no-ff` merge has
no conflict. B22f's close is already on main (`f2e9fb6`). The close's one pointer (B26c's spec's Read first names
`### B26c`) is applied on the branch.

**Merge message:**
`Merge task/B26b: part 1, phase kinds stored and served (Phase.kind required and nullable on DropDetail.phases[], the WS snapshot's phases[] and the lobby's phase (lobby, lobby.tick: the kind at phase.index, at build time); null only for a drop of 6-8 phases; the read-time rule core.schedule.phase_kinds: the stored kinds when whole and valid, else by count anchored at the end (5 -> WARMUP..LAST; 1-4 -> ..FINAL), no backfill; kinds never hashed (hash_0 keeps [[fromS,resetS],...]); tools/seed.py stores the kinds; admin create's phases are their own AdminPhase (request unchanged, kind marked B26c); every other B26b mark retagged B26c (docs/tasks/B26c/spec.md, with V14)); contract 0.13.28 (patch, not breaking; 019's rest answered), no migration (head 0020), no golden; review fixes (concurrency-clock NITs 1-2; contract-keeper MINOR 1-5, NITs 1-3) (make gate and make perf AB=main owed at the owner's word)`

**BACKLOG.md**

- **§1, a new B26b row** (at the end of §1, after B22f's):
  ```
  - [ ] **B26b** — reviews on `be23bd0`: concurrency-clock 0 BLOCKER, 0 MAJOR, 0 MINOR, 3 NIT; contract-keeper 0, 0,
    5 MINOR, 3 NIT; ledger-money and security-privacy not on the panel (no money, auth or personal data path).
    - **Fix:** `3b533a9` (concurrency NIT 1: `row.phases` parsed once in `_view` / `live_view`; NIT 2: `kind_at`
      refuses a negative index) and `1530203` (contract MINOR 1: deploy the API and the gateways first or together,
      and treat a missing `kind` as null; MINOR 2: admin create's 201 carries `kind`, an old replay doesn't; MINOR 3:
      a null `kind` is a neutral phase, never an index-based name; MINOR 4: `tests/unit/test_admin_create_phases.py`,
      `AdminPhase`'s 422 for `kind`; MINOR 5: B26c's plan question on publishing a DRAFT stored without kinds; NITs
      1–3: B26c's spec and B26b's wording). No reviewer re-read the fixes.
    - **Runs:** see B26b's report §3 (`make check` 4,191 passed on `284d6f1`, 4,193 on `1530203`, 1 skipped, 2
      xfailed; the five new and changed slow files 138 passed on `284d6f1`, not re-run after the fixes; schedule
      unit + property 129 passed at 500 examples, `app/core/schedule.py` 100 %; `tests/unit/core/test_schedule.py`
      and `tests/unit/live` passed after the fixes, the fast contract tests, drift and marks too; contract-keeper's
      slow contract files b05, b07, b08, b09, b19a 27 passed on `be23bd0`; bandit clean; `timing_scan` exit 0;
      `make gate DRY=1` on `9425aa0`: 114 of 172 slow files, 19 perf tests). On battery; no timing judged.
    - Merged `<merge>`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
    - **Left:** concurrency NIT 3, the duplicate `PhaseKind` in `app/shared/config.py` (§4 B26c)
  ```
- **§1 pointer:** in B26a's row, "Left: contract-keeper NIT "422s naming the safety stop" (B26b's Scope)" →
  "(§4 B26c)".
- **§2, a new row** (after the 0.13.27 row):
  ```
  - [ ] drop-frontend syncs contract 0.13.28 (B26b part 1, merged `<merge>`, after B22f's 0.13.27). Not breaking:
    `kind` was marked and never sent, and only output is added; no operation, `ErrorCode`, golden or migration
    change. **Mini-app:** `kind` is **required and nullable** in three places: `DropDetail.phases[].kind` (openapi
    `Phase`), the WS snapshot's `phases[].kind`, and the lobby's `phase.kind` (`lobby`, `lobby.tick`: the kind at
    `phase.index`). WARMUP, HEATING, HOT, FINAL, LAST, in order, each at most once, the last FINAL or LAST. The phase
    word and the FINAL / LAST red come from `kind`, never from the index or the reset, even for an old drop (the
    server names a drop stored without kinds by its count). **null only for a 6–8-phase drop** (every phase of it;
    admin create allows 8 until B26c): show a neutral phase (its number), never an index-based name, and keep null
    away from `assertPhase` (it throws past five). **During the deploy** a phase can arrive without `kind` (an
    older API or gateway, a read cached a moment before): treat a missing `kind` like null. **Types:** `kind?:` →
    `kind: "WARMUP" | "HEATING" | "HOT" | "FINAL" | "LAST" | null` on openapi `Phase`, WS `phase` and
    `lobbyFields.phase` (`ws-types.ts`). **Mocks, fixtures, samples:** a `kind` on every phase (the five
    `GET /config` `defaultDrop` gives). **Marks table:** `Phase.kind`, `ws:phase.kind`, `ws:lobbyFields.phase.kind`
    go; `AdminPhase.kind` (B26c) is new; every other B26b row becomes B26c. **Admin (V14):** admin create's phases
    are `AdminPhase` (`{fromS, resetS}`; the request is unchanged, only the generated type's name changes); a `kind`
    there is still 422 `VALIDATION` (`loc ["body","phases",i,"kind"]`) until B26c; its 201 now carries `kind` on
    every phase (by the rule); a replay of a create first sent before 0.13.28 returns its stored 201 without it
    (read the drop again). **Retires:** the index-based phase names in live mode (`phases.ts`' "the fifth reads as
    Final"). Requests answered: 019, the rest (the phase kinds a live join relies on; 019 is `synced` on their side
    since 0.13.13). Deploy: the API and the gateways first, or together (no migration). Told by /pm, ⟨date told⟩ —
    B26b report §1, CHANGELOG 0.13.28 — before live mode names phases from the server (assumed)
  ```
- **§2 pointer fixes:**
  - In the 0.13.11 row, after "`kind` is B26b's", add "(served since 0.13.28, the B26b row below)".
  - In the 0.13.15 row, after "the phase by `index` until B26b)", add "(served, required and nullable, in 0.13.28)".
  - Optional: in the 0.13.13 row, "(019, V4)" → "(019, V4; 019's rest in 0.13.28)".
- **§3, two new rows** (after B22f's row):
  ```
  - [ ] **B26b** (merged `<merge>`): `make gate` owed at the owner's word (27 and 30 Nov 2026).
    - **Selection:** `make gate DRY=1` on `9425aa0`'s tree: 114 of 172 slow files, 1,959 of 2,810 slow tests (wide:
      `tests/_drops.py`'s `insert_drop` and `app/modules/drops/service.py` reach most rigs); no migration; perf
      paths `app/modules/live/{lobby,messages,snapshot}.py`, 19 perf tests (the row below).
    - **Gate command:** `make gate DIFF=<merge>^1..<merge>`, or the combined `make gate DIFF=c6e974d..<merge>`
      (which also covers the rows from B21d's to B22f's and B27c's).
    - **Ran instead:** see B26b's §1 row (the five slow files 138 passed on `284d6f1`, not re-run after `3b533a9` /
      `1530203`; `test_admin_drops_api.py` and `test_b26_migration.py` got only comment edits and were not run).
    - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B26b report §3, §5 — before
      the demo (assumed, as B22f's)
  - [ ] **B26b** (merged `<merge>`): `make perf AB=main` **required, owed** (the owner, 30 Nov 2026: features and
    integration first, perf and hardening later): the gateway's snapshot and lobby (`app/modules/live`), 19 perf
    tests. Expected neutral (the kinds are read once per snapshot read from the row's jsonb, one tuple index per
    lobby build, five short strings more per snapshot); not measured (on battery). **Reusing the A/B:** the quiet
    slot's `make perf AB=788b43c` on main after `<merge>` measures B26b too, and a neutral result closes this row.
    Otherwise run `make perf AB=f2e9fb6` (`<merge>^1`, B26b alone). AC power, `make dev` stopped, alone, after the
    gate — B26b report §5 — before the demo (assumed)
  ```
- **§4:**
  - **Remove the `### B26b` heading and its two rows.** Its 019 row is done by B26b (CHANGELOG 0.13.28 "Contract
    requests answered: 019, the rest") and merges with it, so it goes rather than being ticked. Its admin-create row
    moves to the new heading below.
  - **`### B26c`, new heading** (where `### B26b` was, after `### B25`):
    ```
    ### B26c

    - [ ] Admin create: `validate_phase_kinds`, `validate_phases(…, None)` everywhere, an upper cap on `fromS` /
      `resetS`, the `RESET_BELOW_30S` rename and the 422s naming the safety stop (`MAX_DURATION_OUT_OF_RANGE`,
      `PHASE_AFTER_SAFETY_STOP`: §1's B26a row, its left NIT); all in patches together with V14 (moved from B25's
      lockstep row) — B18 report Follow-ups, B17 contract-keeper, B26a contract-keeper NIT, B26b plan §6 — B26c's
      spec Scope
    - [ ] One `PhaseKind`: `app/shared/config.py` keeps its own Literal, and its `_DEFAULT_KINDS` duplicates
      `core.schedule.PHASE_KINDS` (only start-up validation keeps the values equal); one source, B26c's plan picks
      which — B26b concurrency-clock NIT 3 (left: `config.py` is imported by every process, so it would have
      widened the owed gate for a type-only cleanup), report §4 — B26c (it changes admin create's terms next to it)
    ```
  - **`### B25`, the lockstep row:** "(B26b refuses `maxDurationS`, B25 refuses `minRegistrations`)" → "(B26c
    refuses …)". Change "— B26b first, then B25" → "— B26c first, then B25".
  - **`### B09f (parked)`, the `in_final_phase` row:** "close by kind FINAL / LAST (kinds stored from B26b)" →
    "close by kind FINAL / LAST (readable since B26b, 0.13.28: `core.schedule.phase_kinds` names every drop of 1–5
    phases, stored or by count, and `kind_at(kinds, index)` gives the phase's kind; None for 6–8 phases until B26c
    caps admin create at 5)".
  - Optional, the "Three specs' Gates still say `make verify`" row: "B26a's and B26b's specs say it" → "B26a's,
    B26b's and B26c's specs say it".

**README.md "## Next up"** (the whole section):
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 30 Nov 2026, main `<merge>` (contract 0.13.28, migration head 0020; next 0021). M1 left: B16b (the sender
ID). M2: B26c (V14). M3: B22e, B25 (V14); B23b, B23c. Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B22e](B22e/spec.md) — 0021's `registrations` index (launch blocker), Me's stats and onboarding (M, ~2 h
  + gates, assumed; its spec's B22g split if the index work grows). The owner's order (30 Nov 2026). Perf owed, not waited for.
- **Then (the owner's order, 30 Nov 2026, relayed word for word by drop-frontend's PM: "i want to complete
  functionalies and integration with our backend", perf and hardening later):** [B23b](B23b/spec.md);
  [B23c](B23c/spec.md) (022 asked at its plan); [B25](B25/spec.md) (its admin-create change after B26c's). One at
  a time: each bumps the contract. [B21j](B21j/spec.md) later, with the perf work.
- **Not to pick yet:** [B26c](B26c/spec.md) — the board lists it ready once B26b is merged, but it is timed with
  drop-frontend's V14 admin console (on hold): start it when V14 is scheduled.
- **Alongside, own session:** none. Every ready feature bumps the contract; B16b waits on the sender ID; B12a–c are
  hardening (later, the owner's order).
- **Your asks:** one quiet slot, deferred (30 Nov 2026): `make gate DIFF=c6e974d..<merge>`, then `make perf
  AB=788b43c` (now also B26b's); B22e's D1; B21j's D1 or its top-up held; verify's wrong-try recount; rule 2,
  PRD; `endedAt`; join burst; KYC; `.env` (add `ADMIN_JWT_PUBLIC_KEY_PATH` from `.env.example`).
- **Owed before launch:** §3 — demo: gates B21d…B26b and B27c, perf B20b…B20d and B26b, full verify, rule 2/11,
  PRD, B27b's `make dev`, B27c's wss room; staging: deploys, 0017, 0020, break count; paid production: B20e, KYC;
  pilot: B18 A/B, B21a knee; launch: B12, the `registrations` index (B22e).
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.28 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.27 told; 0.13.28 ⟨date told⟩); F12e's wss room run on the `DEV_TLS=1` stack → drop-frontend; V5 →
  B21's deploy; V14 → B26c, B25's admin create; sender ID → B16b; 022 → B23c.
```
Optional, the owner's edits: the Parked B26 line "split into B26a (merged f6b45b0) and B26b" → "split into B26a
(merged f6b45b0), B26b (merged `<merge>`) and B26c"; a Parked line "B26c — blocked: timed with drop-frontend's V14
admin console (on hold)", so the board stops listing B26c as ready.

**The lead's close:** BACKLOG +5 rows (§1 B26b; §2 the 0.13.28 sync; §3 B26b's `make gate` and its
`make perf AB=main`; §4 B26c NIT 3), 1 moved (§4 B26b's admin-create row → `### B26c`, B26a's left NIT folded in),
0 ticked, 1 removed (§4 B26b's 019 row, done). NEW TASKS: none (B26c drafted at the plan gate; no MAJOR, money,
lock, clock or security bug left).
- **NEXT:** B22e — 0021's `registrations` index, Me's stats and onboarding · M (~2 h + gates, assumed: 6 criteria,
  one migration on a bid-transaction table, so every perf test runs, B13d) · why: the owner's order of 30 Nov 2026;
  B26c waits on V14 · start: `/task B22e`. **THEN:** B23b (017 accepted on their side), B23c (022 proposed, asked at
  its plan). **ALONGSIDE:** none (every ready feature bumps the contract; B22e takes 0021).
- **ASKS FOR THE OWNER:** merge `task/B26b` (unblocks B22e's 0.13.29 and drop-frontend's 0.13.28 sync); the quiet
  slot (`make gate DIFF=c6e974d..<merge>`, then `make perf AB=788b43c`: closes the §3 gate rows B21d…B26b and the
  perf rows, B26b's included); optional: a Parked line for B26c until V14; B22e's D1 at its gate; carried over:
  B21j's D1 or its top-up held, verify's wrong-try recount, rule 2, PRD, `endedAt`, join burst, KYC, `.env`.
- **WAITING ON OTHERS:** V14 → B26c (and B25's admin-create change); 022 → B23c.
- **DRIFT:** README's Next and Waiting lines name B26b (the Next up above fixes both); B26a's §1 row, B25's lockstep
  row and B09f's row name B26b for B26c's work (the retags above); after the merge the board lists B26c "ready"
  (the README line above, or the owner's Parked line); `make board` from a worktree says "drop-frontend not found"
  (`../drop-frontend` resolves inside `.claude/worktrees`; set `DROP_FRONTEND_DIR`, or an optional §4 "No task yet"
  row for `tools/board.py` to resolve from the main checkout); `.claude/worktrees/magical-yalow-bd54ca` is still on
  the merged `claude/b21a-2944b9` (carried over from B22f's close).
