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

Updated 28 Nov 2026, main `2a0e1bf` (contract 0.13.14, migration head 0016). M1 left: B16b (the sender ID).
M2: B21a → B21b, B20b, B20c, B21c (B26b with V14). M3: B22 → B25; B23b–d. Dev stack: B27b.

- **In flight:** B21a — players-only room, own worktree (`task/B21a`, plan approved; 0.13.15 after B23e, perf);
  [B27b](B27b/spec.md) — `make dev` migrates, `make seed-drop`, own worktree (`task/B27b`, starting; no contract).
- **Next:** [B23d](B23d/spec.md) — the claim's typed name: 0017 on `prize_claims`, `Claim`'s four fields, the
  redaction key (M, ~2 h + gates, assumed), in the first slot B21a or B27b frees. Ready; no bid path or engine.
- **Then:** B21b (bid log for players, `paused` 005) after B21a; [B20b](B20b/spec.md) (the next migration, perf;
  unblocks B22); [B20c](B20c/spec.md); B21c (020); [B23b](B23b/spec.md) after B26a's perf; [B23c](B23c/spec.md).
- **Alongside, own session:** none: B21a and B27b are the two sessions. B23d shares only the contract chain with
  B21a (0.13.16 after it) and no file with B27b.
- **Your asks:** `.env`'s `SHARE_URL_TEMPLATE` → `https://localhost:3000/d/{code}`, or delete the line (the old http
  one breaks the share url's `^https://` in dev); B26a's `make perf AB=cf43158`, then B20a's `AB=363ad2a`, alone;
  after B27b merges, its by-hand `make dev` once on your dev database (criterion 1).
- **Owed before launch:** BACKLOG §3 — demo: `make gate DIFF=12a1bd2..2a0e1bf`, B16's, B16/B16c/B16a/B18a/B19a/
  B26a/B20a perf, a full `make verify`, rule 11; staging: B19a/B23e/B26a deploys; pilot: B18 A/B, B21 knee, share
  previews; launch: handles; B12.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.14 (0.13.11 with F37, 0.13.13 with F14; 0.13.14 told 28
  Nov 2026); V5 → B21's deploy; V14 → B26b, B25; AfroMessage sender ID → B16b; 021 → B22; 022 → B23c.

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
- [B23](B23/spec.md) — superseded: split into B23a (merged b35ab73) and B23b–B23e, the owner, 28 Nov 2026.
- [B26](B26/spec.md) — superseded: split into B26a (merged f6b45b0) and B26b, the owner, 28 Nov 2026.
- The starter drop (no task ID yet) — deferred: no starter drop for now, the owner, 25 Nov 2026 (plan O2, P3).
  No drop `kind`, eligibility, `starterDrop` config, Home card or airtime prize in phase 1.
