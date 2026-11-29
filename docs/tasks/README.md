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

Updated 29 Nov 2026, main `cda591f` (contract 0.13.25, migration head 0020; next 0021). M1 left: B16b (the sender
ID). M2: B26b (V14). M3: B22d, B25 (V14); B23b, B23c. Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B22d](B22d/spec.md) part 1 — Me's fields and the consent-free patch (M, ~2 h + gates; assumed). The
  stats need the `registrations` index first (scope 6): its `scope` decides if part 1 carries it (perf) or waits.
- **Then:** [B21j](B21j/spec.md) — B21h's part B, the leave's 503 at once (S, ~1 h + gates + perf), after the perf
  on main; [B22d](B22d/spec.md)'s next part — the `users` migration, the `registrations` index, `AckTrue` (perf).
- **Alongside, own session:** none. B22d and B21j both bump the contract; B16b waits on the sender ID; B20e is
  held with phase 2.
- **Your asks:** one quiet slot: `make gate DIFF=c6e974d..cda591f`, then `make perf AB=788b43c` (B21j's leave waits on
  it); B21j's D1, or its top-up held with phase 2; verify's wrong-try recount; rule 2, PRD; `endedAt`; join burst; KYC; `.env`.
- **Owed before launch:** §3 — demo: gates B21d…B21h, perf B20b…B20d, full verify, rule 2/11, PRD, B27b's `make dev`;
  staging: deploys, 0017, 0020, break count; paid production: B20e, KYC; pilot: B18 A/B, B21a knee; launch: B12, the
  `registrations` index (B22d).
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.25 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.25 told 29 Nov 2026); V5 → B21's deploy; V14 → B26b, B25; sender ID → B16b; 022 → B23c.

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
- [B22](B22/spec.md) — superseded: split into B22a (merged 6cd6c49), B22b (merged 6f05447), B22c (merged 7aca598)
  and B22d, the owner, 29 Nov 2026.
- [B23](B23/spec.md) — superseded: split into B23a (merged b35ab73) and B23b–B23e, the owner, 28 Nov 2026.
- [B26](B26/spec.md) — superseded: split into B26a (merged f6b45b0) and B26b, the owner, 28 Nov 2026.
- The starter drop (no task ID yet) — deferred: no starter drop for now, the owner, 25 Nov 2026 (plan O2, P3).
  No drop `kind`, eligibility, `starterDrop` config, Home card or airtime prize in phase 1.
