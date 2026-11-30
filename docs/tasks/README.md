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

Updated 30 Nov 2026, main `daffd9f` (contract 0.13.31, migration head 0022; next 0023, B25's). M1 built: the
owner's AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c (V14). M3: B25 (V14), B23f (the
photo). Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B25](B25/spec.md) — admin postpone, the funding gate removed (L, assumed: 0023, a two-admin command, the
  engine, WS, inbox; split at its scope, part 1 the postpone, ~2 h + gates). The owner's order; 0.13.31 is in.
- **Then:** B25 part 2 (the T−30 gate and its refunds removed: the engine, perf); [B21j](B21j/spec.md) later, with
  perf. One contract bump at a time.
- **Not to pick yet:** [B23f](B23f/spec.md) — the photo's publish (L, assumed: split at its scope), after the media
  answer; [B26c](B26c/spec.md) — with V14 (on hold); [B16f](B16f/spec.md) — when something reads delivery state.
- **Alongside, own session:** none beside B25: it adds 0023 and bumps the contract, as every other ready feature
  bumps it; B12a–c are hardening (later, the owner's order).
- **Your asks:** B25's gate: a cap on postpones or a refund window, and whether cancel's creator rule (D29) applies
  (§4 B25); where DROP's media lives (`MEDIA_HOST`, the public copy) → B23f and any staging deploy; `make sms-test
  STATUS_AFTER=20 LOCALE=am|om` (a Safaricom `07…` if any); the two SMS budgets and the staging token; one quiet
  slot: `make gate DIFF=c6e974d..daffd9f`, then `make perf AB=788b43c` (B22g's, B23c's and B23b's too); B16b's M1;
  B21j's D1; wrong-try recount; rule 2, PRD; `endedAt`; join burst; KYC; `.env`; B23's Parked line (B23b's merge).
  FYI: `smsReminders` (§4).
- **Owed before launch:** §3 — demo: gates B21d…B23b and B27c, perf B20b…B20d, B26b, B22e, B16b, B22g, B23c and
  B23b, full verify, rule 2/11, PRD, B27b's `make dev`; hosted phone demo: B16b's am/om sends; staging: deploys,
  0017, 0020–0022 (`MEDIA_HOST`), break count; paid production: B20e, KYC; pilot: B18 A/B, B21a knee; launch: B12,
  B16b's M1 share.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.31 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.31 told, the last five 30 Nov 2026; 022 answered in 0.13.30, 017 in full in 0.13.31); V5 → B21's
  deploy; V14 → B26c, B25's admin create; AfroMessage's sender-name approval → production SMS; the media host
  (owner, ops) → B23f.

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
