# B25e report — a short start lead for test drops on staging

Branch `task/B25e`, cut from main `f5b1a7b` (contract 0.13.39, migration head 0024), in worktree
`task-b25e-e36407`. /pm started it (`/task B25e auto`, chain mode) on the owner's direct ask of 4 Dec 2026 in /pm's
session ("for testing i want to start a drop after 5 minutes"). Summary:
- **A setting, `MIN_START_LEAD_S`:** 900 s (15 minutes) by default; **production refuses less** at start-up; dev,
  test and staging take 60 s or more. Admin create, publish and a postpone (its request and its approval) use it.
- **Staging: 60 s**, on the `drop-staging-admin` service (render.yaml). Postman makes a drop **6 minutes** out by
  default (`startInMinutes`), `tools/staging_drops.py` too (`--start-in 6`, at least 3).
- **Contract 0.13.40** (patch, descriptions only), with BACKLOG §4's two "next contract patch" rows folded in.
- **No migration** (head 0024), no golden file, `ErrorCode`, flag, WS event, dependency or money path.
- Not pushed, not merged. Render untouched; `.env` not read.

## 1. What changed

- **`app/core/schedule.py`:** `validate_schedule` and `validate_postpone` take a keyword-only `lead_ms`, default
  `MIN_START_LEAD_MS` (15 min), so core stays pure and every existing caller, row and property keeps its meaning.
  `lead_ms` is an int ≥ 0 (a negative one is a `ValueError`). Docstring: what a short lead means for reminders.
- **`app/shared/config.py`:** `min_start_lead_s` (`MIN_START_LEAD_S`), default `MIN_START_LEAD_MS // 1000` (900),
  `ge=60`, `le=86_400` (a value typed as milliseconds, 900000, would refuse every drop); `min_start_lead_ms`;
  `_start_lead_guard` (last of the guards): any `DROP_ENV` not dev, test or staging refuses less than 900 —
  "MIN_START_LEAD_S must be at least 900 in production (players get 15 minutes' notice of a drop's start)".
- **`app/modules/drops/service.py`:** a **required** keyword `lead_ms` on `create_draft`, `publish`,
  `check_postpone_start` and `_check_schedule` (mypy names any caller that forgets it; nothing falls back to 15
  minutes silently). The texts name the lead in use (`_lead_words`: "15 minutes", "1 minute", "90 seconds"):
  422 `guardrail.start_too_soon` ("the start must be at least 1 minute away (players get notice of it)", `msg`
  "at least 1 minute ahead"), publish's 409 `INVALID_STATE` ("publish at least 1 minute before the start: …"), the
  postpone's 422 ("the new start must be at least 1 minute away"). With the default every text is as before.
- **`app/modules/lifecycle/service.py`:** `postpone(…, lead_ms=)` (the approval's re-check under the drop lock).
- **`app/modules/admin/router.py`:** create, publish, the postpone's request and its approval pass
  `settings_of(request).min_start_lead_ms`. No lock, transaction or clock read moved: `now` is still `db_now_ms`,
  read where it was (after the lock for publish and the approval).
- **`render.yaml`:** `MIN_START_LEAD_S: "60"` on `drop-staging-admin` only (plan D5), with a comment.
- **`tools/staging_drops.py`:** `MIN_START_IN` 20 → 3 minutes (staging's minute plus the tool's 90 s timeout for a
  sleeping admin service, `HTTP_TIMEOUT_S`, so the publish still has its minute), `DEFAULT_START_IN` 6 (`--start-in` default), texts; a server still at 15 minutes answers 422, printed.
- **Postman** (`docs/postman/drop-staging-admin.postman_collection.json`): collection variable `startInMinutes`
  ("6"); the create's pre-request script fills `startAt` that many minutes ahead (6 if the variable is empty or
  not a number). The stale "the server wants startAt 30+ min ahead" comment is gone.
- **Contract 0.13.40** (`openapi.yaml`, `ws-events.schema.json`, `CHANGELOG.md`; descriptions only):
  - publish, its 409, the postpone (request, approval, its `startAt`) and `AdminDropCreate`'s schedule: "at least
    the server's start lead: 15 minutes in production; a test environment may set it shorter, down to 1 minute";
    admin create and the postpone say that a start less than 10 minutes away gets no 15-minute reminder and no
    DROP_STARTING;
  - folded in: the ingress paragraph labelled production's as a whole (B28a contract-keeper MINOR 2); one
    sentence in ws-events on the order of a sub's answer against that drop's messages on one socket (drop-frontend's
    F71 L6 / F12i N3; the gateway already works so, `app/modules/live/hub.py` `_sync`).
- **Docs:** the runbook (`docs/runbooks/render-staging.md`: the smoke checklist's tool line, From Postman step 5,
  a B25e note under Every later deploy), `app/core/README.md`, `app/modules/drops/README.md`, TDD v1.4's header (one
  sentence), ADR-020 (one sentence), `.env.example`.
- **Tests:** new `tests/unit/test_b25e_start_lead.py` (the setting, the guard, the texts, Postman) and
  `tests/integration/test_b25e_start_lead.py` (slow: the API at 60 s and 300 s); added rows in
  `tests/unit/core/test_schedule.py` and a property in `tests/property/test_schedule_props.py`;
  `tests/unit/test_render_blueprint.py` (the admin process's staging settings: 60, the others 900);
  `tests/unit/test_staging_drops.py` (the 3-minute floor, the 6-minute default); the callers of the changed
  signatures (`tests/unit/test_admin_create_phases.py`, `tests/integration/test_render_predeploy.py`).

## 2. Criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| 1 | At 60 s, create + publish a drop 5 minutes out; refuse one under 60 s; the default's 15-minute tests unchanged | `test_b25e_start_lead.py::test_a_one_minute_lead_creates_and_publishes_a_drop_five_minutes_out` (API: 201, SCHEDULED, listed upcoming), `…::test_a_short_lead_still_refuses_a_start_too_soon` (API at 300 s: 422 at 4 min, publish 409 at 4 min, texts "5 minutes"); under 60 s on fixed clocks: `test_schedule.py::test_validate_schedule_takes_the_lead` (59 999 ms → START_TOO_SOON, 60 000 → OK), `tests/unit/test_b25e_start_lead.py::test_the_422_names_the_lead` (59 s → 422 `guardrail.start_too_soon`, "at least 1 minute"); the property `test_schedule_passes_exactly_at_the_lead`; unchanged and green: `test_admin_drops_api.py::test_create_start_lead_is_15_minutes`, `test_admin_postpone_api.py::test_refusals`, `…::test_a_start_that_came_too_close_is_refused_at_the_approval`, every older `test_schedule.py` row (§3) |
| 2 | Production refuses a lead under 900 s at start-up | `tests/unit/test_b25e_start_lead.py::test_production_refuses_a_lead_under_15_minutes` (899, 300, 60 refused; 900, 1800 taken; unset 900), `…::test_staging_takes_one_minute`, `…::test_dev_and_test_take_one_minute`, `…::test_the_lead_is_whole_seconds_within_a_day` |
| 3 | The postpone's approval uses the same lead | `tests/integration/test_b25e_start_lead.py::test_the_postpone_uses_the_setting` (300 s: the request takes a start 10 minutes out, which 15 refuse, and the approval applies it; a requested start moved to 4 minutes out is refused at the approval, "at least 5 minutes", PENDING kept); `tests/unit/test_b25e_start_lead.py::test_the_postpone_check_takes_the_same_lead`, `test_schedule.py::test_validate_postpone_takes_the_lead` |
| 4 | Postman and the tool make a 5–6-minute drop; the runbook says how | `tests/unit/test_b25e_start_lead.py::test_postman_starts_a_drop_six_minutes_out`; `tests/unit/test_staging_drops.py::test_the_default_start_is_six_minutes`, `…::test_the_shortest_start_passes_stagings_lead`, `…::test_a_start_too_soon_is_refused_here`; `tests/unit/test_render_blueprint.py::test_the_admin_service_takes_a_one_minute_lead`; `tests/integration/test_render_predeploy.py::test_a_staging_product_makes_a_valid_drop` (the tool's 3-minute body passes create at 60 s); the runbook (§1) |
| 5 | Contract drift passes; the CHANGELOG says what clients see | `python -m tools.contract_drift` → "contract drift: OK" (marks B21h 1, B23f 1); CHANGELOG 0.13.40 (§1); contract-keeper (§4) |

## 3. Runs

This Mac on battery (83 %, discharging), load 3.5–4.7, 16 GiB free (97 % used): none of these is a timing run.

- **`make check`** on `6411b51`: ruff and format clean, mypy on the changed files clean, import-linter kept;
  **1 failed, 5,095 passed, 1 skipped** (88 s). The failure: `tests/contract/test_b17_v2_contract.py::
  test_no_b25a_mark_left`, a wording pin on B25a's "at least 15 minutes away"; updated to 0.13.40's texts and a
  new pin `test_b25e_the_start_lead_is_the_servers` added (`97f7b08`): that file 99 passed.
- **`make check` on the final code `e40a4b0`** (after both reviews' fixes): ruff, format, mypy, import-linter
  (6 kept, 0 broken), **5,099 passed, 1 skipped**, 0 failed (86 s). The head `a930f16` after it changes a test docstring, a comment in the
  staging tool and this report: ruff, format and those three unit files passed on it.
- **The task's own tests:** `tests/unit/test_b25e_start_lead.py` 21, `tests/unit/core/test_schedule.py` 156,
  `tests/property/test_schedule_props.py` 12 (100 examples; verify runs 500), `tests/unit/test_staging_drops.py` 40,
  `tests/unit/test_render_blueprint.py` 22, `tests/unit/test_admin_create_phases.py` 12,
  `tests/unit/test_admin_product_schema.py`: all passed.
- **Slow files, by file** (Testcontainers), on `97f7b08`'s code (the later commits change contract texts, READMEs,
  docstrings, tests and the staging tool only; `test_render_predeploy.py`, which uses the tool's floor, ran again
  on `e40a4b0`: 10 passed): `tests/integration/test_b25e_start_lead.py` 3,
  `test_admin_drops_api.py` 81, `test_admin_postpone_api.py` 19, `test_render_predeploy.py` 10,
  `test_admin_lifecycle_api.py` 37, `tests/contract/test_b05_responses_match_contract.py` 4: **154 passed**, none
  failed.
- **Contract drift:** `python -m tools.contract_drift` → "contract drift: OK" (marks B21h 1, B23f 1).
- **B13a:** `python -m tools.timing_scan` lists no B25e entry (every start in the API tests is minutes away; the
  unit tests use fixed clocks); `tests/meta/test_b13_gate.py` passed.
- **Not run (owed, BACKLOG §3; /pm's notes and the owner's word of 27 Nov 2026):**
  - **`make gate`**: `make gate DRY=1` picks **156 of 191 slow files, 2,523 of 3,079 slow tests** (`app/core/
    schedule.py` and `app/shared/config.py` reach most of the app), plus the static steps and every fast test with
    coverage (`app/core` at 100 %: `_lead`'s refusal is covered by `test_a_negative_lead_is_a_caller_bug`).
  - **`make perf AB=main`** on **19 perf tests** (`app/modules/lifecycle/service.py` is a perf path: the bid perf,
    the wallet waits, the engine's close latency, the gateway fan-out, reconcile). The edit there is one keyword
    on the admin-only postpone; the engine's start, close and tick are untouched, so no change is expected.
  - `make verify`: at the owner's word only.

## 4. Reviews

### contract-keeper (on `97f7b08`): 0 BLOCKER, 1 MAJOR, 5 MINOR, 6 NIT

It ran `make openapi` (drift OK), the fast contract tests (335 passed, 1 skipped) and the task's unit files plus
`tests/unit/live/test_hub.py` (281 passed). Agreed with D7 (no lead in `GET /config`). Fixed in `6fe71b2`:
- **MAJOR 1:** the new ws-events sentence (and its CHANGELOG bullet) said nothing a sub's answer covers comes after
  it; but `hub._covered` forwards a buffered lifecycle message at the snapshot's own seq, and a `registered` count
  made after the read began (`test_hub.py`: `["snapshot","you","resumed","you"]`). Now: nothing newer comes before
  the answer; what arrives during the read is held and sent after it, without the bids and `you` it covers; a
  lifecycle message or `registered` count it already reflects may still follow (apply it again, harmless). Pins
  updated.
- **MINOR 2, 3:** `app/modules/drops/README.md`'s `publish` line (15 minutes) and `app/modules/admin/README.md`
  (B07's "30 min", and the publish 409 list): the start lead.
- **MINOR 4:** the runbook's "set `startInMinutes` to 16 or more" to test the reminder wouldn't work: the fan-out
  runs once as the window opens, to who has joined then. Now "20 or more, publish at once, testers join before the
  last 15 minutes" (runbook and §8); the contract's create text and the CHANGELOG say the rule.
- **MINOR 5:** "15 minutes in production" while production takes 900–86 400: every text now "15 minutes by default
  and never less in production".
- **MINOR 6** (board: README's B21j version, BACKLOG 1110, 2354, 2359, a sync row): the project-lead's close, §7.
- **NITs:** 7 (CHANGELOG: F71 L6 / F12i N3 answered), 8 (postpone wording; the approval's lead is the server's,
  "the same setting"), 9 (reflow), 10 (the CORS and rate-limit sentences that point at the ingress say production),
  12 (pin: no "at least 15 minutes" left in the contract) fixed; 11 (a BACKLOG row for V14's read of the lead) to
  the close.
Re-read on `6fe71b2`: **no BLOCKER or MAJOR open**, the fixes broke nothing (drift OK, fast contract tests 335
passed, 1 skipped). Two optional NITs left: the reminder "as their window opens" is within about 5 s of the
publish for a drop published inside it (the next clause says so), and three long lines in the contract files.

### concurrency-clock (up to `6fe71b2`): 0 BLOCKER, 0 MAJOR, 2 MINOR, 4 NIT

Rule 2 holds: the DB clock is read where it was in all four paths (create after the key lock; publish after `FOR
UPDATE`; the request on `peek.now`; the approval after key → drop → approval locks); no new `datetime.now`,
`time.time` or `monotonic`; lock order and transaction scope unchanged (`settings_of` reads memory). The request
and the approval pass the same setting; `lead_ms` is required in the service, no other caller. A 60 s lead breaks
nothing it checked: the engine's 1 s tick, the reminders' 5 s tick and once-per-start mark, NEW_DROP's expiry,
B31a's copies, the lobby, `join_open`, the deploy guards, the postpone SMS. Timing: no B25e entry in the scan; it
ran the task's fast files and `test_b13_gate.py` (420 passed, 1 skipped). Perf "no change expected" fair: no picked
perf test times postpone, create or publish. Fixed in `e40a4b0`:
- **MINOR 1:** the plan named 2 perf files; the selection picks 19 perf tests in 8 files and 156 slow files (a
  run over 15 minutes): the plan now says so (the report had the right numbers).
- **MINOR 2:** `MIN_START_IN = 2` left the publish no slack after a cold admin service (90 s timeout, "about a
  minute" to wake): now **3** (`HTTP_TIMEOUT_S`), asserted against the lead plus the timeout; the runbook says 3.
- **NIT 3:** `lifecycle.postpone`'s docstring: "the same setting the request checked, read now, not stored".
- **NIT 4:** a scan (`test_every_app_call_passes_the_lead`): every call from `app/` to `validate_schedule` /
  `validate_postpone` names `lead_ms`.
- **NIT 5:** the report's placeholders: filled.
- **NIT 6** (left): `tests/unit/test_b25e_start_lead.py` imports `_deployed` from `tests/unit/test_client_config.py`,
  as that module imports its helpers from `test_shared_basics.py`: the existing pattern; a shared helper module
  would move three tests' helpers, out of scope.
Re-read on `e40a4b0`: **no BLOCKER or MAJOR open**, the fixes broke nothing (it re-ran the three unit files).
Three new NITs: the `test_staging_drops.py` docstring (fixed in `a930f16`); httpx's 90 s is per step, so a slower
wake can take longer (harmless: the server answers 422 or 409; the comment says so now, `a930f16`); the scan misses
a call through an aliased import (left: mypy covers the service layer; BACKLOG §4 B21j, §7 E5).

## 5. Deviations and doc conflicts

- **Staging's value on the admin service, not the `drop-staging` group** (plan D5): only the admin surface
  creates, publishes and postpones drops, so a line on `drop-staging-admin` touches that one service; a group
  line would reach every service, the gateway and the worker included (which deploy only between drops).
- **The tool's default is 6 minutes now**, not 20 until the redeploy (the lead's suggestion): the tool reaches
  staging only with a worker deploy, Postman is the main path, and a server still at 15 minutes says so in its 422.
- **Perf path by rule:** the spec said none expected; `app/modules/lifecycle/*` is on the perf paths
  (`tools/selection.py`), so `make perf AB=main` is owed (§3), with `make gate`.
- **TDD v1.4's header** said 15 minutes flat; the owner's ask is the newer decision, so it gained one sentence
  (plan "Conflicts between docs"). The spec's "line ~514" pointed at publish's 409; the approval is in
  `lifecycle.postpone`.
- **The sub-minute refusal is pinned on fixed clocks**, not through the API: a start under a minute away against
  the database clock is a deadline race (B13a); the API tests use minutes on both sides.

## 6. Follow-ups

- **Owed runs (BACKLOG §3):** `make gate` on the final commit (156 of 191 slow files, 2,523 tests: over 15
  minutes, the owner's to schedule) and `make perf AB=main` on its 19 perf tests (lifecycle is a perf path; no
  change expected).
- **The owner's staging steps** (§8): push, Blueprint sync, deploy `drop-staging-admin`, re-import Postman; the
  first 5-minute drop closes criterion 4 on staging.
- **drop-frontend syncs 0.13.40** (with 0.13.39): nothing to build; the ws-events sentence answers F71 L6 /
  F12i N3.
- **B21j's planned bump moves to 0.13.41** (README's B21j line, BACKLOG's rows naming 0.13.40 for B21j).
- **V14 (contract-keeper NIT 11):** if the console wants a date picker that knows the floor, an admin-side read
  of the start lead (additive; the 422's `detail` is text, not a field).
- **Optional (contract-keeper re-read):** three long lines in the contract files; "as their window opens" is
  within about 5 s of a publish inside the window.

## 7. Board changes for the merge (for /pm's board commit)

The project-lead's close (`close B25e`, text only; it edited no file), with this session's one change: **no §1 row**
(the lead's E10), because concurrency-clock re-read its fixes on `e40a4b0` after the close was written (§4), as
contract-keeper did on `6fe71b2`. Write B25e's merge sha for `<merge>`. BACKLOG line numbers are main `f5b1a7b`'s
(2,652 lines) with **main `200f62e`'s in brackets** (main moved during the close: `200f62e` adds 7 lines to §2 at
672–678, so +7 from line 672 on); each edit also quotes its old text. Edits are bottom-up. The branch touches
neither BACKLOG, README nor B25e's spec.

```
BACKLOG: +7 rows (§2 drop-frontend syncs 0.13.40; §3 B25e at its staging deploy, §3 B25e make gate, §3 B25e make
  perf AB=main; §4 ### B21j ×1 [the re-reads' optional NITs, for 0.13.41]; §4 No task yet ×2 [an admin-side read of
  the start lead (V14, contract-keeper NIT 11), a shared settings test helper (concurrency-clock NIT 6)]), 3 amended
  in place (§2 0.13.39 row: "B21j's 0.13.40" → "B25e's 0.13.40"; §3 B25a staging row: --start-in 6 once the worker
  runs B25e; §4 ### B12b private-keys row's trigger), 2 ticked (§4 No task yet: the ingress paragraph is
  production's; the socket's order after sub), 1 removed (§3 B28a's staging row, ticked 4 Dec, B28a merged 4817d9b,
  "remove at the next close"), §1 row: no (both reviewers re-read their fixes: contract-keeper on 6fe71b2,
  concurrency-clock on e40a4b0), §3: make gate (DIFF=<merge>^1..<merge>, or the quiet slot's c6e974d..<merge>),
  make perf AB=main (19 perf tests; lifecycle is a perf path), the owner's B25e deploy of drop-staging-admin + first
  5-minute drop
NEW TASKS: none (no BLOCKER or MAJOR left; every follow-up is optional or folds into B21j, V14's backend side or
  §3's quiet slot)
```

### 7.1 B25e's spec: the Done line

`docs/tasks/B25e/spec.md` keeps its Status paragraph (lines 3–5). Insert after line 5 ("…for staging, dev and test
only."), before `**Depends on:** B25a …`:
```
Done: merged into main `<merge>` (4 Dec 2026). The start lead is a setting, `MIN_START_LEAD_S`: 900 s (15 minutes)
by default; production refuses less at start-up; dev, test and staging take 60 s or more. Admin create, publish, a
postpone's request and its approval check it (`core.schedule`'s `validate_schedule` / `validate_postpone` take
`lead_ms`; the drops service requires it), and the 422 / 409 texts name the lead in use. Staging: 60 s on
`drop-staging-admin` only (render.yaml); Postman makes a drop 6 minutes out (`startInMinutes`), and
`tools/staging_drops.py` does too (`--start-in 6`, at least 3). Contract 0.13.40 (patch, descriptions only), with
BACKLOG §4's ingress paragraph (production's) and the socket's order after `sub` folded in. No migration (head 0024),
golden, `ErrorCode`, flag, WS event or money path. `make gate` and `make perf AB=main` owed (BACKLOG §3); criterion
4 closes on staging at the owner's first 5-minute drop (§3).
```
No Parked line.

### 7.2 BACKLOG edits (bottom-up)

**E1. §4 No task yet, lines 2359–2367 [2366–2374].** Replace the row "The socket's order after `sub`, in words …"
(it ends "…in the next contract patch / (B21j's 0.13.40), with the row above") with these two rows:
```
- [x] The socket's order after `sub`, in words (`contracts/ws-events.schema.json`, the top description) —
  drop-frontend's question (F71 L6 / F12i contract N3, 4 Dec 2026) — **B25e** (0.13.40: nothing newer than a sub's
  answer comes before it on one socket; what arrives during the read is held and sent after it, without the bids and
  `you` it covers; a lifecycle message or `registered` count it already reflects may still follow; remove at the
  next close)
- [ ] A shared helper module for the settings tests: `tests/unit/test_b25e_start_lead.py` imports `_deployed` from
  `tests/unit/test_client_config.py`, which imports its own helpers from `tests/unit/test_shared_basics.py` (test
  modules importing each other's helpers; the existing pattern, so B25e kept it) — B25e concurrency-clock NIT 6
  (left), report §4 — the next task that changes those test files
```

**E2. §4 No task yet, lines 2354–2358 [2361–2365].** Replace the row "The contract's ingress paragraph … — in the next
contract patch" with:
```
- [x] The contract's ingress paragraph (`contracts/openapi.yaml`, "The ingress in front of the API answers some
  requests itself") labelled production-only — B28a contract-keeper MINOR 2, report §6 item 7 — **B25e** (0.13.40:
  the whole paragraph production's, and the CORS and rate-limit sentences that point at it; remove at the next
  close)
```

**E3. §4 No task yet, insert after line 2353 [2360]** (after the `ADMIN_CORS_ORIGINS` row, which ends "…the backend
side of V14's first hosted-console task (§2's V14 row)"):
```
- [ ] Optional: an admin-side read of the server's start lead (`MIN_START_LEAD_S`: 15 minutes by default and never
  less in production, 1 minute on staging's `drop-staging-admin`), so V14's date picker can show the floor. Additive,
  not breaking; today only the `detail` text of the 422 `guardrail.start_too_soon` and publish's 409 names it, and
  B25e plan D7 kept it out of `GET /config` (the mini-app never creates drops) — B25e contract-keeper NIT 11, report
  §6 — the backend side of V14's first admin-create task, if the console wants it (§2's V14 row)
```

**E4. §4 ### B12b, line 2206 [2213].** In the private-keys row, change the last line.
old:
```
  API holds both already — B28a security-privacy m4, report §6 item 6 — with the next render.yaml change
```
new:
```
  API holds both already — B28a security-privacy m4, report §6 item 6 — with the next render.yaml change that
  touches the groups or the launcher (B25e's one `MIN_START_LEAD_S` line on `drop-staging-admin` didn't take it)
```

**E5. §4 ### B21j, insert after line 2044 [2051]** (after the `count_active` row, before the blank line and
`### B23f`):
```
- [ ] Optional, descriptions only: three long lines in the contract files, and the reminders' "as their window
  opens" (within about 5 s of a publish made inside the window; the next clause says so) — B25e contract-keeper's
  re-read on `6fe71b2`, report §4 — B21j's 0.13.41, if it edits those texts. Also optional (concurrency-clock's
  re-read, `e40a4b0`): `test_every_app_call_passes_the_lead` misses a call through an aliased import (mypy covers
  the service layer)
```

**E6. §3, insert after line 1834 [1841]** (after B28a's `make gate` row, which ends "…AC power, alone — B28a report
§3 — before the demo", and before `**B28, the owner's first staging deploy**`):
```
- [ ] **B25e** (merged `<merge>`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 (report §3): 156 of 191
  slow files, 2,523 of 3,079 slow tests (`app/core/schedule.py` and `app/shared/config.py` reach most of the app),
  plus the static steps and every fast test with coverage. Ran instead: `make check` on `e40a4b0` 5,099 passed,
  1 skipped; 6 slow files by file, 154 passed (report §3). Command: `make gate DIFF=<merge>^1..<merge>`, or extend
  the quiet slot to `make gate DIFF=c6e974d..<merge>` (EXTRA= the 7 fixture files). AC power, `make dev` stopped,
  alone — B25e report §3, §6 — before the demo
- [ ] **B25e** (merged `<merge>`): `make perf AB=main` **required, owed**. Perf path: `app/modules/lifecycle/service.py`
  (one required keyword, `lead_ms`, on the admin-only `postpone`); 19 perf tests in 8 files (the bid perf, the
  wallet waits, the engine's close latency, the gateway fan-out, reconcile). Expected neutral: the engine's start,
  close and tick are untouched, and no picked perf test times create, publish or postpone (concurrency-clock).
  **Reusing the A/B:** the quiet slot's `make perf AB=788b43c` on main after `<merge>` reaches these tests; a neutral
  result closes this row, otherwise `make perf AB=<merge>^1`. AC power, `make dev` stopped, alone, after the gate —
  B25e report §3 — before the demo
```

**E7. §3, lines 1691–1703 [1698–1710].** Remove the ticked row "- [x] **B28a, at its staging deploy** (**done 4 Dec
2026:** …", which ends "…closes at the owner's first call, before V14 uses the address". Put this row in its place,
after B31a's staging row:
```
- [ ] **B25e, at its staging deploy** (contract 0.13.40, no migration; render.yaml adds `MIN_START_LEAD_S: "60"` to
  `drop-staging-admin` only): push main; Render → Blueprints → Manual Sync (that one setting, no other service);
  `drop-staging-admin` → Manual Deploy → Deploy latest commit (skip it if the sync started one; safe at any time,
  it isn't the live game); re-import `docs/postman/drop-staging-admin.postman_collection.json` (keep `baseUrl` and
  the token; `startInMinutes` is 6), then create a drop and publish it within 5 minutes: it starts 6 minutes after
  the create (closes B25e criterion 4 on staging). A 422 "at least 15 minutes away" means the admin service runs
  the old code or lacks the setting. The worker, the gateway and the API take B25e at their next deploy, between
  drops; until the worker runs it, `tools/staging_drops.py drop` needs `--start-in 20`. With drops this short,
  create no test drop while deploying the worker or the gateway (the 30-minute check can stop being true a minute
  later). A drop published less than 10 minutes ahead gets no 15-minute reminder or DROP_STARTING (to test them:
  `startInMinutes` 20 or more, publish at once, testers join before the last 15 minutes) — B25e report §6, §8,
  render-staging.md's B25e note — closes at the owner's first 5-minute drop
```

**E8. §3 B25a staging row, line 1640 [1647].**
old:
```
  After it, test drops with `--start-in 20` (no `--min-registrations`) — render-staging.md's B25a note, CHANGELOG
```
new:
```
  After it, test drops with `--start-in 20` (no `--min-registrations`); once the worker runs B25e, `--start-in 6`
  (3 at least; Postman: 6 minutes, `startInMinutes`, once `drop-staging-admin` runs B25e) — render-staging.md's B25a
  and B25e notes, CHANGELOG
```
Line 1641 ("  0.13.34, concurrency-clock MINOR 1 — closes at the owner's redeploy") stays.

**E9. §2 0.13.39 row, lines 1109–1111 [1116–1118], plus a new row after it.** In line 1110 [1117], change the start:
old: `  B21j's 0.13.40, and tell /pm before anyone tests against …`
new: `  B25e's 0.13.40 (next row), and tell /pm before anyone tests against …`
Then insert after line 1111 [1118], which ends "…— CHANGELOG 0.13.39 — before V14's plan", before the F12e row:
```
- [ ] drop-frontend syncs contract 0.13.40 (B25e, merged `<merge>`, after B28a's 0.13.39; a patch, descriptions
  only; no request answered), with their 0.13.39 sync. **Mini-app:** nothing to build (it never creates, publishes
  or postpones drops; a countdown reads `startAt`, and on staging a drop may now go from published to live in
  minutes). ws-events' top description now says the order on one socket after `sub`: nothing newer than its answer
  comes first; messages that arrive during the read are held and sent after it, without the bids and `you` it
  covers; a lifecycle message or `registered` count it already reflects may still follow (apply it again,
  harmless); per socket, not across a replaced one — answers F71 L6 / F12i N3. The ingress paragraph is production's:
  staging's answers never come from an ingress (no encoded-path 400, 16 KiB 413, per-address 429 or allowlist 403
  there; a host's 502/504 is a lost answer). **Admin (V14):** admin create's `startAt`, publish and a postpone's new
  start need the server's start lead: 15 minutes by default and never less in production, down to 1 minute in a
  test environment (staging's admin service: 1 minute); `guardrail.start_too_soon` (422) and publish's 409 are
  unchanged, their `detail` names the lead in use; no field reads it (§4 No task yet). A drop published less than
  10 minutes ahead reminds nobody (no 15-minute reminder, no DROP_STARTING). **Types and marks:** unchanged (B21h 1,
  B23f 1). **Deploy:** none on their side. /pm tells their PM at the merge — CHANGELOG 0.13.40, B25e report §6 —
  before V14's plan
```

(The lead's E10, a §1 row for concurrency-clock's unread fixes, is dropped: they were re-read, §4.)

### 7.3 README "## Next up" (replace the whole section)

The lead rewrote it: most of the current section is out of date (the 4 Dec redeploy is done, drop-frontend's socket
log is in, B25e leaves "In flight").

```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 4 Dec 2026, main `<merge>` (contract 0.13.40, migration head 0024; 0025 kept for B12e). B25e merged: a test
drop on staging can start about 5 minutes after it is made, once `drop-staging-admin` runs it (production keeps 15
minutes). Staging: on Render since 1 Dec (B28), redeployed 4 Dec 2026 with everything up to B28a (the admin API at
its own URL works, B31's headers seen; B31a's postpone check and the invariants run not done yet). M1 built: the
owner's AfroMessage test send left (B16b: am, om, a Safaricom number). M2: V14 / F11 builds on B26c. M3: B23f (the
photo). Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B30a](B30a/spec.md) — why staging's sockets get replaced or slow, measured from drop-frontend's two room
  logs, then a recommendation; no code (S–M, ~1–2 h, no slow gate). Its waits cleared 4 Dec 2026; the demo runs there.
- **Then:** [B28b](B28b/spec.md) — a request-body cap on Render (staging has no nginx), before a demo with anyone
  outside the team (S–M, perf); [B21j](B21j/spec.md) — the leave's in-progress rule, after D1 and the quiet slot's
  perf (0.13.41); [B12h](B12h/spec.md) — 503s in the contract, after B21j's bump.
- **Alongside, own session:** [B12i](B12i/spec.md) criterion 1 — the placement's order checks (S–M, ~1–1.5 h +
  `make gate` with `EXTRA=` the 7 fixture files, owed in the quiet slot). B30a writes only its own docs: no shared
  file, no second slow run.
- **Not to pick yet:** [B23f](B23f/spec.md) — after the media answer. [B12e](B12e/spec.md) — needs your go for every
  perf test (0025); [B12f](B12f/spec.md) after it (the S4 run, the ETB 2,000 ceiling); [B12g](B12g/spec.md) — the
  timeout value, perf if it lands in `api.py`; [B16f](B16f/spec.md) — until B12a or V14 reads delivery state.
- **Your asks:** (1) B25e on staging: push main; Render → Blueprints → Manual Sync; `drop-staging-admin` → Deploy
  latest commit; re-import the Postman collection; make one drop 6 minutes out (report §8, BACKLOG §3). (2) The 4
  Dec redeploy's open checks: B31a's postpone check at the admin URL, the invariants once (B12c, B12d); and tell /pm
  whether 0024's pre-check and the 6–8-phase query ran, so the B25a, B30, B25d and B26c staging rows can close.
  (3) B21j's D1. (4) One quiet slot, when you choose: `make gate DIFF=c6e974d..<main's head>` (`EXTRA=` the 7 fixture
  files), then `make perf AB=788b43c` (the owed gates and perf rows up to B25e, BACKLOG §3). Test drops:
  `--start-in 6` once the worker runs B25e (`ADMIN_API_URL` first), `--start-in 20` until then. Later, no rush: the
  call-desk number (`SUPPORT_PHONE` / `SUPPORT_CALLS_FROM`, `SUPPORT_CHAT_URL`); where DROP's media lives → B23f;
  `make sms-test STATUS_AFTER=20 LOCALE=am|om`; B16b's M1; B18a's MINORs 3/4 (the revoke → B12e, the invariants →
  B12i); B12c's D1, `smsReminders`, the free-entry SMS line (M6); wrong-try recount; rule 2, PRD; `endedAt`; join
  burst; KYC; `.env`. FYI: staging's admin API answers any valid admin token from anywhere, up to an hour per token
  (render-staging.md's leak steps); B16g's full cost (ADR-018 "As built · B16g"); the gateway stays on the free plan
  ("B31 only", 3 Dec 2026); Render's edge caching stays off (BACKLOG §4).
- **Owed before launch:** §3 — demo: gates B21d…B31, B25d, B26c, B27c, B12c, B12d, B16g, B31a, B28a and B25e, perf
  B20b…B20d, B26b, B22e, B16b, B22g, B23c, B23b, B25, B25a, B30, B31, B31a, B25d, B25e, B12c's two `_due_now` tests
  and B12d's `check_all` perf tests, the timed entries of B25 and B30, full verify, rule 2/11, PRD, B27b's `make dev`;
  hosted phone demo: B16b's am/om sends; staging: the smoke checklist (B28), the 4 Dec redeploy's open checks
  (above), B25e's admin deploy and first 5-minute drop, the day-30 Postgres, 0017, 0020–0024 (`MEDIA_HOST`
  placeholder), break count; paid production: B20e, KYC, `PRODUCT_IMAGE_HOSTS` (B29); pilot: B18 A/B, B21a knee
  (with B30's K), B18a's MINORs 3/4; launch: B12 (S3, S4 → B12f, S2, K), B16b's M1 share, the gate's old-row code
  (B25a, with `as_migrator_without`'s `STATUS_GUARD` users), the 6–8-phase query (§4).
- **Waiting on others:** drop-frontend: their sync of 0.13.39 and 0.13.40 together (nothing to build; 0.13.40
  answers F71 L6 / F12i N3; BACKLOG §2) and their 024 → `in-contract`; F64's smoke keeps its 6 s wait until B31a's
  postpone check; V14 / F11 builds on 0.13.36. Older notes: 0.13.18 first, 0.13.19 the bell, 0.13.20 with V5; V5 →
  B21's deploy. Your admin UI design (§2) → V14's plan (the console's origin then: §4 `ADMIN_CORS_ORIGINS`).
  AfroMessage's sender-name approval → production SMS. The media host (owner, ops) → B23f. drop-frontend's host and
  its /d/ forward → share links on staging.
```

### 7.4 The lead's picks and drift

```
NEXT: B30a — measure why staging's sockets get replaced or slow, from drop-frontend's two room logs (slow pongs
  1.0–2.9 s and slow API reads on DR-QHTV0, 4 Dec 2026), then recommend what works on the free plan; no code ·
  S–M (~1–2 h, no slow gate) · why: both of its waits cleared after Next up was written (the 4 Dec redeploy,
  f5145ce, and the second log, 200f62e) + the hosted demo runs on Render staging's live room · start: /task B30a
THEN: 1. B28b — a request-body cap on Render (security-privacy's re-review: MAJOR for the staging deployment), before
  a demo with anyone outside the team; S–M + make perf AB=main (HTTP stack, owed under the owner's word)
  2. B21j — after D1 and the quiet slot's perf; its bump is 0.13.41 now. B12h follows it.
ALONGSIDE: B12i criterion 1 (B30a writes only docs/tasks/B30a/: no shared file, migration or contract; only B12i has
  a slow gate). Risk: both sessions rewrite README's Next up (/pm merges the board text)
ASKS FOR THE OWNER: B25e's staging steps (→ criterion 4 on staging); B31a's postpone check and the invariants run
  once, and whether 0024's pre-check and the 6–8-phase query ran (→ the B25a, B30, B25d, B26c, B31a staging rows);
  B21j's D1; the quiet slot when the owner chooses (→ most §3 gate/perf rows, B25e's included)
DRIFT (for /pm's board commit, not counted above):
- Main moved during the close: 200f62e (+7 lines in BACKLOG §2 at 672–678): use the bracketed numbers or the quoted
  text.
- §3's B31 staging row (1649 [1656]) can be ticked now: /pm saw everything it asks for (f5145ce). Its first line:
  "- [x] **B31, at its staging deploy** (**done 4 Dec 2026:** /pm saw `s-maxage=5`, `cf-cache-status: DYNAMIC` and
  `age` on a cached read after the owner's redeploy; remove at the next close) (no migration; …". The B25a (1636),
  B30 (1642), B25d (1656) and B26c (1664) staging rows need the owner's word (ask 2).
- BACKLOG §3 keeps five rows ticked in the 28 Nov run block (lines 1154, 1276, 1846, 1853, 1859) as that block's
  record; left.
```

## 8. In plain words (for the owner)

**What you get:** on staging, a test drop can start about 5 minutes after you make it. Production still needs
15 minutes and refuses to start if anyone sets it lower.

**After /pm merges it, do this once:**
1. **Push** main to GitHub (as you usually do).
2. In Render: **Blueprints → your Blueprint → Manual Sync**. It adds one setting (`MIN_START_LEAD_S = 60`) to
   `drop-staging-admin` only. No other service changes.
3. In Render: open **`drop-staging-admin` → Manual Deploy → Deploy latest commit** (skip it if the sync already
   started a deploy). This is safe at any time: it isn't the live game, nobody's connection drops.
4. Nothing else needs a deploy now. The worker, the gateway and the API take this code next time you deploy them
   (between drops, as always).

**Making a 5-minute drop in Postman:**
1. Re-import `docs/postman/drop-staging-admin.postman_collection.json` (keep your `baseUrl` and the token in the
   Vault), or open **2. Create a drop → Pre-request** and paste the new script from the file.
2. Make a token on the laptop (`make -s staging-admin-token ROLE=OPS`) and put it in `adminToken`.
3. Send **2. Create a drop**, then **3. Publish it** within 5 minutes. The drop starts **6 minutes after the
   create**. To change that, set the collection variable **`startInMinutes`** (Variables tab), e.g. 10.
4. If you get `422` "at least 15 minutes away", the admin service is still on the old code: do steps 2–3 above.

**Good to know:**
- A short drop sends **no "starts in 15 min" SMS** and no "starting soon" message in the app: those go out once,
  15 minutes before the start, to whoever has joined by then. To test them, set `startInMinutes` to 20 or more,
  publish at once, and have the testers join before the last 15 minutes.
- With drops this short, **don't create a test drop while you deploy the worker or the gateway**: the rule "no
  drop starting within 30 minutes" can stop being true a minute after you checked.
- `tools/staging_drops.py drop` (the worker's Shell) also makes a 6-minute drop by default once the worker has
  this code; until then use `--start-in 20`.
