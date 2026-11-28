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

Updated 28 Nov 2026, main `4a08492` (contract 0.13.16, migration head 0017; B21b takes 0.13.17, B20b 0018). M1
left: B16b (the sender ID). M2: B21b, B21c, B20b, B20c (B26b with V14). M3: B22 → B25; B23b, B23c.

- **In flight:** [B21b](B21b/spec.md) — implementing, own worktree (`task/B21b`, 0.13.17, no migration; perf owed).
  [B23d](B23d/report.md) merged `4a08492`.
- **Next:** B13g (proposed, spec to write) beside B21b — slow pytest runs print every stack after 10 min
  (`-o faulthandler_timeout=600`, output to a file) by default (S, ~45 min + gates). Before the next long slow run.
- **Then:** [B20b](B20b/spec.md) — the entry-fee tick, 0018, perf, after B21b's merge (unblocks B22 → B25);
  [B21c](B21c/spec.md) — the ceiling, 020; [B20c](B20c/spec.md); [B23b](B23b/spec.md) after B26a's perf; [B23c](B23c/spec.md).
- **Alongside, own session:** none more: B20b, B20c, B21c and B23b are perf (B21b is the one perf task); B23c's
  awards migration runs every perf test (B13d) and would take B20b's 0018.
- **Your asks:** the owed perf, alone, `make dev` stopped: B26a's `AB=cf43158`, B20a's `AB=363ad2a`, then B21a's
  `AB=22602bb`; the shared `make gate DIFF=12a1bd2..4a08492`; the KYC name copy's retention, (a) or (b) → B12a;
  `.env`'s `SHARE_URL_TEMPLATE` → `https://localhost:3000/d/{code}` (or delete it); B27b's empty-database `make dev`.
- **Owed before launch:** BACKLOG §3 — demo: `make gate DIFF=12a1bd2..4a08492`, B16's, B16/B16c/B16a/B18a/B19a/
  B26a/B20a/B21a perf, a full `make verify` (timed margins; the hang row first), rule 11; staging: B19a/B23e/B26a
  deploys, B23d's 0017 order; pilot: B18 A/B, B21a's knee, share previews, the KYC name copy; launch: handles; B12.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.16 (0.13.16 told 28 Nov 2026, before E1's phone claim
  form); V5 → B21's deploy; V14 → B26b, B25; AfroMessage sender ID → B16b; 021 → B22; 022 → B23c.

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
