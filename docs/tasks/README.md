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

Updated 28 Nov 2026, main `a0a77ab` (contract 0.13.18, migration head 0018; the next task to merge one takes 0019
/ 0.13.19). M1 left: B16b (the sender ID). M2: B21c, B20c (B26b with V14). M3: B22 → B25; B23b, B23c.

- **In flight:** B21g — the gateway's batched session checks, own worktree, its slow tests (`app/modules/live`, perf).
  [B20b](B20b/report.md) merged `a0a77ab` (the entry-fee tick; 0018, 0.13.18; gate and perf owed).
- **Next:** [B22](B22/spec.md) part a (B22a, proposed split) — the inbox: list, read, unread count, OUTBID / winner /
  cancel notices with 023's refund (M, ~2 h + gates). Beside B21g: no shared file, no perf path (assumed); gates after.
- **Then:** [B21c](B21c/spec.md) part 1 — the bid decision ceiling, after B21g's merge (M2's V5; perf);
  [B21f](B21f/spec.md) — the time floor (next migration, perf); [B20c](B20c/spec.md); the join burst (your option).
- **Alongside, own session:** none — B22a is the second session; B21c, B21f, B20c, B23b and the join burst are perf
  tasks (one at a time); B22a and B21c both bump the contract: the second to merge renumbers.
- **Your asks:** restart `make dev` (0018); after B21g, one quiet slot: `make gate DIFF=c6e974d..a0a77ab`, then one
  `make perf AB=788b43c` (B20b + B21g); PRD's tick sentence; join-burst option; KYC (a)/(b); `.env` URL; B27b's DB.
- **Owed before launch:** §3 — demo: B21d/B20b's gate, B20b's perf, rule 11's and the PRD's wording, B21a/B20a's
  margins, B27/B27b's `make dev`; staging: deploys, 0017; pilot: B18's A/B, B21a's knee, previews, KYC; launch: B12.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.18 (0.13.18 first, told 28 Nov 2026: un-ticked accounts
  can't join before it; 0.13.15, 0.13.17 with V5); V5 → B21's deploy; V14 → B26b, B25; sender ID → B16b; 022 → B23c.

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
- [B21](B21/spec.md) — superseded: split into B21a (merged 4bf5bab), B21b and B21c, the owner, 28 Nov 2026.
- [B23](B23/spec.md) — superseded: split into B23a (merged b35ab73) and B23b–B23e, the owner, 28 Nov 2026.
- [B26](B26/spec.md) — superseded: split into B26a (merged f6b45b0) and B26b, the owner, 28 Nov 2026.
- The starter drop (no task ID yet) — deferred: no starter drop for now, the owner, 25 Nov 2026 (plan O2, P3).
  No drop `kind`, eligibility, `starterDrop` config, Home card or airtime prize in phase 1.
