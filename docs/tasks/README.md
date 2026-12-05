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

Updated 4 Dec 2026, main `01d1d37` (contract 0.13.40, migration head 0024; 0025 kept for B12e). B25e merged: a test
drop on staging can start about 5 minutes after it is made, once `drop-staging-admin` runs it (production keeps 15
minutes). Staging: on Render since 1 Dec (B28), redeployed 4 Dec 2026 with everything up to B28a (the admin API at
its own URL works, B31's headers seen; B31a's postpone check and the invariants run not done yet). M1 built: the
owner's AfroMessage test send left (B16b: am, om, a Safaricom number). M2: V14 / F11 builds on B26c. M3: B23f (the
photo). Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B30a](B30a/spec.md) — why staging's sockets get replaced or slow, measured from drop-frontend's two room
  logs, then a recommendation; no code (S–M, ~1–2 h, no slow gate). Its waits cleared 4 Dec 2026; the demo runs there.
- **Then:** [B32](B32/spec.md) — the close and the cancel on the socket with no read per player, from drop-frontend's
  request 026 (F75, 10,000 players; additive contract, the next free patch; M–L, perf: engine and gateway; the
  mini-app spreads its reads 0–10 s until then); [B28b](B28b/spec.md) — a request-body cap on Render (staging has no nginx), before a demo with anyone
  outside the team (S–M, perf); [B21j](B21j/spec.md) — the leave's in-progress rule, after D1 and the quiet slot's
  perf (0.13.41); [B12h](B12h/spec.md) — 503s in the contract, after B21j's bump.
- **Alongside, own session:** [B12i](B12i/spec.md) criterion 1 — the placement's order checks (S–M, ~1–1.5 h +
  `make gate` with `EXTRA=` the 7 fixture files, owed in the quiet slot). B30a writes only its own docs: no shared
  file, no second slow run.
- **Not to pick yet:** [B23f](B23f/spec.md) — after the media answer. [B12e](B12e/spec.md) — needs your go for every
  perf test (0025); [B12f](B12f/spec.md) after it (the S4 run, the ETB 2,000 ceiling); [B12g](B12g/spec.md) — the
  timeout value, perf if it lands in `api.py`; [B16f](B16f/spec.md) — until B12a or V14 reads delivery state.
- **Your asks:** (1) B25e on staging: push main; Render → Blueprints → Manual Sync; `drop-staging-admin` → Deploy
  latest commit; re-import the Postman collection; make one drop 6 minutes out (report §8, BACKLOG §3). (2) The 4
  Dec redeploy's open checks: B31a's postpone check at the admin URL, the invariants once (B12c, B12d); and tell /pm
  whether 0024's pre-check and the 6–8-phase query ran, so the B25a, B30, B25d and B26c staging rows can close.
  (3) B21j's D1. (4) One quiet slot, when you choose: `make gate DIFF=c6e974d..<main's head>` (`EXTRA=` the 7 fixture
  files), then `make perf AB=788b43c` (the owed gates and perf rows up to B25e, BACKLOG §3). Test drops:
  `--start-in 6` once the worker runs B25e (`ADMIN_API_URL` first), `--start-in 20` until then. Later, no rush: the
  call-desk number (`SUPPORT_PHONE` / `SUPPORT_CALLS_FROM`, `SUPPORT_CHAT_URL`); where DROP's media lives → B23f;
  `make sms-test STATUS_AFTER=20 LOCALE=am|om`; B16b's M1; B18a's MINORs 3/4 (the revoke → B12e, the invariants →
  B12i); B12c's D1, `smsReminders`, the free-entry SMS line (M6); wrong-try recount; rule 2, PRD; `endedAt`; join
  burst; KYC; `.env`. FYI: staging's admin API answers any valid admin token from anywhere, up to an hour per token
  (render-staging.md's leak steps); B16g's full cost (ADR-018 "As built · B16g"); the gateway stays on the free plan
  ("B31 only", 3 Dec 2026); Render's edge caching stays off (BACKLOG §4).
- **Owed before launch:** §3 — demo: gates B21d…B31, B25d, B26c, B27c, B12c, B12d, B16g, B31a, B28a and B25e, perf
  B20b…B20d, B26b, B22e, B16b, B22g, B23c, B23b, B25, B25a, B30, B31, B31a, B25d, B25e, B12c's two `_due_now` tests
  and B12d's `check_all` perf tests, the timed entries of B25 and B30, full verify, rule 2/11, PRD, B27b's `make dev`;
  hosted phone demo: B16b's am/om sends; staging: the smoke checklist (B28), the 4 Dec redeploy's open checks
  (above), B25e's admin deploy and first 5-minute drop, the day-30 Postgres, 0017, 0020–0024 (`MEDIA_HOST`
  placeholder), break count; paid production: B20e, KYC, `PRODUCT_IMAGE_HOSTS` (B29); pilot: B18 A/B, B21a knee
  (with B30's K), B18a's MINORs 3/4; launch: B12 (S3, S4 → B12f, S2, K), B16b's M1 share, the gate's old-row code
  (B25a, with `as_migrator_without`'s `STATUS_GUARD` users), the 6–8-phase query (§4).
- **Waiting on others:** drop-frontend: their sync of 0.13.39 and 0.13.40 together (nothing to build; 0.13.40
  answers F71 L6 / F12i N3; BACKLOG §2) and their 024 → `in-contract`; F64's smoke keeps its 6 s wait until B31a's
  postpone check; V14 / F11 builds on 0.13.36. Older notes: 0.13.18 first, 0.13.19 the bell, 0.13.20 with V5; V5 →
  B21's deploy. Your admin UI design (§2) → V14's plan (the console's origin then: §4 `ADMIN_CORS_ORIGINS`).
  AfroMessage's sender-name approval → production SMS. The media host (owner, ops) → B23f. drop-frontend's host and
  its /d/ forward → share links on staging.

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
