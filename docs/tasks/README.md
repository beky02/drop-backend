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

Updated 27 Nov 2026, main `d96a5ed`. M1 order: B16 → B16c → B16a → B16d → B16b ([V2 joint
plan](../v2-joint-plan.md) §5).

- **In flight:** [B16a](B16a/spec.md) — planning (`task/B16a`, main checkout, chain mode). Scoped L (~2.5–3 h),
  split proposed: part 1 the sign-up credit (+ the version out of `api.py`), part 2 (B16e) the admin routes.
- **Next:** B16a part 2 (B16e, if the split is taken) — admin user search, test credit, `make test-credit` (M,
  ~1.5 h + gates). V14's admin console and topping up demo accounts need it; M1's sign-up doesn't.
- **Then:** [B16d](B16d/spec.md) — the rename and support's revoke (M); [B16b](B16b/spec.md) — AfroMessage (waits
  on the sender ID); M2 [B19](B19/spec.md) → [B26](B26/spec.md) → [B20](B20/spec.md) → [B21](B21/spec.md).
- **Alongside, own session:** [B13f](B13f/spec.md) — `make gate`'s table rules (S, ~1 h + gates), in a worktree:
  `tools/selection.py` and its tests (B16a keeps that file out of its diff); gates one after the other, never both.
- **Your asks:** B16a's plan gate (the split; `make gate` for its spec's `make verify`; the version out of `api.py`,
  perf AB=main required either way); B13f D1; B16c's perf (owed); B16d D1 (reserved names); rule 11.
- **Owed before launch:** BACKLOG §3 — the demo: B16's gate + perf, B16c's and B18a's perf, a full `make verify`,
  rule 11; the pilot: B18's A/B, B21's knee; real money: B16's residual, safer play, age check, B09l; launch: B12.
- **Waiting on others:** AfroMessage sender ID → B16b; drop-frontend's 0.13.4 sync (told 27 Nov 2026) → its
  phone sign-up; V5 / V5a → B21 / B26, V14 → B25's, B26's admin create; Ethio Telecom, telebirr → phase 2.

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
