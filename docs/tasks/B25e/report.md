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
  `tests/unit/test_staging_drops.py` (the 2-minute floor, the 6-minute default); the callers of the changed
  signatures (`tests/unit/test_admin_create_phases.py`, `tests/integration/test_render_predeploy.py`).

## 2. Criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| 1 | At 60 s, create + publish a drop 5 minutes out; refuse one under 60 s; the default's 15-minute tests unchanged | `test_b25e_start_lead.py::test_a_one_minute_lead_creates_and_publishes_a_drop_five_minutes_out` (API: 201, SCHEDULED, listed upcoming), `…::test_a_short_lead_still_refuses_a_start_too_soon` (API at 300 s: 422 at 4 min, publish 409 at 4 min, texts "5 minutes"); under 60 s on fixed clocks: `test_schedule.py::test_validate_schedule_takes_the_lead` (59 999 ms → START_TOO_SOON, 60 000 → OK), `tests/unit/test_b25e_start_lead.py::test_the_422_names_the_lead` (59 s → 422 `guardrail.start_too_soon`, "at least 1 minute"); the property `test_schedule_passes_exactly_at_the_lead`; unchanged and green: `test_admin_drops_api.py::test_create_start_lead_is_15_minutes`, `test_admin_postpone_api.py::test_refusals`, `…::test_a_start_that_came_too_close_is_refused_at_the_approval`, every older `test_schedule.py` row (§3) |
| 2 | Production refuses a lead under 900 s at start-up | `tests/unit/test_b25e_start_lead.py::test_production_refuses_a_lead_under_15_minutes` (899, 300, 60 refused; 900, 1800 taken; unset 900), `…::test_staging_takes_one_minute`, `…::test_dev_and_test_take_one_minute`, `…::test_the_lead_is_whole_seconds_within_a_day` |
| 3 | The postpone's approval uses the same lead | `tests/integration/test_b25e_start_lead.py::test_the_postpone_uses_the_setting` (300 s: the request takes a start 10 minutes out, which 15 refuse, and the approval applies it; a requested start moved to 4 minutes out is refused at the approval, "at least 5 minutes", PENDING kept); `tests/unit/test_b25e_start_lead.py::test_the_postpone_check_takes_the_same_lead`, `test_schedule.py::test_validate_postpone_takes_the_lead` |
| 4 | Postman and the tool make a 5–6-minute drop; the runbook says how | `tests/unit/test_b25e_start_lead.py::test_postman_starts_a_drop_six_minutes_out`; `tests/unit/test_staging_drops.py::test_the_default_start_is_six_minutes`, `…::test_the_shortest_start_passes_stagings_lead`, `…::test_a_start_too_soon_is_refused_here`; `tests/unit/test_render_blueprint.py::test_the_admin_service_takes_a_one_minute_lead`; `tests/integration/test_render_predeploy.py::test_a_staging_product_makes_a_valid_drop` (the tool's 2-minute body passes create at 60 s); the runbook (§1) |
| 5 | Contract drift passes; the CHANGELOG says what clients see | `python -m tools.contract_drift` → "contract drift: OK" (marks B21h 1, B23f 1); CHANGELOG 0.13.40 (§1); contract-keeper (§4) |

## 3. Runs

This Mac on battery (83 %, discharging), load 3.5–4.7, 16 GiB free (97 % used): none of these is a timing run.

- **`make check`** on `6411b51`: ruff and format clean, mypy on the changed files clean, import-linter kept;
  **1 failed, 5,095 passed, 1 skipped** (88 s). The failure: `tests/contract/test_b17_v2_contract.py::
  test_no_b25a_mark_left`, a wording pin on B25a's "at least 15 minutes away"; updated to 0.13.40's texts and a
  new pin `test_b25e_the_start_lead_is_the_servers` added (`97f7b08`): that file 99 passed.
- **`make check` on the final code `e40a4b0`** (after both reviews' fixes): ruff, format, mypy, import-linter
  (6 kept, 0 broken), **5,099 passed, 1 skipped**, 0 failed (86 s).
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

BOARD_PLACEHOLDER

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
