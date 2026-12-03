# B26c plan — admin create without a hard stop and with phase kinds; `maxDurationS` null (folds B25c)

**auto-approved** (`/task B26c auto`, started by /pm, 3 Dec 2026); **D0 answered by the owner** (3 Dec 2026, via
/pm, their words: "ship B26c as patch 0.13.36"): the breaking admin-create changes ship as patch 0.13.36, which
settles §7 conflict 1 (the contracts README's minor-bump rule). The other D-answers (§5) are the recommended ones
(the project-lead's scope brief and this plan), taken under **the owner's standing approval (27 Nov 2026)**. The owner, 3 Dec 2026:
drop-frontend's V14 admin console is the next phase, "Start B26c" (the V14 hold is lifted).

Branch `task/B26c` from `main` `0c4ebe3`, rebased onto `5ba5e2f` (B25d merged `7d19822`: migration head 0024,
contract still 0.13.35). Contract **0.13.36** (patch:
delivers 0.13.0's approved admin-create items, D0). **No migration** (head stays 0024, B25d's). No golden file (`gen_golden.py` has no phase-guardrail case), no `ErrorCode`, no flag, no WS event.

**Folds B25c** (admin create refuses `minRegistrations`): the same files (`admin/schemas.py`, `admin/router.py`,
`drops/service.py`, `drops/repo.py`, `tools/staging_drops.py`, `tests/_api.py`, `AdminDropCreate`) and the same
owner ask; one breaking admin-create patch instead of two. B25a (its dependency) is merged (`444bb93`). B25c's spec
closes as folded at the close.

**Gates** (the owner's rule for this run: no `make gate` / `make perf` / `make verify`): `make check`, the new and
changed fast tests, and by file the slow tests listed in §6. `make gate` is **owed** (BACKLOG §3). `make perf
AB=main` is **not required**: no file on `PERF_PATHS` or the HTTP stack changes (`app/core/schedule.py`,
`app/modules/drops`, `app/modules/admin`, `app/shared/config.py`, `tools/`, `contracts/`), no migration;
`app/modules/lifecycle`, the live view and the engine's `DueDrop` keep their `max_duration_s` /
`min_registrations` fields untouched. Reviews: contract-keeper, concurrency-clock (light: publish's checks and the
caps that now bound the clock's inputs).

## 1. What changes

- **`core.schedule`** (pure):
  - `MAX_PHASES = len(PHASE_KINDS)` (5; was 8).
  - The safety stop goes from the guardrails: `validate_phases(phases)` loses its `max_duration_s` parameter, and
    `MAX_DURATION_S`, `MAX_DURATION_OUT_OF_RANGE` and `PHASE_AFTER_SAFETY_STOP` go (the spec: "the safety-stop
    rules go with the field"). One rule set at create, at publish and at the config's start-up check.
  - **Caps** (D2): `MAX_FROM_S = 10_800` (`PHASE_TOO_LATE`, `guardrail.phase_too_late`) and `MAX_RESET_S = 3_600`
    (`RESET_TOO_LONG`, `guardrail.reset_too_long`).
  - **Rename** (D3): `RESET_BELOW_30S` → `RESET_TOO_SHORT` (`guardrail.reset_too_short`).
  - Order, first failure wins: `PHASES_LENGTH`; `FIRST_PHASE_NOT_AT_0`; then phase by phase in list order
    `RESET_TOO_SHORT`, `RESET_TOO_LONG`, and from the second phase `PHASES_NOT_INCREASING`, `RESET_INCREASES`,
    `PHASE_TOO_LATE` (the old relative order, the cap where the safety-stop rule was).
  - `validate_phase_kinds(kinds)` returns `(code, index)` like `validate_phases` (index of the first bad kind;
    None for `KINDS_LENGTH`), so the API can point at `phases[i].kind`. It takes `Sequence[object]` (a missing
    stored kind is `KIND_UNKNOWN` at its index).
  - New `validate_stored_kinds(stored)`: a DRAFT's stored kinds at publish (D1): none stored → OK (made before
    B26c; served by `phase_kinds`' count rule); otherwise `validate_phase_kinds` (so a partial set is refused).
  - `phase_kinds` / `default_kinds` / `kind_at` stay (B26b's read rule, for drops stored without kinds).
- **`drops`**:
  - `DraftSpec` loses `max_duration_s` and `min_registrations`, gains `kinds`. `create_draft`: ladder → phases →
    kinds (`validate_phase_kinds` → 422 VALIDATION at `["body","phases",i,"kind"]`) → product → schedule.
  - `repo.insert_draft` stores each phase's `kind` beside `from_s` / `reset_s` (as `tools/seed.py` since B26b),
    omits `max_duration_s` (the column's `DEFAULT 10800`, unused since B26a) and writes `min_registrations = 0`
    ("no minimum": decides nothing since B25a; 0001's `NOT NULL CHECK (>= 0)` has no default) (D6).
  - `publish`: the phase rules again (a 6–8-phase DRAFT → 422 `guardrail.phases_length` at `["drop","phases"]`),
    then the stored kinds (`validate_stored_kinds` → 422 at `["drop","phases",i,"kind"]`) (D1). Lock and clock
    reads unchanged (`lock_for_publish` `FOR UPDATE`, the DB clock after it).
  - `DropView` loses `max_duration_s` and `min_registrations` (no reader left) and gains `stored_kinds` (raw, for
    publish); `_COLS` keeps reading the row's columns for the other readers only where they need them.
  - `DropDetailOut.max_duration_s` is always null (public reads and admin create's 201).
  - The 422 messages: "give 1 to 5 phases", "a reset must be at least 10 s", "a reset can be at most 3600 s (1 h)",
    "a phase must start within 10800 s (3 h)", the two kind messages; none names the safety stop.
- **`admin`**: `PhaseIn.kind: PhaseKind` (required; an unknown value → pydantic's 422 VALIDATION);
  `AdminDropCreateIn` loses `max_duration_s` and `min_registrations` (bodies are exact: 422 `extra_forbidden`);
  `AdminDropRowOut` loses `min_registrations`; the `drop.created` audit data loses `maxDurationS` /
  `minRegistrations` and gains `phaseKinds` (`phases` stays `[[fromS,resetS],…]`) (D7). No contract operation serves
  that payload.
- **`app/shared/config.py`** (BACKLOG §4 B26c row 2): `PhaseKind` and the default kinds come from `core.schedule`
  (`PhaseKind`, `PHASE_KINDS`); its own `Literal` and `_DEFAULT_KINDS` go. The start-up check keeps
  `validate_phases` (now without the safety-stop argument) and `validate_phase_kinds`.
- **Callers of admin create in this repo** (D9): `tools/staging_drops.py` sends the default kinds and neither
  `maxDurationS` nor `minRegistrations`; its `--min-registrations` flag goes. The Postman collection
  (`docs/postman/drop-staging-admin.postman_collection.json`) and `docs/runbooks/render-staging.md`'s lines follow.
- **Docs**: `app/core/README.md`, `app/modules/drops/README.md`, `app/modules/admin/README.md` (if they name the
  fields), ADR-020's "As built (B26c)" note, B26c spec's Status (the hold lifted).

## 2. Acceptance criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| 1 | Admin create refuses `maxDurationS` (422 VALIDATION) | `test_admin_drops_api::test_create_body_is_exact` (`maxDurationS`: 10800 and null); contract `test_b05…::test_admin_create_body_matches_contract`; `unit/test_admin_create_phases::test_max_duration_and_min_registrations_are_refused` |
| 2 | Admin create refuses `minRegistrations` (B25c) | same three |
| 3 | Every phase needs a `kind` from the five (missing or unknown → 422 at `["body","phases",i,"kind"]`) | `unit/test_admin_create_phases::test_a_phase_needs_a_kind`, `::test_an_unknown_kind_is_refused`; `test_create_body_is_exact` |
| 4 | Kinds in order, each once, the last FINAL or LAST (422 `guardrail.kinds_not_in_order` / `guardrail.last_kind_not_final` at the phase's `kind`) | `unit/core/test_schedule::test_phase_kinds` (with index); `test_admin_drops_api::test_create_phase_rules_422` (two new rows) |
| 5 | 1–5 phases (6 → `guardrail.phases_length`) | `test_schedule::test_validate_phases`, `::test_constants_follow_the_prd`; `test_create_phase_rules_422` (`six_phases`) |
| 6 | Caps: `fromS` ≤ 10800 (`guardrail.phase_too_late`), `resetS` ≤ 3600 (`guardrail.reset_too_long`), at the field | `test_schedule::test_validate_phases`, `::test_caps_are_inclusive`; `test_schedule_props::test_accepted_lists_are_safe_for_the_clock`; `test_create_phase_rules_422` (two rows) |
| 7 | `RESET_TOO_SHORT` (`guardrail.reset_too_short`, "a reset must be at least 10 s"); no rule or message names the safety stop | `test_schedule::test_checks_run_in_a_fixed_order`, `::test_no_safety_stop_rules`; `test_create_phase_rules_422`; `test_create_reset_minimum_is_10_s`; `unit/test_client_config` (start-up message) |
| 8 | The kinds are stored with the phases and served as given; never hashed | `test_admin_drops_api::test_create_stores_and_serves_the_kinds` (row's `phases` JSON, the 201 and the public read after publish: a 3-phase WARMUP, HOT, LAST drop is served so, not by the count rule); `hash_0` reads `Phase(from_s, reset_s)` only (existing B26b tests) |
| 9 | Publish: a kind-less DRAFT of 1–5 phases publishes, named by count; a kind-less 6-phase DRAFT → 422 `guardrail.phases_length` at `["drop","phases"]`; stored kinds checked again (a partial or out-of-order set → 422 at `["drop","phases",i,"kind"]`) | `test_admin_drops_api::test_publish_a_draft_without_kinds`, `::test_publish_refuses_six_phases`, `::test_publish_checks_stored_kinds`; `test_schedule::test_validate_stored_kinds` |
| 10 | `DropDetail.maxDurationS` always null (admin 201, public read; also a drop stored with 3600) | `test_admin_drops_api::test_create_draft_201_and_audited`; `test_drops_api::test_max_duration_is_null` |
| 11 | `AdminDropRow` has no `minRegistrations` | `test_admin_drops_api::test_admin_list_rows` |
| 12 | The insert writes `min_registrations = 0` and the column default 10800 for `max_duration_s` | `test_create_draft_201_and_audited` (the row) |
| 13 | Audit: no `maxDurationS` / `minRegistrations`, `phaseKinds` added | `test_create_draft_201_and_audited` |
| 14 | One `PhaseKind` (config takes core's) | `unit/test_client_config::test_one_phase_kind` |
| 15 | Contract 0.13.36: no mark names B26c or B25c; `AdminPhase.kind` required; the implemented view matches the code | `contract/test_b17_v2_contract` (C14, C16, `DEPRECATED`, `test_b26c_marks_gone`); `contract/test_b05…` (request and response schemas); `test_contract_valid::test_app_version_matches_contract`; `python -m tools.contract_drift` |
| 16 | The staging tool sends kinds, no `maxDurationS` / `minRegistrations`; no `--min-registrations` | `unit/test_staging_drops` |
| 17 | The config's default terms still pass the guardrails | `test_schedule::test_default_phases_are_valid`; `unit/test_client_config` |

## 3. Files

- `contracts/openapi.yaml`, `contracts/ws-events.schema.json` (descriptions only), `contracts/CHANGELOG.md` — first.
- `app/core/schedule.py`, `app/core/README.md`.
- `app/modules/drops/{service,repo,schemas,interface}.py`, `README.md`.
- `app/modules/admin/{schemas,router}.py`, `README.md`.
- `app/shared/config.py`.
- `tools/staging_drops.py`; `docs/postman/drop-staging-admin.postman_collection.json`;
  `docs/runbooks/render-staging.md`; `docs/decisions/ADR-020-no-hard-stop.md` (As built); `docs/tasks/B26c/spec.md`
  (Status).
- Tests: `tests/_api.py` (`drop_body`: kinds, neither field), `tests/unit/core/test_schedule.py`,
  `tests/property/test_schedule_props.py`, `tests/unit/test_admin_create_phases.py`, `tests/unit/test_client_config.py`,
  `tests/unit/test_staging_drops.py`, `tests/integration/test_admin_drops_api.py`, `tests/integration/test_drops_api.py`,
  `tests/contract/test_b05_responses_match_contract.py`, `tests/contract/test_b17_v2_contract.py`.

## 4. Contract (first), patch 0.13.35 → 0.13.36

- `AdminDropCreate`: `maxDurationS` and `minRegistrations` leave `properties` and `required`
  (`additionalProperties: false` → 422); its `x-pending` goes; the description gives the V2 rules as built: 1–5
  phases each with a `kind`, the caps, every phase `errors[].type` (`phases_length`, `first_phase_not_at_0`,
  `reset_too_short`, `reset_too_long`, `phases_not_increasing`, `reset_increases`, `phase_too_late`,
  `kinds_not_in_order`, `last_kind_not_final`), no schema `maximum` (pydantic would answer a different type).
- `AdminPhase.kind`: required, marks gone; description.
- `Phase.kind`: required and nullable as before (D4); null only for a drop of 6–8 phases made before 0.13.36.
- `DropDetail.maxDurationS`: `[integer, null]`, deprecated, **always null**; `x-pending` gone.
- `AdminDropRow.minRegistrations`: removed (not in `required`).
- Prose: `/config`'s description, `POST /admin/drops`, the lifecycle command's publish text (a 6–8-phase DRAFT is
  refused; a DRAFT without kinds is named by count); WS `phase.kind` and `lobbyFields.phase.kind`.
- CHANGELOG 0.13.36: **breaking for admin-create clients** (none in drop-frontend: F11 has no commits; in this repo
  the staging tool and the Postman collection, updated here); **mini-app: nothing** (`maxDurationS` was already
  nullable; `kind` null stays possible for old 6–8-phase drops). B21j's bump moves to 0.13.37.

## 5. Decisions

- **D0 (owner ask, breaking):** deliver 0.13.0's approved admin-create items now as patch 0.13.36: refuse
  `maxDurationS` and `minRegistrations`; `kind` required on every phase, 1–5 phases; `fromS` ≤ 10800 and
  `resetS` ≤ 3600; `guardrail.reset_below_30s` → `guardrail.reset_too_short`; `DropDetail.maxDurationS` always
  null; `AdminDropRow.minRegistrations` no longer sent. Recommended: yes, as a patch (0.13.0's entry: "Both are
  request changes in a patch"; no drop-frontend client exists yet). **Answered: yes, patch 0.13.36** (the owner,
  3 Dec 2026, via /pm: "ship B26c as patch 0.13.36").
- **D1, publish of a DRAFT stored without kinds:** accept 1–5 phases, named by `phase_kinds` (as they are served
  already; nothing written, no backfill); 6–8 phases → 422 `PHASES_LENGTH`, and a first reset over an hour (taken
  before B26c) → 422 `RESET_TOO_LONG` (D2; concurrency-clock MINOR 2); stored kinds checked again; a partial set
  (SQL only) refused. Only staging and dev can hold such drafts.
- **D2, the caps:** `fromS` ≤ 10800 (today `fromS < maxDurationS ≤ 10800`: refuses nothing admin create accepts
  now); `resetS` ≤ 3600 (12× the default Warm-up 5:00; the countdown stays within 60:00). Today's 3601–10800 s
  first resets are refused (the tightening 0.13.0 declared).
- **D3, the rename:** `RESET_TOO_SHORT`, paired with `RESET_TOO_LONG`; names no number.
- **D4, `Phase.kind` stays nullable** (B26b D2 = A): staging may hold 6–8-phase drops made before 0.13.36 (not
  checked). A data query before launch decides whether it can narrow (a §4 row at the close).
- **D5, `MAX_PHASES` = `len(PHASE_KINDS)`**; the safety-stop parameter and rules removed rather than `None`
  everywhere.
- **D6, `min_registrations`:** the insert writes 0; no migration (a DEFAULT would be 0025 on `drops`, a bid-path
  table: every perf test, after B25d's 0024).
- **D7, the audit payload:** `phaseKinds` added, the two fields dropped.
- **D8, kind errors:** an unknown kind is the enum's (pydantic 422); order and the last kind are guardrails;
  `KINDS_LENGTH` can't fire through the API (`PHASES_LENGTH` runs first).
- **D9, the repo's own callers** (staging tool, Postman, runbook) change in the same commit as the server.

## 6. Backlog rows, gates, review panel

- **Taken:** §4 ### B26c row 1 (the spec's scope; closes B26a's left contract-keeper NIT on the 422 texts); §4
  ### B26c row 2 (one `PhaseKind`); §4 ### B25c row 1 (the lockstep: the fold).
- **Left:** §4 ### B25c row 2 (`postponedFromStartAt` in the finance report: `reports` isn't touched and doesn't
  read `min_registrations`) → "the next task that changes the finance report"; §1 B26a's review row; §4 the
  `.env` row; §4 B12a's drop-length row; the `tools/selection.py` rows.
- **Runs here, by file** (never while another session's slow tests or perf run; `-o faulthandler_timeout=600`):
  fast: `tests/unit/core/test_schedule.py`, `tests/property/test_schedule_props.py`,
  `tests/unit/test_admin_create_phases.py`, `tests/unit/test_client_config.py`, `tests/unit/test_staging_drops.py`;
  slow: `tests/integration/test_admin_drops_api.py`, `test_drops_api.py`, `test_admin_postpone_api.py`,
  `test_my_drops_api.py`, `test_bids_api.py` (a bid-path smoke), `tests/contract/test_b05_responses_match_contract.py`,
  `test_b17_v2_contract.py`; then `make check`, `python -m tools.contract_drift`, `make golden`.
- **Owed (§3):** `make gate` (the `tests/_api.py` change reaches nearly every slow test through `ApiRig`).
- **Review panel:** contract-keeper; concurrency-clock (light).

## 7. Doc conflicts (listed, settled by D0)

1. `contracts/README.md` (rules line): "breaking change → minor bump while < 1.0", against the marks rule (a task
   removes its marks in a 0.13.x patch) and 0.13.0's owner-approved line "Both are request changes in a patch".
   **Settled by the owner's answer to D0** (3 Dec 2026: "ship B26c as patch 0.13.36"): a task delivering 0.13.0's
   approved breaking items removes its marks in a patch; B25's 0.13.32 is the precedent.
2. B26c's and B25c's spec Status lines still say "on hold, timed with V14": lifted by the owner on 3 Dec 2026
   (B26c's Status fixed here; B25c marked folded at the close).

## 8. Risks

- **Clock:** the caps land in the same commit that stops taking `maxDurationS` (which bounded `fromS` and the
  first reset at 10800); without them a huge value would reach the engine's deadline arithmetic.
- **Coverage:** the by-file runs leave most slow tests for the owed gate (the `drop_body` change reaches them).
- **Deploy:** saved Postman requests answer 422 after the deploy until re-imported; staging DRAFTs with 6–8 phases
  can't be published (D1, by design).
- **Collision:** B25d may touch `tests/_api.py` or `tests/_drops.py`; whichever merges second rebases.
