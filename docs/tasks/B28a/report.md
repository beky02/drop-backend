# B28a report — the admin API on a public staging URL

Branch `task/B28a`, cut from main `d745542` (contract 0.13.38, migration head 0024), in worktree
`task-b28a-608ac0`. /pm started it (`/task B28a auto`, chain mode) on the owner's direct decision of 4 Dec 2026 ("no
we have to make the admin apis accessable through urls"), which removes B28's protection (plan D2,
`test_no_public_admin_surface`) **for staging only**. Summary:
- **Contract 0.13.39** (patch, descriptions only): staging serves the admin endpoints at a public address of their
  own; production unchanged. No request answered.
- **No migration** (head 0024), no golden file, `ErrorCode`, flag, WS event, dependency, money path or `app/` change
  (so no perf path).
- Not pushed, not merged. Render untouched; `.env` not read.

## 1. What changed

- **What the owner gets:** a fourth Render web service, `drop-staging-admin`, serving only the admin API at a normal
  https URL. Postman calls it with a token from `make -s staging-admin-token`; no SSH tunnel.
- **`render.yaml`:** the `drop-staging-admin` service (web, Docker, Frankfurt, **free**, `0.5c-512mb` $7/month named
  beside it, `autoDeployTrigger: off`, `healthCheckPath: /healthz`, `render_launch admin`). Its environment: both
  groups (the database as `drop_app`, the five secret files, the API's `AUTH_HASH_SECRET` / `RATE_LIMIT_KEY_SECRET`),
  the database's address parts, `REDIS_URL`, `API_SURFACE=admin` (over the group's `public`) and `SMS_MODE=sink`: no
  AfroMessage token, SMS budgets, team-number list or migrator credentials. Comments: the header (the owner's
  decision, the token the only guard, production unchanged), the worker's, the private group's.
- **`tools/render_launch.py`:**
  - `admin` command: as `api` (key files, the composed environment, the schema wait as `drop_app`), then the
    API's uvicorn argv on Render's `PORT` (`admin_command` = `api_command`).
  - `SURFACES` + `surface_env`: `api` always serves `public`, `admin` always `admin` with `CORS_ORIGINS=""`, whatever
    Render's environment says, in any spelling (Settings reads names case-insensitively); a differing value is
    logged (`API_SURFACE=… from Render ignored`), never obeyed. So no Blueprint mistake, and no surprise in Render's
    group-versus-service precedence, can move a surface.
  - `worker_children`: the engine and arq only (the loopback admin child, `ADMIN_HOST`, `ADMIN_PORT` removed).
- **`tools/staging_drops.py`:** `drop` and `list` call the admin service at `ADMIN_API_URL` (`admin_url`: an https
  origin, plain http to loopback only; a strict host name, a port 1–65535, no user, path, query or fragment;
  refusals never repeat the value and name no default host), with a 90 s timeout (a free service wakes in about a
  minute). The token is read before the URL, as before.
- **Postman collection:** `baseUrl` = `https://set-admin-url-from-render.invalid` (a host that never resolves, RFC
  6761) and a collection-level pre-request guard that stops every request until `baseUrl` is an https origin set
  from the Render page (security-privacy M1: never a plausible `onrender.com` name, which Render may have given a
  stranger); the description (no tunnel; the token is the only guard).
- **`Makefile`:** `make staging-admin-token` takes an optional `KEY=` (a rotated laptop-only key; the leak steps).
- **Contract 0.13.39:** the admin endpoints rule (production: the admin ingress and its allowlist 403; staging: a
  public https address of its own, no VPN, allowlist or ingress, the token the only check; no host named) and the
  `adminBearer` sentence (staging tokens signed by the operators with a staging-only key). CHANGELOG.
- **Docs:** `docs/runbooks/render-staging.md` (What runs where; costs and the shared 750 free hours; How the pieces
  fit; Before you start: 2FA's reason, the SSH key now optional; first deploy steps 4–6; the smoke checklist's admin
  item by URL, copied from the Render page, the token off curl's command line; the demo drop's `ADMIN_API_URL`; From
  Postman without a tunnel; suspending the admin service between sessions; B28a's one-time deploy note; From free to
  paid; Rotating secrets: the admin service redeployed, and the steps when a token leaks (suspend, a new key,
  `KEY=`); Troubleshooting; What is different from production, now saying there is no request-body limit; For an
  in-country production). ADR-017: a dated amendment (staging only).
  B28 plan: dated notes on D2 and doc conflict 1.

## 2. Criteria ↔ evidence

| AC | Evidence |
|---|---|
| 1. The Blueprint describes the admin service with `API_SURFACE=admin` on a public URL; the API still `public`; no service `all` | `tests/unit/test_render_blueprint.py`: `test_the_admin_surface_is_its_own_web_service` (replaces `test_no_public_admin_surface`: api `public`, admin `admin`, gateway / engine / arq `public`, none `all`; the worker has no admin child; the only service-level `API_SURFACE` is the admin service's, equal to `SURFACES["admin"]`; the admin service is `web`), `test_services_and_plans` (admin: web, free), `test_every_plan_line_names_its_paid_plan` (6 plan lines, each with its paid plan), `test_every_service_runs_the_launcher` (`render_launch admin`, `/healthz`, autoDeploy off) |
| 2. The launcher's `admin` command serves on `PORT` with the API's flags; the worker's children match the plan | `tests/unit/test_render_launch.py`: `test_web_commands_bind_render_port` (`admin_command` = the API's argv, on the given port), `test_the_admin_command_execs_uvicorn_on_port` (`main(["admin"])` with `PORT=10123`: argv on 10123, `API_SURFACE=admin`, `CORS_ORIGINS=""`, `drop_app` URL, the schema wait as `drop_app`, no migrator or raw password; a missing secret file → exit 1 before uvicorn), `test_each_web_command_pins_its_surface` (7 cases: api → public, admin → admin + no CORS, a differing Render value logged and ignored), `test_the_worker_runs_engine_and_arq` (two children, engine essential, no uvicorn, no `ADMIN_PORT`) |
| 3. The admin service starts with staging settings; no token → 401; a non-admin path → 404; through `create_app` with `API_SURFACE=admin` | `test_render_blueprint.py`: `test_each_process_starts_with_staging_settings[admin]` (now the admin web service's env: staging, `drop_app`, demo money, no mock login), `test_the_admin_service_answers_as_the_admin_surface` (the Blueprint's admin env through the launcher → staging `Settings` → `create_app`: `GET /v1/admin/drops` and `POST /v1/admin/products` 401 `UNAUTHENTICATED`, a junk bearer 401; `/v1/drops`, `/v1/config`, `/v1/auth/otp/request`, `/docs`, `/openapi.json`, `/` 404 `NOT_FOUND`; `/healthz` 200; a preflight from the mini-app's origin gets no `Access-Control-Allow-Origin`), `test_the_admin_service_holds_no_sms_or_migrator_secret`; `tests/unit/test_api_surface.py` unchanged and green |
| 4. The runbook and the Postman collection let the owner create a product and a drop at the admin URL with a token, no tunnel | Read: runbook "From Postman" steps 1–6 and the smoke checklist's admin item; `test_admin_product_schema.py::test_the_postman_collection_matches_the_contract_and_holds_no_secret` (+ `baseUrl` is the `.invalid` placeholder, the collection's guard is there; no `localhost`, no `http://`, no `drop-staging-admin.onrender.com`). The guard checked under node: the placeholder, a path, `/` at the end and `http://` stop; `https://drop-staging-admin-ab12.onrender.com` passes. **Open until the owner's first call after the deploy** (§7's BACKLOG §3 row) |
| `staging_drops` reaches the admin service (plan D2) | `tests/unit/test_staging_drops.py`: `test_the_admin_url_is_an_https_origin` (7, incl. `[::1]` and a mixed-case host), `test_the_admin_url_is_refused_without_echoing_it` (18: empty, no scheme, plain http off loopback, a path, a query, a fragment, user:password, `evil@host`, a bad port, port 0, a stray `:`, `;`, a backslash, `_`, a leading `-`, ftp, no host; no default host in the message), `test_drop_and_list_need_the_admin_url` |
| The surface pin can't be bypassed | `test_render_launch.py::test_the_pin_covers_every_spelling_of_the_names` (security-privacy n1: `api_surface=public` beside `API_SURFACE=admin`, a mixed-case `Cors_Origins`) |
| The secrets tests still hold | `test_no_secret_is_written_in_the_blueprint`, `test_key_paths_name_the_generated_files`, `test_the_gateway_gets_no_keys_or_sms_token` (+ the admin service shares the API's hash secrets; no migrator on the admin service) |
| The contract patch | `tests/contract/test_contract_valid.py`, `test_routes_match_contract.py`, `test_b29_responses_match_contract.py`; `make openapi`: contract drift OK; `test_api_surface.py::test_a_process_logs_the_surface_it_serves` (the app's version = 0.13.39) |

## 3. Runs

On AC power (charging), load 6–7, 16 GiB free.
- **`make check`** on `3436b9d` (before the reviews): green — 5,041 passed, 1 skipped. On `4fa3e8d` (the review
  fixes): green — 5,051 passed. **On the final tree (the re-review NITs, this report's commits): green — 5,054
  passed, 1 skipped**, 3,107 deselected (slow); ruff, mypy (strict, changed files), import-linter 6 contracts kept.
- **The task's files** (`test_render_blueprint.py`, `test_render_launch.py`, `test_staging_drops.py`,
  `test_admin_product_schema.py`, `test_api_surface.py`, `test_staging_admin_token.py`): 258 passed on `3436b9d`,
  three random-order runs of the first five green (250 each); on the final tree, all six plus
  `test_contract_valid.py`: **278 passed**.
- **Slow:** `tests/integration/test_render_predeploy.py` (it imports `tools/render_launch.py` and
  `tools/staging_drops.py`): **10 passed** (Testcontainers).
- **Contract:** `make openapi` → contract drift OK (on `3436b9d` and `4fa3e8d`); `tests/contract/test_contract_valid.py`,
  `test_routes_match_contract.py`, `test_b29_responses_match_contract.py` green; the contract-keeper ran every fast
  contract test on `4fa3e8d`: green.
- **Not run:** `make gate` (owed, BACKLOG §3, the owner's standing word of 27 Nov 2026). `make gate DRY=1` on
  `6f8762b` (the project-lead) picks **30 of 190 slow files, 223 of 3,076 slow tests**: `test_render_predeploy.py`
  [10] by import, 27 contract files through `contracts/openapi.yaml` and the CHANGELOG, 2 meta files; "perf: no perf
  path changed". 41 of the 223 ran here (`test_render_predeploy.py` 10, `test_b29_responses_match_contract.py` 31).
  **`make perf AB=main`: not owed** (no perf path: `app/` is unchanged). No new clock read or deadline in a test
  (B13a). Load / chaos: none.
- **Not checked here:** Render itself (a Blueprint sync, the free service, the secret files reaching it): the
  owner's deploy (§8).

## 4. Reviews

Both read-only, after `make check` on `3436b9d`; each re-read its own fixes on `4fa3e8d`. concurrency-clock and
ledger-money not on the panel (`supervise()` unchanged but its child list; no money path).

**security-privacy (required: a protection removed, staging only)** on `6f8762b`: 0 BLOCKER, **1 MAJOR**, 4 MINOR,
6 NIT. Re-read on `4fa3e8d`: every finding closed or knowingly deferred, no merge blocker; two residual NITs, fixed
in the report commit (below).
- **M1 (closed):** the Postman `baseUrl`, the tool's hint and the runbook's copy-paste commands named
  `https://drop-staging-admin.onrender.com`, which Render may have given someone else (it suffixed the API's name),
  and they carry the token. Fixed (`4fa3e8d`): `baseUrl` = `https://set-admin-url-from-render.invalid` plus a
  collection-level guard that stops every request until `baseUrl` is an https origin; the runbook copies the URL from
  the Render page into `ADMIN_URL` / `ADMIN_API_URL` with a "never type the name from memory" warning; the tool names
  no default host (tested). Its option 2 (a Blueprint OWNER line and a launcher self-check): judged not needed by the
  reviewer; a §4 row (E2).
- **m1 (closed):** the leak steps' commands didn't work (`make staging-secrets` takes no folder; `make
  staging-admin-token` had no key option) and skipped the fastest stop. Rewritten: suspend first; `uv run python -m
  tools.staging_secrets --dir …`; replace `admin_es256.pub`; resume and deploy, then check an old-key token gets
  401; `make staging-admin-token … KEY=…` (the Makefile takes it now); the `audit_log` note. Residual NIT (fixed):
  a resumed instance may still trust the old key until the deploy is Live; one leaked short token can also be
  closed by staying suspended past its expiry.
- **m2 (closed):** suspend the admin service between sessions (How the pieces fit, From Postman, §8).
- **m3 (deferred, §4 row E3):** no way to tell a leaked token's admin calls from the owner's (same `sub`, `jti`
  never logged, no access log): `admin_call` logging, with the stale `app/` wording (n3's app part).
- **m4 (deferred, §4 row E3):** the admin service holds `jwt_es256.pem` and `telebirr_merchant_private.pem` it never
  uses (secret files belong to the group): per-command key lists or a third group.
- **n1 (closed):** the pin missed other spellings (`api_surface=` wins in Settings): every spelling dropped first;
  `test_the_pin_covers_every_spelling_of_the_names`.
- **n2 (closed):** `admin_url` accepted non-host netlocs (`\`, `;`, `:`, `:0`): strict host name, port 1–65535,
  the rebuilt netloc must match. Residual NIT (fixed): `urlsplit` drops tabs and newlines silently: any whitespace
  or control character is refused first (tested).
- **n3 (closed for `tools/`; the `app/` part with m3), n4 (closed: the token goes to curl on stdin), n5 (closed:
  Postman signed out, or clear history), n6 (closed: Render's inbound IP rules exist, Scale or Enterprise only;
  plan D5 corrected).**
- **The body-size gap** (raised by the contract-keeper, rated by the re-review): **MAJOR for the staging
  deployment, from B28**, not made worse for players by B28a and not blocking this merge, but its own task before
  the next demo: **[B28b](../B28b/spec.md)** (proposed; `app/shared/json_body.py`, perf owed).

**contract-keeper (the description patch, 0.13.39)** on `6f8762b`: 0 BLOCKER, 0 MAJOR, 4 MINOR, 7 NIT. Re-read on
`4fa3e8d`: all contract findings closed; two new optional NITs (left: a long plain scalar in the `adminBearer`
description, cosmetic; the suspend advice is a deployment fact, now in E10's drop-frontend row instead of the
CHANGELOG).
- **MINOR 1 (closed):** the `adminBearer` scheme's own description now names staging's operator-signed tokens; the
  CHANGELOG bullet retitled.
- **MINOR 2 (closed):** the ingress paragraph's admin-ingress answers say "production"; the older gap (staging's
  public address has no nginx either) → a §4 row (E2).
- **MINOR 3 (closed in the docs; the fix is B28b):** plan D7 and the runbook claimed body caps that don't exist.
- **MINOR 4 (at the merge):** B21j's planned 0.13.39 → 0.13.40 (§7.3's README text).
- **NITs 1–5 (closed):** "under `/v1`", "(B28a, 0.13.39)", the token sentence by environment with the two-admin
  rehearsal, the CHANGELOG's V14 notes and Sync line, the YAML comment. **NIT 6** (`app/modules/auth/admin.py`'s
  docstring): with m3's row.

**No BLOCKER or MAJOR open on B28a.** The one MAJOR it raised is closed; the deployment's body-size MAJOR predates it
and is B28b.

## 5. Deviations and doc conflicts

- **Beyond the spec, from the scope:** `tools/staging_drops.py` (its `drop` and `list` called the worker's loopback;
  without the fix, dropping the child would have broken the runbook's Shell path), the contract patch (spec item 6:
  the contract named where admin routes are served), ADR-017's amendment (its decision 1 describes an allowlisted
  admin ingress), `test_admin_product_schema.py`'s `baseUrl` check.
- **From the reviews:** the Postman `baseUrl` is a `.invalid` placeholder with a guard, not the plan's
  `https://drop-staging-admin.onrender.com` (security-privacy M1); `make staging-admin-token` takes `KEY=` (m1); the
  surface pin drops every spelling (n1); `admin_url` is stricter (n2). The contract patch grew to the `adminBearer`
  scheme's description and "production" on the ingress paragraph's admin answers (contract-keeper MINOR 1, 2).
- **Plan corrections** (dated in the plan): D5 said Render's Blueprint has no inbound allowlist for web services;
  Render has one, at its edge, on Scale or Enterprise workspaces only (IPv4). D7 listed "the body caps
  (`JsonRoute`)"; `JsonRoute` has no size cap (contract-keeper MINOR 3, confirmed: a 2 MiB body without a token is
  read and answered 422). The runbook's production table said "body caps" since B28; corrected.
- **The launcher pins the surface** for `api` too (plan D3), not only for `admin`: the mini-app's API can never
  serve another surface, whatever the groups say.
- **Doc conflicts** (plan, none resolved silently): the contract's admin rule (patched for staging); ADR-017 /
  ADR-010 / TDD §8.2 / `infra/README.md` (production only now; ADR-017 amended); B28 plan D2 and doc conflict 1
  (dated notes); the runbook's "its 2FA protects it" (rewritten).
- **`app/` untouched on purpose:** the stale "admin ingress" wording in `app/modules/auth/admin.py`'s docstring and
  `app/shared/config.py`'s comment (security n3, contract NIT 6) goes to a §4 row with the admin-call logging that
  touches the same file, so this diff stays out of `app/` (no perf path, and the owed `make gate` stays small).

## 6. Follow-ups

Each is a §7 row (E3, E2, E7, E14):
1. **An IP allowlist for the staging admin service** (plan D5, optional, ### B12b): Render's inbound IP rules (at
   its edge, unforgeable, IPv4) if the workspace ever moves to Scale or Enterprise; otherwise a setting off by
   default in the admin token dependency, answering the contract's 403, only after the `CF-Connecting-IP` row.
2. **The admin UI's CORS origin** (plan D6, V14): `ADMIN_CORS_ORIGINS` on the admin service, passed by the
   launcher's `admin` command.
3. **The owner's first admin call at the URL** closes criterion 4 (§3 staging row).
4. **A request-body cap on Render: task [B28b](../B28b/spec.md)** (new spec, proposed; contract-keeper MINOR 3,
   security-privacy's re-review: MAJOR for the staging deployment, from B28, before the next demo): nothing in the
   app caps a body but the webhook's 8 KiB, and Render has no nginx, so the public API and the admin service read
   any body Render and Cloudflare pass, before the token check. A cap at the contract's numbers (16 KiB public,
   64 KiB admin), 413 `VALIDATION`; `app/shared/json_body.py`, so perf.
5. **Admin-call logging** (security-privacy m3, ### B12b): every laptop token carries the same `sub`, `jti` is never
   logged, and there is no access log, so after a leak the owner can't tell the attacker's admin calls from theirs.
   Log `admin_call` (`jti`, `sub`, role, route template, request id) and a capped `admin_token_rejected` (a coarse
   reason only); optionally `jti` in `audit_log`'s data. With it: `app/modules/auth/admin.py`'s docstring and
   `app/shared/config.py:162`'s comment ("only through the admin ingress": production only now; security n3,
   contract NIT 6).
6. **The admin service's unneeded private keys** (security-privacy m4, ### B12b): it holds `jwt_es256.pem` and
   `telebirr_merchant_private.pem` because secret files belong to the group and `check_key_files` wants all five.
   Per-command key lists, a verify-only user key on the admin surface, the two private keys in a third group linked
   to the API and the worker only. Small extra risk: the public API holds both already.
7. **The contract's ingress paragraph is production's** (contract-keeper MINOR 2's older gap, the next contract
   patch): staging's public address on Render has no nginx ingress either (no 16 KiB 413, no encoded-path 400, no
   per-address 429), which the contract never said; label the paragraph production-only.
8. **Optional: `ADMIN_API_URL` as a Blueprint OWNER line** with the launcher's `admin` command refusing a value that
   names another `onrender.com` host (as `check_live_ws_url` does), so `staging_drops` reads a checked value
   (security-privacy M1's option 2, not taken: one more owner step that fails the first deploy when Render suffixes
   the name; Postman still needs the URL typed).

## 7. Board changes for the merge (for /pm's board commit)

The project-lead's close (`close B28a`, text only; it edited no file), with this session's additions: E3 corrected
(Render's inbound IP rules) and holding the review rows, E6 updated to the final runs, E10 with the suspend note
(contract-keeper's new NIT), E13 not needed (each reviewer re-read its own fixes, §4), the body cap as a new task
(B28b, §7.3) instead of a row. Write B28a's merge sha for
`<merge>`. BACKLOG line numbers are main `d745542`'s (2,585 lines), bottom-up; the branch touches neither BACKLOG,
README nor B28a's spec.

```
BACKLOG: +10 rows (§2 drop-frontend syncs 0.13.39; §3 B28a at its staging deploy, §3 B28a make gate; §4 ### B12b
  ×3 [the admin IP allowlist (D5), admin-call logging + the app/ wording, the admin service's private keys]; §4 No
  task yet ×3 [the admin UI's CORS origin (D6), the contract's ingress paragraph is production's, optional
  ADMIN_API_URL OWNER line]), 6 amended in place (§2 V14 row; §2 0.13.38 row's staging
  sentence; §3 B26c and B31a staging rows; §3 B28 first deploy (ssh -L); §3 B28 free → paid), 0 ticked, 1 removed
  (§4 No task yet's eviction row, ticked by B31a, merged 5810133), §1 row: no (both reviewers re-read their fixes),
  §3: make gate (DIFF=<merge>^1..<merge>, or the quiet slot's c6e974d..<merge>), the owner's B28a deploy + first
  admin call at the URL; make perf AB=main not owed
NEW TASKS: B28b — a request-body cap where no ingress stands (docs/tasks/B28b/spec.md, on this branch; proposed):
  security-privacy's re-review rates the staging deployment's missing body cap MAJOR (from B28, not blocking B28a),
  before the next demo with anyone outside the team. Everything else is optional or folds into B12b, V14's backend
  side or the next contract patch
```

### 7.1 B28a's spec: the Done line

`docs/tasks/B28a/spec.md` keeps its Status paragraph (lines 3–8). Insert after line 8 ("…(ADR-010, ADR-017, TDD
§8.2)."), before `**Depends on:** B28 …`:
```
Done: merged into main `<merge>` (4 Dec 2026). Staging serves the admin API at its own public https URL: a fourth
Render web service, `drop-staging-admin` (free; `0.5c-512mb` named beside it), `API_SURFACE=admin`, the admin token
the only check. The launcher's `admin` command serves on `PORT` and pins each web command's surface (`api` →
public, `admin` → admin with no CORS, every spelling); the worker runs the engine and arq only (its loopback admin
child is gone); `tools/staging_drops.py drop|list` take `ADMIN_API_URL`. Postman's `baseUrl` is a `.invalid`
placeholder with a guard until the owner sets the admin URL from Render's page; the runbook drops the tunnel and
gives leak steps. Contract 0.13.39 (patch, descriptions only); ADR-017 amended (staging only); production
unchanged. No migration, golden, `ErrorCode`, flag, WS event, money path or `app/` change. `make gate` owed
(BACKLOG §3); criterion 4 closes at the owner's first admin call after the deploy (§3).
```
No Parked line.

### 7.2 BACKLOG edits, bottom-up, main `d745542`

**E1. Lines 2545–2556** (§4 No task yet, `- [x] Evict a drop's shared copies …` through `…drop-state copy of the
process rather than indexing by drop id: plan D1, D2)`): **remove** (B31a, which ticked it, is merged).

**E2. After line 2293** (the end of the "drop-frontend's V14 admin console reads `/config` …" row, before the
`**B13c:**` row), insert:
```
- [ ] The admin UI's browser origin on staging (V14, once it has a host): an `ADMIN_CORS_ORIGINS` value on
  `drop-staging-admin` that the launcher's `admin` command passes as `CORS_ORIGINS` (`tools/render_launch.py`
  `surface_env` pins `""` today), checked by Settings' staging guards (https, no wildcard); a few lines and a test
  in `tests/unit/test_render_launch.py`; no contract change (CHANGELOG 0.13.39) — B28a plan D6, report §6 item 2 —
  the backend side of V14's first hosted-console task (§2's V14 row)
- [ ] The contract's ingress paragraph (`contracts/openapi.yaml`, "The ingress in front of the API answers some
  requests itself") describes production's nginx: staging's public address on Render has none (no 16 KiB 413, no
  encoded-path 400, no per-address 429), which the contract never said; B28a labelled only the admin ingress's
  answers "production". Label the whole paragraph production-only (descriptions only) — B28a contract-keeper
  MINOR 2, report §6 item 7 — in the next contract patch
- [ ] Optional: `ADMIN_API_URL` as an OWNER line in render.yaml's `drop-staging` group, with `render_launch admin`
  refusing a value naming another `.onrender.com` host than its own `RENDER_EXTERNAL_URL` (as `check_live_ws_url`
  does for the gateway), so `tools/staging_drops.py` reads a checked value with no `export` in the Shell. Not taken
  in B28a: one more owner step that fails the first deploy when Render suffixes the name, and Postman still needs
  the URL typed — B28a security-privacy M1 option 2, report §6 item 8 — if the Shell's `export` trips the owner
```

**E3. After line 2151** (### B12b, the end of the Redis ACLs row, before the blank line and `### B12i`), insert:
```
- [ ] Optional: an IP allowlist for the staging admin service (`drop-staging-admin`, B28a). Unforgeable: Render's
  inbound IP rules for web services (at Render's edge, IPv4 CIDRs, the Blueprint's `ipAllowList` on the service),
  but only on a Scale or Enterprise workspace (render.com/docs/inbound-ip-rules; not this workspace's plan).
  Otherwise a setting, off by default, checked in the admin token dependency (not the HTTP stack, so no perf path),
  answering 403 `FORBIDDEN`, only after the `CF-Connecting-IP` row above (until then a caller through a Cloudflare
  Worker picks the address). Either way a contract patch (0.13.39 says staging has no allowlist 403); the owner's
  address changes on mobile networks — B28a plan D5, report §6 item 1 — if the admin URL is misused, or before
  anyone outside the team holds a staging admin token
- [ ] Admin-call logging (staging's admin API is public since B28a): every laptop token carries the same `sub`
  (`tools/staging_admin_token.py` `STAGING_OWNER_ID`), `jti` is required but never logged, and there is no access
  log, so after a leak the owner can't tell another's admin calls from their own. Log `admin_call` (`jti`, `sub`,
  role, route template, request id) on each accepted admin request and a rate-capped `admin_token_rejected` (a
  coarse reason, never the token); optionally `jti` in `audit_log`'s data. With it, the "only through the admin
  ingress" wording in `app/modules/auth/admin.py`'s docstring and `app/shared/config.py:162` (production only since
  B28a) — B28a security-privacy m3 and n3, contract-keeper NIT 6, report §6 item 5 — before anyone outside the team
  holds a staging admin token
- [ ] The staging admin service holds two private keys it never uses (`jwt_es256.pem`, signing players' tokens, and
  `telebirr_merchant_private.pem`): secret files belong to `drop-staging-private`, and `check_key_files` requires
  all five. Per-command key lists in `tools/render_launch.py`, a verify-only user key on the admin surface in
  `build_resources`, the two private keys in a third group linked to the API and the worker only. Small: the public
  API holds both already — B28a security-privacy m4, report §6 item 6 — with the next render.yaml change
```

**E4. Line 1811** (the last line of `**B28, free → paid**`, `  kv → \`256mb\` before a demo`): replace it with:
```
  kv → `256mb` before a demo; `drop-staging-admin` (B28a, free) → `0.5c-512mb` ($7/month) only if its wake (about
  a minute after 15 min idle) gets in the way, or if scanners keep it awake and use up the workspace's 750 free
  instance hours (Render then suspends the free services for the rest of the month; suspending the admin service
  between sessions avoids both)
```

**E5. Lines 1806–1808** (`**B28, the owner's first staging deploy**`, from `  Render's database user (if the
pre-deploy stops…` to `  the hosted phone demo`): replace them with:
```
  Render's database user (if the pre-deploy stops, stop and ask); the admin API at `drop-staging-admin`'s URL (B28a
  replaced the `ssh -L` tunnel: the smoke checklist's admin item; the SSH key is optional now); the plan names;
  PID 1's environment — B28 report §6 — before drop-frontend's hosted smoke and the hosted phone demo
```

**E6. After line 1803** (the end of B31a's `make perf AB=main` row, before `**B28, the owner's first staging
deploy**`), insert:
```
- [ ] **B28a** (merged `<merge>`): `make gate` owed at the owner's word (27 Nov 2026). DRY=1 on `6f8762b`: 30 of
  190 slow files, 223 of 3,076 slow tests (27 contract files through `contracts/openapi.yaml` and the CHANGELOG,
  `tests/integration/test_render_predeploy.py` through `tools/render_launch.py` / `tools/staging_drops.py`, 2 meta
  files); no perf path (no `app/` change), no migration. Ran instead: `make check` on the final tree (5,054
  passed, 1 skipped), the task's files (278 passed), `test_render_predeploy.py` (10 passed), `make openapi` drift OK, the
  fast contract tests green. Command: `make gate DIFF=<merge>^1..<merge>`, or extend the quiet slot to
  `make gate DIFF=c6e974d..<merge>` (EXTRA= the 7 fixture files). AC power, alone — B28a report §3 — before the demo
```

**E7. After line 1679** (the end of B31a's staging row, `  owner's check`, before `**B28** (merged \`40fe5cd\`):
\`make gate\``), insert:
```
- [ ] **B28a, at its staging deploy** (contract 0.13.39, no migration; in the one push with the pending B29 + B25a +
  B30 + B31 + B25d + B26c + B12c + B12d + B16g + B31a redeploy; render-staging.md's B28a note): the Blueprint sync
  creates `drop-staging-admin` (free) and links both groups. Checked only there (plan risks, assumed): the private
  group's secret files reach the new service (if its log says `secret files missing`, link it on the group's page
  and deploy it again); Render's name suffix (copy the URL from the service's page, never typed from memory: the
  plain name may be a stranger's). Then `curl -s <admin URL>/healthz`, Postman re-imported with `baseUrl` set to
  that URL (until then its guard stops every request), and the owner's first admin call with a token from
  `make -s staging-admin-token`, no tunnel: create a product and a drop (closes B28a criterion 4). The worker's
  redeploy in the same push ends its loopback admin child (an old worker's child is harmless: loopback only) —
  B28a report §2 AC4, §6 item 3 — closes at the owner's first call, before V14 uses the address
```

**E8. Lines 1669–1679** (`**B31a, at its staging deploy**`, the whole row): replace it with:
```
- [ ] **B31a, at its staging deploy** (contract 0.13.38, no migration; in the one push with the pending B29 + B25a +
  B30 + B31 + B25d + B26c + B12c + B12d + B16g + B28a redeploy): `drop-staging-api` (the subscription),
  `drop-staging-worker` (the engine: the start row) and, since B28a, `drop-staging-admin` (the admin surface: the
  pause, resume and postpone rows; created at this push's Blueprint sync, so it runs B31a from its first deploy)
  must run it, in any order (assumed: nothing old reads the new types, and the notifications worker ignores them).
  After all three, and after B31's curl check: read a SCHEDULED test drop's Detail anonymously (`GET
  /v1/drops/{id}`, no token) so a copy is held, postpone the drop at the admin URL (Postman, B28a), and read it again
  anonymously within a second. Expect the new `startAt`, `postponedFromStartAt` set and no `age` header. A stale
  answer means the API's subscription isn't up: look for the `live_feed_*` lines in the API's log. One more Redis
  connection per public API process (Render Key Value's connection limit not checked, plan §7). render-staging.md
  has no B31a note (assumed none needed). Then drop-frontend's F64 smoke can drop its 6 s wait (§2) — B31a report
  §6 item 3 — closes at the owner's check
```

**E9. Lines 1656–1662** (`**B26c, at its staging deploy**`, the whole row): replace it with:
```
- [ ] **B26c, at its staging deploy** (contract 0.13.36, no migration), in the one push with the pending B29 + B25a +
  B30 + B31 + B25d redeploy: (1) `tools/staging_drops.py` ships with the server (plan D9). Main's tool sends phase
  kinds, which staging before 0.13.36 refuses (422), so create test drops only after the redeploy (its
  `--min-registrations` flag is gone; since B28a its `drop` and `list` call the admin service: `export
  ADMIN_API_URL=<admin URL>` first); (2) re-import `docs/postman/drop-staging-admin.postman_collection.json` (a
  saved old create answers 422; since B28a set its `baseUrl` to the admin service's URL, no tunnel); (3) a staging
  DRAFT of 6–8 phases or with a reset over an hour can't be published (422 `guardrail.phases_length` /
  `guardrail.reset_too_long`): create it again; (4) then §4 No task yet's 6–8-phase query — B26c report §6 items
  1–2, render-staging.md's B26c and B28a notes — closes at the owner's redeploy
```

**E10. After line 1103** (the end of §2's "drop-frontend syncs contract 0.13.38" row, before the F12e wss row),
insert:
```
- [ ] drop-frontend syncs contract 0.13.39 (B28a, merged `<merge>`, after B31a's 0.13.38; a patch, descriptions
  only; no request answered). **Mini-app:** nothing (it never calls admin endpoints). **Admin (V14):** on staging
  the admin endpoints have a public https address of their own (no VPN, allowlist or ingress; the admin token is
  the only check, so no allowlist 403 there); the contract names no host (staging's is `drop-staging-admin`'s URL,
  render-staging.md). A hosted console's browser origin needs a backend change first (§4 No task yet,
  `ADMIN_CORS_ORIGINS`); staging tokens are minted by an operator; the free admin service may take a minute to wake,
  and the owner may keep it suspended between sessions (ask before testing against it). **Types and marks:**
  descriptions only (CHANGELOG 0.13.39). /pm tells their PM at the merge — CHANGELOG 0.13.39 — before V14's plan
```

**E11. Lines 1101–1103** (the 0.13.38 row's last three lines, from `  0.13.38: descriptions only). **Staging:** …` to
`…before F64's smoke drops its 6 s wait`): replace them with:
```
  0.13.38: descriptions only). **Staging:** F64's smoke keeps reading past the shared age (6 s) until
  `drop-staging-api`, `drop-staging-worker` and `drop-staging-admin` (B28a: the admin surface's postpone) run B31a
  (§3's staging row). /pm tells their PM at the merge — B31a report §6 item 2, CHANGELOG 0.13.38 — before F64's
  smoke drops its 6 s wait
```

**E12. Lines 648–649** (§2 V14 row, from `  for a hosted console, an admin sign-in …` to `…before V14's plan`): replace
them with:
```
  for a hosted console, an admin sign-in (no identity proxy, ADR-010; staging tokens are signed on the laptop) and
  the console's origin on the admin service (`ADMIN_CORS_ORIGINS`, §4 No task yet). The reachable admin address is
  answered for staging: `drop-staging-admin`'s own https URL (B28a, merged `<merge>`, 4 Dec 2026; the token the
  only check) — /pm's admin status check, 3 Dec 2026 — before V14's plan
```

**E13.** No §1 row: each reviewer re-read its own fixes (§4).

### 7.3 README "## Next up" (replace lines 22–77, the whole section)

The project-lead's text, with one addition (B28b in **Then**, from the security re-review):
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 4 Dec 2026, main `<merge>` (contract 0.13.39, migration head 0024; 0025 kept for B12e). M1 built: the owner's
AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c merged; V14 / F11 builds on it. M3: B23f (the
photo). B28a merged: staging's admin API gets its own public URL (`drop-staging-admin`; the admin token is the only
lock; production unchanged). B31a merged (drop-frontend's 025). B12c and B12d part A merged (invariants); the rest is
B12e–B12h and [B12i](B12i/spec.md). Staging: live on Render since 1 Dec (B28); B25a, B30, B31, 0024, B26c, B12c,
B12d, B16g, B31a and B28a wait for one redeploy. Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B12i](B12i/spec.md) criterion 1 — the placement's order checks, B12d's part B (S–M, ~1–1.5 h + `make
  gate` with `EXTRA=` the 7 fixture files, BACKLOG §3). The only ready task whose first part waits on no one.
- **Then:** [B30a](B30a/spec.md) — the socket drops on staging, after the redeploy and drop-frontend's socket log;
  [B21j](B21j/spec.md) — the leave's in-progress rule, after D1 and the quiet slot's perf (0.13.40);
  [B12h](B12h/spec.md) — 503s in the contract, after B21j's bump;
  [B28b](B28b/spec.md) — a request-body cap on Render (staging has no nginx: an unauthenticated large body reaches
  the API and the admin service), before the next demo with anyone outside the team (S–M, perf).
- **Alongside, own session:** none. B21j would share no file with B12i (assumed: the leave and the contract against
  the invariants), but it waits on D1 and the perf run. Never two slow runs at once.
- **Not to pick yet:** [B23f](B23f/spec.md) — after the media answer. [B12e](B12e/spec.md) — needs your go for every
  perf test (0025); [B12f](B12f/spec.md) after it (the S4 run, the ETB 2,000 ceiling); [B12g](B12g/spec.md) — the
  timeout value, perf if it lands in `api.py`; [B16f](B16f/spec.md) — until B12a or V14 reads delivery state.
- **Your asks:** push main and redeploy staging for B29, B25a, B30, B31, B25d, B26c, B12c, B12d, B16g, B31a and
  B28a, between drops (none starting within 30 min), per BACKLOG §3's staging rows and render-staging.md's B25a,
  B30, 0024, B26c and B28a notes: 0024's pre-check `0 | 0 | 0` first; the worker first, nothing created until
  `engine_leader_acquired` (a failed worker deploy: B25a's `funding_checked_at` SQL; the new worker has no admin
  child); the Blueprint sync, which creates `drop-staging-admin` (B28a: `/healthz`, Postman re-imported with
  `baseUrl` set to its URL); the API, then B31's curl check (`s-maxage=5`, `cf-cache-status: DYNAMIC`, `age` on a
  second read) and B31a's (postpone a test drop at the admin URL: its anonymous Detail within a second shows the new
  start); the gateway, `/livez`; old 6–8-phase or over-an-hour DRAFTs created again, the 6–8-phase query; then the
  invariants once (B12c, B12d); then your first admin call at the URL with a token from
  `make -s staging-admin-token`, no tunnel (closes B28a). Then one live drop with drop-frontend logging its sockets
  (B30a). B21j's D1. One quiet slot: `make gate DIFF=c6e974d..<main's head>` (EXTRA= the 7 fixture files, BACKLOG §3
  B12c/B12d; covers B12d's, B16g's, B31a's and B28a's gates), then `make perf AB=788b43c` (B22g…B25d, B31 and B31a,
  B12c's two `_due_now` tests, B12d's `check_all` perf tests; B21j's leave waits on it). B18a's MINORs 3/4 (the
  revoke → B12e, the invariants → B12i). Test drops: `--start-in 20`, after the redeploy (`ADMIN_API_URL` first).
  The call-desk number (`SUPPORT_PHONE` / `SUPPORT_CALLS_FROM`, `SUPPORT_CHAT_URL`); where DROP's media lives →
  B23f; `make sms-test STATUS_AFTER=20 LOCALE=am|om`; B16b's M1; wrong-try recount; rule 2, PRD; `endedAt`; join
  burst; KYC; `.env`. FYI: staging's admin API now answers anyone holding a valid admin token, from anywhere, for
  up to an hour per token (render-staging.md's leak steps); B31a merged with its required `make perf AB=main` owed
  under your standing word (27 Nov 2026); B16g's full cost (ADR-018 "As built · B16g"); B12c's D1, `smsReminders`,
  the free-entry SMS line (M6). The gateway stays on the free plan ("B31 only", 3 Dec 2026); Render's edge caching
  stays off (BACKLOG §4).
- **Owed before launch:** §3 — demo: gates B21d…B31, B25d, B26c, B27c, B12c, B12d, B16g, B31a and B28a, perf
  B20b…B20d, B26b, B22e, B16b, B22g, B23c, B23b, B25, B25a, B30, B31, B31a, B25d, B12c's two `_due_now` tests and
  B12d's `check_all` perf tests, the timed entries of B25 and B30, full verify, rule 2/11, PRD, B27b's `make dev`;
  hosted phone demo: B16b's am/om sends; staging: the smoke checklist (B28), the B25a…B28a redeploy (0024's
  pre-check, B31's curl check, B31a's postpone check, the admin service's first call, the Postman re-import, the
  invariants once), the day-30 Postgres, 0017, 0020–0024 (`MEDIA_HOST` placeholder), break count; paid production:
  B20e, KYC, `PRODUCT_IMAGE_HOSTS` (B29); pilot: B18 A/B, B21a knee (with B30's K), B18a's MINORs 3/4; launch: B12
  (S3, S4 → B12f, S2, K), B16b's M1 share, the gate's old-row code (B25a, with `as_migrator_without`'s
  `STATUS_GUARD` users), the 6–8-phase query (§4).
- **Waiting on others:** drop-frontend: the live client's socket log for one staging drop after the redeploy (each
  replaced socket's rule, close code and time; pong gaps) → B30a; their sync of 0.13.33–0.13.39 (F59, if it hasn't
  started; 0.13.37 is F63's follow-up, the one refresh retry; 0.13.38 and 0.13.39 have nothing to build, and F64's
  smoke keeps its 6 s wait until the redeploy; 0.13.39 tells V14 that staging's admin API has its own address;
  BACKLOG §2) and their 024 → `in-contract`; V14 / F11 builds on 0.13.36. Older notes: 0.13.18 first, 0.13.19 the
  bell, 0.13.20 with V5; V5 → B21's deploy. Your admin UI design (§2) → V14's plan (the console's origin then:
  §4 `ADMIN_CORS_ORIGINS`). AfroMessage's sender-name approval → production SMS. The media host (owner, ops) →
  B23f. drop-frontend's host and its /d/ forward → share links on staging.
```
(The old "and their 024 and 025 → `in-contract`" now reads "024": §2's 0.13.38 row already records 025 as
in-contract, their `0a93f6eb`.)

### 7.4 The lead's picks and drift

```
NEXT: B12i criterion 1 — bid_hash_chain flags a resume whose lastSeq and time disagree (B12d's part B) · S–M
  (~1–1.5 h + make gate; one file, app/modules/invariants/service.py, and its unit and property tests; no
  migration, no contract; sizing carried from B31a's close the same day, spec not re-read: B28a touched none of
  its files) · why: rule 2, the only ready task whose first part waits on no one (B30a waits on the redeploy and
  drop-frontend's log, B21j on D1 and the quiet slot's perf, B12e on your perf go, B12g on the timeout value, B23f on
  the media answer, B16f on B12a/V14; B12a and B12b are hardening, after features per the 30 Nov order) · start:
  /task B12i (its spec says "Not approved yet": approved at the plan gate; EXTRA= the 7 fixture files)
THEN: 1. B30a — after the staging redeploy (now with B31a and B28a) and drop-frontend's socket log  2. B21j — after
  D1 and the quiet slot's make perf AB=788b43c; its contract bump is now 0.13.40 (B28a took 0.13.39). B12h follows
  B21j's bump  3. B28b (added by B28a's session, not the lead) — the body cap, before the next demo with anyone
  outside the team; its spec says "Not approved yet"
ALONGSIDE: none (never two slow runs at once)
ASKS FOR THE OWNER:
- the staging redeploy, now with B28a (the Blueprint sync creates drop-staging-admin), then your first admin call at
  its URL with a token, no tunnel → closes B28a criterion 4; B31a's postpone check runs through it; B30a
- B21j's D1 → B21j
- one quiet slot: make gate DIFF=c6e974d..<merge> (EXTRA= the 7 fixture files; covers B12d, B16g, B31a, B28a), then
  make perf AB=788b43c → B21j's leave, §3's rows
- FYI: staging's admin API now answers any valid admin token from anywhere; a leaked token works for up to an hour
  (render-staging.md's leak steps). Your decision of 4 Dec 2026, staging only
DRIFT:
- README Next up: "In flight: B28a" → fixed by 7.3
- README Then: "B21j … (0.13.39)": B28a took 0.13.39 → 0.13.40, fixed by 7.3 (contract-keeper MINOR 4)
- §4 No task yet's ticked eviction row (main 2545–2556), task B31a merged → removed by E1
- §3 B31a staging row and §2's 0.13.38 row name the worker as the admin surface; since B28a it is
  drop-staging-admin → fixed by E8, E11
- §2 V14 row "on Render the admin surface is the worker's loopback" → fixed by E12
- §3's ticked rows at main lines 1146, 1268, 1812, 1819, 1825 (the 28 Nov owed-run block and the B19a, B26a,
  B20a perf rows it ran) → remove at /pm's call (repeated from B31a's close)
- make board from the worktree can't see drop-frontend ("set DROP_FRONTEND_DIR") → known, §4's tools/board.py row
```

## 8. In plain words (for the owner)

**What changed:** the admin API (add products, create, publish, postpone and cancel drops, claims, reports) gets its
own web address on Render, `drop-staging-admin`. Postman talks to it directly. No SSH tunnel any more.

**The cost you accepted:** on staging, the admin token is now the only thing in front of these routes: no VPN, no
IP list, no 2-step sign-in. Keep tokens short (15 minutes), never paste one anywhere shared, and if one leaks, the
runbook's "If a token leaks" steps end every token at once. Production keeps the full protection.

**Money:** the admin service is on Render's free plan ($0). It sleeps after 15 minutes without calls, so the first
call after a break takes about a minute. If that gets annoying, its paid plan is $7 a month.

**What you do after the merge** (when you next deploy, between drops):
1. **Push** the code to your private repository, as usual.
2. **Sync the Blueprint:** in Render, **Blueprints → your DROP Blueprint → Manual Sync**. Render creates the new
   service `drop-staging-admin` and starts it. It needs no values from you (it asks for none) and gets the secret
   files it needs from the `drop-staging-private` group by itself.
3. **Deploy the worker** (Manual Deploy), with no drop running or starting in the next 30 minutes. This is the same
   between-drops rule as always; it also stops the worker's old tunnel-only admin API.
4. **Find the admin URL:** open `drop-staging-admin` in Render. Its address is at the top of the page. **Copy it
   from there; never type the name from memory:** Render may have added a few letters (as it did for the API,
   `drop-staging-api-n5km`), and then the plain name could be someone else's service, which would get your token.
   Open `<that address>/healthz` in a browser: it should say `{"status":"ok"}`.
5. **Postman:**
   - **Re-import** `docs/postman/drop-staging-admin.postman_collection.json` (File → Import, replace the old one).
   - Open the collection's **Variables** tab and set **`baseUrl`** to the address from step 4: just the address,
     with no `/` at the end and no `/v1`. (Until you do, every request stops with "Set baseUrl to the URL on
     drop-staging-admin's Render page". That is on purpose.)
   - Make a token on your laptop: `make -s staging-admin-token ROLE=OPS TTL=900`. Put it in Postman's **Vault** as
     `drop-staging-admin-token`, and set the collection's **`adminToken`** to `{{vault:drop-staging-admin-token}}`.
     Or paste it into `adminToken`'s **current value** only.
   - Send **"1. Add a product"**, then **"2. Create a drop (DRAFT)"**, then **"3. Publish the drop"**. A `401` means
     the token expired: make a new one. A `404` means `baseUrl` is wrong (the mini-app's address, or it ends in
     `/v1`).
6. Tell /pm when your first call worked: that closes this task's last check.

**One older gap the review found:** since staging went up (B28), it accepts very large requests without a sign-in
(production's front door refuses them; Render has none). Nothing is wrong yet, but a stranger could slow or crash a
free service with one big request. A short follow-up task, **B28b**, adds the limit; it is meant to be done before
the next demo with anyone outside the team.

**Two habits that keep it safe:** between work sessions you can **Suspend** `drop-staging-admin` (its Settings) and
**Resume** it when you need it; nobody can reach it while it is suspended. If a token ever leaks (pasted in a chat,
a shared Postman workspace, a screenshot), follow the runbook's "If a token leaks" steps: suspend first, then a new
key.
