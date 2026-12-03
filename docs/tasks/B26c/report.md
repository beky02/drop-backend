# B26c report — admin create with phase kinds, no hard stop and no funding gate (contract 0.13.36; B25c folded)

Branch `task/B26c`, cut from main `0c4ebe3` and rebased onto `ebc1b12` (after B25d's merge `7d19822`: migration
head 0024), in worktree `youthful-aryabhata-3cff85`, started by /pm (`/task B26c auto`). **Contract 0.13.36**
(patch: the owner, 3 Dec 2026, via /pm: "ship B26c as patch 0.13.36"). **No migration** (head stays 0024), no
golden file, `ErrorCode`, flag or WS event. Not pushed, not merged; the shared dev database untouched
(Testcontainers only).

## 1. What changed
- **Contract 0.13.36** (first, `73c00dc`): `AdminDropCreate` loses `maxDurationS` and `minRegistrations`
  (`additionalProperties: false` → 422) and describes every phase rule with its `errors[].type` in check order;
  `AdminPhase.kind` required (the five, never null), `fromS` / `resetS` carry their limits; `DropDetail.maxDurationS`
  always null (still `[integer, null]`, deprecated); `AdminDropRow.minRegistrations` removed; the prose of `/config`,
  `POST /admin/drops` (and its 422), publish, `Phase.kind` and the two WS `kind` descriptions; every B26c / B25c mark
  gone. CHANGELOG 0.13.36 (breaking for admin-create clients; mini-app: nothing).
- **`app/core/schedule.py`** (`b3ed516`): `MAX_PHASES = len(PHASE_KINDS)` (5); `validate_phases(phases)` without
  the safety stop (`MAX_DURATION_S`, `MAX_DURATION_OUT_OF_RANGE`, `PHASE_AFTER_SAFETY_STOP` removed); the caps
  `MAX_RESET_S = 3600` (`RESET_TOO_LONG`) and `MAX_FROM_S = 10800` (`PHASE_TOO_LATE`); `RESET_BELOW_30S` →
  `RESET_TOO_SHORT`. `validate_phase_kinds` returns `(code, index)` and takes any values (a missing kind is
  `KIND_UNKNOWN`); new `validate_stored_kinds` (publish: none stored passes; else the kind rule).
- **`app/shared/config.py`**: `PhaseKind` and the default kinds from `core.schedule` (its own `Literal` and
  `_DEFAULT_KINDS` gone, BACKLOG §4 B26c row 2); the start-up check runs the same phase rules as admin create, so the
  default terms now meet the caps too.
- **`app/modules/drops`** (`7a49065`): `DraftSpec` takes `kinds`, loses `max_duration_s` / `min_registrations`;
  `create_draft` checks ladder → phases → kinds → product → schedule; `repo.insert_draft` stores each phase's
  `kind`, lets `max_duration_s` take its column default and writes `min_registrations = 0`; `publish` re-runs the
  phase rules and `validate_stored_kinds`; `DropView` loses `max_duration_s` / `min_registrations` (no reader
  left) and gains `stored_kinds`; `DropDetailOut.max_duration_s` is `None`; the 422 messages name no safety stop.
  The bid path's `DropForBid`, the engine's `DueDrop`, lifecycle's `DropForLifecycle` and the live view keep their
  fields (perf paths, untouched).
- **`app/modules/admin`**: `PhaseIn.kind: PhaseKind` (required); `AdminDropCreateIn` without the two fields;
  `AdminDropRowOut` without `min_registrations`; the `drop.created` audit data has `phaseKinds` and neither field.
- **`tools/staging_drops.py`**: sends the default kinds, neither field; `--min-registrations` removed.
- **Docs** (`a69a6d1`): `app/core/README.md`, `app/modules/drops/README.md`, `app/modules/admin/README.md`,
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
Hashes are the branch's after its rebase onto `ebc1b12` (one board commit: BACKLOG only); every run below ran
on the same trees before that rebase (`00dd1bf` → `e44cb02`, `18fc0b8` → `ad69327`).
- **`make check`** on `ad69327`: green — ruff, mypy (changed files), **4912 passed, 1 skipped** (unit, property,
  golden), import-linter 6 contracts KEPT (1 m 32 s). The first run (`9c80c99`) failed on
  `property/test_b26_every_drop_ends.py` (it still called `validate_phases(phases, None)`): fixed in `ad69327`.
- **`make golden`**: no diff. **`python -m tools.contract_drift`**: OK (marks left: B21h 1, B23f 1).
- **Slow, by file** (`-o faulthandler_timeout=600 --no-cov`, `-p no:randomly`):
  `integration/test_admin_drops_api.py` **80 passed** (one failure in a new assertion on the first run: a key
  reuse has no `errors[]`; fixed, rerun green); `integration/test_drops_api.py` **57 passed** (after fixing
  `test_detail_fields`'s `maxDurationS == 10800`); `integration/test_admin_postpone_api.py` **19 passed**;
  `integration/test_my_drops_api.py` **20 passed**; `integration/test_bids_api.py` **56 passed** (the bid-path
  smoke); `contract/test_b05_responses_match_contract.py` **4 passed**; `integration/test_render_predeploy.py`
  **10 passed**; and, for reach, `integration/test_admin_lifecycle_api.py` **37**, `test_admin_auth.py` **26**,
  `test_join_api.py` **30**, `test_b31_shared_reads.py` **4**, `test_share_page.py` **23** (all on `ad69327`).
- **After the review fixes (`e44cb02`):** `make check` green — **4913 passed, 1 skipped**, 6 import contracts kept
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

Both on `ad69327`, read-only; **no BLOCKER or MAJOR**. Every finding fixed in `e44cb02`.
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
   the Postman collection after the deploy (a saved old create answers 422); staging DRAFTs of 6–8 phases or with a
   reset over an hour can't be published (create them again).
2. **`Phase.kind` nullable** (plan D4): a data query on staging before launch (`SELECT count(*) FROM drops WHERE
   jsonb_array_length(phases) > 5`); if none, a later patch may narrow `kind` to non-null.
3. **B25c** closes as folded into B26c; its row 2 (`postponedFromStartAt` in the finance report) moves to "the next
   task that changes the finance report" (`reports` doesn't read `min_registrations`).
4. **drop-frontend:** /pm tells them 0.13.36 (V14 / F11 builds on it: kinds on every phase, 1–5 phases, neither
   field, the new `errors[].type` list).
5. **Board text:** README's "Your asks" still mentions `--start-in 60 --min-registrations 1` for test drops; the
   flag is gone with B26c.

## 7. Board changes for the merge (for /pm's board commit)

The project-lead's close (`close B26c`), as text for /pm's board commit; it edited no file. Write B26c's merge sha for `<merge>`. BACKLOG line numbers are for main `ebc1b12`. The branch touches neither BACKLOG nor README apart from its Next up, which is replaced whole. Apply the BACKLOG edits bottom-up, in the order given. (Commit hashes are the branch's after its rebase onto `ebc1b12`: the review fixes `e44cb02`, the reviewed head `ad69327`.)

```
BACKLOG: +5 rows (§1 B26c; §2 drop-frontend's 0.13.36 sync; §3 B26c gate, B26c staging deploy; §4 No task yet:
  the 6–8-phase query for `Phase.kind`), 1 moved (§4 B25c row 2 → No task yet), 2 amended (§1 B26a's and B26b's
  "Left": done in B26c), 0 ticked, 3 removed (§4 ### B26c rows 1–2 and ### B25c row 1; both headings go), §1 row:
  yes (the fixes in `e44cb02` were not re-read), §3: B26c make gate (nearly every slow file), the B26c staging deploy
  (in the pending redeploy)
NEW TASKS: none (no MAJOR, no money, lock, clock or security bug left; the 6–8-phase query is a staging check plus
  an optional later patch)
```

### 7.1 Done lines

**`docs/tasks/B26c/spec.md`** (under its Status line):
```
Done: merged into main `<merge>` (3 Dec 2026): contract 0.13.36, a patch on the owner's word (breaking for
admin-create clients only). Admin create takes a `kind` on every phase (1–5 phases, the five in order, the last
FINAL or LAST), refuses `maxDurationS` and `minRegistrations` (B25c folded in), caps `resetS` at 3600 and `fromS` at
10800, and names the 10 s minimum `guardrail.reset_too_short`; publish checks the phase rules and stored kinds again
(an old DRAFT of 6–8 phases or with a reset over an hour is refused); `DropDetail.maxDurationS` always null;
`AdminDropRow.minRegistrations` gone; one `PhaseKind` (core's). No migration (head 0024), no golden change.
`make gate` owed (BACKLOG §3); no perf path.
```

**`docs/tasks/B25c/spec.md`** (under its Status line):
```
Done: folded into B26c, merged into main `<merge>` (3 Dec 2026; B26c's plan, approved at its gate): admin create
refuses `minRegistrations` (422) and `AdminDropRow.minRegistrations` is gone, in contract 0.13.36. Its BACKLOG row 2
(`postponedFromStartAt` in the finance report) moved to §4 No task yet. No `task/B25c` branch: the board shows it
closed once README's Parked lists it (the owner's line).
```

### 7.2 BACKLOG edits (main `ebc1b12`, bottom-up)

**(a) After line 2307 (§4 No task yet, its last row, ending "(assumed), with B12c"): insert**
```
- [ ] `postponedFromStartAt` in the finance report: `app/modules/reports` doesn't carry a moved drop's first start
  — B25 ledger-money NIT 4 (left), report §4; moved from ### B25c at B26c's close (B25c folded into B26c, which
  didn't touch `reports`: it doesn't read `min_registrations`) — the next task that changes the finance report
- [ ] `Phase.kind` (REST `Phase`, WS `phase` and `lobbyFields.phase`) stays nullable only for drops of 6–8 phases
  made before 0.13.36 (B26c plan D4). Query staging after B26c's deploy: `SELECT count(*) FROM drops WHERE
  jsonb_array_length(phases) > 5`, by status. The count can't grow after that deploy: create caps at 5, and publish
  refuses an old DRAFT of 6–8. If none was published, a later patch may narrow `kind` to non-null, with
  drop-frontend told — B26c plan D4, report §6 item 2 — the query: the owner, any staging session after the
  redeploy, before launch; the patch: with the next contract change to `Phase`
```

**(b) Lines 1819–1840: delete them**: `### B25c`, the blank line, its rows 1821–1827, the blank line 1828, `### B26c`, the blank line, its rows 1831–1839 and the blank line 1840. Line 1818 (blank) is then followed by `### B30a (B30's part B: measure on staging, then recommend)`.

**(c) After line 1599 (§3, the end of B25d's perf row, "item 1 — before the demo"): insert**
```
- [ ] **B26c** (merged `<merge>`): `make gate` owed at the owner's word (27 Nov 2026). No DRY=1 on record:
  `tests/_api.py`'s `drop_body` (kinds, neither field) reaches nearly every slow test through `ApiRig` (24 files
  create drops through admin create). Ran instead: B26c's §1 row (twelve slow files by file on `ad69327`; on
  `e44cb02` the three the fixes reach). `make perf AB=main` not required: no perf-path file, no migration. Command:
  `make gate DIFF=<merge>^1..<merge>`, or extend the quiet slot to `make gate DIFF=c6e974d..<merge>`. AC power,
  `make dev` stopped, alone — B26c report §3 — before the demo
```

**(d) After line 1537 (§3, the end of B25d's staging-deploy row, "closes at the owner's redeploy"): insert**
```
- [ ] **B26c, at its staging deploy** (contract 0.13.36, no migration), in the one push with the pending B29 + B25a +
  B30 + B31 + B25d redeploy: (1) `tools/staging_drops.py` ships with the server (plan D9). Main's tool sends phase
  kinds, which staging before 0.13.36 refuses (422), so create test drops only after the redeploy (its
  `--min-registrations` flag is gone); (2) re-import `docs/postman/drop-staging-admin.postman_collection.json` (a
  saved old create answers 422); (3) a staging DRAFT of 6–8 phases or with a reset over an hour can't be published
  (422 `guardrail.phases_length` / `guardrail.reset_too_long`): create it again; (4) then §4 No task yet's
  6–8-phase query — B26c report §6 items 1–2, render-staging.md's B26c notes — closes at the owner's redeploy
```

**(e) After line 985 (§2, the end of drop-frontend's 0.13.33–0.13.35 sync row, "drop"): insert**
```
- [ ] drop-frontend syncs contract 0.13.36 (B26c with B25c folded in, merged `<merge>`, after B31's 0.13.35; a patch
  on the owner's word, breaking for admin-create clients only). **Mini-app:** nothing (`Phase.kind` stays required
  and nullable, null only for a 6–8-phase drop made before 0.13.36; `DropDetail.maxDurationS` always null).
  **Admin (V14, F11):** every phase of `POST /admin/drops` sends a `kind` (the five in order, each at most once, the
  last FINAL or LAST), 1–5 phases; never `maxDurationS` or `minRegistrations` (422); `resetS` ≤ 3600
  (`guardrail.reset_too_long`), `fromS` ≤ 10800 (`guardrail.phase_too_late`); the 10 s minimum is
  `guardrail.reset_too_short`; publish checks again (an old DRAFT of 6–8 phases or with a reset over an hour answers
  422: create it again); `AdminDropRow.minRegistrations` gone; an old create retried after the deploy answers 422
  though the DRAFT exists: check `GET /admin/drops` first. **Types and marks:** CHANGELOG's "Sync 0.13.36" (the
  B25c 2 and B26c 4 rows go; B21h 1, B23f 1 stay). With F59 if it hasn't started, else V14's first admin-create
  task. Told by /pm at the merge, 3 Dec 2026 — B26c report §6 item 4, CHANGELOG 0.13.36 — before V14 / F11 creates
  a drop
```

**(f) After line 563 (§1, the end of B25d's row, before `## 2.`): insert**
```
- [ ] **B26c** — reviews on `ad69327`, read-only: contract-keeper 0 BLOCKER, 0 MAJOR, 3 MINOR and NITs;
  concurrency-clock (light; it ran the core unit and property files, 150 passed) 0, 0, 2 MINOR, 2 NIT; ledger-money
  and security-privacy not on the panel (no money, auth or personal-data path). Fix `e44cb02`, every finding, not
  re-read: concurrency MINOR 1 (the every-drop-ends property draws old resets up to 3 h), MINOR 2 (an old DRAFT with
  a reset over an hour refused at publish, `guardrail.reset_too_long`, tested and documented), NIT 1 (a kinds/phases
  count mismatch is a 422 `guardrail.kinds_length`, not a 500), NIT 2 (`PhaseKind` at the repo); contract MINOR 1
  (publish's order starts with the ladder), MINOR 2 (`guardrail.kind_unknown` named), MINOR 3 (CHANGELOG's "Sync
  0.13.36"), NITs (the command's 422, `phases_length`'s `loc`, `maxDurationS` required in the generated schema,
  replays across the deploy, `contracts/README.md`'s patch exception, stale test texts). Runs: `make check` 4,912
  passed, 1 skipped on `ad69327`, 4,913 on `e44cb02`; `make golden` clean; contract drift OK on both; slow by file on
  `ad69327`: admin drops 80, drops 57, admin postpone 19, my drops 20, bids 56, B05 contract 4, render predeploy 10,
  admin lifecycle 37, admin auth 26, join 30, B31 shared reads 4, share page 23; on `e44cb02`: admin drops 81 (the
  long-reset publish case), drops 57, B05 contract 4; all passed. Merged `<merge>`; `make gate` owed (§3), no perf
  path. No BLOCKER or MAJOR open; nothing left
```

**(g) Line 364 (§1 B26b row): replace with**
```
  - **Left:** concurrency NIT 3, the duplicate `PhaseKind` in `app/shared/config.py` (done in B26c, `<merge>`)
```

**(h) Lines 81–82 (§1 B26a row, its last two lines): replace with** (the row itself stays: `c73eab4`, `29a567b` and `486945e` are still not re-read)
```
  open in B26a's diff. Left: contract-keeper NIT "422s naming the safety stop" (done in B26c, `<merge>`);
  concurrency-clock MINOR 6 (§4 B09f), NIT 2 (done in B21b, `d9f4161`), NIT 3 (§4 B12c)
```

### 7.3 README "## Next up" (replace the whole section)
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 3 Dec 2026, main `<merge>` (contract 0.13.36, migration head 0024; next 0025). M1 built: the owner's
AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c merged (0.13.36, admin create with phase
kinds); V14 / F11 builds on it. M3: B23f (the photo); B25c folded into B26c. No funding gate since B25a; since B25d
only a cancel refunds, in the database too. Staging: live on Render since 1 Dec (B28); products from Postman since
B29; B25a, B30, B31, 0024 and B26c wait for one redeploy. Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none (B26c merged `<merge>`, 3 Dec 2026: admin create takes phase kinds, 1–5 phases, no hard stop,
  refuses `maxDurationS` and `minRegistrations`; publish checks again; contract 0.13.36, no migration).
- **Next:** [B12c](B12c/spec.md) part A — the two invariants (`spend_counter_mismatch`, the deadline at the last bid)
  and §4's `moved_drop_gated` rename (M, ~2 h + `make gate`; no perf path). Next in the order, no outside wait.
- **Then:** [B30a](B30a/spec.md) — the socket drops measured on staging (S–M), after the redeploy and drop-frontend's
  client log; the rest of B12c, split at its scope (B12d…B12g); [B16f](B16f/spec.md) when something reads delivery state.
- **Alongside, own session:** [B21j](B21j/spec.md) — the leave's in-progress rule (020), once D1 is answered and the
  quiet slot's perf has run (its Depends on). Registrations and the contract vs B12c's invariants: no shared file.
  Its contract bump is 0.13.37. Never two gate or perf runs at once.
- **Not to pick yet:** [B23f](B23f/spec.md) — after the media answer.
- **Your asks:** B25c's Parked line (`superseded: folded into B26c (merged <merge>)`), else the board shows it ready.
  Push main and redeploy staging for B29, B25a, B30, B31, B25d and B26c, between drops (none starting within 30
  min). First 0024's pre-check (render-staging.md step 4's 0024 note) → `0 | 0 | 0`, then one push. The worker
  first; create, publish or postpone nothing until its log shows `engine_leader_acquired`. If the worker's deploy
  fails, run B25a's `funding_checked_at` SQL. The API, then B31's check: `curl -sD - -o /dev/null
  https://drop-staging-api-n5km.onrender.com/v1/drops?status=results` → `s-maxage=5`, still `cf-cache-status:
  DYNAMIC`, `age` on a second read within 5 s. The gateway, then `/livez` → `{"status":"ok"}`. Then the Blueprint
  sync and the Postman collection re-imported (B26c); a DRAFT of 6–8 phases or with a reset over an hour: create it
  again; then the 6–8-phase query (BACKLOG §4). Sources: render-staging.md's B25a, B30, 0024 and B26c notes, B31
  report §6. Then one live drop with drop-frontend logging its sockets (B30a). B21j's D1. One quiet slot: `make gate
  DIFF=c6e974d..<merge>`, then `make perf AB=788b43c` (B22g…B25d; B26c adds no perf path; B21j's leave waits on
  it). Test drops: `--start-in 20`, only after the redeploy (main's tool sends kinds; `--min-registrations` is
  gone). The call-desk number (`SUPPORT_PHONE` / `SUPPORT_CALLS_FROM`, `SUPPORT_CHAT_URL`); where DROP's media
  lives → B23f; `make sms-test STATUS_AFTER=20 LOCALE=am|om`; B16b's M1; wrong-try recount; rule 2, PRD; `endedAt`;
  join burst; KYC; `.env`. FYI: `smsReminders`, the free-entry SMS line (M6). The gateway stays on the free plan
  ("B31 only", 3 Dec 2026); Render's edge caching stays off (BACKLOG §4).
- **Owed before launch:** §3 — demo: gates B21d…B31, B25d, B26c and B27c, perf B20b…B20d, B26b, B22e, B16b, B22g,
  B23c, B23b, B25, B25a, B30, B31, B25d, the timed entries of B25 and B30, full verify, rule 2/11, PRD, B27b's
  `make dev`; hosted phone demo: B16b's am/om sends; staging: the smoke checklist (B28), the B25a + B30 + B31 + B25d
  + B26c redeploy (0024's pre-check, B31's curl check, the Postman re-import), the day-30 Postgres, 0017, 0020–0024
  (`MEDIA_HOST` placeholder), break count; paid production: B20e, KYC, `PRODUCT_IMAGE_HOSTS` (B29); pilot: B18 A/B,
  B21a knee (with B30's K); launch: B12, B16b's M1 share, the gate's old-row code (B25a, with
  `as_migrator_without`'s `STATUS_GUARD` users), the 6–8-phase query (§4).
- **Waiting on others:** drop-frontend: the live client's socket log for one staging drop after B30's deploy (each
  replaced socket's rule, close code and time; pong gaps) → B30a. Their sync of 0.13.33 (admin only), 0.13.34 (WS
  `postponed`'s two times required) and 0.13.35 (the bell stops polling, shared reads go without the token; their
  024 → `in-contract`) in one task (F59, if it hasn't started), and 0.13.36 (admin create's kinds; V14 / F11
  builds on it). Older notes: 0.13.18 first, 0.13.19 the bell, 0.13.20 with V5. V5 → B21's deploy. Your admin UI
  design (§2) → V14's plan. AfroMessage's sender-name approval → production SMS. The media host (owner, ops) → B23f
  (staging on a placeholder). drop-frontend's host and its /d/ forward → share links on staging.
```

### 7.4 The lead's picks and drift
- **Next:** B12c part A — the two invariants (`spend_counter_mismatch`, the deadline at the last bid) and §4's
  `moved_drop_gated` rename. M (~2 h + `make gate`), no perf path. The owner's order; ready, no outside wait (B30a
  waits on the redeploy and drop-frontend's log, B21j on D1 and the quiet slot's perf). Start: `/task B12c`.
- **Then:** B30a once the redeploy and the socket log are in; B12c's next part (B12d…B12g).
- **Alongside:** B21j (no file shared with B12c part A; contract 0.13.37); never its gates at the same time as B12c's.
- **Asks for the owner:** B25c's Parked line (`superseded: folded into B26c`); the one staging redeploy, now with
  B26c (the tool with the server, the Postman re-import, then the 6–8-phase query); one quiet slot (`make gate
  DIFF=c6e974d..<merge>`, then `make perf AB=788b43c`); B21j's D1.
- **Drift:** B25c reads "ready" after the merge until the owner's Parked line; B26c's spec Status says "In progress"
  until 7.1's Done line; §3 keeps five ticked rows from 28 Nov (lines 1028, 1150, 1608, 1615, 1621 on `ebc1b12`),
  left as at B25d's close.

## 8. Next
**Next (the lead's pick):** B12c part A (M, no perf path). **Owner's asks:** B25c's Parked line; the staging
redeploy with B26c (tool with server, Postman re-import, the 6–8-phase query); the quiet slot; B21j's D1.
