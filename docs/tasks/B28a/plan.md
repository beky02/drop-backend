# B28a plan — the admin API on a public staging URL

**auto-approved** (chain mode, `/task B28a auto`; the recommended answers under the standing approval of 27 Nov
2026, as /pm's notes say). The protection removed (B28 plan D2, `test_no_public_admin_surface`) is the owner's
direct decision of 4 Dec 2026, for **staging only**: production keeps the admin ingress and the TOTP proxy.

Branch `task/B28a` from main `d745542` (contract 0.13.38, migration head 0024). No migration, no golden change,
no money path.

## Decisions (recommended, taken)

- **D1 = a web service of its own, `drop-staging-admin`.** Web, Docker, Frankfurt, `autoDeployTrigger: off`,
  `healthCheckPath: /healthz`, `dockerCommand: python -m tools.render_launch admin`, `API_SURFACE=admin` set on the
  service (over the group's `public`). **Plan: free** (sleeps after 15 min idle, about a minute to wake), with
  `0.5c-512mb` ($7/month) named beside it. Only the owner calls it, so it can stay free for a demo too.
- **D2 = the worker drops its loopback admin child.** One admin path; the 512 MB worker sheds a uvicorn process.
  The one reason found to keep it, `tools/staging_drops.py drop|list` (they call `http://127.0.0.1:8002`), is
  fixed instead: they take the admin service's URL from `ADMIN_API_URL` (required for those two commands, `https://`
  only, an origin with no path, user or query; `http://` to loopback only, for tests and dev). The tool still runs
  from the worker's Shell (`product` needs the migrator there); Postman is the main path.
- **D3 = the launcher pins each web command's surface.** `api` serves `public`, `admin` serves `admin` with
  `CORS_ORIGINS=""`, whatever Render's environment says (`surface_env`); a Render value that differs is named in
  the log. So no Blueprint mistake, and no surprise in Render's group-vs-service precedence, can move a surface;
  `all` can't be reached from either command (and `create_app` refuses it in staging anyway). The Blueprint's
  `API_SURFACE=admin` on the service is for the dashboard and criterion 1; a test holds the two equal.
- **D4 = what the admin service holds.** Both groups (`drop-staging`, `drop-staging-private`): the database as
  `drop_app`, the five secret files (`check_key_files` needs them; secret files belong to the group, so the new
  service gets them at the Blueprint sync), and the same `AUTH_HASH_SECRET` / `RATE_LIMIT_KEY_SECRET` as the API
  (admin user search hashes as the API does). Plus the database's address parts and `REDIS_URL`. **`SMS_MODE: sink`,
  set explicitly, as the gateway's:** no AfroMessage token, no SMS budgets, no `OTP_ALLOWED_NUMBERS`. Checked: no
  admin route sends an SMS (`app/modules/admin/*` has no SMS call; notices go through the outbox to the worker's arq;
  the login, the only API sender, is 404 on the admin surface). No migrator credentials, no pre-deploy. Exactly what
  the worker's admin child had today, minus the SMS secrets.
- **D5 = no IP allowlist in this task** (a §4 row at close). Why: on Render the app reads the caller's address from
  `X-Forwarded-For` through Cloudflare, and a caller through a Cloudflare Worker can choose it (B28 plan D4), so an
  app-level allowlist is forgeable until the `CF-Connecting-IP` row lands; the owner's address changes on mobile
  networks; Render's Blueprint has no inbound allowlist for web services (only for Postgres and Key Value); and a
  middleware in `app/entrypoints/api.py` would make `make perf AB=main` owed. The row says: a setting, off by
  default, checked in the admin token dependency (not the HTTP stack), answering the contract's 403 `FORBIDDEN`,
  after `CF-Connecting-IP`; take it if the admin URL is ever misused or before anyone outside the team holds a token.
  *(Corrected after the review, 4 Dec 2026: Render does offer inbound IP rules for web services, at its edge, before
  the request reaches the app and so not forgeable through `X-Forwarded-For`, but only on Scale or Enterprise
  workspaces, IPv4 only (render.com/docs/inbound-ip-rules, the Blueprint's `ipAllowList` on a web service). Not
  this workspace's plan: the §4 row names it as the unforgeable option if the plan ever changes.)*
- **D6 = CORS: none on the admin service now.** The launcher sets `CORS_ORIGINS=""` for `admin` (the group's value is
  the mini-app's origin, which must not reach admin routes). When the admin UI has a host (V14): an
  `ADMIN_CORS_ORIGINS` value on the admin service, which the launcher's `admin` command passes as `CORS_ORIGINS`
  (Settings' staging guards then check it: https, no wildcard). A few lines and a test in V14's task; not built now.
- **D7 = what still guards the admin routes** (spec item 3; listed, unchanged):
  - the admin token: ES256 only, `typ: at+jwt`, issuer `drop-staging-admin`, audience `drop-admin`, at most 1 h
    (`ADMIN_TOKEN_MAX_TTL_S=3600`; the runbook says 15 min), `sub` a UUID, signed on the laptop with a staging-only
    key whose public half is the only part on Render (B28 criterion 5); every role check as before;
  - `RawPathGuard` (the plain spelling only) and `SurfaceGuard` (`/docs`, `/openapi.json` and every public path
    404 on the admin surface);
  - the idempotency keys, the two-admin approvals (a rehearsal on staging: one laptop key signs any `sub`);
    *(corrected after the contract-keeper's MINOR 3: `JsonRoute` has no size cap. Nothing in the app limits a
    request body but the webhook's 8 KiB (only what Render and Cloudflare pass); the body is read before the token check. A §4 row; not built here: a
    limit in the HTTP stack is a perf path)*
  - rate limits: the admin user search's (30 per 10 min per admin). No per-address limit on 401s: a token can't be
    guessed (ES256), and a flood costs the free instance's CPU only. Listed in the report's risks.
- **D8 = contract: a description-only patch, 0.13.39.** The admin endpoints rule says "In staging and production the
  admin endpoints are served only by the admin ingress … reached through the VPN or an IP allowlist … 403". Reworded
  so production keeps it and staging says: an address of its own (no host named: deployment facts stay out of the
  contract, B31a's contract-keeper, `fe35ab6`), no VPN or allowlist, no ingress 403, the admin token is the check.
  CHANGELOG entry; frontend: nothing to build. B21j's planned 0.13.39 moves to 0.13.40 (§7 board change).
- **D9 = ADR-017 gets a dated amendment** (staging only, the owner's decision, production unchanged), and B28 plan
  D2 / doc conflict 1 a dated note (spec item 5). ADR-010 and TDD §8.2 are about production: unchanged.

## Acceptance criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| 1 | The Blueprint describes the admin service with `API_SURFACE=admin` on a public URL; the API is still `public`; no service is `all` | `test_render_blueprint.py`: `test_services_and_plans` (5 services: admin web free), `test_every_plan_line_names_its_paid_plan` (6 lines), `test_every_service_runs_the_launcher` (admin runs `render_launch admin`, `/healthz`), `test_the_admin_surface_is_its_own_web_service` (replaces `test_no_public_admin_surface`: api `public`, admin `admin`, gateway/engine/arq `public`, none `all`; the only service-level `API_SURFACE` is the admin service's and equals `SURFACES["admin"]`; the worker has no admin child) |
| 2 | The launcher's `admin` command serves on `PORT` with the API's flags; the worker's children match D2 | `test_render_launch.py`: `test_web_commands_bind_render_port` (admin = api's argv on `PORT`), `test_the_worker_runs_engine_and_arq` (renamed: two children), `test_each_web_command_pins_its_surface` (`surface_env`: api → public, admin → admin + no CORS, a differing value logged), `test_the_admin_command_execs_uvicorn_on_port` (`main(["admin"])` with `_exec` and `wait_for_schema` stubbed: argv on `PORT`, env `API_SURFACE=admin`, `CORS_ORIGINS=""`, no migrator) |
| 3 | The admin service starts with staging settings; no token → 401; a non-admin path → 404; through `create_app` with `API_SURFACE=admin` | `test_render_blueprint.py`: `test_each_process_starts_with_staging_settings[admin]` (now the admin web service's env), `test_the_admin_service_answers_as_the_admin_surface` (new: the Blueprint's admin env → staging `Settings` → `create_app` with test resources: `/v1/admin/drops` and `/v1/admin/products` 401, `/v1/drops`, `/docs`, `/openapi.json` 404, `/healthz` 200, a preflight from the mini-app's origin gets no `Access-Control-Allow-Origin`); `test_the_admin_service_holds_no_sms_or_migrator_secret` (new); `tests/unit/test_api_surface.py` (unchanged: the admin surface's 401/404 in test settings) |
| 4 | The runbook and the Postman collection let the owner create a product and a drop at the admin URL with a token, no tunnel | Read; `test_admin_product_schema.py::test_the_postman_collection_matches_the_contract_and_holds_no_secret` (+ `baseUrl` is an https placeholder, not localhost); the owner's first call after the deploy closes it (BACKLOG §3 row) |
| — | `staging_drops` reaches the admin service (D2) | `test_staging_drops.py`: `test_the_admin_url_is_required_and_checked` (missing, `http://` off loopback, a path, a user part, a query → refused without echoing a token; https origin and loopback http accepted) |
| — | The secrets test still holds | `test_no_secret_is_written_in_the_blueprint`, `test_the_gateway_gets_no_keys_or_sms_token` (unchanged), `test_key_paths_name_the_generated_files` |
| — | The contract patch | `tests/contract/test_contract_valid.py`, `make openapi` (descriptions only; version 0.13.39 = the app's) |

## Files

- `render.yaml`: the `drop-staging-admin` service (D1, D4); comments (header, the worker's, the private group's).
- `tools/render_launch.py`: `SURFACES`, `surface_env`, `admin_command`, the `admin` subcommand; `worker_children`
  without the admin child; `ADMIN_HOST`/`ADMIN_PORT` removed; docstring.
- `tools/staging_drops.py`: `ADMIN_API_URL` (D2).
- Tests: `tests/unit/test_render_blueprint.py`, `tests/unit/test_render_launch.py`, `tests/unit/test_staging_drops.py`,
  `tests/unit/test_admin_product_schema.py` (the collection's `baseUrl`).
- `docs/runbooks/render-staging.md`: What runs where, How the pieces fit, Before you start, first deploy steps 4–6,
  the smoke checklist, the demo drop (`ADMIN_API_URL`), From Postman, Every later deploy (B28a's one-time note),
  From free to paid, Rotating secrets (redeploy the admin service), Troubleshooting, What is different from
  production, For an in-country production.
- `docs/postman/drop-staging-admin.postman_collection.json`: `baseUrl` = `https://drop-staging-admin.onrender.com`
  (a placeholder: the service's page has the real one), the description.
- `contracts/openapi.yaml` (0.13.39, the admin rule), `contracts/CHANGELOG.md`.
- `docs/decisions/ADR-017-ingress-and-surfaces.md` (amendment), `docs/tasks/B28/plan.md` (D2 and doc conflict 1:
  dated notes).

No new dependency. Not touched: `app/` (so no perf path: `make perf AB=main` not owed), migrations, golden files.

## Backlog rows taken (from the lead's scope)

- §2 V14 row: "a reachable admin address (on Render the admin surface is the worker's loopback)": answered for
  staging; the console's CORS origin (D6) and an admin sign-in stay open. Amended at close.
- §3 "B28, free → paid": the admin service's paid plan named. §3 "B28, the owner's first staging deploy" (`ssh -L`),
  "B31a, at its staging deploy" (the worker's admin surface), "B26c, at its staging deploy" (`staging_drops`): amended
  at close to the admin service.
- Left: `/docs` off outside dev (the admin service already 404s them), `CF-Connecting-IP`, Redis ACLs (B12b),
  V14's `/config` on admin.

## Gates and review

`make check`; the task's tests (`test_render_blueprint.py`, `test_render_launch.py`, `test_staging_drops.py`,
`test_admin_product_schema.py`, `test_api_surface.py`, `tests/contract/`); `make openapi`. `make gate` owed (BACKLOG
§3, the owner's standing word, 27 Nov 2026). `make perf AB=main`: not owed (no perf path). No new clock read (B13a).
Review: **security-privacy** (required: a protection removed) and **contract-keeper** (the description patch).
concurrency-clock not needed: `supervise()` is unchanged, only its child list.

## Doc conflicts (listed; none resolved silently)

1. The contract's admin rule (staging and production behind an admin ingress with an allowlist, its 403) vs B28a:
   patched for staging (D8), production unchanged.
2. ADR-017 decision 1 ("Admin: … from allowlisted networks only"), ADR-010, TDD §8.2 and `infra/README.md` (admin
   ingress + TOTP proxy) vs staging: the owner decided for staging only (4 Dec 2026); ADR-017 gets a dated amendment
   (D9); the others describe production and stay.
3. B28 plan D2 and its doc conflict 1 ("no public URL serves `/v1/admin/*`"): dated notes (spec item 5).
4. `render-staging.md`: "the admin API is reached through this account, so its 2FA protects it" and the production
   table's reason: rewritten (the account's 2FA still guards the database, the secrets and the Shell).

## Risks

- **Security:** the laptop's staging admin key is now the only factor (before: the Render account's 2FA and SSH key
  stood in front). A leaked token works from anywhere for up to an hour (no revocation); a leaked key until
  `admin_es256.pub` is replaced and the admin service redeployed (the rotation section names it). Only the admin
  search is rate-limited. **Privacy:** admin routes return team members' personal data (claims, user search) to a
  token holder over a public URL; staging holds team numbers only (Frankfurt, the data-law note).
- **Cost:** a third free web service in the workspace's 750 free instance hours a month (Render suspends free
  services for the rest of the month when they run out). Idle, it sleeps; scanners hitting a public URL can keep it
  awake. The runbook says so and names the paid plan.
- **Deploy:** the service comes from a Blueprint sync inside the pending redeploy (B25a … B31a, 0024): the worker
  first (its pre-deploy migrates), and the admin service waits for the schema mark as the API does. Render may add a
  suffix to the name (it did for the API, `-n5km`): the runbook and Postman read the URL from the service's page.
  Assumed: the private group's secret files reach the new service at the sync (they belong to the group); if not,
  the launcher's "secret files missing" message says what to do.
- **Breakage:** an old worker still runs its loopback child until it is redeployed; harmless (loopback only), and
  the runbook's B28a note deploys the worker.

## Owner decisions

None open. Made: the admin API is public on staging only (4 Dec 2026). The rest takes the recommended answers.
