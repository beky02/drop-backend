# B25e — A short start lead for test drops on staging

**Status:** proposed 4 Dec 2026 by /pm. **The owner's direct ask, in /pm's session (4 Dec 2026):** "for testing i want to
start a drop after 5 minutes. waiting 35 minutes or 1 hour is a lot?" Production keeps the 15-minute rule; this is
for staging, dev and test only.
Done: merged into main `01d1d37` (4 Dec 2026). The start lead is a setting, `MIN_START_LEAD_S`: 900 s (15 minutes)
by default; production refuses less at start-up; dev, test and staging take 60 s or more. Admin create, publish, a
postpone's request and its approval check it (`core.schedule`'s `validate_schedule` / `validate_postpone` take
`lead_ms`; the drops service requires it), and the 422 / 409 texts name the lead in use. Staging: 60 s on
`drop-staging-admin` only (render.yaml); Postman makes a drop 6 minutes out (`startInMinutes`), and
`tools/staging_drops.py` does too (`--start-in 6`, at least 3). Contract 0.13.40 (patch, descriptions only), with
BACKLOG §4's ingress paragraph (production's) and the socket's order after `sub` folded in. No migration (head 0024),
golden, `ErrorCode`, flag, WS event or money path. `make gate` and `make perf AB=main` owed (BACKLOG §3); criterion
4 closes on staging at the owner's first 5-minute drop (§3).
**Depends on:** B25a (merged: the 15-minute lead, `MIN_START_LEAD_MS`, no funding gate).
**Read first:** CLAUDE.md (rules 2, 7, 8; `app/core` is pure), `app/core/schedule.py` (`MIN_START_LEAD_MS`,
`validate_schedule`, `validate_postpone`), `app/modules/drops/service.py` (create, publish, the postpone approval:
line ~514), `app/shared/config.py` (staging and production guards), `render.yaml` (the `drop-staging` group),
`tools/staging_drops.py` (`MIN_START_IN`), `docs/postman/drop-staging-admin.postman_collection.json` (the create's
pre-request script: 40 minutes), `contracts/openapi.yaml` (the "15 minutes" in admin create, publish and postpone),
the B25a report (plan D2: why 15 minutes, the players' notice), the reminders (B22c: what a drop starting minutes
after its publish gets).

## Why
The owner tests on staging with the team. A test drop has to start at least 15 minutes after it is created and
published, and the Postman collection and `tools/staging_drops.py` use 40 and 20 minutes. The owner wants a drop to
start about 5 minutes after it is made.

## Scope
1. **A setting for the lead:** for example `MIN_START_LEAD_S`, default 900 (15 minutes, today's rule).
   - `app/core/schedule.py` takes the lead as a parameter. Its default stays `MIN_START_LEAD_MS`, so core stays pure
     and existing callers, golden rows and property tests don't change.
   - The drops service passes the setting to create, publish and the postpone approval.
   - **Bounds:** dev, test and staging accept 60 s or more (the plan may pick another floor, with its reason).
     Production refuses any value under 900 at start-up, like the other production guards.
2. **Staging's value:** `render.yaml`'s `drop-staging` group sets it (not a secret). Recommended: 60 s, so a drop
   created and published a minute or two later can start 5 minutes after it was made.
3. **The tools:**
   - The Postman create's pre-request script fills a start 6 minutes ahead (or the plan's choice), and the runbook
     says the server's own lead is the floor.
   - `tools/staging_drops.py --start-in` accepts the shorter start (its `MIN_START_IN`). Either it reads the floor
     from the server's answer (a 422 `guardrail.start_too_soon`), or it is set by hand; the plan picks.
4. **What a short lead touches** (the plan checks each and says what happens):
   - reminders or notices timed before the start (B22c);
   - the waiting room and lobby (WAITING → `started`);
   - `joinOpen` before the start;
   - the deploy rule "none starting within 30 minutes", which stays the owner's;
   - B25's postpone approval, which re-checks the lead.
   Nothing there may assume 15 minutes silently.
5. **Contract:** a patch (descriptions only). The three "at least 15 minutes" texts say "at least the server's start
   lead: 15 minutes in production; a test environment may set it shorter, down to 1 minute".
   - Optional: `GET /config` gains the lead, if the plan finds a client needs it. That's additive and needs
     contract-keeper's view.
   - **Fold in if small:** BACKLOG §4 No task yet's "The socket's order after `sub`, in words" (one sentence in
     ws-events, drop-frontend's question) and "The contract's ingress paragraph … production-only". Both are
     descriptions only and both wait for the next patch.
   - **Version:** the next free patch (0.13.40). B21j then takes 0.13.41; the plan updates the README line.

## Not in scope
Production's lead (stays 15 minutes), the deploy-time rules of migrations, the engine's start itself, practice
drops (frontend only).

## Acceptance criteria
1. With the setting at 60 s, a staging-like app creates and publishes a drop that starts 5 minutes later, and
   refuses one that starts in under 60 s (`guardrail.start_too_soon`). With the default, today's 15-minute tests stay
   green unchanged.
2. Production refuses a lead under 900 s at start-up (a unit test of the settings guard).
3. Postpone's approval uses the same lead (a test).
4. The Postman collection and `tools/staging_drops.py` make a 5–6-minute drop; the runbook says how.
5. Contract drift passes; the CHANGELOG says what clients see (nothing for the mini-app; admin and tools may start
   sooner on staging).

## Gates
`make check`, the task's own tests and the slow admin drop files by file (`tests/integration/test_admin_drops_api.py`
and what the plan finds). `make gate` owed (BACKLOG §3). Perf: none expected (the drops service's create, publish and
postpone aren't perf paths; if the plan touches `app/entrypoints/api.py`, say so). Reviews: contract-keeper,
concurrency-clock (the lead is a deadline comparison: rule 2, `clock_timestamp()`).

**Size:** S (~1 h + gates). **Owner decisions:** made: a shorter lead on staging for testing (above). The floor and
the staging value take the recommended answers under the standing approval of 27 Nov 2026. Production is unchanged
and no money path is touched.
