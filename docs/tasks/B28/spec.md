# B28 — The Render deploy kit (staging for team testing and the demo)

**Status:** proposed 1 Dec 2026 by /pm from the owner's choice: "lets use render and we will add later a payment"
(after /pm compared Oracle Always Free, AWS credits, a Mac with Cloudflare Tunnel, and Render). The owner said
"Start B28". Approved at its plan gate (the owner's standing approval, 27 Nov 2026).
Done: merged into main `40fe5cd` (1 Dec 2026): the Render staging kit, no contract or migration; one app/ change (D11). make gate owed; the first deploy is the owner's (BACKLOG §3).
**Depends on:** none. B25 may merge before or after; this task touches no `app/` module B25 touches (assumed).
**Blocks:** the first hosted deployment (BACKLOG §3's staging rows: deploys, 0017, 0020–0022, `MEDIA_HOST`, the
break count); the hosted phone demo (B16b's real SMS on staging); drop-frontend's hosted smoke.
**Read first:** CLAUDE.md, `Dockerfile`, `docker-compose.yml`, `infra/README.md` (ADR-017's `API_SURFACE`, the
admin ingress, the admin identity proxy), `infra/postgres/init/01-roles.sql`, `app/shared/config.py` (every
`drop_env in ("staging", "production")` guard), `app/entrypoints/engine.py` (the `pg_try_advisory_lock(42)` leader
on its own connection), `.env.example`, `docs/runbooks/README.md`, BACKLOG §3's staging rows (each migration's
deploy order), `docs/tasks/B16b/report.md` §5 (SMS on a hosted stack), `docs/tasks/B23c/report.md` (`MEDIA_HOST`),
the memory of the owner's decision (`render-deploy-decision`), and Render's own docs (Blueprints `render.yaml`,
web services, background workers, Postgres, Key Value, secret files, environment groups, pre-deploy commands,
WebSockets, regions, the free plan's limits).

## Goal
One `render.yaml` Blueprint and a short runbook take DROP's backend from this repo to a working Render staging
(`DROP_ENV=staging`): drops start and close on time, the live room works over wss, phone login sends real codes
through AfroMessage, and the admin API answers to a staging admin key. It starts mostly on Render's free plan and
moves to paid plans by changing `plan:` lines, with no code change.

## What the owner chose and what Render's free plan allows (research of 1 Dec 2026; verify on render.com)
- Free web services sleep after 15 min without traffic (about a minute to wake); free Postgres is 1 GB, has no
  backups and expires 30 days after creation; background workers have no free plan.
- So the minimum that runs a drop: one paid background worker (Starter, about $7/mo) running the engine and the
  arq worker; the API and the gateway on the free plan; free Postgres and Key Value. Then upgrade Postgres before
  day 30 (Basic, about $6/mo) and the web services and Key Value before a demo (about $24/mo more).
- Region: Frankfurt (assumed nearest to Addis Ababa among Render's regions).
- Data law: Render is outside Ethiopia (Proc. 1321/2024). This staging is for team testing and the demo, with team
  phone numbers and demo money only; production moves to an in-country host (TDD §1.4). Say so in the runbook.

## Scope
1. **`render.yaml` (Blueprint)**, Docker runtime from this repo's `Dockerfile`:
   - `drop-api` (web, public surface), `drop-gateway` (web, WebSockets), `drop-engine-worker` (background worker:
     the engine and arq together under one small supervisor or a shell `wait` script, so one paid worker covers
     both; the engine's leader lock needs its own direct connection), `drop-postgres` (Postgres 16), `drop-kv`
     (Key Value);
   - the admin surface (ADR-017: `API_SURFACE=admin` in staging): a separate small web service, or the plan says
     why and how it stays safe otherwise;
   - each service's `plan:` set to the cheapest that works today, with the paid plan named beside it;
   - an environment group for the shared settings and Render secret files for keys.
2. **Staging settings:** every value staging refuses to start without, with how to get it:
   - `DROP_ENV=staging`; `LIVE_WS_URL=wss://<gateway host>/v1/live`; `WEB_HOST`, `SHARE_HOST`, `MEDIA_HOST`,
     `SHARE_URL_TEMPLATE` (https); `CORS_ORIGINS` (drop-frontend's hosted https origin);
   - `TRUSTED_PROXY_IPS`: what Render's proxy looks like to the app, and the safe value (not `*`; staging refuses
     it). Find out; if Render's proxy addresses can't be pinned, say what the app should do and ask the owner only
     if it weakens a protection;
   - `ADMIN_JWT_PUBLIC_KEY_PATH` (a staging admin key, never `tools/keys/`), `ADMIN_TOKEN_MAX_TTL_S` ≤ 3600,
     `RATE_LIMIT_KEY_SECRET`, `AUTH_HASH_SECRET` (32+ chars), the user-token keys, the telebirr keys;
   - `TELEBIRR_MODE` explicit (telebirr is phase 2: the mock's sign-in must not be served on a public staging);
   - `SMS_MODE=afromessage`, `AFROMESSAGE_TOKEN` (the owner's, set by the owner in Render's dashboard),
     `AFROMESSAGE_SENDER` (`AfroMessage` is allowed in staging), the two hourly budgets (the owner's numbers);
   - `PUSH_MODE`, Sentry (optional), the flags (paid flags OFF except what the demo needs: `make flags-on` is
     dev-only; how staging switches `PAID_BIDDING_ENABLED` for demo money, through the admin flow or a one-off).
3. **A key and secret generator:** a `tools/` command that writes a fresh staging key set and secrets to a local,
   gitignored folder for the owner to paste or upload into Render. It never prints a private key, never reuses
   the dev keys, and never writes into the repo.
4. **The database on Render's managed Postgres** (no superuser): create `drop_migrator`, `drop_app` and
   `drop_readonly`, the ownership and grants `01-roles.sql` and the migrations expect, adapted to what Render
   allows (say what differs and why). Migrations run as `drop_migrator` on each deploy: a pre-deploy command if
   the plan allows it, else the worker's start script, before the processes start. Note the between-drops rule
   for 0016, 0020, 0021 and 0022 (a fresh database has no drops).
5. **Admin tokens on staging:** there's no admin identity proxy yet (ADR-010). A dev-free way for the owner to sign
   a short staging admin token from the laptop with the staging admin private key (like `make admin-token`, but
   never the dev key), and the rule that the private half never goes to Render.
6. **The runbook** (`docs/runbooks/render-staging.md`): first deploy step by step (Render account, the private Git
   repo or registry, the Blueprint, the owner's secrets, the first migration, the smoke checklist: `/healthz`,
   `/v1/config`, a wss ticket, a real code SMS, a demo drop from start to close, the admin API); every later
   deploy (between drops, back up first, roll back to the previous deploy); the upgrade path from free to paid,
   service by service, with the day-30 Postgres deadline; and what changes for an in-country production.

## Not in scope
- Pushing the code anywhere, creating the Render account, or entering the owner's secrets: the owner's actions.
  The task prepares them and says exactly what to do.
- Any change to the API contract, the migrations already on main, or money paths. If `app/` must change (for
  example to read Render's `PORT` or its proxy headers), keep it minimal, say why, and get it reviewed.
- Production hosting.

## Decisions for the plan (recommendations taken under the standing approval unless they weaken a protection)
- D1: one worker service running the engine and arq, or two (cost vs isolation).
- D2: the admin surface: its own free web service, or not deployed until V14.
- D3: migrations: pre-deploy command, or the worker's start script.
- D4: `TRUSTED_PROXY_IPS` on Render.
- D5: telebirr on staging: `TELEBIRR_MODE` value and the mock's sign-in off.

## Gates
`make check` and the task's own tests (the generator, a `render.yaml` schema or lint check if one exists, a
settings test that the staging template satisfies `Settings` with `DROP_ENV=staging`). `make gate` owed at the
owner's word. Reviewers: security-privacy (secrets, keys, the public surface, admin tokens), concurrency-clock if
the engine's start-up or lock handling changes.
