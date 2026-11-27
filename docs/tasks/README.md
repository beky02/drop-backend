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

Updated 27 Nov 2026, main `12a1bd2` (B16d merging, contract 0.13.6). M1 order: B16 → B16c → B16a → B16d →
B16e (B16d's split) → B16b ([V2 joint plan](../v2-joint-plan.md) §5).

- **In flight:** B19a — finished on `task/B19a` (worktree, migration 0015, contract 0.13.7), merges after B16d; its
  gate and perf owed at your word (its report); /pm folds its board rows (B19b's spec comes with it).
- **Next:** [B16e](B16e/spec.md) — the rename, `PATCH /me/handle` (M, ~1.5–2 h + gates), once B19a is merged. The
  rest of M1's B16d (your order; D1, D2 answered); its gate asks B13b MAJOR 3 again (`users`).
- **Then:** [B26](B26/spec.md) — no hard stop, "Last call" (M2's line; blocks B20 → B21, B22, B25; perf, golden);
  B19b — results and the bid log's order (blocks B23). [B16b](B16b/spec.md) when the sender ID comes.
- **Alongside, own session:** none: B26 and B19b bump the contract too (`info.version`, CHANGELOG). Chained as
  B16d / B19a were (your parallel mode), B26 could run in a worktree; gates one at a time.
- **Your asks:** merge `task/B16d`, then `task/B19a`; tell drop-frontend 0.13.6 (BACKLOG §2: its marks test); your
  word on B16d's owed `make gate` (~30 min, §3); B16e's plan gate (MAJOR 3); rule 11's copy.
- **Owed before launch:** BACKLOG §3 — demo: B16 gate + perf, B16d gate, B16c/B16a perf, B18a perf, a full `make
  verify`, rule 11; pilot: B18 A/B, B21 knee; real money: B16 residual, safer play, age check, B09l; launch: B12, names.
- **Waiting on others:** AfroMessage sender ID → B16b; drop-frontend's 0.13.4, 0.13.5 (told) and 0.13.6 (not told)
  syncs → its phone sign-up, V14; V5 / V5a → B21 / B26, V14 → B25's, B26's admin create; telebirr → phase 2.

## Parked

The owner's calls only, one line each: `- <IDs> — superseded | deferred | blocked: why, who, when`. The board
reads these lines. A parked task is never picked. Remove its line to bring it back.

- [B09a](B09a/spec.md) — superseded: by B09g (DROP makes no refunds at telebirr, ADR-016), the owner, 22 Nov
  2026. Don't merge or resume `task/B09a`, and never combine its migration 0008 with main's.
- [B09f](B09f/spec.md), [B09i](B09i/spec.md), [B09k](B09k/spec.md), [B09m](B09m/spec.md) — deferred: telebirr
  payments are phase 2, after Ethio Telecom accepts the proposal and the demo, the owner, 23 Nov 2026
  (confirmed 25 Nov 2026). `TOPUP_ENABLED` stays OFF.
- The starter drop (no task ID yet) — deferred: no starter drop for now, the owner, 25 Nov 2026 (plan O2, P3).
  No drop `kind`, eligibility, `starterDrop` config, Home card or airtime prize in phase 1.
