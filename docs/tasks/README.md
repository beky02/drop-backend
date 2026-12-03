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

Updated 3 Dec 2026, main `589980a` (contract 0.13.35, migration head 0023; next 0024). M1 built: the owner's
AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c (V14). M3: B25c (V14), B23f (the photo);
no funding gate since B25a. Staging: live on Render since 1 Dec (B28); products from Postman since B29; Render
restarts a stuck gateway (`/livez`) once B30 is deployed; anonymous public reads are shared (5–30 s) once B31 is.
Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none (B31 merged `589980a`, 3 Dec 2026: the bell without a poll, shared public reads; contract
  0.13.35, answering drop-frontend's 024). B30 merged `de36489`; its part B is [B30a](B30a/spec.md).
- **Next:** B25d (proposed; its spec is still to write, from BACKLOG §4's B25d row) — 0024: only a cancel books an
  `ENTRY_FEE_REFUND` (S, ~45 min + gates; every perf test). Money hardening before the pilot, and the only pick
  with no outside wait.
- **Then:** [B30a](B30a/spec.md) — the socket drops measured on staging, then recommended (S–M), after the B30 deploy
  and drop-frontend's client log; [B12c](B12c/spec.md) — money and capacity hardening (L: split at its scope; its
  `/result` row starts from B31's cache); [B16f](B16f/spec.md) when something reads delivery state.
- **Alongside, own session:** [B21j](B21j/spec.md) — the leave's in-progress rule (020), once D1 is answered; its
  contract bump is 0.13.36 now (B31 took 0.13.35); no file shared with B25d (registrations and the contract vs
  0024 on `ledger_entries`). Never run two perf runs at once.
- **Not to pick yet:** [B26c](B26c/spec.md), then [B25c](B25c/spec.md) — with V14; [B23f](B23f/spec.md) — after the
  media answer.
- **Your asks:** push main and redeploy staging for B29, B25a, B30 and B31, between drops (none starting within 30
  min). The worker first, and create, publish or postpone nothing until its log shows `engine_leader_acquired`. The
  API, then B31's check: `curl -sD - -o /dev/null https://drop-staging-api-n5km.onrender.com/v1/drops?status=results`
  → `cache-control: public, max-age=0, s-maxage=5` and still `cf-cache-status: DYNAMIC`; a second read within 5 s
  carries `age`. The gateway's new code, then `curl -s https://<gateway>/livez` → `{"status":"ok"}`. Then the
  Blueprint sync (photo hosts, `/livez`, the worker's shutdown delay). Sources: render-staging.md's B25a and B30
  notes, B31 report §6. Then one live drop with drop-frontend logging its sockets (B30a). B21j's D1. Test drops:
  `--start-in 20` after that deploy, `--start-in 60 --min-registrations 1` before it. The call-desk number
  (`SUPPORT_PHONE` / `SUPPORT_CALLS_FROM`, `SUPPORT_CHAT_URL`); where DROP's media lives → B23f; `make sms-test
  STATUS_AFTER=20 LOCALE=am|om`; one quiet slot: `make gate DIFF=c6e974d..589980a`, then `make perf AB=788b43c`
  (B22g…B31); B16b's M1; wrong-try recount; rule 2, PRD; `endedAt`; join burst; KYC; `.env`. FYI:
  `smsReminders`, the free-entry SMS line (M6). The gateway stays on the free plan for now (the owner, 3 Dec 2026:
  "B31 only"); Render's edge caching stays off (its own decision: BACKLOG §4 No task yet).
- **Owed before launch:** §3 — demo: gates B21d…B31 and B27c, perf B20b…B20d, B26b, B22e, B16b, B22g, B23c, B23b,
  B25, B25a, B30, B31, the timed entries of B25 and B30, full verify, rule 2/11, PRD, B27b's `make dev`; hosted
  phone demo: B16b's am/om sends; staging: the smoke checklist (B28), the B25a + B30 + B31 redeploy (B31's curl
  check), the day-30 Postgres, 0017, 0020–0023 (`MEDIA_HOST` placeholder), break count; paid production: B20e, KYC,
  `PRODUCT_IMAGE_HOSTS` (B29); pilot: B18 A/B, B21a knee (with B30's K); launch: B12, B16b's M1 share, the gate's
  old-row code (B25a).
- **Waiting on others:** drop-frontend: the live client's socket log for one staging drop after B30's deploy (each
  replaced socket's rule, close code and time; pong gaps) → B30a; their sync of 0.13.33 (admin only), 0.13.34 (WS
  `postponed`'s two times required) and 0.13.35 (doc comments: the bell stops polling, shared reads go without the
  token; their 024 → `in-contract`) in one task (F59, if it hasn't started); older notes: 0.13.18 first, 0.13.19
  the bell, 0.13.20 with V5; V5 → B21's deploy; V14 → B26c, B25c; AfroMessage's sender-name approval → production
  SMS; the media host (owner, ops) → B23f (staging on a placeholder); drop-frontend's host and its /d/ forward →
  share links on staging.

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
- [B26](B26/spec.md) — superseded: split into B26a (merged f6b45b0), B26b (merged b85a3b8) and B26c, the owner, 28 Nov 2026.
- The starter drop (no task ID yet) — deferred: no starter drop for now, the owner, 25 Nov 2026 (plan O2, P3).
  No drop `kind`, eligibility, `starterDrop` config, Home card or airtime prize in phase 1.
