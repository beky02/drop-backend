# B28a — The admin API on a public staging URL

**Status:** proposed 4 Dec 2026 by /pm. **The owner's direct decision, in /pm's session (4 Dec 2026):** "no we have
to make the admin apis accessable through urls", answering "Keep admin requests behind the tunnel, or open them on a
public URL?". /pm told them the cost first: with no VPN, IP allowlist or TOTP proxy, the token is the only thing
between the internet and the admin routes. This removes a protection B28 kept on purpose (B28 plan D2,
`test_no_public_admin_surface`). The owner's word covers that removal for **staging only**. Production keeps the
admin ingress and the TOTP identity proxy (ADR-010, ADR-017, TDD §8.2).
Done: merged into main `4817d9b` (4 Dec 2026). Staging serves the admin API at its own public https URL: a fourth
Render web service, `drop-staging-admin` (free; `0.5c-512mb` named beside it), `API_SURFACE=admin`, the admin token
the only check. The launcher's `admin` command serves on `PORT` and pins each web command's surface (`api` →
public, `admin` → admin with no CORS, every spelling); the worker runs the engine and arq only (its loopback admin
child is gone); `tools/staging_drops.py drop|list` take `ADMIN_API_URL`. Postman's `baseUrl` is a `.invalid`
placeholder with a guard until the owner sets the admin URL from Render's page; the runbook drops the tunnel and
gives leak steps. Contract 0.13.39 (patch, descriptions only); ADR-017 amended (staging only); production
unchanged. No migration, golden, `ErrorCode`, flag, WS event, money path or `app/` change. `make gate` owed
(BACKLOG §3); criterion 4 closes at the owner's first admin call after the deploy (§3).
**Depends on:** B28 (merged `40fe5cd`: the Blueprint, the launcher, the staging admin token).
**Read first:** CLAUDE.md, `render.yaml`, `tools/render_launch.py` (`ADMIN_HOST`, the worker's supervisor, the web
commands on `PORT`), `docs/tasks/B28/plan.md` (D2, doc conflict 1), `docs/decisions/ADR-017-ingress-and-surfaces.md`
(two surfaces of one image; `all` refused in staging), ADR-010 (admin tokens), `docs/runbooks/render-staging.md`
("From Postman"), `docs/postman/drop-staging-admin.postman_collection.json`, `tests/unit/test_render_blueprint.py`,
`tests/unit/test_render_launch.py`, `tools/staging_admin_token.py`.

## Why
Today the admin API (products, drops, publish, postpone, cancel, claims, reports) answers only on the staging
worker's loopback, through an SSH tunnel to Render. The owner wants to call it from Postman, and later from the
admin UI, at a normal https URL.

## Scope
1. **A public admin web service** in `render.yaml`. For example `drop-staging-admin`: web, Docker, Frankfurt,
   `API_SURFACE=admin`, so every path but `/v1/admin/*` and `/healthz` is 404 (ADR-017).
   - The mini-app's API stays `public`, with every `/v1/admin/*` path still 404 there.
   - Staging keeps refusing `all`.
   - The plan picks free (sleeps after 15 min idle, about a minute to wake) or `0.5c-512mb` ($7/month). Recommended:
     free first, as the owner chose for Render (1 Dec 2026), with the paid plan named beside it.
   - It gets the same database user and secrets as the admin surface has today (the private group), and nothing
     the gateway doesn't need either.
2. **The launcher:** an `admin` web command on Render's `PORT`, with the same uvicorn flags as `api`, through
   `tools/render_launch.py`.
   - The plan decides whether the worker keeps its loopback admin child. Recommended: drop it, so there is one
     admin path, and the 512 MB worker sheds a process. Keep it only if the plan finds a reason.
3. **What stays:**
   - every admin call needs an admin token signed on the laptop with the staging-only key, at most 1 hour (B28
     criterion 5);
   - `RawPathGuard`; no CORS origins until the admin UI has a host (the plan says how one is added then);
   - the admin surface's rate limits, if any (the plan lists what applies).
   - The plan also weighs an optional IP allowlist for the admin service (a setting, off by default; the owner's
     address may change on mobile networks) and recommends one way.
4. **Tests:**
   - `test_no_public_admin_surface` becomes: the public API is `public`, the admin service is `admin`, and no
     service is `all`;
   - the launcher's `admin` command binds `PORT`;
   - the admin service starts with staging settings (`test_each_process_starts_with_staging_settings`);
   - the secrets test still holds (no secret inline; the gateway gets no keys).
5. **Docs:**
   - `render-staging.md` "From Postman" becomes "the admin URL from the service's page, a token, no tunnel";
     keep the tunnel only as the fallback if the worker keeps its loopback child;
   - the deploy order (the new service gets the private group's secret files at the Blueprint sync);
   - `render.yaml`'s comments; the Postman collection's `baseUrl` (a placeholder for the admin service's URL);
   - B28's doc conflict 1 is updated to say the admin surface is public on staging by the owner's decision of
     4 Dec 2026.
6. **Contract:** none expected. If `contracts/openapi.yaml` names where the admin routes are served, the plan says so
   and takes a patch.

## Not in scope
Production's admin ingress and TOTP proxy (unchanged), the admin UI (V14), new admin routes, the public API's
surface, a custom domain.

## Acceptance criteria
1. The Blueprint describes the admin service with `API_SURFACE=admin` on a public URL. The public API is still
   `public`; no service is `all`. Unit tests show both.
2. The launcher's `admin` command serves on `PORT` with the API's flags. The worker's children match the plan's
   choice. Unit tests show both.
3. The admin service starts with staging settings. A call without a token answers 401; a non-admin path answers 404.
   A test through `create_app` with `API_SURFACE=admin` (exists or added).
4. The runbook and the Postman collection let the owner create a product and a drop at the admin URL with a token
   from `make -s staging-admin-token`, with no tunnel. Checked by reading; the owner's first call after the
   deploy closes it (BACKLOG §3 staging row).

## Gates
`make check` and the task's own tests. `make gate` owed (BACKLOG §3, the owner's standing word). Perf: none
expected (`render.yaml` and `tools/render_launch.py` aren't perf paths). If the plan adds an allowlist middleware in
`app/entrypoints/api.py`, `make perf AB=main` is owed. Review: **security-privacy (required: a protection
removed)**.

**Size:** S–M (~1–1.5 h). **Owner decisions:** made: the admin API is public on staging (above). The plan and
deploy choices take the recommended answers under the standing approval of 27 Nov 2026. Money isn't touched and the
contract is unchanged.
