# B26c report — admin create with phase kinds, no hard stop and no funding gate (contract 0.13.36; B25c folded)

Branch `task/B26c`, cut from main `0c4ebe3` and rebased onto `5ba5e2f` (after B25d's merge `7d19822`: migration
head 0024), in worktree `youthful-aryabhata-3cff85`, started by /pm (`/task B26c auto`). **Contract 0.13.36**
(patch: the owner, 3 Dec 2026, via /pm: "ship B26c as patch 0.13.36"). **No migration** (head stays 0024), no
golden file, `ErrorCode`, flag or WS event. Not pushed, not merged; the shared dev database untouched
(Testcontainers only).

## 1. What changed
- **Contract 0.13.36** (first, `43caf85`): `AdminDropCreate` loses `maxDurationS` and `minRegistrations`
  (`additionalProperties: false` → 422) and describes every phase rule with its `errors[].type` in check order;
  `AdminPhase.kind` required (the five, never null), `fromS` / `resetS` carry their limits; `DropDetail.maxDurationS`
  always null (still `[integer, null]`, deprecated); `AdminDropRow.minRegistrations` removed; the prose of `/config`,
  `POST /admin/drops` (and its 422), publish, `Phase.kind` and the two WS `kind` descriptions; every B26c / B25c mark
  gone. CHANGELOG 0.13.36 (breaking for admin-create clients; mini-app: nothing).
- **`app/core/schedule.py`** (`7c603f8`): `MAX_PHASES = len(PHASE_KINDS)` (5); `validate_phases(phases)` without
  the safety stop (`MAX_DURATION_S`, `MAX_DURATION_OUT_OF_RANGE`, `PHASE_AFTER_SAFETY_STOP` removed); the caps
  `MAX_RESET_S = 3600` (`RESET_TOO_LONG`) and `MAX_FROM_S = 10800` (`PHASE_TOO_LATE`); `RESET_BELOW_30S` →
  `RESET_TOO_SHORT`. `validate_phase_kinds` returns `(code, index)` and takes any values (a missing kind is
  `KIND_UNKNOWN`); new `validate_stored_kinds` (publish: none stored passes; else the kind rule).
- **`app/shared/config.py`**: `PhaseKind` and the default kinds from `core.schedule` (its own `Literal` and
  `_DEFAULT_KINDS` gone, BACKLOG §4 B26c row 2); the start-up check runs the same phase rules as admin create, so the
  default terms now meet the caps too.
- **`app/modules/drops`** (`88f4f19`): `DraftSpec` takes `kinds`, loses `max_duration_s` / `min_registrations`;
  `create_draft` checks ladder → phases → kinds → product → schedule; `repo.insert_draft` stores each phase's
  `kind`, lets `max_duration_s` take its column default and writes `min_registrations = 0`; `publish` re-runs the
  phase rules and `validate_stored_kinds`; `DropView` loses `max_duration_s` / `min_registrations` (no reader
  left) and gains `stored_kinds`; `DropDetailOut.max_duration_s` is `None`; the 422 messages name no safety stop.
  The bid path's `DropForBid`, the engine's `DueDrop`, lifecycle's `DropForLifecycle` and the live view keep their
  fields (perf paths, untouched).
- **`app/modules/admin`**: `PhaseIn.kind: PhaseKind` (required); `AdminDropCreateIn` without the two fields;
  `AdminDropRowOut` without `min_registrations`; the `drop.created` audit data has `phaseKinds` and neither field.
- **`tools/staging_drops.py`**: sends the default kinds, neither field; `--min-registrations` removed.
- **Docs** (`402bb2a`): `app/core/README.md`, `app/modules/drops/README.md`, `app/modules/admin/README.md`,
  ADR-020 "As built (B26c)", the Postman collection's create body (kinds, no fields), `render-staging.md`'s B26c
  notes (deploy the tool with the server; re-import the collection), B26c spec's Status.
- **Tests**: `tests/_api.py` `drop_body` (kinds, no fields); `tests/_drops.py` (`kinds` may hold None, a stored
  null); `unit/core/test_schedule.py`, `property/test_schedule_props.py`, `unit/test_admin_create_phases.py`,
  `unit/test_client_config.py`, `unit/test_staging_drops.py`, `integration/test_admin_drops_api.py`,
  `integration/test_render_predeploy.py`, `contract/test_b05…`, `contract/test_b17_v2_contract.py`.

## 2. Criteria ↔ evidence

All in `make check` (fast) or the by-file slow runs of §3; every row passes.

| # | Criterion | Evidence |
|---|---|---|
| 1, 2 | `maxDurationS` and `minRegistrations` refused (422 VALIDATION) | `unit/test_admin_create_phases::test_max_duration_and_min_registrations_are_refused` (4 cases, `extra_forbidden` at the field); `integration/test_admin_drops_api::test_create_body_is_exact` (incl. `maxDurationS` 10800, `minRegistrations` 2); `contract/test_b05…::test_admin_create_body_matches_contract` |
| 3 | Every phase needs a kind from the five (and one per phase: `test_one_kind_per_phase_or_a_422`) | `test_admin_create_phases::test_a_phase_needs_a_kind`, `::test_an_unknown_kind_is_refused` (5 values); `test_create_body_is_exact`; the B05 contract test (missing, unknown, null kind) |
| 4 | Kind order and last kind, at `phases[i].kind` | `unit/core/test_schedule::test_phase_kinds` (18 cases with index); `test_admin_drops_api::test_create_phase_rules_422[kinds_not_in_order, last_kind_not_final]` |
| 5 | 1–5 phases | `test_schedule::test_validate_phases`, `::test_constants_follow_the_prd`; `test_create_phase_rules_422[six_phases, no_phases]` |
| 6 | Caps (`reset_too_long`, `phase_too_late`) | `test_schedule::test_caps_are_inclusive`, `::test_validate_phases`; `property/test_schedule_props::test_the_verdict_is_the_rules`, `::test_accepted_lists_are_safe_for_the_clock`, `::test_bids_on_accepted_phases_never_shorten_the_clock`; `test_create_phase_rules_422[reset_too_long, phase_too_late]` |
| 7 | `reset_too_short`; no rule or message names the safety stop | `test_schedule::test_no_safety_stop_rules`, `::test_checks_run_in_a_fixed_order`; `test_create_phase_rules_422[reset_too_short]`; `test_create_reset_minimum_is_10_s`; `unit/test_client_config` (`RESET_TOO_SHORT`, `RESET_TOO_LONG` at start-up) |
| 8 | Kinds stored and served as given | `test_admin_drops_api::test_create_stores_and_serves_the_kinds` (row JSON, the 201, the public read after publish: WARMUP, HOT, LAST); `test_create_draft_201_and_audited` |
| 9 | Publish: kind-less 1–5 published by count; 6 phases (or a reset over an hour) refused; stored kinds re-checked | `test_admin_drops_api::test_publish_a_draft_without_kinds`, `::test_publish_refuses_an_old_draft_past_todays_rules` (6 phases; a 2 h reset), `::test_publish_checks_stored_kinds` (3 cases); `test_schedule::test_validate_stored_kinds`; `test_schedule_props::test_what_publish_takes_is_served_as_stored` |
| 10 | `DropDetail.maxDurationS` always null | `test_create_draft_201_and_audited` (201); `integration/test_drops_api::test_detail_fields`, `::test_max_duration_is_null` (a row stored with 3600) |
| 11 | `AdminDropRow` without `minRegistrations` | `test_admin_drops_api::test_admin_list_rows` |
| 12 | Insert: `min_registrations` 0, `max_duration_s` the default | `test_create_draft_201_and_audited` (the row: 10800, 0) |
| 13 | Audit: `phaseKinds`, neither field | `test_create_draft_201_and_audited` |
| 14 | One `PhaseKind` | `unit/test_client_config::test_one_phase_kind` |
| 15 | Contract 0.13.36: no B26c / B25c mark, implemented view = code | `contract/test_b17_v2_contract::test_no_b26c_mark_left` (and C14, C16, `DEPRECATED`); `contract/test_b05…` (4 tests); `test_contract_valid::test_app_version_matches_contract`; `python -m tools.contract_drift` → OK |
| 16 | Staging tool: kinds, neither field, no flag | `unit/test_staging_drops` (incl. `test_no_min_registrations_flag`); `integration/test_render_predeploy::test_a_staging_product_makes_a_valid_drop` |
| 17 | The default terms pass the rules | `test_schedule::test_default_phases_are_valid`; `test_client_config::test_the_default_terms_take_admin_creates_caps` |

## 3. Runs (the owner's rule for this run: no `make gate` / `make perf` / `make verify`)

AC power, 13 GiB free, load 3–5 before the runs; no other session's pytest running.
- **`make check`** on `18fc0b8`: green — ruff, mypy (changed files), **4912 passed, 1 skipped** (unit, property,
  golden), import-linter 6 contracts KEPT (1 m 32 s). The first run (`ad5e838`) failed on
  `property/test_b26_every_drop_ends.py` (it still called `validate_phases(phases, None)`): fixed in `18fc0b8`.
- **`make golden`**: no diff. **`python -m tools.contract_drift`**: OK (marks left: B21h 1, B23f 1).
- **Slow, by file** (`-o faulthandler_timeout=600 --no-cov`, `-p no:randomly`):
  `integration/test_admin_drops_api.py` **80 passed** (one failure in a new assertion on the first run: a key
  reuse has no `errors[]`; fixed, rerun green); `integration/test_drops_api.py` **57 passed** (after fixing
  `test_detail_fields`'s `maxDurationS == 10800`); `integration/test_admin_postpone_api.py` **19 passed**;
  `integration/test_my_drops_api.py` **20 passed**; `integration/test_bids_api.py` **56 passed** (the bid-path
  smoke); `contract/test_b05_responses_match_contract.py` **4 passed**; `integration/test_render_predeploy.py`
  **10 passed**; and, for reach, `integration/test_admin_lifecycle_api.py` **37**, `test_admin_auth.py` **26**,
  `test_join_api.py` **30**, `test_b31_shared_reads.py` **4**, `test_share_page.py` **23** (all on `18fc0b8`).
- **After the review fixes (`00dd1bf`):** `make check` green — **4913 passed, 1 skipped**, 6 import contracts kept
  (2 m 12 s, load ~10 from other work); `tools.contract_drift` OK; the B17, contract-valid and marks tests green;
  slow by file: `integration/test_admin_drops_api.py` **81 passed** (the new long-reset publish case),
  `integration/test_drops_api.py` **57 passed**, `contract/test_b05…` **4 passed**. The other slow files above
  touch nothing the fixes changed (texts, a test, a 422 before the insert, a type).
- **Not run (owed, BACKLOG §3):** `make gate` — the `tests/_api.py` `drop_body` change reaches nearly every slow
  test through `ApiRig` (24 files create drops through admin create; the rest of them unrun here). `make perf
  AB=main` is not required: no perf-path file and no migration (plan, the project-lead's scope). `make verify`:
  at the owner's word.

## 4. Deviations from the plan
- `test_b26c_marks_gone` is named `test_no_b26c_mark_left` (the file's pattern).
- **The default drop terms now meet the caps too** (one rule set, plan §1): a deployment whose
  `DEFAULT_DROP_PHASES` has a phase from past 3 h or a reset over an hour no longer starts. The defaults (Last call
  from 60 min, 5:00 first reset) pass; B18's `test_a_safety_stop_is_not_checked` (Last call from 4 h) became
  `test_the_default_terms_take_admin_creates_caps`.
- **`property/test_b26_every_drop_ends.py`** (not in the plan's list): it now draws today's phase lists and the
  wider ones stored before B26c (up to 8 phases, starts to 4 h, resets to an hour), so the "every drop ends"
  property still covers old live drops.
- **`integration/test_admin_postpone_api.py::test_a_moved_drop_starts_without_the_funding_gate`** sets
  `min_registrations = 2` in its migrator statement: admin create now stores 0, and the test is about a drop
  under its minimum.
- `tests/_drops.py`: `kinds` may hold None (a stored null), for publish's partial-set test.

## 5. Reviews (the lead's panel: contract-keeper, concurrency-clock light; ledger-money and security-privacy not needed)

Both on `18fc0b8`, read-only; **no BLOCKER or MAJOR**. Every finding fixed in `00dd1bf`.
- **concurrency-clock** (light; ran the core unit and property files, 150 passed): the caps bound everything the
  clock and engine receive (Python ints and `timedelta`; no SQL arithmetic on `phases` since 0016; deadlines at
  most start + 1 h, boundaries at most start + pauses + 3 h); lock, transaction scope and clock reads unchanged
  (`lock_for_publish`, then `db_now_ms`, then pure checks on the locked row); old SCHEDULED / LIVE / PAUSED drops
  never re-checked; `kind` never hashed (every reader builds `Phase(from_s, reset_s)`; `h0` serializes pairs).
  - MINOR 1, the every-drop-ends property's old branch never drew resets past an hour → it draws up to the old
    stop's 3 h, and "today" requires resets ≤ 3600.
  - MINOR 2, an old DRAFT with a first reset of 3601–10800 s is refused at publish (`reset_too_long`) but untested
    and unwritten → `test_publish_refuses_an_old_draft_past_todays_rules[reset_over_an_hour]`, plan D1, the drops
    README, the comment in `publish`, the contract's publish text, CHANGELOG and runbook.
  - NIT 1, a `DraftSpec` with more or fewer kinds than phases would be a 500 from `zip(strict=True)` → a 422
    `guardrail.kinds_length` before the insert (`test_admin_create_phases::test_one_kind_per_phase_or_a_422`).
  - NIT 2, `repo.insert_draft` typed the kind as `str` → `PhaseKind`.
- **contract-keeper** (ran `make openapi`, the drift tool, the B17 and contract-valid tests): request and response
  schemas match the code; all six B26c / B25c marks gone; the `errors[].type` list and its order match
  `service.py` and `core.schedule`; WS descriptions accurate; the CHANGELOG says plainly it is breaking, shipped as
  a patch on the owner's word, and the mini-app has nothing to do.
  - MINOR 1, publish's text said "422 VALIDATION" though its first re-check is the ladder (`LADDER_INVALID`) →
    "in create's order: the ladder (422 LADDER_INVALID with `reason`), then …"; `AdminDropCreate`'s last line
    names the ladder too.
  - MINOR 2, `guardrail.kind_unknown` (publish, a partial stored set) was named nowhere → named in publish's text
    and the CHANGELOG.
  - MINOR 3, no "Sync 0.13.36" line → added (the generated-type changes, the marks-table rows that go).
  - NITs: publish's CHANGELOG bullet and the runbook name the long-reset refusal; the lifecycle command's 422 says
    "a phase, kind or schedule rule"; `phases_length`'s `loc` is `phases` itself; `DropDetailOut.max_duration_s` has
    no default (required in the generated schema, as in the contract); a CHANGELOG line on replays across the
    deploy (an old command's stored `AdminDropRow` may carry `minRegistrations`; an old create retried answers
    422: check `GET /admin/drops`); four stale "until B26c" test texts reworded; `contracts/README.md`'s rules line
    gets the owner's patch exception (B25's 0.13.32, B26c's 0.13.36).

## 6. Follow-ups
1. **Deploy** (with the staging redeploy, BACKLOG §3): the staging tool ships with the server (plan D9); re-import
   the Postman collection after the deploy (a saved old create answers 422); staging DRAFTs of 6–8 phases can't be
   published (create them again).
2. **`Phase.kind` nullable** (plan D4): a data query on staging before launch (`SELECT count(*) FROM drops WHERE
   jsonb_array_length(phases) > 5`); if none, a later patch may narrow `kind` to non-null.
3. **B25c** closes as folded into B26c; its row 2 (`postponedFromStartAt` in the finance report) moves to "the next
   task that changes the finance report" (`reports` doesn't read `min_registrations`).
4. **drop-frontend:** /pm tells them 0.13.36 (V14 / F11 builds on it: kinds on every phase, 1–5 phases, neither
   field, the new `errors[].type` list).
5. **Board text:** README's "Your asks" still mentions `--start-in 60 --min-registrations 1` for test drops; the
   flag is gone with B26c.
