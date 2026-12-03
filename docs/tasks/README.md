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

Updated 3 Dec 2026, main `a43ddc7` (contract 0.13.34, migration head 0023; next 0024). M1 built: the owner's
AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c (V14). M3: B25c (V14), B23f (the photo);
no funding gate since B25a. Staging: live on Render since 1 Dec (B28); products from Postman since B29. Before
paid production: B20e (top-ups), P5, KYC.

- **In flight:** [B30](B30/spec.md) part A — planning (`task/B30`): every wait on a socket's path bounded, a
  health check that catches a stuck gateway, the runbook row (M, ~2 h; make check + its own tests, gate/perf owed).
- **Next:** B25d (proposed, no spec yet) — 0024: only a cancel books an `ENTRY_FEE_REFUND` (S, ~45 min + gates;
  every perf test). Hardening before the pilot; the owner's order after B30.
- **Then:** B30's part B (a new spec at B30's close) — the socket drops measured on Render, after B30 is on
  staging; [B16f](B16f/spec.md) when something reads delivery state.
- **Alongside, own session:** [B21j](B21j/spec.md) — the leave's in-progress rule (020), contract 0.13.35, once D1
  is answered; no file shared with B30 (registrations, contract vs gateway, `live`, render.yaml). Never run two
  perf runs at once.
- **Proposed, waits for the owner's start:** [B31](B31/spec.md) — lighter client load: the bell without a
  poll, shared public reads (drop-frontend's cost proposals, the owner's "not overload our backend", 3 Dec 2026;
  M; contract patch; `api.py`, a perf path). No file shared with B30.
- **Not to pick yet:** [B26c](B26c/spec.md), then [B25c](B25c/spec.md) — with V14; [B23f](B23f/spec.md) — after the
  media answer.
- **Your asks:** push main and redeploy staging for B29 and B25a (render-staging.md's notes): between drops (none
  starting within 30 min), the worker first; create, publish or postpone nothing until its log shows
  `engine_leader_acquired`; then the gateway and the API; the photo hosts by a Blueprint sync. Test drops:
  `--start-in 20` after that deploy, `--start-in 60 --min-registrations 1` before it. The call-desk number
  (`SUPPORT_PHONE` / `SUPPORT_CALLS_FROM`, `SUPPORT_CHAT_URL`); B21j's D1; where DROP's media lives → B23f;
  `make sms-test STATUS_AFTER=20 LOCALE=am|om`; one quiet slot: `make gate DIFF=c6e974d..444bb93`, then `make perf AB=788b43c` (B22g…B25a); B16b's M1; wrong-try
  recount; rule 2, PRD; `endedAt`; join burst; KYC; `.env`. FYI: `smsReminders`, the free-entry SMS line (M6).
- **Owed before launch:** §3 — demo: gates B21d…B25a and B27c, perf B20b…B20d, B26b, B22e, B16b, B22g, B23c, B23b,
  B25, B25a, B25's timed entries, full verify, rule 2/11, PRD, B27b's `make dev`; hosted phone demo: B16b's am/om
  sends; staging: the smoke checklist (B28), the B25a redeploy, the day-30 Postgres, 0017, 0020–0023 (`MEDIA_HOST`
  placeholder), break count; paid production: B20e, KYC, `PRODUCT_IMAGE_HOSTS` (B29); pilot: B18 A/B, B21a knee;
  launch: B12, B16b's M1 share, the gate's old-row code (B25a, §4 No task yet).
- **Waiting on others:** drop-frontend's syncs: 0.13.32 done (F54, their `22bd61c0`, smoke 40/40, 3 Dec 2026);
  0.13.33 (admin only) and 0.13.34 (WS `postponed`'s two times required, the gate's branch dropped) in one task;
  older notes: 0.13.18 first, 0.13.19 the bell, 0.13.20 with V5; V5 → B21's deploy; V14 → B26c, B25c;
  AfroMessage's sender-name approval → production SMS; the media host (owner, ops) → B23f (staging on a
  placeholder); drop-frontend's host and its /d/ forward → share links on staging; drop-frontend's client log of
  2 Dec (each replaced socket's close code and time; pongs during the stuck spell?) → B30's evidence and part B.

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
