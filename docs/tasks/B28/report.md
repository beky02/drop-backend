# B28 report — the Render deploy kit (staging for team testing and the demo)

Branch `task/B28` from main `f460fdc`, main `e6146f7` (B25: contract 0.13.32, migration 0023) merged in at
`4c28726`. Head before this report: `933cb94`. Plan: `docs/tasks/B28/plan.md`, auto-approved in chain mode. D1–D10
and the addendum's D11 were taken under the owner's standing approval of 27 Nov 2026.

Change footprint:
- **No contract, migration, golden, money-path, perf-path or dependency change.**
- **One `app/` change**, after the security review, kept minimal: `OTP_ALLOWED_NUMBERS`, in
  `app/shared/config.py` and `app/modules/auth/otp.py` (§1, D11).
- Shared files touched lightly: `.env.example` (one line), `.gitignore` (`*.dump`), `Dockerfile` (group 1000),
  `Makefile` (two targets), `docs/runbooks/README.md` (one row), `infra/README.md` (a pointer).

## 1. What was built

| Piece | What it does |
|---|---|
| `render.yaml` | Five resources in Frankfurt. **`drop-staging-api`**: web, free. **`drop-staging-gateway`**: web, free; read-only database access; no keys, no SMS token, none of the API's secrets. **`drop-staging-worker`**: worker, `0.5c-512mb`, $7/month, the one paid service; runs the engine, arq and the admin API on `127.0.0.1:8002`; the pre-deploy migrates. **`drop-staging-kv`**: Key Value, free, `ipAllowList: []`, `noeviction`. **`drop-staging-db`**: Postgres 16, free, `ipAllowList: []`, owned by `drop_migrator`. Each `plan:` names its paid plan. `autoDeployTrigger: off`. Groups: `drop-staging` (every process: D4's trusted proxies, D5's telebirr mock and webhook budgets, the read-only password) and `drop-staging-private` (API and worker only: the `drop_app` password, the two HMAC secrets, the key paths and the five secret files). Secrets are `generateValue` or `sync: false`; nothing secret is written in the file. |
| `tools/render_launch.py` | **`api`**: the secret files, then the database URLs from the parts (D6), then a wait (up to 5 min) until the database's schema mark is at this code's head, then uvicorn on `PORT`. **`gateway`**: checks `LIVE_WS_URL` names it, gets read-only URLs only, the same wait, then uvicorn. **`worker`**: re-execs as **`supervise`** with the composed environment, so the migrator's credentials aren't in PID 1. The engine is essential: its exit stops the instance (exit 1). arq or the admin API starts again after 1 → 30 s, and stops the instance after 5 short runs in a row, so a broken deploy fails. SIGTERM goes to all, with 25 s of grace. **`predeploy`**: the database's env, then the 20-minute between-drops stop when a migration is pending, then the roles, then `alembic upgrade head`, then the mark. A database newer than the code is a code rollback: nothing migrates. A migration's own 55006/55P03 becomes "deploy between drops". **`flag`**: the staging paid flag, as the migrator. Refuses unless `DROP_ENV=staging`; prints no URL, password or key. |
| `tools/render_db.py` | `sync_roles`: every check first (owner, CREATEROLE, no extra attribute, no role membership), then `drop_app` and `drop_readonly` created or re-passworded with SCRAM verifiers computed locally (no plaintext password reaches the server), then CONNECT and USAGE. `upgrade_state`, `drops_in_the_way` (20 min: 0023's window), the schema mark (`COMMENT ON DATABASE`, readable by every role), `set_staging_flag`. |
| `tools/staging_secrets.py` (`make staging-secrets`) | Fresh keys into `~/.drop-staging/keys` (0700, private keys 0600, `O_EXCL`). `upload/`: five secret files. `laptop-only/`: the admin signing key. Refuses a folder inside the repo or one that isn't empty; prints names only. The telebirr stand-in's private half is never written. |
| `tools/staging_admin_token.py` (`make staging-admin-token`) | ES256 `at+jwt`, `iss=drop-staging-admin`, ≤ 3600 s (900 by default), signed with the laptop-only key. Refuses dev keys, keys inside the repo, keys others can read, and longer lifetimes. Reads no `.env` and no settings. |
| `tools/render_probe.py` | The one-off check of Render's proxy chain (D4): each caller's peer, forwarding headers and the address the app would take. `nosniff`; after an hour it answers 410 with nothing. |
| `OTP_ALLOWED_NUMBERS` (`app/`) | Staging's team numbers. A code request for any other number gets the contract's same 202 ("a code is on its way, or one already is"), with no SMS and no row. Required in staging while the phone login is served; refused in production; at most 200; never in a repr or an error. |
| `Dockerfile` | The app user joins group 1000 (D7: Render's Docker secret files). |
| `docs/runbooks/render-staging.md` | The data law first. The owner's first deploy step by step; the smoke checklist (with the forge check and the PID 1 environment check); later deploys (between drops, backups to `~/.drop-staging/backups`, each migration's rules up to 0023, rollback); free → paid with the day-30 deadline; rotation; troubleshooting; what stays off; what differs from production. |

## 2. Criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| 1 | The Blueprint: services, plans, region, Docker, deploys by hand, no secret inline, no public admin, private datastores | `tests/unit/test_render_blueprint.py` (18 passed): services and plans, every plan line names its paid plan, the launcher on every service, pre-deploy only on the worker, no public admin surface, datastores private, no secret written, key paths name the generated files, the gateway gets nothing it doesn't use, the trusted proxies equal the launcher's list, values the code also holds |
| 2 | Every process starts with the staging settings | `test_each_process_starts_with_staging_settings[api, gateway, engine, arq, admin]`: the Blueprint's values plus Render's stand-ins, through the launcher's own composition, accepted by `Settings` with `DROP_ENV=staging`. Also no mock sign-in, real SMS, team list only, clamped webhook budgets. Confirmed in the rehearsal (§3). |
| 3 | The key generator | `tests/unit/test_staging_secrets.py` (7 passed): private modes, refuses a folder in the repo or one not empty, never prints a key, fresh keys that aren't the dev keys, the stand-in has no private half, the keys load as the app loads them |
| 4 | Users and grants on managed Postgres; migrations on deploy; between drops | `tests/integration/test_render_predeploy.py` (9 passed, its own Postgres 16, owner a non-superuser with CREATEROLE). It covers: roles created and migrated to 0023; no extra powers (the gateway's own write check, append-only `bids`, no CREATE); a second run is a no-op that syncs passwords; a drop starting soon stops it and leaves passwords unchanged; 0023's own 55006 reads "deploy between drops"; the schema wait; a newer database is a code rollback; a membership (`pg_write_all_data`) is refused; the staging flag. Unit: the RFC 7677 SCRAM vector; `sync_roles` refusals with nothing changed. |
| 5 | Staging admin tokens from the laptop | `tests/unit/test_staging_admin_token.py` (8 passed): accepted by `verify_admin_token` with the staging issuer, refused with the dev issuer; refuses dev keys, long lifetimes and loose files; reads no `.env`. Rehearsal: admin 200 with a token, 401 without, 401 with the dev issuer. |
| 6 | The worker's supervisor | `tests/unit/test_render_launch.py` (46 passed). Real child processes: SIGTERM reaches all; an engine exit or failed start stops the rest; arq restarts and the engine runs on; 5 short runs stop the instance; a long run resets; a child ignoring SIGTERM is killed; an unexpected error stops the children; signal handlers are restored. Rehearsal: SIGTERM stop in about 1 s with `engine_leader_released`; engine SIGKILL → worker exit 1. |
| 7 | D4 checkable at the first deploy | `tests/unit/test_render_probe.py` (7 passed): the derived address for the reported chains (a forged first entry ignored, IPv6 through the split /29, Render-only and nothing-trusted variants), nothing logged, 410 after its lifetime |
| 8 | The runbook | `docs/runbooks/render-staging.md`; the `docs/runbooks/README.md` row; the `infra/README.md` pointer |
| D11 | Team numbers only | `tests/unit/auth/test_otp_allowlist.py` (9 passed) and `tests/integration/test_otp_api.py::test_a_number_off_the_team_list_gets_the_same_answer_and_nothing_else`. Rehearsal: unlisted → 202, `NOT_LISTED`, no SMS |

## 3. Runs

All on the Mac, at times on battery and loaded (load 10 at one point); nothing here judges timing.
- **`make check`** on `933cb94`: **4,583 passed**, 1 skipped; ruff and format clean, mypy clean, import-linter 6
  kept / 0 broken. Earlier runs: `173e1d3` gave 1 failure (the timing scan flagged the integration test's connect
  timeouts, fixed in `5651442`); `1ab6d58` 4,561 passed; `92b1673` 4,579 passed.
- **The task's files** on `92b1673`: **437 passed**. That run covered the five new unit files, the allowlist
  unit file, the three settings files the guard touched, `tests/integration/test_render_predeploy.py`,
  `tests/integration/test_otp_api.py` (all of it) and `tests/meta/test_b13_gate.py`. After `933cb94`,
  `test_render_launch.py`, `test_render_probe.py` and `test_render_predeploy.py` passed again (62).
- **bandit** on the five new tools and the two `app/` files: no issue (B608 on a constant fixed in `1ab6d58`).
  `tools.timing_scan`: nothing unlisted.
- **`make gate DRY=1`** on `5651442`: 3 of 181 slow files (14 tests), no perf path. The `app/` change adds
  `test_otp_api.py` and the auth importers to the selection. **`make gate` was not run, at the owner's word:
  owed.** `make perf`: not required (no perf path).
- **Local rehearsal of the kit in the real Docker image.** It ran three times; the last was on `933cb94`, each on
  its own network with `b28-*` names, cleaned up after; the owner's `make dev` containers were untouched.
  - Postgres 16 with a CREATEROLE non-superuser owner, Redis, and Render-like secret files (root:1000, 0440).
  - Pre-deploy: roles created, 0001→0023.
  - API, gateway and worker up (`api_started` public/admin, `engine_leader_acquired`, arq's 27 functions);
    `/healthz` 200 on both web services.
  - Public `/v1/admin/drops` and `/v1/%61dmin/drops` → 404.
  - Loopback admin 200 with a staging token, 401 without, 401 with the dev issuer.
  - The flag tool on and off; `TOPUP_ENABLED` refused.
  - SIGTERM stop in about 1 s; engine SIGKILL → exit 1.
  - Missing secret files → one message.
  - Unlisted OTP → 202 `NOT_LISTED`.
  - The gateway's environment has no `DATABASE_URL` or `drop_app` password; PID 1 and the children have no
    migrator credentials.
  - The worker used 240 MB of 512.

## 4. Review

| Reviewer | First pass | Fixed in | Re-review | Fixed in |
|---|---|---|---|---|
| security-privacy | 0 BLOCKER, 2 MAJOR, 5 MINOR, 4 NIT | `92b1673` (all) | 0, 0, 0, 5 NIT | `933cb94` (all) |
| concurrency-clock (the supervisor and start-up order only) | 0 BLOCKER, 1 MAJOR, 4 MINOR, 3 NIT | `92b1673` (all but two declined parts of NIT 6) | 1 new MINOR, 2 NIT | `933cb94` (all) |

What the findings were:
- **security MAJOR 1:** the gateway held the write role's password and the API's secrets.
- **security MAJOR 2:** "team numbers only" was only written down: the public API sent codes to any number.
  That became D11.
- **security MINORs:** D4's lockout wording and forge check; role memberships unchecked; the PID 1 environment
  checked on Render; the one-person two-admin approval; backups next to the code.
- **concurrency MAJOR:** a Key Value blip ended arq, and with it the leading engine.
- **concurrency MINORs:** a worker couldn't roll back past a migration; the pre-deploy order; a raw traceback from
  a migration's refusal; the schema wait guarded only the connect.
- **concurrency's new MINOR (re-review):** a broken arq would have restarted forever.

Declined, with reasons:
- `tini` (it isn't in the image, and the start-up window without handlers is about 1 s).
- Reaping Shell orphans as PID 1 (`waitpid(-1)` would race `Popen.poll` for our own children's exit codes).
- Pinning `maxShutdownDelaySeconds` (Render's default 30 s; our grace is 25 s).
- `sync: false` for `LIVE_WS_URL` and the support numbers (they would have to be typed on three services; the
  gateway's self-check covers the ticket leak, and runbook step 1 covers the placeholder).

No BLOCKER or MAJOR is open.

## 5. Deviations and doc conflicts

- **The `app/` change (D11)** wasn't expected by the spec. It is the minimal way to make the spec's own premise
  (team numbers only) true on a public URL. No contract change: the contract already gives the same answer
  either way.
- **The worker re-execs into `supervise`** (not one process). The admin API runs in the worker (D2), not as a
  service of its own. The spec's two options would have put it on a public URL or left staging without drops.
- **The deploy order changed with B25:** worker, then gateway, then API (0023's order). A release's own note
  wins.
- **Doc conflicts** (plan.md lists all five, with how each is treated):
  - the admin ingress and TOTP proxy;
  - the nginx ingress, including the share host: share links don't open on staging;
  - "gitignored folder" against "never in the repo";
  - in-country hosting;
  - Key Value ACLs.

## 6. Follow-ups

- **Read `CF-Connecting-IP`** when the peer is in `10.0.0.0/8` (D4's residual: through a Cloudflare Worker, a
  caller picks their per-IP key). It needs an `app/entrypoints` change, a perf path.
- **`/docs` and `/openapi.json` off outside dev** (they're public on staging and list the admin routes;
  pre-existing).
- **Share links on staging:** drop-frontend's host forwarding `/d/<code>` to `/v1/share/<code>`, or a share
  server on Render.
- **Verified only at the owner's first deploy:**
  - Render's proxy chain (the probe);
  - `CREATEROLE` on Render's database user;
  - `ssh -L` into a worker;
  - the plan names;
  - PID 1's environment on Render.

## 7. Board changes for the merge (the project-lead's close, as text: /pm applies them)

From `project-lead` mode `close B28`. It ran read-only on 1 Dec 2026 and edited nothing; I corrected three facts
(first-review commits, a test count, the pre-deploy's order). `<M>` is the merge commit. Line numbers are
`docs/tasks/BACKLOG.md` at main `e6146f7` (unchanged on the branch): match on the quoted strings and rewrap to
120 columns.

**Merge message:**
`Merge task/B28: the Render deploy kit (staging for team testing and the demo): render.yaml (api and gateway free web, worker 0.5c-512mb running the engine, arq and the admin surface on loopback, Postgres 16 free, Key Value free; Frankfurt; deploys by hand); tools/render_launch.py (env composition; the supervisor: only the engine is essential, arq/admin restart with backoff and give up after 5; the pre-deploy checks the env, then the 20-min between-drops stop, then the roles, then migrates as the owner), render_db.py, staging_secrets.py, staging_admin_token.py, render_probe.py (D4's proxy check); Dockerfile group 1000; make staging-secrets / staging-admin-token; docs/runbooks/render-staging.md; OTP_ALLOWED_NUMBERS (D11, app/shared/config.py + auth/otp.py: staging sends codes to team numbers only, same 202). No contract, migration, money, golden or perf path. Reviews: security-privacy 2 MAJOR, concurrency-clock 1 MAJOR, all fixed (92b1673) and re-reviewed; the re-review fixes (933cb94) not re-read. make check 4,583 passed; make gate owed at the owner's word.`

### BACKLOG §1 (new row at the end of §1)
```
- [ ] **B28** — reviews on `5651442` (security-privacy) and `1ab6d58` (concurrency-clock, the supervisor and
  start-up only): security-privacy 0 BLOCKER, 2 MAJOR, 5 MINOR, 4 NIT; concurrency-clock 0, 1 MAJOR, 4 MINOR,
  3 NIT. Fix `92b1673`, re-read by both: security 0/0/0, 5 NIT; concurrency 1 new MINOR (a broken arq restarts
  forever), 2 NIT; all fixed in `933cb94`, not re-read. Declined: tini, Shell-orphan reaping, pinning
  maxShutdownDelaySeconds, `sync: false` for LIVE_WS_URL and the support numbers. Runs: `make check` 4,583
  passed on `933cb94`; the task's files 437 passed on `92b1673` and 62 again on `933cb94`; the Docker rehearsal
  (report §3). Merged `<M>`; `make gate` owed (§3). No BLOCKER or MAJOR open.
```

### BACKLOG §3: three new rows
```
- [ ] **B28** (merged `<M>`): `make gate` owed at the owner's word. DRY=1 on `5651442` picked 3 of 181 slow files
  (14 tests), no perf path; since then `test_otp_api.py` and the auth importers joined the selection. Command:
  `make gate DIFF=<M>^1..<M>`, or extend the quiet slot to `make gate DIFF=c6e974d..<M>`. AC power, alone —
  before the demo
- [ ] **B28, the owner's first staging deploy** (render-staging.md "First deploy" steps 1–7, then the Smoke
  checklist). Checked only there: Render's proxy chain (`tools/render_probe.py`, step 7, D4); CREATEROLE on
  Render's database user (if the pre-deploy stops, stop and ask); `ssh -L` into the worker (the dashboard Shell
  is the fallback); the plan names; PID 1's environment — B28 report §6 — before drop-frontend's hosted smoke and
  the hosted phone demo
- [ ] **B28, free → paid** (render-staging.md "From free to paid"): `drop-staging-db` → `0.1c-256mb` before day
  30 after creation (after that it is unreachable, and 14 days later deleted); api and gateway → `0.5c-512mb` and
  kv → `256mb` before a demo
```

### BACKLOG §3: updates to existing rows
Append ` On Render: in docs/runbooks/render-staging.md (B28). Stays open until the owner's first staging
deploy.` to each of:
- "- [ ] B26a, at its first staging deploy:" (1504)
- "- [ ] **B21f, at its first staging deploy:**" (1510)
- "- [ ] **B22e, at its first staging deploy:**" (1519)
- "- [ ] **B25, at its first staging deploy:**" (1424)
- "- [ ] **B23c, at its first staging deploy:**" (1526), also: "MEDIA_HOST is render.yaml's placeholder until §2's
  media row is answered."
- "- [ ] B12 criterion 3:" (1015), also: "and render-staging.md itself (0017's rule is in its step 4)."

Different additions:
- "- [ ] B19a and B23e, at the first staging deploy" (1495): add "Render has no ingress or share server. Links
  open once drop-frontend's host forwards /d/<code> to /v1/share/<code> (§2). The nginx part stays for
  production."
- "- [ ] **B20c, before it reaches staging**" (1532): add "Trivially 0 at the first deploy (a fresh database).
  Remove the row then."

### BACKLOG §2
- Media row (918): change "blocks B23f's plan and any staging deploy from `fce2cd9` on" to "blocks B23f's plan;
  staging runs on render.yaml's placeholder (B28)".
- AfroMessage row (494): change "the token in the staging secret store" to "the token and the budgets as
  `sync: false` values on the API and the worker (render-staging.md step 4, B28)".
- New row:
  `- [ ] drop-frontend's hosted origin (render.yaml predicts drop-staging-web.onrender.com for WEB_HOST,
  SHARE_HOST, MEDIA_HOST, CORS_ORIGINS), and that host forwarding /d/<code> to /v1/share/<code> — B28 plan doc
  conflict 2 — blocks share links on staging`

### BACKLOG §4
- Under `### B12b`: `- [ ] Read CF-Connecting-IP when the peer is in 10.0.0.0/8 (D4's residual: through a
  Cloudflare Worker a caller picks their own per-IP key; the per-number caps, the SMS budget and
  OTP_ALLOWED_NUMBERS still hold). app/entrypoints/api.py is a perf path — B28 plan D4, report §6 — before the
  pilot, or at once if the probe shows a different chain`
- Under `### B12b`: `- [ ] /docs and /openapi.json off outside dev (api.py hides them only in production; on
  staging they list the admin routes; pre-existing) — B28 report §6 — with the row above (same file)`
- Under `### No task yet`: `- [ ] The next task that changes render.yaml or tools/render_launch.py: pin
  maxShutdownDelaySeconds (Render's default 30 s is above the supervisor's 25 s grace; concurrency-clock NIT 8).
  Shell-orphan reaping as PID 1 was declined because waitpid(-1) races Popen.poll (NIT 6). Recorded only.`
- Ticked: 0. Removed: 1, the `[x]` "B25 on the dev stack" row (1418), since B25 is merged. The `[x]` rows of the
  28 Nov block stay, because open rows cite them.

### README (docs/tasks/README.md)
- Next up header: "Updated 1 Dec 2026, main `<M>` (contract 0.13.32, migration head 0023; next 0024)."
- In flight: none.
- Alongside: none. B21j needs a contract bump; the B12b rows touch api.py, a perf path; B23f waits on the media
  answer; B26c waits on V14.
- Your asks: drop "B25's merge" (stale: B25 merged as `c9de52b`). Put first: "the first staging deploy
  (render-staging.md; render.yaml's OWNER lines first)". The quiet slot becomes `make gate DIFF=c6e974d..<M>`.
- Owed: add "B28's gate", and under staging "the first deploy, day-30 Postgres".
- Waiting on others: "the media host → B23f (staging on a placeholder); drop-frontend's host and its /d/
  forward → share links on staging".
- Done line for B28's spec: `Done: merged into main <M> (1 Dec 2026): the Render staging kit, no contract or
  migration; one app/ change (D11). make gate owed; the first deploy is the owner's (BACKLOG §3).`

### The owner's next steps (docs/runbooks/render-staging.md, in its order)
1. Fix render.yaml's OWNER lines: the support numbers are placeholders, and drop-frontend's host is a guess.
2. Push to a private repo.
3. Run `make staging-secrets`.
4. Set up the Render account with 2FA, a card and your SSH key.
5. Create the Blueprint. Enter these on both the API and the worker: `AFROMESSAGE_TOKEN`, the two SMS budgets and
   `OTP_ALLOWED_NUMBERS`.
6. Upload the 5 secret files to `drop-staging-private`.
7. Deploy the worker, then the gateway, then the API.
8. Run the probe check (step 7), then the smoke checklist.

After that: upgrade Postgres before day 30, and move the web services and Key Value to paid before a demo. The
cost is $7/month until then.

**Next (the lead's pick):** B25a part 1: the engine's T−30 gate and its refunds go, and POSTPONED is no longer
produced (M, about 2 h + gates, perf). It is the owner's order, and it is ready.
