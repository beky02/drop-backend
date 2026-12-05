# DROP staging on Render (B28)

This runbook takes the backend from this repo to a running Render staging. It covers:
- the first deploy, step by step, with the steps only the owner takes marked **Owner**;
- the smoke checklist;
- every later deploy, backups and rolling back;
- the move from the free plan to paid plans, with the day-30 database deadline;
- what differs from production.

The Blueprint is [`render.yaml`](../../render.yaml); the plan behind it is [`docs/tasks/B28/plan.md`](../tasks/B28/plan.md).

> **Data law: team testing and the demo only.** Render's Frankfurt region is outside Ethiopia (Proc.
> 1321/2024). Use team phone numbers and demo money only. Staging enforces the first: it sends login codes only
> to the numbers in `OTP_ALLOWED_NUMBERS` (any other number gets the usual answer, and no SMS and no record), and
> refuses to start without that list. Never invite real users, never load production data, and never switch
> `TOPUP_ENABLED` on here. Production moves to an in-country host (TDD §1.4). When the testing
> or the demo is over, delete the staging database (Render keeps no copy of a deleted database).

## What runs where

| Render resource | What it runs | Plan today | Paid plan, and when |
|---|---|---|---|
| `drop-staging-api` (web) | the mini-app's API (`API_SURFACE=public`: every `/v1/admin/*` path is 404) | free | `0.5c-512mb`, $7/month, before a demo (free sleeps after 15 min idle, then takes about a minute to wake) |
| `drop-staging-gateway` (web) | the live room, `wss://<gateway>/v1/live` | free | `0.5c-512mb`, $7/month, before a demo (sleeping closes every live socket) |
| `drop-staging-admin` (web) | the admin API (`API_SURFACE=admin`: every path but `/v1/admin/*` and `/healthz` is 404), at its own public URL (B28a) | free | `0.5c-512mb`, $7/month, only if waking it gets in the way (only you call it) |
| `drop-staging-worker` (background worker) | the drop engine and the arq worker (notices, crons) | `0.5c-512mb`, **$7/month** | already paid: workers have no free plan |
| `drop-staging-db` (Postgres 16) | the database | free (1 GB, **expires 30 days after creation**) | `0.1c-256mb`, $6/month + $0.30/GB, **before day 30** |
| `drop-staging-kv` (Key Value) | Redis: rate limits, live tickets, the outbox's pub/sub, the arq queue | free (25 MB, no persistence) | `256mb`, $10/month, before a demo |

What it costs: $7 a month from the first deploy, $13 a month once the database is paid, and $37 a month with
everything players use on paid plans for a demo ($44 with the admin service paid too; it can stay free). All of
it is in Frankfurt (Render's nearest region to Addis Ababa).

The three free web services share your workspace's free instance hours (750 a month). A free service uses hours
only while awake: it sleeps after 15 minutes without requests. If the hours run out, Render suspends the free
services until the month ends; moving the API and the gateway to paid plans (before a demo) avoids it.

How the pieces fit:
- **Migrations run in the worker's pre-deploy** (`python -m tools.render_launch predeploy`). It runs as the
  database's own user, `drop_migrator`. It checks the database is staging's, refuses to migrate while a drop
  runs or starts within 30 minutes (20 before B25d), then creates the app roles `drop_app` and `drop_readonly` (or sets their
  passwords again) and runs `alembic upgrade head`.
- **The worker's processes:** if the engine stops, the worker stops and Render restarts it. If arq stops (a Key
  Value restart ends it), only arq starts again, after a wait of up to 30 s; the engine keeps closing drops on
  time.
- **The API, the admin service and the gateway wait for it.** They start only once the database is at their
  code's migration, and wait up to 5 minutes. So deploy the worker first.
- **The admin API has its own public URL** (`drop-staging-admin`, B28a). You decided this on 4 Dec 2026, for
  staging only: there is no VPN, IP allowlist or TOTP sign-in in front of it, as production will have. **The admin
  token is the only thing that stops a stranger.** It answers only `/v1/admin/*` and `/healthz`; every other path
  is 404 there, and every `/v1/admin/*` path is 404 on the mini-app's API. Between work sessions you can
  **Suspend** it (its **Settings**) and **Resume** it when you need it: while suspended nobody reaches it, and
  scanners can't keep it awake and use up the free hours below.
- **Admin tokens are signed on your laptop**, with a staging key that never goes to Render. A token lasts at most
  an hour (15 minutes is the usual), and anyone holding it can use the admin API from anywhere until it expires.

## Before you start (Owner)

You need:
- **A Render account with two-factor authentication on** (Account settings → Security). The account holds the
  database, the secrets and the worker's Shell (which has the database owner's password), so its 2FA protects
  them.
- **A card on the account**, for the worker ($7/month).
- **A private Git repository** holding this code (GitHub, GitLab or Bitbucket; step 2). The code has never left
  the laptop: pushing it is your decision. Claude never pushes.
- **Your AfroMessage token**, and the two hourly SMS budgets you choose:
  - `SMS_HOURLY_BUDGET_LOGIN`: the most login codes sent in an hour, all numbers together;
  - `SMS_HOURLY_BUDGET_NOTICES`: the most notices (win, reminder) an hour.
  Pick numbers your AfroMessage balance can carry. A budget that is used up answers 503 until the hour turns.
- **The team's phone numbers** (`OTP_ALLOWED_NUMBERS`): only these get login codes. Write them comma-separated,
  in any usual form (`0911…`, `+251911…`). Adding someone later means editing it on both the API and the worker
  (**Environment**), then redeploying both.
- **drop-frontend's hosted address.** The mini-app is deployed on Vercel, not Render, at its production address
  `drop-frontend-gamma.vercel.app` (`render.yaml`). Use the production address, never a per-deploy preview URL
  (it changes every deploy), and keep it at most 30 characters (the code SMS). To change it, replace it everywhere
  in `render.yaml`, push, and redeploy the API, the gateway and the worker.
- **An SSH key on your laptop** is no longer needed (B28a: the admin API has its own URL). It only adds SSH
  access to the worker, as an alternative to the dashboard's **Shell** tab.

## First deploy

### 1. Check the deployment's own values in `render.yaml`

The `drop-staging` group's lines marked `OWNER` are this deployment's values. Each is checked when a process
starts: staging refuses `localhost`, private addresses and `http`.

| Setting | What to put | Where it comes from |
|---|---|---|
| `WEB_HOST` | drop-frontend's host, no scheme (`drop-frontend-gamma.vercel.app`) | drop-frontend's PM. At most the length the code SMS allows (the API says so at start). |
| `SHARE_HOST`, `SHARE_URL_TEMPLATE` | the same host, and `https://<SHARE_HOST>/d/{code}` | Staging has no share server; see "What is different from production" |
| `MEDIA_HOST` | the same host (a placeholder) | No delivery photo is published on staging. B23f decides where media lives. |
| `CORS_ORIGINS` | `https://<WEB_HOST>` | Only that origin's browser pages may call the API |
| `TERMS_URL_*`, `PRIVACY_URL_*` | drop-frontend's legal pages, https | drop-frontend |
| `SUPPORT_PHONE`, `SUPPORT_CALLS_FROM` | the support line players see, and the number the claims desk calls from (`+` and digits) | **You.** The file holds a placeholder (`+251900000000`); replace it. |
| `LIVE_WS_URL` | `wss://<the gateway's host>/v1/live` | Render's URL for `drop-staging-gateway`. Check it after step 4. |

Everything else in the group is set for staging and needs no change. The rest of `render.yaml`:
- `TELEBIRR_MODE=mock`: no telebirr sign-in is served on staging, and top-ups stay off.
- `TRUSTED_PROXY_IPS`: see step 7.
- Smaller database pools: the free database allows 100 connections.
- Webhook budgets clamped to one unverified body an hour.
- `generateValue` secrets: `AUTH_HASH_SECRET`, `RATE_LIMIT_KEY_SECRET` and the two app-role passwords. Render
  generates them and nobody needs to see them. The `drop_app` password and the API's two secrets are in the
  `drop-staging-private` group, which the gateway doesn't link: the gateway gets read-only database access and
  its own, unused secrets.

Commit the edit.

### 2. Put the code in a private repository (Owner)

On github.com: **New repository**, name it (e.g. `drop-backend`), set it to **Private**, and add no README. Then,
in this checkout:

```bash
git remote add origin git@github.com:<your-account>/drop-backend.git
```

```bash
git push -u origin main
```

`.gitignore` keeps `.env`, `tools/keys/` and every `*.pem` out of git. Check with `git status` that no key or
`.env` is staged before you push.

### 3. Make the staging keys (Owner)

```bash
make staging-secrets
```

It writes a fresh key set into `~/.drop-staging/keys`. That folder is outside the repo and only you can read it.
The tool prints file names only, never key material.
- `upload/`: five files for Render (step 5).
- `laptop-only/admin_es256.pem`: signs your staging admin tokens. **Never upload it.** Keep a copy in your
  password manager. If it is lost, run the tool again into a new folder and upload the new `admin_es256.pub`.

These are not the dev keys in `tools/keys/`: staging refuses those.

### 4. Create the services from the Blueprint (Owner)

1. Optional: in Render, **Account settings → SSH public keys → Add**, and paste `~/.ssh/id_ed25519.pub` (only
   for SSH into the worker; the dashboard's Shell works without it).
2. **New → Blueprint**, connect your Git provider, and pick the private repository. Render reads `render.yaml`.
   It lists 6 resources and 2 environment groups.
3. Render asks for the values marked `sync: false`, which are never in the file. Enter each one twice, once for
   `drop-staging-api` and once for `drop-staging-worker` (`drop-staging-admin` asks for none):
   - `AFROMESSAGE_TOKEN`: your token;
   - `SMS_HOURLY_BUDGET_LOGIN` and `SMS_HOURLY_BUDGET_NOTICES`: your numbers;
   - `OTP_ALLOWED_NUMBERS`: the team's phone numbers, comma-separated.
4. **Apply.** Render creates the database, the Key Value instance and the services, and starts a first deploy of
   each.

That first deploy is expected to fail: the secret files aren't uploaded yet. The logs say
`render_launch: secret files missing: … Upload them to the drop-staging-private group`.

**If Render rejects a plan name** (its plan names have changed before): pick the same size in the dashboard, and
change the `plan:` line in `render.yaml` to the name the dashboard shows.

Note each service's URL on its page. If Render added a suffix (for example
`drop-staging-gateway-x1y2.onrender.com`), change `LIVE_WS_URL` in `render.yaml`, commit and push. Render applies
the change to the group. The admin service's URL is the one Postman needs (its `baseUrl`, see
[From Postman](#from-postman)); nothing in `render.yaml` names it.

### 5. Upload the secret files (Owner)

Go to **Environment Groups → drop-staging-private → Secret Files → Add Secret File**. Add each file from
`~/.drop-staging/keys/upload/`. The name is exactly the file name, and the contents are the whole file:

| Secret file name | What it is |
|---|---|
| `jwt_es256.pem` | signs players' access tokens (the API) |
| `jwt_es256.pub` | checks them |
| `admin_es256.pub` | checks your staging admin tokens (only the public half) |
| `telebirr_merchant_private.pem` | our telebirr merchant key (telebirr is a later phase) |
| `telebirr_public.pem` | a stand-in for telebirr's key, so that no notify can verify on staging |

Render serves them at `/etc/secrets/<name>`. The group is linked to the API, the admin service and the worker,
not to the gateway.

### 6. Deploy in order (Owner)

1. **`drop-staging-worker` → Manual Deploy → Deploy latest commit.** Its pre-deploy log should read:
   - `created drop_app`
   - `created drop_readonly`
   - `migrating to <head>`
   - `database at <head>`

   Then the worker's log shows `started engine`, `started arq` and `engine_leader_acquired`.
2. **`drop-staging-gateway` → Manual Deploy.** Its log shows `database ready for <head>`, then uvicorn.
3. **`drop-staging-api` → Manual Deploy.** Same.
4. **`drop-staging-admin` → Manual Deploy.** Same, and its first line from the app is `api_started` with
   `surface: admin`.

A fresh database has no drops, so the between-drops rules of the later-deploy section don't apply here. B20c's
break count is 0 on a fresh database, so there is nothing to check.

**If the pre-deploy says the database user can't create roles**, stop. Don't work around it by running the app
as `drop_migrator`: the app would then own the tables and could rewrite the append-only ones. Ask in the project
(the follow-up is to create the two roles from Render's dashboard and grant them by hand).

### 7. Check the client address (Owner, once)

The API takes each phone's address from `X-Forwarded-For`, but only through the proxies listed in
`TRUSTED_PROXY_IPS`. This feeds the per-address rate limits and the login code caps. The list holds Render's
private network (`10.0.0.0/8`) and Cloudflare's published ranges. That matches what Render users report: Render
sits behind Cloudflare. Render's docs don't describe the chain, so check it once:

1. **New → Web Service**, from the same repository. Choose Docker, **Free**, region **Frankfurt**, and Docker
   command `python -m tools.render_probe`. Create it.
2. Open its URL on the laptop, then on a phone **on mobile data**. Each page shows `derived`. Compare it with that
   device's own public address (search "what is my IP" on the same device).
3. Check that a forged header doesn't win:
   ```bash
   curl -s -H 'X-Forwarded-For: 203.0.113.9' https://<probe>.onrender.com/
   ```
   `derived` must be your own address, not `203.0.113.9`.
4. **Both match:** the list is right. Delete the probe service. (After an hour it answers 410 and shows
   nothing, but it keeps running until you delete it.)
5. **`derived` is an address starting with `104.`, `172.6`, `162.15` or `2a06:` (a Cloudflare edge), a `10.`
   address, or `203.0.113.9`:** the chain differs from what users report. Send the page's JSON to the project (it
   holds only your own addresses), and delete the service.

The team-number list leaves one small thing open too: a number on the list answers a little more slowly (it
waits for AfroMessage), so someone timing the answers could tell a team number from another, and each such try
sends that teammate a real code. The per-number caps bound it.

What the proxy list leaves open: someone who sends requests through a Cloudflare Worker reaches Render from a
Cloudflare address, so they can choose the address the API sees. That lets them dodge the per-address limits, or
spend someone else's: for example, forge a carrier's shared address and use up its code requests, so the team
can't get codes for a while. The per-number caps, the team-number list and the hourly SMS budgets still hold.
If that happens during a demo, ask the project: the follow-up is to read Cloudflare's `CF-Connecting-IP`
instead.

## Smoke checklist

Replace the hosts with your services' URLs.

- [ ] `curl -s https://drop-staging-api.onrender.com/healthz` → `200`.
- [ ] `curl -s https://drop-staging-api.onrender.com/v1/config`: JSON with `money.demo: true`, and the links and
      support numbers you set.
- [ ] `curl -s -o /dev/null -w '%{http_code}\n' https://drop-staging-api.onrender.com/v1/admin/drops` → `404`.
      The public surface serves no admin route.
- [ ] `curl -s https://drop-staging-gateway.onrender.com/healthz` → `200`; the same for `/livez` (Render's
      health check since B30) and `/readyz` (the gateway's self-probe passes: Key Value and the database answer).
- [ ] **The admin API at its URL** (B28a). Copy the URL from the top of `drop-staging-admin`'s page, exactly.
      **Never type the name from memory:** Render adds a suffix when a name is taken (the API got `-n5km`), so
      the plain name may be someone else's service, and your token would go to them. A free service that slept
      takes about a minute to answer the first call. Keep the URL in a variable (paste it in place of `<…>`):

  ```bash
  ADMIN_URL='https://<the host on drop-staging-admin's page>'
  ```

  ```bash
  curl -s "$ADMIN_URL/healthz"
  ```

  `{"status":"ok"}`. Without a token, an admin call answers `401`, and any other path `404`:

  ```bash
  curl -s -o /dev/null -w '%{http_code}\n' "$ADMIN_URL/v1/admin/drops"
  ```

  ```bash
  curl -s -o /dev/null -w '%{http_code}\n' "$ADMIN_URL/v1/config"
  ```

  With a token from your laptop (the header goes in on stdin, so the token isn't on curl's command line):

  ```bash
  TOKEN=$(make -s staging-admin-token ROLE=OPS)
  ```

  ```bash
  printf 'Authorization: Bearer %s\n' "$TOKEN" | curl -s -H @- "$ADMIN_URL/v1/admin/drops"
  ```

  The answer is `200` with a list. Then `unset TOKEN`.
- [ ] **The migrator's credentials are only in the pre-deploy.** In the worker's **Shell**:

  ```bash
  tr '\0' '\n' </proc/1/environ | grep -c MIGRATOR
  ```

  It must print `0`. The processes run without them; your Shell session has them, as the service does. If it
  prints more, Render runs something of its own as PID 1 with the full environment: tell the project, and keep
  the worker's Shell to yourself until it's fixed.
- [ ] **A real code SMS.** In drop-frontend's hosted app, sign in with a team phone number. The code arrives by
      SMS from AfroMessage. Sign-up credits demo money (`SIGNUP_TEST_CREDIT_SANTIM`).
- [ ] **Only team numbers.** Ask for a code for a number not on the list (a teammate's spare SIM, or any number
      that isn't on it). The app shows "code sent", but no SMS arrives, and the API's log says
      `auth.otp_request` `NOT_LISTED`.
- [ ] **The live room.** In the app, open a drop. It gets a ticket from `POST /v1/live/ticket` and connects to
      `wss://<gateway>/v1/live`. Wake the gateway first if it slept: open its `/healthz`.
- [ ] **A demo drop from start to close.**
  1. Add a product and a drop: from Postman (B29, see [From Postman](#from-postman)), or in the worker's
     **Shell** (`tools/staging_drops.py`), below. In the Shell the product goes in as the database's owner; the
     drop goes through the admin API, with the default terms, and is published. It starts 6 minutes later by
     default (B25e; `--start-in` takes 3 or more): the server's start lead is the floor, 1 minute on staging
     (render.yaml's `MIN_START_LEAD_S` on `drop-staging-admin`; production keeps 15 minutes). If the admin service
     still runs code from before B25e, the tool prints its 422 ("at least 15 minutes"): use `--start-in 20` until
     it is deployed.
     ```bash
     python -m tools.staging_drops product --name "Galaxy A17" --cost-etb 33000 --image https://<an image URL>
     ```
     It prints the product's id. On the laptop, make a token (`make -s staging-admin-token ROLE=OPS`), then in the
     Shell read it without echoing it (paste, then Enter):
     ```bash
     read -rs TOKEN && export TOKEN
     ```
     Tell the tool where the admin API is (B28a: the URL at the top of `drop-staging-admin`'s page, copied
     exactly, never typed from memory; https only):
     ```bash
     export ADMIN_API_URL='https://<the host on drop-staging-admin's page>'
     ```
     ```bash
     python -m tools.staging_drops drop --product <the id> --start-in 6
     ```
     ```bash
     python -m tools.staging_drops list
     ```
     Since B25a (contract 0.13.34) a drop starts at its time however many joined: no funding gate postpones it.
     Since B26c (contract 0.13.36) the tool sends each phase's `kind` and has no `--min-registrations` (admin
     create refuses `minRegistrations` and `maxDurationS`): deploy the tool and the server together. Before B25a
     was deployed, drops with too few players 30 minutes before their start were postponed; those stay POSTPONED.
  2. Switch paid bidding on for demo money, in the worker's **Shell**:
     ```bash
     python -m tools.render_launch flag on PAID_BIDDING_ENABLED --note "team test 1"
     ```
     It works on staging only, as the database's owner. It refuses `TOPUP_ENABLED` (telebirr is a later phase)
     and `FREE_TOKENS_ENABLED` (locked off). Switch it off the same way with `flag off`.
  3. Two team phones join, bid, and watch the clock. The engine closes the drop at its deadline, and the results
     show the winner.

## From Postman

B29: the admin API adds catalogue products, so a product and its drop can be made from Postman on the laptop,
without the worker's Shell. B28a: Postman calls the admin service at its own URL, with a token. No tunnel. The
mini-app's API answers `404` to every `/v1/admin/*` path; the admin service answers only those (and `/healthz`).

1. **Find the admin URL:** in Render, open `drop-staging-admin`; its URL is at the top of the page. Copy it
   from there, exactly. **Never type the name from memory:** Render adds a suffix when a name is taken (the API
   got `-n5km`), so the plain name may be someone else's service, and every request would hand them your token.
   If the service slept (15 minutes without calls), the first request takes about a minute; open
   `<admin URL>/healthz` in a browser first to wake it. If you suspended it (below), **Resume** it first.
2. **Sign a token on the laptop** (15 minutes here; at most 1 hour; the key never leaves
   `~/.drop-staging/keys/laptop-only`):
   ```bash
   make -s staging-admin-token ROLE=OPS TTL=900
   ```
   Keep it in Postman's **Vault** (local and encrypted, never synced) and set the collection's `adminToken` to
   `{{vault:drop-staging-admin-token}}`; or paste it into `adminToken`'s current value only (a secret-typed
   variable). Never put it in a shared workspace or an exported file. Signed in to Postman, the history syncs to
   Postman's cloud as you send: if Postman signed out (its lightweight API client) does what you need, use it;
   otherwise clear the history and the console after each session. Make a new token when calls answer `401`. The
   token is the only thing in front of the admin API: whoever has it can call it from anywhere until it expires,
   so keep the TTL short.
3. **Import the collection** `docs/postman/drop-staging-admin.postman_collection.json` (File → Import; re-import
   it after B28a: the old one points at the tunnel). It holds no token or key. Its variables: `baseUrl`
   (`https://set-admin-url-from-render.invalid`, a placeholder: **set it to the admin URL from step 1**, in the
   collection's **Variables** tab, with no `/` at the end and no `/v1`; until you do, every request stops before
   it is sent with "Set baseUrl to the URL on drop-staging-admin's Render page"), `adminToken`, `productId`,
   `dropId`. Every
   request sends `Authorization: Bearer {{adminToken}}`; every write sends `Idempotency-Key: {{$guid}}`, a fresh
   UUID per send. To retry a request that timed out without making a second product or drop, send it again with
   the same key: set the header to the UUID of the first try instead of `{{$guid}}`.
4. **Add a product:** `POST {{baseUrl}}/v1/admin/products` (replace the example's image URL first). Required: `name` (1–120 characters), `condition`
   (NEW, USED, REFURBISHED), `category` (PHONE, TV, APPLIANCE, AIRTIME, OTHER), `costSantim` (integer santim:
   ETB 33,000 = `3300000`), `images` (1–10 https URLs; the first is the main image). Optional: `specs` (a flat map
   of strings), `referencePriceSantim`, `referenceSource`, `retailerReference`, `imageSmall` / `imageMedium`
   (160 px and 720 px WebP, https), `warranty`, `deliveryTerms`, `stock` (default 1). The texts users see take no
   phone numbers, emails, links or long digit runs (`422`). `201` carries the product's `id`: the collection's
   test script saves it as `productId`. Products are never changed or removed through the API: for a mistake,
   add a new one. `GET {{baseUrl}}/v1/admin/products` lists them, newest first. **A business kit** (B33): the
   request "1b. Add a business kit (instead of 1)": `kind` `KIT` with 2–12 `items` (`{qty, name}`, qty 1–99,
   names as a product name's), `referencePriceSantim` the whole kit's value, a category such as GAMING, BARBER,
   CAFE, JUICE or TAILORING (the five B33 added to the list above). Its drop is made as any drop's (step 5); it
   shows in the app's kits row (`GET /drops?kind=kit`).
5. **Create the drop:** `POST {{baseUrl}}/v1/admin/drops` with the default terms in the collection's body
   (`GET /config` `defaultDrop`). Set `startAt` at least the server's start lead ahead (B25e: 1 minute on
   staging, render.yaml's `MIN_START_LEAD_S` on `drop-staging-admin`; 15 minutes in production and wherever it
   isn't set) and `registrationOpensAt` before it (now is fine), both UTC with milliseconds, e.g.
   `2026-12-02T15:00:00.000Z`. The collection's pre-request script fills `{{startAt}}` (**`startInMinutes`**
   from now: 6 by default, so the drop starts about 5 minutes after you publish it; change it in the collection's
   **Variables**) and `{{registrationOpensAt}}` (now) at each send; for another start, type the time in the body
   instead of `{{startAt}}`. Re-import the collection after B25e (or edit the create's pre-request script). A
   start the server finds too soon answers `422` `guardrail.start_too_soon`, and its `detail` names the lead
   ("at least 1 minute away"). **A short drop sends no 15-minute reminder SMS and no "starting soon" inbox
   row to anyone who joins after you publish it:** both go once, as their window opens 15 minutes before the
   start, to who has joined by then (a drop published less than 10 minutes ahead gets none at all). To test them,
   set `startInMinutes` to 20 or more, publish at once, and have the testers join before the last 15 minutes.
   `201` is a
   DRAFT; the test script saves `dropId`. It starts at its time however many joined (no funding gate since B25a).
   Since B26c (contract 0.13.36) every phase in the body has its `kind` and the body has no `maxDurationS` or
   `minRegistrations` (both refused, 422): **re-import the collection after that deploy**, a saved old request
   answers 422. A DRAFT made before it with 6–8 phases or a reset above an hour can't be published (422
   `guardrail.phases_length` / `guardrail.reset_too_long`): create it again.
6. **Publish it:** `POST {{baseUrl}}/v1/admin/drops/{{dropId}}/publish` with `{"reason": "team test"}` (5–500
   characters, no personal data: it goes into the audit log). `200` and users see it.

`403` means the token's role can't do that (ADMIN or OPS create; FINANCE and COMPLIANCE only list). `503` with
`Retry-After`: the same key's first request is still running; send it again with the same key.
`PRODUCT_IMAGE_HOSTS` on staging (render.yaml's `drop-staging` group) lists the same hosts as drop-frontend's
CSP `DROP_IMAGE_ORIGINS`: change both together (drop-frontend's side needs a Vercel redeploy). A product photo on
any other host is refused with `422 product.image_host`. Production requires the CDN's hosts, DROP-owned only
(never a host shared between a provider's customers).

## Every later deploy

1. **Between drops.** No drop LIVE or PAUSED, and none SCHEDULED to start within 30 minutes. Migrations 0016,
   0020 and 0021 (5 minutes), 0023 (20 minutes) and 0024 (30 minutes) refuse otherwise (55006). The pre-deploy also stops first
   with `deploy between drops (docs/runbooks/render-staging.md)` when a migration is pending.
2. **Back up first:**
   - on a paid database: Render's point-in-time recovery (3 days on a Hobby workspace), or **Export** on the
     database's page (kept 7 days);
   - on the free database: no backups. Add your current address to the database's **Access Control**. Then,
     with the host from the database's **Connect** menu (external), and its password read without echoing it:
     ```bash
     mkdir -p ~/.drop-staging/backups && chmod 700 ~/.drop-staging/backups
     ```
     ```bash
     read -rs PGPASSWORD && export PGPASSWORD
     ```
     ```bash
     (umask 077; PGSSLMODE=require pg_dump -h <external host> -U drop_migrator -d drop -n public --no-owner -Fc -f ~/.drop-staging/backups/drop-staging-$(date +%F).dump)
     ```
     Then `unset PGPASSWORD` and remove your address again (the Blueprint keeps the list empty). The dump holds
     team phone numbers: keep it out of this checkout (`.gitignore` refuses `*.dump` anyway).
3. **Push**, then deploy **the worker, then the gateway, then the API and the admin service**: Manual Deploy on
   each, waiting for
   **Live**. A release's own deploy note wins over this order (step 4). The API and the gateway wait up to
   5 minutes for the worker's migration. If they're deployed first, they fail without replacing the running
   version. Once the worker is **Live**, watch its log for a minute: no `arq exited`. If arq can't start, the
   worker gives up after five tries (about half a minute) and the deploy fails, so Render keeps the old one.
   **The admin service** (B28a) deploys like the API, after the worker.
4. **The migrations' own rules** (BACKLOG §3), once there is data:
   - **0016** (B26a), **0020** (B21f), **0021** (B22e): between drops, then the server. To undo: the code first,
     then the migration, between drops. After a failed 0021 downgrade, see its docstring for the index.
   - **0017** (B23d): migrate, then the server.
   - **0022** (B23c): `MEDIA_HOST` is set (staging refuses to start without it). Migrate outside a drop's closing
     window: 0022 waits at most 2 s for `awards`, and on 55P03 you retry. Then the API.
   - **0023** (B25, admin postpone): no drop LIVE or PAUSED, and none starting within 20 minutes. Migrate, then
     the worker and the gateway together, then the API. After the first postpone, a rollback is a forward fix
     only: 0023's downgrade refuses.
   - **B29** (admin products, contract 0.13.33): no migration. Deploy the worker (its admin API serves the
     route; since B28a, the admin service); the API and the gateway don't change. Since 3 Dec 2026 render.yaml
     sets `PRODUCT_IMAGE_HOSTS`
     (`cms.smcyberzone.com,www.samsungplaza.com.np`, the same hosts as drop-frontend's CSP).
   - **B25a** (no funding gate, contract 0.13.34): no migration. The engine runs in the worker (with arq; the
     admin API too before B28a), so the worker goes first: deploy it between drops, with no drop starting within
     30 minutes (an
     old engine still gates a drop at T−30 until the new worker leads). **Create, publish or postpone nothing**
     until the new worker's log shows `engine_leader_acquired`: while the old instance still leads, a drop
     published 15–30 minutes ahead, or just postponed, would be gated at once and its entries refunded. Then
     the gateway and the API, in any order (neither changes behaviour). Drops already POSTPONED stay POSTPONED.
     **Rolling the worker back past B25a turns the gate back on** for every SCHEDULED drop made or postponed
     since (nothing writes `funding_checked_at` any more). Prefer a fix forward; if you must roll back, first
     mark them as passed, as the database's owner (psql as in "Back up first" above), then roll back:
     ```sql
     UPDATE drops SET funding_checked_at = date_trunc('milliseconds', clock_timestamp())
     WHERE status = 'SCHEDULED' AND funding_checked_at IS NULL;
     ```
     B25a's code reads that column only for POSTPONED drops (My drops, the reports), so it changes nothing else.
   - **B30** (the gateway's stuck socket path): no migration, no contract change. render.yaml now points the
     gateway's health check at `/livez` (and pins the worker's `maxShutdownDelaySeconds: 30`). Order matters:
     **deploy the gateway's new code first** (between drops: a deploy closes every live socket), check
     `curl -s https://<gateway>/livez` → `{"status":"ok"}`, **then sync the Blueprint, between drops too** (the
     worker's new `maxShutdownDelaySeconds` may redeploy it, and the engine with it). The other way round,
     the old gateway answers `/livez` with 404 and Render restarts it every minute. **Rolling the gateway back
     past B30:** set its health check path back to `/healthz` first (the service's **Settings**, or the
     Blueprint), for the same reason.
   - **0024** (B25d: only a cancel refunds, in the database; no contract change). A worker older than B25a, on
     0024, can neither gate an under-minimum drop nor **start** it (its start runs the gate first): both are
     refused, its tick fails and retries, nothing is written, and the drop stays SCHEDULED past its start until
     a B25a worker leads. So:
     1. **Before the deploy**, as the database's owner (psql as in "Back up first"), this must print `0 | 0 | 0`
        (old POSTPONED drops gave every entry back, which nothing in the app could do after 0024; every entry
        fee and bid fee names its drop and bid, which a cancel's refund needs after 0024). Anything else: stop
        and ask in the project (the only repair after 0024 is the migrator with
        `ledger_entries_refund_needs_cancel` off for one reviewed transaction).
        ```sql
        SELECT
          (SELECT count(*) FROM registrations g JOIN drops d ON d.id = g.drop_id
            WHERE d.status = 'POSTPONED' AND g.status <> 'REFUNDED') AS stranded_entries,
          (SELECT count(*) FROM registrations g JOIN ledger_entries l ON l.id = g.entry_ledger_entry_id
            WHERE l.ref_id <> g.drop_id) AS entry_fee_ref,
          (SELECT count(*) FROM bids b JOIN ledger_entries l ON l.id = b.ledger_entry_id
            WHERE l.ref_id <> b.id) AS bid_fee_ref;
        ```
     2. **Deploy between drops**, none starting within 30 minutes (0024 and the pre-deploy refuse otherwise).
        The pre-deploy migrates while the old worker still runs. In one push with B25a (the pending B29 + B25a
        + B30 + B31 redeploy) that is enough: the new worker leads within minutes, before any drop that reached
        T−30 meanwhile starts (the old gate's refusals are only log noise). To have B25a lead first anyway,
        deploy B25a's merge commit (`444bb93`) first (Manual Deploy, a specific commit), then the head.
     3. **If the worker's deploy fails** after its pre-deploy applied 0024 (Render keeps the old worker), run
        B25a's SQL above (`UPDATE drops SET funding_checked_at …`) at once, and again for any drop created
        while the old worker leads: the old gate then skips them and the old start starts them. Then fix
        forward.
     4. 0024 holds `ledger_entries` for milliseconds (`CREATE TRIGGER`) and waits at most 2 s for it: every
        ledger writer waits meanwhile (bids, joins, refunds, the webhook's top-up credits, sign-up demo
        credits, admin adjustments). On 55P03, retry. Nothing reads 0024: the API and the gateway in any order.
     5. **Rolling the worker back past B25a** needs 0024 undone first (a project decision: step 5; its
        downgrade refuses only while a drop is LIVE or PAUSED and loses nothing), or B25a's SQL meanwhile. To
        anything from B25a on, roll back freely.
   - **B28a** (the admin API at its own URL, contract 0.13.39; no migration), once:
     1. Push, then **Blueprints → your Blueprint → Manual Sync** (or the sync Render offers): it creates
        `drop-staging-admin` and links both groups to it, the private group's secret files included. Its first
        deploy waits for the database like the API's; nothing else changes.
     2. Check it: `curl -s https://<admin URL>/healthz` → `{"status":"ok"}` (the smoke checklist's admin item).
        If its log says `secret files missing`, the files didn't reach it: check on the `drop-staging-private`
        group's page that `drop-staging-admin` is among the services it is linked to, then deploy it again.
     3. Set Postman's `baseUrl` to its URL ([From Postman](#from-postman), step 3).
     4. **Deploy the worker, between drops** (no drop LIVE or PAUSED, none starting within 30 minutes: its engine
        restarts). The new worker no longer runs the admin API on its loopback; until it is deployed, the old
        loopback one keeps answering through the tunnel, which does no harm.
     5. If you use `tools/staging_drops.py drop` or `list` in the worker's Shell: `export ADMIN_API_URL=<admin
        URL>` first (the smoke checklist's demo drop).
   - **B25e** (a short start lead for test drops, contract 0.13.40; no migration), once:
     1. Push, then **Blueprints → your Blueprint → Manual Sync**: it adds `MIN_START_LEAD_S=60` to
        `drop-staging-admin` only (not to a group, so no other service changes).
     2. **Deploy `drop-staging-admin`** (Manual Deploy → Deploy latest commit), if the sync didn't already. It
        moves no drop and holds no socket, so any time is fine. Its log: start-up as usual.
     3. Postman: re-import `docs/postman/drop-staging-admin.postman_collection.json` (keep `baseUrl` and the
        token), or edit the create's pre-request script by hand. Then **2. Create a drop** and **3. Publish it**
        within 5 minutes: the drop starts 6 minutes after the create.
     4. The worker and the gateway need nothing now; they take this code at their next deploy (between drops, as
        always). `tools/staging_drops.py`'s new default (6 minutes) arrives with the worker.
     5. **With 5-minute drops, the deploy rule needs care:** "none starting within 30 minutes" can stop being true
        a minute after you checked. Make no test drop while you deploy the worker or the gateway.
   - Every later migration: read its task's report for the deploy note before you deploy.
5. **Rolling back:** each service's **Events** page has **Rollback** to an earlier deploy. Roll back the code,
   never the database. Older code runs on a newer schema: the API and the gateway start when the database is
   ahead of them, and the worker's pre-deploy migrates nothing then (`newer than this code: a code rollback`). A
   downgrade by hand is a decision for the project, not a step of this runbook. If one is ever made, clear the
   database's schema mark after it as the migrator (`COMMENT ON DATABASE drop IS NULL`) and deploy the worker
   again, or newer code would start on the older schema.

## From free to paid

| When | What | How |
|---|---|---|
| **Before day 30 after the database was created** (the date is on its page). After day 30 it is unreachable; 14 days later Render deletes it with its data. | `drop-staging-db` → `0.1c-256mb` ($6/month) | Back up (step 2 above). On the database's page: **Change instance type**. Then set `plan: 0.1c-256mb` in `render.yaml`, commit and push, so the Blueprint matches. |
| Before a demo | `drop-staging-api` and `drop-staging-gateway` → `0.5c-512mb` ($7/month each) | Change `plan:` in `render.yaml`, push; or change it on each service's **Settings**, then update the file. |
| Only if waking it gets in the way | `drop-staging-admin` → `0.5c-512mb` ($7/month) | Same. Players never call it, so it can stay free for a demo. |
| Before a demo | `drop-staging-kv` → `256mb` ($10/month) | Same. Upgrading a free Key Value instance empties it. That loses only rate-limit windows, live tickets and queued jobs, which the crons queue again. Do it between drops. |
| Paid worker | already `0.5c-512mb` | Watch its memory on the **Metrics** tab: two processes share 512 MB (the engine and arq). If it restarts with out-of-memory, move it to `1c-2g`. |

## Rotating secrets

Rotate **between drops**: the processes still running hold the old values until each is deployed again.

- **The app-role passwords:** `DROP_APP_DB_PASSWORD` is in the `drop-staging-private` group,
  `DROP_READONLY_DB_PASSWORD` in `drop-staging`. **Generate** a new value. Then deploy the worker: its pre-deploy
  sets the new passwords. Then the gateway, then the API and the admin service.
- **`AUTH_HASH_SECRET`** (in `drop-staging-private`): rotating it voids every live login code and sign-up token.
  **`RATE_LIMIT_KEY_SECRET`** (same group): rotating it only resets the rate-limit windows. Redeploy the API, the
  admin service and the worker after either. The gateway's own copies are never used.
- **The keys:** make a new set in a new empty folder (`make staging-secrets` has no folder option):
  `uv run python -m tools.staging_secrets --dir ~/.drop-staging/keys-<date>`. Replace the five secret files and
  redeploy the API, the admin service and the worker; sign admin tokens with the new key from then on
  (`make -s staging-admin-token ROLE=OPS KEY=~/.drop-staging/keys-<date>/laptop-only/admin_es256.pem`). Players' access tokens stop working (they last
  15 minutes); the app
  refreshes them.
- **An admin token** lives at most an hour (`ADMIN_TOKEN_MAX_TTL_S=3600`), 15 minutes by default. Keep it in a
  shell variable, never in a file, a chat or a ticket. A second admin, for two-admin approvals, signs with
  `--sub <their uuid>`:

  ```bash
  uv run python -m tools.staging_admin_token --role ADMIN --sub <uuid>
  ```

  **If a token leaks** (pasted somewhere, a shared Postman workspace, a screenshot), it works from anywhere until
  it expires (B28a: no VPN or allowlist). Stop it at once, then end every admin token:
  1. **Suspend `drop-staging-admin`** (its **Settings → Suspend**): no admin call gets through from then on. Players
     don't notice (the mini-app never calls it).
     Only one short token leaked, and the laptop key itself is safe? Staying suspended until that token's expiry
     has passed (15 minutes usually, at most an hour) closes it too, with no new key: then **Resume**, and skip to
     step 5. Otherwise go on.
  2. Make a new key set in a new empty folder:

     ```bash
     uv run python -m tools.staging_secrets --dir ~/.drop-staging/keys-<date>
     ```

  3. In `drop-staging-private`'s **Secret Files**, replace only `admin_es256.pub` with the new folder's
     `upload/admin_es256.pub`. Then **Resume** `drop-staging-admin` and **Manual Deploy** it (it is the only service
     that serves admin routes). Until that deploy is **Live**, the resumed instance may still trust the old key:
     once it is, check that a token signed with the old key answers `401`.
  4. Sign new tokens with the new key:

     ```bash
     make -s staging-admin-token ROLE=OPS TTL=900 KEY=~/.drop-staging/keys-<date>/laptop-only/admin_es256.pem
     ```

  5. Tell the project when the leak happened: the database's `audit_log` lists every admin change with its time
     (every laptop token carries the same admin id, so the times are what tell yours from another's).

## Troubleshooting

| You see | Do |
|---|---|
| `render_launch: secret files missing: …` | Step 5, then deploy that service again |
| `secret files this user can't read` | The image's user must be in group 1000 (the `Dockerfile` says so). Rebuild from a commit that has it. |
| The API or the gateway: `waiting for the worker's pre-deploy: database behind` (or `unmarked`, `unreachable`), then a failed deploy | Deploy the worker first and wait for **Live**, then deploy that service again |
| The pre-deploy: `deploy between drops` | Wait until no drop is LIVE, PAUSED or about to start, then deploy again |
| The pre-deploy: `can't create roles (no CREATEROLE)` | Stop (step 6) |
| The pre-deploy: `the database is at …, which this code doesn't know` | Deploy the code that has that migration; never downgrade |
| The worker restarts again and again: `stopping: engine exited with …` | The engine's own log lines just above say why. Drops don't close while the engine is down. |
| The worker logs `arq exited with …: starting it again in … s` | Usually Key Value restarting: arq comes back by itself, with waits up to 30 s, and the engine keeps closing drops meanwhile. If it never comes back, check Key Value's page. |
| The worker stops: `arq exited with …, 5 times in a row` | Right after a deploy: that code's arq can't start; the deploy failed and the old worker runs on. Read the lines above it, and roll back or fix the code. Otherwise: Key Value has been down over half a minute; Render restarts the worker. |
| The gateway refuses to start: `LIVE_WS_URL names …, but this gateway is …` | Render gave the gateway another address: set `LIVE_WS_URL` in `render.yaml` to the one it names, push, deploy the gateway, then the API |
| Someone not on the team says they asked for a code and none came | As designed: only `OTP_ALLOWED_NUMBERS` get codes. Add them (Before you start). |
| Login codes don't arrive: 503 with a long `Retry-After` | An hourly SMS budget is spent. Wait for the hour, or raise the budget on both the API and the worker. |
| The live room drops after a quiet spell | The free gateway slept: open its `/healthz`, or move it to a paid plan (above). In its log, a sleep is a plain "Shutting down" 15 or more minutes after its last socket, with no `live_stuck` since its start and no deploy in **Events**. Waking takes up to about a minute (on 4 Dec 2026 the new process served 39 s after the old one stopped, B30a). |
| **The live room shows "offline"** (sockets open, no countdown) or keeps reconnecting | Check the gateway: `curl -s -w ' %{http_code}\n' https://<gateway>/readyz`, then the same for `/livez` (B30). **Both 200:** the gateway serves. Look for `live_loop_stalled` in its log. It means the gateway itself was held up (`max_ms` says for how long). Check **Metrics**' CPU for that minute: at the free plan's 0.1 limit, a paid instance helps (**From free to paid**, the owner's call); otherwise note the times and `max_ms` for a code task. None was seen in 2 h 12 min of uptime on 4 Dec 2026, through three drops (B30a). Slow pongs of 1–3 s (in a player's `?livelog=1` log) with no such line are delays outside the gateway: the player's device or network, Cloudflare, or Render's proxy. The app may show "reconnecting" for a second or two, and nothing on our side fixes that, so don't restart. Then look at the client's side. **`/readyz` 503, `/livez` 200:** Key Value or the database is failing and the gateway is riding it out; sockets get 1013 and clients reconnect by themselves. The log's `live_probe_failed` names the step: `feed` or `tickets` → Key Value's page; `database` → the database's page. Don't restart: it can't help. **`/livez` 503** (`live_stuck` in the log): no probe has passed for 30 s; Render restarts the gateway by itself about a minute later. If it hasn't within 2 minutes and Key Value and the database are both available, **Manual Deploy → Restart service**. **Before any restart, capture the spell:** note the time, then run `curl -s -o /dev/null -w '%{http_code} %{time_total}s\n' https://<gateway>/healthz` (and `/readyz`, `/livez`), then `curl -sS -i -N --max-time 15 -H 'Connection: Upgrade' -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' -H 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==' https://<gateway>/v1/live` (no ticket: a healthy gateway answers `101` and then a close frame at once; write down whether the 101 came, how long it took, and whether anything followed). Then save the gateway's log for the spell (its **Logs** page) and a screenshot of **Metrics** (CPU) into a file outside the repo. Other lines: `live_read_timeout` (a database read given up after 10 s, its sockets closed 1013), `live_feed_down` / `live_feed_lost` (Key Value). |
| `paid_play.*` or `FLAG_OFF` on joins and bids | `PAID_BIDDING_ENABLED` is off (smoke checklist, the demo drop) |
| Postman: every admin call `401` | The token expired (make a new one), was signed for another role or key, or `adminToken` isn't set. A `404` instead: `baseUrl` points at the mini-app's API, or ends in `/v1` (it is the bare admin URL) |
| Postman: the first admin call hangs for about a minute | The free admin service slept after 15 minutes without calls; it answers once awake. Open `<admin URL>/healthz` first. |
| The admin service's log: ``API_SURFACE='public' from Render ignored: `admin` serves 'admin'`` | Harmless: the launcher keeps it on the admin surface. It means the service's own `API_SURFACE=admin` didn't win over the group's; tell the project. |

## Keep off on staging

- **Sentry and traces** (`SENTRY_DSN`, `OTEL_EXPORTER_OTLP_ENDPOINT`): leave them unset until BACKLOG's scrubbing
  row is fixed. Request query strings could carry a phone number to a third party.
- **`TOPUP_ENABLED`**: telebirr is a later phase. The flag tool refuses it.
- **Real users and real money.** See the data-law note at the top.
- **The API's `/docs` and `/openapi.json`** are public on staging, as in dev, and list every route (admin ones
  included; they answer 404 here). The admin service answers 404 to both. Nothing secret is in them, but a BACKLOG
  row asks to turn them off outside dev.

## What is different from production

| Production design | Staging on Render | Why it is acceptable here |
|---|---|---|
| An admin ingress behind a VPN or an IP allowlist, then a TOTP identity proxy that issues the tokens (ADR-010, `infra/README.md`) | The admin API at its own public URL (`drop-staging-admin`, B28a), with no VPN, allowlist or TOTP proxy. Tokens signed on your laptop with a staging-only key, at most an hour. | Your decision of 4 Dec 2026, for staging only: the token is the only guard. Staging holds team numbers and demo money only. The admin ingress and the TOTP proxy remain production requirements. |
| An nginx public ingress: the path allowlist, encoded-path refusal, body limits, the share host's server, the read timeout, per-address socket caps (`infra/deploy/nginx/`) | Render's proxy behind Cloudflare. The API's own `API_SURFACE=public` (404 to every admin path, any spelling), `AdminPathGuard` and rate limits. **The API caps request bodies itself** (B28b, contract 0.13.42), at nginx's numbers: 413 `VALIDATION` over 16 KiB on `drop-staging-api` and over 128 KiB on `drop-staging-admin`, before any token is read. A body sent without a `Content-Length` is read only up to the cap. The webhook keeps its own 8 KiB rule (400). The settings are `PUBLIC_MAX_BODY_BYTES` and `ADMIN_MAX_BODY_BYTES`: their defaults, and the only values staging accepts. | Team traffic only. **Share links (`https://<SHARE_HOST>/d/<code>`) don't open on staging**: nothing serves `/d/` there until drop-frontend's host forwards it to `/v1/share/<code>`. |
| Redis with per-client credentials, and `arq:*` denied to every client but the worker | One private Key Value instance on Render's private network, shared credentials | Not reachable from outside Render (`ipAllowList: []`) |
| A synchronous Postgres replica and failover (TDD §1.4); `log_error_verbosity = terse`; chrony slewing the database host's clock | One managed instance. Render runs its clock and its logs. | No failover drills on staging |
| One active engine and a standby | One engine in the worker; Render restarts it | A restart takes the leader lock again within seconds |
| Two admins approve a pause, cancel or postpone (ADR-013), each through the identity proxy | One laptop key signs any admin id (`--sub`), so one person can be both approvers | The owner runs staging alone; the second approval is a rehearsal of the flow, not a control |
| Login codes to any Ethiopian number | Codes only to `OTP_ALLOWED_NUMBERS` (staging refuses to start without the list) | Team numbers only, outside Ethiopia |
| In-country hosting | Frankfurt | Team numbers and demo money only |

## For an in-country production

The kit is Render-specific: `render.yaml`, `tools/render_launch.py` and its database URL composition, the
public admin web service, the Cloudflare entries in `TRUSTED_PROXY_IPS`, and the stand-in telebirr key. Production
follows `infra/README.md` instead:
- an admin ingress with the TOTP identity proxy;
- the nginx ingress, with the share host;
- `TELEBIRR_MODE=real`, with telebirr's own key;
- an approved AfroMessage sender name;
- separate Redis credentials;
- a replica and backups.

What carries over:
- the role setup (`drop_migrator` owns the database; `drop_app` and `drop_readonly` log in with no other power);
- migrations before the servers;
- the deploy order;
- the between-drops rules.
