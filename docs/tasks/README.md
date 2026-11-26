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

Updated 26 Nov 2026, main `cdee4fc` (B13d merges next). Order from the [V2 joint plan](../v2-joint-plan.md) §5.

- **In flight:** [B16](B16/spec.md) part 1 (sign in with a code) — gate, own worktree: merge main after B13d, then
  `make gate` (near full until B13e) and `make perf AB=main` (0014 on `users`, B13d D2), reviews, report.
- **Next:** [B16](B16/spec.md) — finish it (M; code done, gate and reviews left). M1 of the demo, in progress; its
  close writes B16c's spec.
- **Then:** B16c — sign-up, handles (spec at B16's close; O13's words); [B16a](B16a/spec.md) — demo money, after B16c;
  [B16b](B16b/spec.md) — AfroMessage; M2 [B19](B19/spec.md) → [B26](B26/spec.md) → [B20](B20/spec.md) → [B21](B21/spec.md).
- **Alongside, own session:** [B13e](B13e/spec.md) — a helper change selects its symbols' users (M, ~2 h + gate):
  `tools/selection.py` and its tests only; its gate after B16's gate and perf, before B16c's. Risk: CLAUDE.md lines.
- **Your asks:** merge B13d; B13e's plan gate (D1–D3); B16's merge after its gate; O13's blocked words (B16c); B18a's
  perf (`AB=abbbabd`, ~20 min); D2's cost after B16; ledger-money MINORs 3/4; rule 11, project-lead.md; AfroMessage.
- **Owed before launch:** BACKLOG §3 — the demo: a full `make verify` after B18, B13b, B18a; B18a's perf; rule 11;
  the pilot: B18's HTTP A/B, B21's knee, B18a's prod checks; real money: safer play, an age check; B09l; B12; B16 D1/D4.
- **Waiting on others:** AfroMessage sender ID → B16b; drop-frontend's V5 / V5a → B21 / B26, V14 → B25's and B26's
  admin-create patches; Ethio Telecom and telebirr → the parked phase-2 tasks, and safer play (P5).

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
