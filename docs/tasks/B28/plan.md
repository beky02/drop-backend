# B28 plan — the Render deploy kit (staging for team testing and the demo)

**auto-approved** (chain mode: `/task B28 auto` from /pm). The D-decisions below are the recommended answers, taken
under **the owner's standing approval (27 Nov 2026, "Yeah lets accept there recommendations")**. None of them
costs money beyond the spec's minimum (one paid worker) or weakens a protection; where a choice would, it is
named and not taken.

Branch `task/B28` from main `f460fdc` (contract 0.13.31, migration head 0022). B25 runs alongside (admin
postpone, 0023, 0.13.32): no file of B25's is touched here.

## What Render's docs say (read 1 Dec 2026), and what this plan relies on

| Fact | Source |
|---|---|
| Free web services spin down "15 minutes without receiving any inbound traffic"; spin-up "about one minute"; 750 free hours a month per workspace | render.com/docs/free |
| Free Postgres: 1 GB, "expire 30 days after creation", then "a grace period of 14 days to upgrade it to a paid compute plan", then Render "deletes the database"; no backups; one free database per workspace; max 100 connections | render.com/docs/free, /docs/compute-plans |
| Free Key Value: 25 MB, 50 connections, "do not continually persist their state to disk"; upgrading a free Key Value to paid loses its data | render.com/docs/free |
| Background workers have no free plan (smallest `0.5c-512mb`, $7/month); "they don't receive any incoming network traffic" | /docs/blueprint-spec, /docs/background-workers, /pricing |
| `preDeployCommand` is "available for paid web services, private services, and background workers"; it "executes on a separate instance"; "If any command fails or times out, the entire deploy fails" and the service keeps its last good deploy | /docs/deploys |
| Blueprint: `runtime: docker`, `dockerCommand` ("If omitted, Render uses the CMD"), `healthCheckPath` (web only), `region: frankfurt`, `autoDeployTrigger: off`, `envVars` with `sync: false` / `generateValue: true` / `fromDatabase` / `fromService` / `fromGroup`, `envVarGroups` (no `sync: false` and no service references in a group), `databases` with `databaseName`, `user`, `postgresMajorVersion`, `ipAllowList: []` ("private connections only"), Key Value `type: keyvalue` with a required `ipAllowList` and `maxmemoryPolicy` | /docs/blueprint-spec |
| Plans: web `free` / `0.5c-512mb` ($7); worker `0.5c-512mb` ($7); Postgres `free` / `0.1c-256mb` ($6, + $0.30/GB); Key Value `free` / `256mb` ($10) | /docs/blueprint-spec, /pricing |
| "The default value of `PORT` is `10000`"; bind `0.0.0.0`; a different port is "usually" detected | /docs/web-services |
| WebSockets: "Render does not enforce a maximum duration"; use `wss`; SIGTERM then 30 s (up to 300 s with `maxShutdownDelaySeconds`) | /docs/websocket |
| Private network: workers "can send private network requests, but they can't receive them"; free web services can't receive either; same region and workspace only | /docs/private-network |
| SSH and the dashboard Shell: background workers yes (paid), free web services no; `ssh <service>@ssh.<region>.render.com`; Render's own blog tunnels a port with `ssh -L` | /docs/ssh, render.com/blog/ssh-vscode-remote-debugging |
| Secret files: "available at `/etc/secrets/<filename>`", can live in an environment group, 1 MB total; Docker images: "make sure your application user is in group `1000`" | /docs/configure-environment-variables, /docs/docker-secrets |
| Postgres: versions 13–18 (16 available); internal URL `postgresql://USER:PASSWORD@INTERNAL_HOST:5432/DATABASE`; no superuser (community); extra users can be added in the dashboard ("Credential Rotation"), and "Users created directly with the CREATE USER command are not managed by Render" | /docs/postgresql-creating-connecting, /docs/postgresql-credentials |
| Proxy headers: not in Render's docs. Community sources (a Render staff reply, 2021; a 2024 write-up with a header dump): the peer is a `10.x` address, `X-Forwarded-For` is `<client>, <Cloudflare edge>`, Render appends and never strips a client's own `X-Forwarded-For`, Cloudflare sits in front and sets `True-Client-IP` / `CF-Connecting-IP` | feedback.render.com/features/p/send-the-correct-xforwardedfor, rohitpaulk.com/articles/render-rails-remote-ip |
| Cloudflare's published ranges (fetched 1 Dec 2026): 15 IPv4 networks, 7 IPv6 (one is `/29`) | cloudflare.com/ips-v4, /ips-v6 |

Unverified until the owner's first deploy, each with a check in the runbook: the proxy chain (D4, the probe), the
database user's `CREATEROLE` (the pre-deploy stops with a clear message if it lacks it), `ssh -L` on a worker
(the dashboard Shell is the fallback), the plan names (the dashboard offers the same sizes if the Blueprint
check rejects one).

## Decisions (recommended, taken under the standing approval)

- **D1 = one worker.** `drop-staging-worker` (`0.5c-512mb`, $7/month) runs the engine and the arq worker under one
  small supervisor (`tools/render_launch.py worker`): SIGTERM and SIGINT go to every child, and when any child
  exits the supervisor stops the rest and exits non-zero, so Render restarts the instance (an engine that died
  while arq lives would leave drops unclosed). The engine's leader lock keeps two engines safe during a deploy's
  overlap. Two workers would double the cost for isolation staging doesn't need.
- **D2 = the admin surface inside the worker, on loopback.** A third child of the worker's supervisor:
  `uvicorn app.entrypoints.api:app` with `API_SURFACE=admin` on `127.0.0.1:8002`, no CORS origins. No public URL
  serves `/v1/admin/*`: workers receive no network traffic, and loopback isn't the private network either. The
  owner reaches it with `ssh -N -L 8002:127.0.0.1:8002 <worker>@ssh.frankfurt.render.com` (the owner's SSH key in
  the Render account) or from the worker's dashboard Shell. Every call still needs an admin token signed on the
  laptop (D-criterion 5). Free. The alternative the spec names, its own free web service, would put the admin
  surface on a public `onrender.com` URL with no VPN, no IP allowlist and no TOTP proxy: a protection removed,
  so not taken. "Not deployed until V14" would leave staging without drops.
  *(B28a, 4 Dec 2026: replaced by the owner's decision, staging only. The admin surface is now its own free web
  service, `drop-staging-admin`, on a public URL, the token its only guard; the worker runs the engine and arq
  only. See `docs/tasks/B28a/plan.md` and ADR-017's amendment.)*
- **D3 = migrations in the worker's pre-deploy.** `preDeployCommand: python -m tools.render_launch predeploy` (the
  worker is paid): it creates or updates `drop_app` and `drop_readonly` (criterion 4), then runs
  `alembic upgrade head` as the database's own user (`drop_migrator`). The migrator's credentials reach the
  worker's environment only, and the supervisor removes them from its children's. `autoDeployTrigger: off` on
  all three services: a deploy is the owner's act, between drops, worker first (it migrates), then the API, then
  the gateway (B21a). *(After B25 merged: the gateway, then the API, 0023's order; a release's own note wins.)* For the first deploy (Render deploys a new Blueprint's services in parallel), the API's and
  the gateway's launchers wait up to 5 minutes until they can sign in as their role and the `deployment` table
  exists, so they never start on an empty database. A pending migration while a drop is LIVE or PAUSED, or
  SCHEDULED to start within 5 minutes (*20 after B25's 0023*), stops the pre-deploy with a "deploy between drops" message (0016, 0020,
  0021 refuse then anyway; this says why before they do).
- **D4 = `TRUSTED_PROXY_IPS` = Render's private network `10.0.0.0/8` + Cloudflare's published ranges** (the IPv6
  `/29` split into eight `/32`s: the guard refuses IPv6 networks wider than `/32`). With the community-reported
  chain (peer `10.x`, `X-Forwarded-For: <client>, <Cloudflare edge>`), uvicorn's middleware then takes the
  address Cloudflare saw: each phone's own IP, so the per-IP and per-network limits (B06, B16) work as designed.
  `10.0.0.0/8` alone would key everyone on a Cloudflare edge address: shared buckets, and B16's per-network code
  caps keyed on whichever edge served the request. The residual risk is named in the runbook: a request sent
  through a Cloudflare Worker reaches Render from a Cloudflare address with a client-chosen `X-Forwarded-For`,
  so a determined caller can pick their own per-IP key; the per-number caps and the global SMS budget still hold.
  Not `*`, nothing wider than the guard allows. **Checked at the first deploy** with `tools/render_probe.py`, a
  one-off free web service that answers each caller with what the app would take as its address (its own
  addresses only, never logged). If the chain differs, the runbook says what to set; every failure mode of this
  list is "too coarse", none is "forgeable without Cloudflare".
- **D5 = `TELEBIRR_MODE=mock`, set explicitly; the mock's sign-in is off.** `Settings.mock_login_served` is False
  outside dev and test unless the mode is `real`, so no `test-<msisdn>` login is served. `TOPUP_ENABLED` stays OFF
  in the database. The processes that build the telebirr adapter (API, worker) get a stand-in key pair from the
  generator: our merchant key, and a "telebirr public key" whose private half is never written, so no notify can
  ever verify. Unverified notify bodies are the only thing the public webhook can store, and staging clamps their
  budgets to one per address, network and all together per hour (`RATE_LIMIT_WEBHOOK_INVALID_*`), about 200 KB a
  day at most instead of infra/README's 213 MB: the free database has 1 GB.

Further choices of the plan (not in the spec's list):
- **D6: the database URLs are built by the launcher**, not typed: each service gets the database's `host`, `port`
  and `database` from `fromDatabase`, and the two app-role passwords are `generateValue` secrets in the shared
  group. The launcher URL-encodes them into `postgresql+asyncpg://` URLs. No `app/` change, no password ever
  handled by the owner, and the API never sees the migrator's credentials.
- **D7: the Dockerfile adds the app user to group 1000** (`groupadd --system --gid 1000 secrets`), as Render's
  Docker secret-file docs require ("make sure your application user is in group `1000`"). Nothing else in the
  image changes; the dev compose services are unaffected.
- **D8: the paid flag on staging** goes through `python -m tools.render_launch flag on PAID_BIDDING_ENABLED
  --note <why>` in the worker's Shell, as the migrator, with the same SQL as `make flags-on`. It refuses unless
  `DROP_ENV` and the database's `deployment.env` are both `staging`, and refuses `TOPUP_ENABLED` (telebirr is a
  later phase) and `FREE_TOKENS_ENABLED` (locked OFF). Demo money comes from sign-up
  (`SIGNUP_TEST_CREDIT_SANTIM`, its default; ADR-018 D7 allows it in staging). Whether and when the paid flag goes
  on is the owner's call, in the runbook.
- **D9: secret files in a separate group.** `drop-staging-private` holds the key paths and the five secret files the
  owner uploads; it is linked to the API and the worker only. The gateway reads no key and links only the shared
  group (it still gets `ADMIN_JWT_PUBLIC_KEY_PATH`, which every staging process must have set, without the file).
- **D10: the AfroMessage token goes to the two processes that send SMS** (API: codes; worker: notices), as
  `sync: false` (entered by the owner in the dashboard). The gateway runs `SMS_MODE=sink`, set explicitly, with no
  token: it sends nothing.

## Criteria (the spec has none numbered; these are its Scope 1–6) → proof

| # | Criterion | Test(s) / proof |
|---|---|---|
| 1 | `render.yaml` describes `drop-staging-api` (web, free, public surface), `drop-staging-gateway` (web, free), `drop-staging-worker` (worker, `0.5c-512mb`: engine + arq + the loopback admin surface), `drop-staging-db` (Postgres 16, free) and `drop-staging-kv` (Key Value, free); Frankfurt; each `plan:` with its paid plan named beside it; Docker runtime from this `Dockerfile`; `autoDeployTrigger: off`; health checks; no secret value inline | `tests/unit/test_render_blueprint.py`: `test_services_and_plans`, `test_every_service_runs_the_launcher`, `test_pre_deploy_only_on_the_paid_worker`, `test_no_public_admin_surface`, `test_datastores_are_private`, `test_no_secret_is_written_in_the_blueprint`, `test_the_gateway_gets_no_keys_or_sms_token`, `test_trusted_proxies_are_render_and_cloudflare` |
| 2 | Every setting staging refuses to start without is in the Blueprint or entered by the owner, and each process's environment satisfies `Settings` with `DROP_ENV=staging` | `test_render_blueprint.py`: `test_each_process_starts_with_staging_settings[api,gateway,engine,arq,admin]` (the Blueprint's values, `sync: false` / `generateValue` / `fromDatabase` / `fromService` stand-ins, through the launcher's own composition), `test_staging_serves_no_mock_login_and_real_sms`, `test_webhook_budgets_are_clamped`; the runbook's settings table |
| 3 | A generator writes a fresh staging key set outside the repo, never prints a private key, never reuses the dev keys | `tests/unit/test_staging_secrets.py`: `test_writes_the_key_set_with_private_modes`, `test_refuses_a_folder_inside_the_repo`, `test_refuses_a_folder_that_is_not_empty`, `test_never_prints_a_private_key`, `test_keys_are_fresh_and_not_the_dev_keys`, `test_the_telebirr_stand_in_has_no_private_half`, `test_the_keys_load_as_the_app_loads_them` |
| 4 | The database users and grants on Render's Postgres (no superuser): `drop_app`, `drop_readonly` with the grants 01-roles.sql gives; migrations to head as the database's owner; the between-drops stop | `tests/integration/test_render_predeploy.py` (slow, its own Postgres 16 container, the owner a non-superuser with `CREATEROLE` as on Render): `test_predeploy_creates_the_roles_and_migrates`, `test_predeploy_twice_is_a_no_op_but_syncs_passwords`, `test_the_roles_have_no_extra_powers`, `test_predeploy_refuses_without_createrole`, `test_predeploy_stops_while_a_drop_is_live`, `test_the_wait_returns_once_the_schema_is_there`; `tests/unit/test_render_launch.py`: `test_scram_verifier_matches_rfc7677` |
| 5 | The owner signs short staging admin tokens on the laptop with the staging admin key; the private half never goes to Render | `tests/unit/test_staging_admin_token.py`: `test_mints_a_token_the_api_accepts`, `test_refuses_a_dev_key`, `test_refuses_a_ttl_over_an_hour`, `test_never_reads_dotenv`; the generator keeps `admin_es256.pem` out of the upload folder (`test_writes_the_key_set_with_private_modes`) |
| 6 | The worker's supervisor: SIGTERM reaches every child; a child's exit stops the others and exits non-zero; the migrator's credentials never reach a child | `tests/unit/test_render_launch.py`: `test_sigterm_reaches_every_child`, `test_a_dead_child_stops_the_rest`, `test_children_never_get_the_migrator`, `test_database_urls_are_encoded`, `test_web_commands_bind_render_port` |
| 7 | D4 is checkable at the first deploy | `tests/unit/test_render_probe.py`: `test_probe_reports_what_the_app_would_take`, `test_probe_logs_nothing` |
| 8 | `docs/runbooks/render-staging.md`: first deploy step by step (the owner's actions), the smoke checklist, later deploys (between drops, back up, roll back), free → paid with the day-30 Postgres deadline, the data-law note, what changes for an in-country production | the runbook; `docs/runbooks/README.md` row; `infra/README.md` pointer |

## Files

New: `render.yaml`; `tools/render_launch.py` (env composition, `api` / `gateway` / `worker` / `predeploy` /
`flag`); `tools/render_db.py` (roles, SCRAM verifiers, the between-drops check, the schema wait, the staging
flag); `tools/staging_secrets.py`; `tools/staging_admin_token.py`; `tools/render_probe.py`;
`docs/runbooks/render-staging.md`; the five test files above.
Changed: `Dockerfile` (group 1000, D7); `Makefile` (`staging-secrets`, `staging-admin-token`);
`docs/runbooks/README.md` (one row: shared with B25 only if B25 adds one); `infra/README.md` (a pointer).
Not changed: `app/` (no line), `contracts/`, `migrations/`, golden files, `app/shared/config.py`, `.env.example`.

No new dependency (PyYAML is already a dev dependency, for the Blueprint test only; the launcher runs in the image
without it).

## Backlog rows taken (from the lead's scope)

Into the runbook's "later deploys" (each stays open on the board until the owner's first staging deploy runs):
§3 B26a 0016, B21f 0020, B22e 0021 (between drops; code rolls back first), B23c 0022 (`MEDIA_HOST` first; retry
on 55P03), B12 criterion 3 / B23d 0017 (migrate, then the server), B20c's break count, B16b's AfroMessage token
and budgets, §2's `MEDIA_HOST` placeholder. Left: B18a's `free_tokens` count (production), B16b's
`make sms-test` (the owner's send), B12's load runs.

## Gates and review panel

`make check` and the new test files (`-o faulthandler_timeout=600`, output to a file). `make gate` and
`make perf AB=main` are not run, at the owner's word (27 Nov 2026): `make gate` is owed, recorded in the report's
board changes. No perf path: `app/` is unchanged; the engine's start-up is unchanged (the supervisor only starts
`python -m app.entrypoints.engine` as `make dev` does).
Reviewers: **security-privacy** (the generator, the keys, the public and admin surfaces, tokens, D4, D5, the data
law) and **concurrency-clock** limited to the supervisor (SIGTERM, a deploy's overlap, the leader handover).

## Doc conflicts (listed, with how this plan treats each; none is resolved silently)

1. `infra/README.md` and TDD §8.2 put the admin surface behind an admin ingress (VPN or IP allowlist) and a TOTP
   identity proxy that issues the tokens. On Render: no ingress and no proxy. This plan keeps the surface off every
   public URL (D2: loopback in the worker, reached through the owner's Render account over SSH) and has the owner
   sign tokens on the laptop with a staging-only key (spec item 5). The TOTP proxy stays a production
   requirement (ADR-010); the runbook says so.
   *(B28a, 4 Dec 2026: by the owner's decision, the admin surface is public on staging, at the
   `drop-staging-admin` web service's URL, with no ingress, allowlist or TOTP proxy in front: the laptop-signed
   token is the only guard. Production keeps the admin ingress and the TOTP proxy.)*
2. `infra/README.md`'s public ingress (nginx: the path allowlist, encoded-path refusal, body limits, the share
   host's server, the read timeout, per-IP socket caps) is absent on Render. What remains: `API_SURFACE=public`
   (404 to every admin path, any spelling), `AdminPathGuard`, the app's body caps and rate limits, Cloudflare in
   front. The share host's `/d/<code>` → `/v1/share/<code>` rewrite has no server here: share links don't open on
   staging until drop-frontend's host serves that path (a follow-up row, not this task).
3. The spec says "a local, gitignored folder" and "never writes into the repo". The generator writes outside the
   repo (default `~/.drop-staging/keys`) and refuses any folder inside it.
4. Proc. 1321/2024 and TDD §1.4 require in-country hosting for production data; Render's Frankfurt is outside
   Ethiopia. The spec limits this staging to team phone numbers and demo money; the runbook says so first.
5. `infra/README.md` asks for the worker's own Redis credentials and `arq:*` denied to other clients; Render's
   Key Value has no per-client ACLs. Staging keeps Key Value private (`ipAllowList: []`, internal network only)
   and accepts the shared credentials; the runbook names it.

## Risks

- The proxy chain may differ from the community reports (D4): the probe settles it at the first deploy.
- Render's database user may lack `CREATEROLE`: the pre-deploy stops and says so; the runbook's fallback is to
  stop and ask (not to run the app as the table owner, which would lose the database-level append-only
  protections).
- Free web services sleep after 15 minutes: the live room drops and the first request waits a minute. Before a
  demo, the API and the gateway go to `0.5c-512mb` (the runbook's upgrade path).
- 512 MB for three Python processes in the worker: about 300 MB expected; Render restarts the instance on OOM,
  and the supervisor's exit makes that visible in the logs.
- Free Postgres allows 100 connections: the Blueprint lowers `ENGINE_MAX_CONCURRENCY`,
  `GATEWAY_READ_CONCURRENCY` and `RECONCILE_CONCURRENCY` to 4 (pools open lazily; staging traffic is small).

## Asks for the owner (at deploy time, in the runbook; none blocks this task)

- The two SMS hourly budgets (entered in the dashboard).
- drop-frontend's hosted origin: the Blueprint predicts `drop-staging-web.onrender.com` for `WEB_HOST`,
  `SHARE_HOST`, `MEDIA_HOST` and `CORS_ORIGINS`; the support numbers; correct them in `render.yaml` before the
  first deploy.
- When to switch `PAID_BIDDING_ENABLED` on for the demo (D8).
- Confirm: team phones and demo money only on Render.

## Addendum after the reviews (1 Dec 2026), under the same standing approval

- **D11 (security-privacy MAJOR 2): `OTP_ALLOWED_NUMBERS`**, the plan's one `app/` change, kept minimal.
  `app/shared/config.py` gets the setting (E.164 after `normalize_msisdn`, at most 200, never in a repr or an
  error). It is required in staging while the phone login is served and refused in production.
  `app/modules/auth/otp.py` `request_code`: a number not on the list gets the contract's same 202 ("a code is on
  its way, or one already is") with nothing sent and nothing stored. So staging, outside Ethiopia, holds team
  numbers only, and spends no SMS on strangers.
  - No contract, migration, money or perf path: `auth/otp.py` and `config.py` aren't perf paths.
  - Existing staging-settings tests take a team number through one helper (`_deploy_as`).
  - Why here and not a follow-up: without it, "team numbers only" was a rule on paper on a public URL.
- **D9 amended (security-privacy MAJOR 1):** `drop-staging-keys` becomes `drop-staging-private`. It also holds
  `DROP_APP_DB_PASSWORD`, `AUTH_HASH_SECRET` and `RATE_LIMIT_KEY_SECRET`, and is linked to the API and the worker
  only. The gateway gets read-only URLs only (`compose_env(app_role=False)`) and its own, unused HMAC secrets.
  It checks that `LIVE_WS_URL` names it (`RENDER_EXTERNAL_URL`), so tickets can't go to a stranger's host.
- **D1 amended (concurrency-clock MAJOR 1):** only the engine is essential. When arq or the admin API exits,
  that child starts again after a 1 → 30 s backoff. A Key Value restart must not stop closes.
- **D3 amended (concurrency-clock MINOR 2–5):**
  - The pre-deploy checks the database's env first, then the 20-minute between-drops stop, and only then the
    roles: a refused deploy changes nothing.
  - A database newer than the code is a code rollback: nothing migrates and the mark stays.
  - A migration's own 55006/55P03 becomes "deploy between drops".
  - The schema wait survives a connection dropped mid-read.
- **Smaller fixes:**
  - the app roles must be members of no role (`pg_auth_members`);
  - the probe sends `nosniff` and stops after an hour;
  - the runbook gains the forge check, the PID 1 environment check, safe backups (`*.dump` in `.gitignore`),
    `read -rs` for tokens, rotation between drops, and the one-person two-admin note.
