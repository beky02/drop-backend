# B25e plan — a short start lead for test drops on staging

**auto-approved** (chain mode, `/task B25e auto`; the recommended answers under the standing approval of 27 Nov
2026, as /pm's notes say: a setting, default 900 s; dev, test and staging down to 60 s; production refuses less
than 900; staging's value 60 s; Postman fills a start about 6 minutes ahead). The owner's ask (4 Dec 2026, /pm's
session): a test drop on staging should be able to start about 5 minutes after it is made. Production keeps 15.

Branch `task/B25e` from main `f5b1a7b` (contract 0.13.39, migration head 0024). No migration, no golden change, no
money path, no flag. **Perf path by rule (the project-lead's scope, correcting the spec's "none expected"):** the
postpone's approval re-checks the start in `app/modules/lifecycle/service.py` (`postpone`), and
`app/modules/lifecycle/*` is on `tools/selection.py`'s perf paths. The edit is one keyword parameter on the
admin-only postpone (not the engine's timed start, close or tick), so no change in the numbers is expected; `make
perf AB=main` (19 perf tests in 8 files, as `tools/selection.py` picks them: see the report §3) is **owed** with
`make gate` (156 of 191 slow files: a run over 15 minutes, the owner's to schedule) (BACKLOG §3; the owner's word
of 27 Nov 2026 and /pm's notes: neither runs now).
`app/entrypoints/api.py` is not touched.

## Decisions (recommended, taken)

- **D1 = a setting `MIN_START_LEAD_S`**, whole seconds, default **900** (15 minutes, today's rule), `ge=60`,
  `le=86_400` (a day: a value meant as milliseconds, 900000, would otherwise refuse every drop for ten days).
  `Settings.min_start_lead_ms` gives it in ms. Production (any `DROP_ENV` not dev, test or staging) refuses a
  value under 900 at start-up, among the other production guards (the 900 comes from
  `core.schedule.MIN_START_LEAD_MS`, so there is one number). Dev, test and staging take 60 or more.
  **Why a 60 s floor:** below a minute the publish's own effects may not be out before the start (the shared-read
  copies end "within about a second", B31a; the workers read `drop.published` from the outbox), and the tools
  need a minute's slack for a cold admin service anyway (D4). Not lower than the spec's recommendation.
- **D2 = core takes the lead as a parameter.** `core.schedule.validate_schedule(…, *, lead_ms=MIN_START_LEAD_MS)`
  and `validate_postpone(…, *, lead_ms=MIN_START_LEAD_MS)`: keyword-only, default today's constant, so core stays
  pure and every existing caller, unit row and property test keeps its meaning. `lead_ms` is an int ≥ 0
  (`require_int`; a negative one is a `ValueError`).
- **D3 = the service takes it required.** `drops.create_draft`, `drops.publish`, `drops.check_postpone_start` and
  `lifecycle.postpone` gain a required keyword `lead_ms`, so no caller can fall back to 15 minutes silently (mypy
  names a missed one). The admin router passes `settings_of(request).min_start_lead_ms` to create, publish, the
  postpone's request and its approval. The texts name the lead the server uses: "at least 15 minutes" with the
  default, "at least 1 minute" at 60 s, "at least 90 seconds" for a lead that isn't whole minutes
  (`_lead_words`). `errors[].type` stays `guardrail.start_too_soon`; publish's 409 `INVALID_STATE` the same.
- **D4 = the tools.**
  - `tools/staging_drops.py` (staging only): `MIN_START_IN` 20 → **3** minutes (the server's 1 minute on staging
    plus the tool's 90 s timeout for a cold admin service, so the publish still has its minute; 2 before
    concurrency-clock MINOR 2); `--start-in` default
    20 → **6**. **The server's lead is the floor:** set by hand here, not read from the server; if the server
    still has 15 minutes (the admin service not yet redeployed), its 422 is printed as it is ("the start must be
    at least 15 minutes away"). Reading the floor from a 422 would need a retry loop for no gain. (The lead
    suggested keeping the default at 20 until the redeploy; 6 is taken because the tool is staging only and runs
    in the worker's Shell, so it reaches staging only with a deploy, and a server still at 15 minutes says so in
    its 422. Postman is the owner's main path, and its 6 minutes need only a re-import.)
  - Postman: the create's pre-request script fills `startAt` **`startInMinutes`** ahead, a new collection variable,
    default **6** (the owner can change it in the collection's Variables without editing the script); the comment
    says the server's own lead is the floor (1 minute on staging, 15 in production).
  - The runbook (`docs/runbooks/render-staging.md`): the smoke checklist's tool line and "From Postman" step 5 say
    how to make a 5–6-minute drop, that the server's lead is the floor, and what a drop that close gets (D6);
    a B25e note under "Every later deploy" says what to redeploy.
- **D5 = staging's value on the admin service, not the shared group.** `render.yaml` sets
  `MIN_START_LEAD_S: "60"` in `drop-staging-admin`'s own `envVars`. **Deviation from the spec's "the drop-staging
  group":** only the admin surface creates, publishes and postpones drops (`API_SURFACE=admin`; the public API
  404s every admin path, the worker runs only the engine and arq since B28a), so the admin service is the one
  process that reads it, and its own line means the change needs only that service redeployed (the runbook says a
  group's other services keep their old values until each is deployed, and the gateway and the worker deploy only
  between drops). A test holds it: the admin process's staging settings have 60, the others 900.
- **D6 = what a short lead touches** (spec scope 4; each checked, nothing assumed 15 minutes silently):
  - **Reminders (B22c):** `REMINDER_15M` (SMS) and the inbox's DROP_STARTING go in `[start − 15 min,
    start − 10 min)` (`core.notices._REMINDER_WINDOWS`), at fan-out time, to who is registered then. A drop
    published less than 10 minutes before its start gets **neither** (the window had closed); one published 10–15
    minutes before gets them at once (to those registered then). Expected for test drops; production's 15 minutes
    keep today's behaviour. No code change; the runbook and the contract (admin create) say so.
  - **New-drop alerts (B10):** queued at publish, expiring at the start (`Notice(…, info.start_at)`): with a short
    lead, quiet hours or the weekly cap may let one expire unsent. No change.
  - **Waiting room and lobby (WAITING → `started`):** the engine arms the start from its 1 s tick
    (`due_work(conn, horizon)`, horizon = tick + 0.5 s), whatever the lead; the room counts down from wherever it
    is. No change.
  - **`joinOpen` before the start:** `core.schedule.join_open` reads `registration_opens_at` only (Postman and the
    tool open registration at once). No change.
  - **The deploy rule "none starting within 30 minutes"** (the runbook, migrations 0023/0024's guards): stays the
    owner's. With 5-minute drops, a drop made after the check can start within the deploy: the runbook's B25e note
    says make no test drop while deploying. No code change.
  - **B25's postpone:** its request and its approval re-check the new start with the same lead (D3; criterion 3).
    A postpone's SMS notice may then reach players close to the new start (B25a plan D2's reason for a lead); on a
    test environment only.
- **D7 = no lead in `GET /config`.** No client needs it: the mini-app never creates drops; the tools take it by
  hand, and every refusal's `detail` names it. Additive later if V14's console wants it.
- **D8 = contract 0.13.40, descriptions only.** The three "at least 15 minutes" texts (admin create's schedule,
  publish and its 409, the postpone and its `startAt`) say "at least the server's start lead: 15 minutes in
  production; a test environment may set it shorter, down to 1 minute", and admin create says what a drop that
  close gets (D6). **Folded in** (BACKLOG §4 "No task yet", both "in the next contract patch"):
  - the ingress paragraph (`openapi.yaml` info, "The ingress in front of the API answers some requests itself")
    labelled production-only as a whole (B28a contract-keeper MINOR 2);
  - one sentence in `ws-events.schema.json`'s top description: on one socket, a sub's snapshot (or lobby) comes
    before every message for that drop that the snapshot predates (`app/modules/live/hub.py` `_sync`; already
    true; per socket, not across a replaced one) — drop-frontend's F71 L6 / F12i N3.
  CHANGELOG 0.13.40: what clients see (nothing for the mini-app; admin and tools may start sooner on a test
  environment). B21j's planned bump moves to **0.13.41** (README's B21j line, BACKLOG's rows naming 0.13.40 for
  B21j).
- **D9 = docs.** `app/core/schedule.py`'s module docstring, `app/core/README.md`, `app/modules/drops/README.md`,
  TDD's v1.4 header line (one sentence: the setting, production at least 15), ADR-020 §(where it names
  `MIN_START_LEAD_MS`: one sentence), `.env.example` if it lists settings.

## Acceptance criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| 1 | At 60 s, a staging-like app creates and publishes a drop that starts 5 minutes later, and refuses one that starts in under 60 s (`guardrail.start_too_soon`); with the default, today's 15-minute tests stay green unchanged | `tests/integration/test_b25e_start_lead.py::test_a_one_minute_lead_creates_and_publishes_a_drop_five_minutes_out`, `…::test_a_short_lead_still_refuses_a_start_too_soon` (API, a 5-minute lead: create 422 at 4 minutes, publish 409 at 4 minutes, minutes only: B13a); the under-60 s refusal on a fixed clock: `tests/unit/core/test_schedule.py::test_validate_schedule_takes_the_lead` (59 999 ms → `START_TOO_SOON`, 60 000 → OK), `tests/unit/test_b25e_start_lead.py::test_the_422_names_the_lead` (`_check_schedule(lead_ms=60_000)`: 422 `guardrail.start_too_soon`, "at least 1 minute"); `tests/property/test_schedule_props.py::test_schedule_passes_exactly_at_the_lead` (any lead); unchanged and green: `test_admin_drops_api.py::test_create_start_lead_is_15_minutes`, `…::test_publish_lead_is_15_minutes`, `test_admin_postpone_api.py::test_refusals`, `…::test_a_start_that_came_too_close_is_refused_at_the_approval`, every existing `test_schedule.py` row |
| 2 | Production refuses a lead under 900 s at start-up | `tests/unit/test_b25e_start_lead.py::test_production_refuses_a_lead_under_15_minutes` (899 refused, 900 and 1800 taken), `…::test_test_environments_take_one_minute` (dev, test, staging: 60 taken, 59 refused), `…::test_the_lead_is_whole_seconds_within_a_day` |
| 3 | Postpone's approval uses the same lead | `tests/integration/test_b25e_start_lead.py::test_the_postpone_uses_the_setting` (a 5-minute lead: the request takes a start 10 minutes out, which 15 refuses; the approval applies a start that came within 10 minutes, and refuses one within 4) |
| 4 | Postman and `tools/staging_drops.py` make a 5–6-minute drop; the runbook says how | `tests/unit/test_staging_drops.py::test_the_shortest_start_passes_stagings_lead`, `…::test_a_start_too_soon_is_refused_here` (0, 1, 2 → "at least 3": 3 after concurrency-clock MINOR 2), `…::test_the_default_start_is_six_minutes`; `tests/unit/test_render_blueprint.py::test_the_admin_service_takes_a_one_minute_lead` (render.yaml → the admin process's staging Settings: 60; the API, gateway, engine and arq: 900); `tests/unit/test_admin_product_schema.py` or a new `test_postman_start_in_minutes` (the create's pre-request reads `startInMinutes`, default 6); the runbook by reading |
| 5 | Contract drift passes; the CHANGELOG says what clients see | `make check`'s contract steps (openapi drift: descriptions only), `tests/contract/*` the diff reaches; CHANGELOG 0.13.40 by reading; contract-keeper |

B13a: no new clock read or deadline in a test outside `perf`: the API tests' starts are minutes away
(`timedelta(minutes=…)`, `interval '… minutes'`), as the 15-minute tests' are; the sub-minute boundary is pinned on
fixed clocks only. `python -m tools.timing_scan` checked.

## Files

- `app/core/schedule.py` — `lead_ms` on `validate_schedule` / `validate_postpone`; docstring.
- `app/shared/config.py` — `min_start_lead_s`, `min_start_lead_ms`, the production guard.
- `app/modules/drops/service.py` — `lead_ms` on create, publish, `check_postpone_start`, `_check_schedule`;
  `_lead_words`; docstrings.
- `app/modules/lifecycle/service.py` — `postpone(…, lead_ms=)`.
- `app/modules/admin/router.py` — passes the setting (create, publish, postpone request and approval).
- `render.yaml` — `MIN_START_LEAD_S: "60"` on `drop-staging-admin`.
- `tools/staging_drops.py`, `docs/postman/drop-staging-admin.postman_collection.json`,
  `docs/runbooks/render-staging.md`.
- `contracts/openapi.yaml`, `contracts/ws-events.schema.json`, `contracts/CHANGELOG.md` (0.13.40).
- Docs: `app/core/README.md`, `app/modules/drops/README.md`, `docs/tdd.md`, ADR-020, `.env.example` (if listed).
- Tests: `tests/unit/core/test_schedule.py`, `tests/property/test_schedule_props.py`,
  `tests/unit/test_b25e_start_lead.py` (new), `tests/unit/test_staging_drops.py`,
  `tests/unit/test_render_blueprint.py`, `tests/integration/test_b25e_start_lead.py` (new; slow), the test
  callers of the changed signatures (`tests/unit/test_admin_create_phases.py`,
  `tests/integration/test_render_predeploy.py`).

## Backlog rows taken

BACKLOG §4 "No task yet": "The contract's ingress paragraph … production-only" and "The socket's order after
`sub`, in words" (D8). README's B21j line: 0.13.40 → 0.13.41.

## Gates and review panel

`make check`; the task's own tests; the slow files by file: `tests/integration/test_b25e_start_lead.py`,
`tests/integration/test_admin_drops_api.py`, `tests/integration/test_admin_postpone_api.py`,
`tests/integration/test_render_predeploy.py` (it calls `create_draft`), `tests/integration/test_admin_lifecycle_api.py`
(lifecycle changes), and the contract tests that reach admin create/publish/postpone
(`tests/contract/test_b05_responses_match_contract.py`). `make gate` and `make perf AB=main` are owed (BACKLOG §3;
/pm: don't run them). Reviews: **contract-keeper**, **concurrency-clock** (the
lead is a deadline comparison on the DB clock, rule 2: `now` stays `db_now_ms` read after the lock; nothing new
reads a clock).

## Risks

- A caller left on the old signature → mypy (required keyword) and the integration tests.
- Staging's admin service redeployed without the Blueprint sync (or the reverse) → it keeps 15 minutes, the tools
  print the server's 422; harmless, and the runbook says the order.
- A production deployment with `MIN_START_LEAD_S` set short → refused at start-up (criterion 2).

## Conflicts between docs

- **TDD v1.4's header** (`docs/tdd.md:16`): "Admin create, publish and a postpone's new start need the start 15
  minutes away". The spec (the owner's direct ask, 4 Dec 2026) keeps 15 minutes in production and lets a test
  environment go down to 60 s. Not two docs disagreeing about what to build: the owner's ask is the newer
  decision, so D9 adds one sentence to that header ("B25e: a setting; production at least 15 minutes") and
  changes nothing else in the TDD. Listed here as CLAUDE.md asks; the owner can undo the sentence.
- **The Postman create's comment** says "the server wants startAt 30+ min ahead": stale since B25a's 15 minutes;
  rewritten with the script (D4).
- **The spec's own pointers:** "the postpone approval: line ~514" is publish's 409 check (the approval is
  `lifecycle.postpone`, `app/modules/lifecycle/service.py:690`), and "Perf: none expected" is wrong by the path
  rule (above).
- The spec puts staging's value in the `drop-staging` group; D5 puts it on the admin service, with the reason (a
  recommendation under the standing approval, not a conflict between docs).

## Owner decisions

None open: the owner asked for the short lead on staging; the floor (60 s), staging's value (60 s), production's
900 and the tools' 6 minutes are the recommended answers /pm passed on under the standing approval.
