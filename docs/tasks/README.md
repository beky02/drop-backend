# Tasks

One folder per task: `spec.md` (what and why), `plan.md` (how, with the D-decisions the owner answered),
`report.md` (what changed, the evidence, the reviews, the follow-ups). One task = one branch `task/<ID>` = one
merge into local `main`, on the owner's yes. Follow-up tasks take the next letter (`B12` → `B12a`).

No spec carries its state as a field. `make board` (`tools/board.py`) works it out from git and these files,
so it can't go stale:

- **done**: its branch is merged into `main` (or `main` has a `Merge task/<ID>` commit);
- **open**: its branch exists and isn't merged. With a `report.md` it is finished, and the owner's merge is next;
- **parked**: listed under "Parked" below;
- **ready**: every task its `**Depends on:**` line names is done (or superseded);
- **waiting**: the rest, with what each waits for.

A spec's `**Status:**` line keeps the human part (proposed, approved with D1 = A, …). The board shows it.

The `project-lead` agent (`.claude/agents/project-lead.md`, project manager and senior backend engineer) keeps
"Next up" and `BACKLOG.md`. `/next` asks it what comes next, `/task next` runs that one task here, and `/pm`
runs the queue, each task in its own session.

## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 4 Dec 2026, main `4817d9b` (contract 0.13.39, migration head 0024; 0025 kept for B12e). M1 built: the owner's
AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c merged; V14 / F11 builds on it. M3: B23f (the
photo). B28a merged: staging's admin API gets its own public URL (`drop-staging-admin`; the admin token is the only
lock; production unchanged). B31a merged (drop-frontend's 025). B12c and B12d part A merged (invariants); the rest is
B12e–B12h and [B12i](B12i/spec.md). Staging: live on Render since 1 Dec (B28); B25a, B30, B31, 0024, B26c, B12c,
B12d, B16g, B31a and B28a: redeployed 4 Dec 2026 by the owner (the admin API at its own URL works; B31's
headers seen; B31a's postpone check and the invariants run not done yet). Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** [B25e](B25e/spec.md) (started 4 Dec 2026, own session) — a short start lead for test drops on staging
  (the owner's ask: a drop starting about 5 minutes after it is made; production keeps 15; patch 0.13.40, B21j then 0.13.41).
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
- **Waiting on others:** drop-frontend: the live client's socket log for one staging drop after the redeploy → B30a
  (their F62 is on Vercel staging since 4 Dec 2026: `?livelog=1`, then `window.__dropSocketLog.text()`); they
  synced 0.13.38 (F71); their sync of 0.13.39 (nothing to build; it tells V14 that staging's admin API has its own
  address; F64's smoke keeps its 6 s wait until the redeploy; BACKLOG §2) and their 024 → `in-contract`; V14 / F11 builds on 0.13.36. Older notes: 0.13.18 first, 0.13.19 the
  bell, 0.13.20 with V5; V5 → B21's deploy. Your admin UI design (§2) → V14's plan (the console's origin then:
  §4 `ADMIN_CORS_ORIGINS`). AfroMessage's sender-name approval → production SMS. The media host (owner, ops) →
  B23f. drop-frontend's host and its /d/ forward → share links on staging.

## Parked

The owner's calls only, one line each: `- <IDs> — superseded | deferred | blocked: why, who, when`. The board
reads these lines. A parked task is never picked. Remove its line to bring it back.

- [B09a](B09a/spec.md) — superseded: by B09g (DROP makes no refunds at telebirr, ADR-016), the owner, 22 Nov
  2026. Don't merge or resume `task/B09a`, and never combine its migration 0008 with main's.
- [B09f](B09f/spec.md), [B09i](B09i/spec.md), [B09k](B09k/spec.md), [B09m](B09m/spec.md) — deferred: telebirr
  payments are phase 2, after Ethio Telecom accepts the proposal and the demo, the owner, 23 Nov 2026
  (confirmed 25 Nov 2026). `TOPUP_ENABLED` stays OFF.
- [B19](B19/spec.md) — superseded: split into B19a (merged d337806) and B19b, the owner, 27 Nov 2026.
- [B20](B20/spec.md) — superseded: split into B20a (merged 87f2b41), B20b and B20c, the owner, 28 Nov 2026.
- [B20e](B20e/spec.md) — deferred: held with phase 2's top-ups (`TOPUP_ENABLED` OFF), B20d plan D6, 29 Nov 2026.
- [B21](B21/spec.md) — superseded: split into B21a (merged 4bf5bab), B21b and B21c, the owner, 28 Nov 2026.
- [B22](B22/spec.md) — superseded: split into B22a (merged 6cd6c49), B22b (merged 6f05447), B22c (merged 7aca598),
  B22d (merged 1cfb168), B22f (merged a9e0d75), B22e (merged ee72fc5) and B22g, the owner, 29 Nov 2026.
- [B23](B23/spec.md) — superseded: split into B23a (merged b35ab73), B23b (merged daffd9f), B23c (merged fce2cd9), B23d, B23e and
  B23f, the owner, 28 Nov 2026.
- [B25c](B25c/spec.md) — superseded: folded into B26c (merged `26c1eed`, 3 Dec 2026) at B26c's plan gate, under the
  owner's standing approval; the owner started B26c and chose its version (0.13.36).
- [B26](B26/spec.md) — superseded: split into B26a (merged f6b45b0), B26b (merged b85a3b8) and B26c, the owner, 28 Nov 2026.
- The starter drop (no task ID yet) — deferred: no starter drop for now, the owner, 25 Nov 2026 (plan O2, P3).
  No drop `kind`, eligibility, `starterDrop` config, Home card or airtime prize in phase 1.
