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

Updated 30 Nov 2026, main `1d7fe15` (contract 0.13.29, migration head 0021; next 0022). M1 built: the owner's
AfroMessage test send left (B16b). M2: B26c (V14). M3: B22g, B23b, B23c, B25 (V14). Before paid production: B20e
(top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B22g](B22g/spec.md) — `AckTrue` on the four `true` fields and `gross_spend` in `my_state` /
  `member_state` (S, ~45 min + gates, assumed). B22e's remainder, the owner's order; no contract bump, no migration.
- **Then (the owner's order, 30 Nov 2026: features and integration first, perf and hardening later):**
  [B23b](B23b/spec.md) — bid receipts (after B22g: both change `app/modules/registrations`); [B25](B25/spec.md)
  (its admin-create change after B26c's). One contract bump at a time. [B21j](B21j/spec.md) later, with perf.
- **Not to pick yet:** [B26c](B26c/spec.md) — with drop-frontend's V14 (on hold); [B16f](B16f/spec.md) — the
  AfroMessage delivery callback, when something reads delivery state (B12a's metrics, support's "did it arrive?").
- **Alongside, own session:** [B23c](B23c/spec.md) — the delivery photo (awards, claims, 0022, a contract bump):
  shares no file with B22g (assumed from both specs); if B22g's plan bumps the contract, the second merge rebases
  `info.version`; gates one at a time, B22g's perf first.
- **Your asks:** `make sms-test STATUS_AFTER=20` in the main checkout (en, am, om; a Safaricom `07…` if any); the
  two hourly SMS budgets and the staging token, for a hosted phone demo; B16b's M1 residual (a per-source share of
  the login window, before launch); 022 at B23c's plan; one quiet slot, deferred: `make gate
  DIFF=c6e974d..1d7fe15`, then `make perf AB=788b43c`; B21j's D1 or its top-up held; verify's wrong-try recount;
  rule 2, PRD; `endedAt`; join burst; KYC; `.env` (`ADMIN_JWT_PUBLIC_KEY_PATH`). FYI: `smsReminders`' wider scope
  (§4).
- **Owed before launch:** §3 — demo: gates B21d…B16b and B27c, perf B20b…B20d, B26b, B22e and B16b, full verify,
  rule 2/11, PRD, B27b's `make dev`, B27c's wss room; hosted phone demo: B16b's test send; staging: deploys, 0017,
  0020, 0021, break count; paid production: B20e, KYC; pilot: B18 A/B, B21a knee; launch: B12, B16b's M1 share.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.29 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.29 told, the last three 30 Nov 2026); F12e's wss room on the `DEV_TLS=1` stack → drop-frontend;
  V5 → B21's deploy; V14 → B26c, B25's admin create; AfroMessage's sender-name approval → production SMS; 022 → B23c.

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
- [B23](B23/spec.md) — superseded: split into B23a (merged b35ab73) and B23b–B23e, the owner, 28 Nov 2026.
- [B26](B26/spec.md) — superseded: split into B26a (merged f6b45b0), B26b (merged b85a3b8) and B26c, the owner, 28 Nov 2026.
- The starter drop (no task ID yet) — deferred: no starter drop for now, the owner, 25 Nov 2026 (plan O2, P3).
  No drop `kind`, eligibility, `starterDrop` config, Home card or airtime prize in phase 1.
