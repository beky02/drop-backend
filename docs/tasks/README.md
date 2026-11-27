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

Updated 27 Nov 2026, main `12a1bd2` (B16a merged, contract 0.13.5). M1 order: B16 → B16c → B16a → B16d → B16b
([V2 joint plan](../v2-joint-plan.md) §5).

- **In flight:** [B16d](B16d/spec.md) — planning (`task/B16d`, main checkout, contract 0.13.6);
  [B19](B19/spec.md) — its own worktree (`task/B19`, migration 0015, contract 0.13.7).
- **Next:** [B16d](B16d/spec.md) — support's session revoke (M, ~1–1.5 h + gates; the owner split the rename off
  as B16e, 27 Nov 2026). The revoke comes before any hosted phone login (its Blocks line).
- **Then:** B16e (proposed) — the rename, `PATCH /me/handle` (M, ~1.5–2 h), after B19's merge (both change
  `drops`); [B26](B26/spec.md) — no hard stop, "Last call". [B16b](B16b/spec.md) when the sender ID comes.
- **Alongside, own session:** [B19](B19/spec.md) — shares only `app/modules/admin` (a textual merge at most) and
  the contract (0.13.6, then 0.13.7; CHANGELOG); one gate at a time on this laptop.
- **Your asks:** none for B16d (its plan gate answered 27 Nov 2026: split, perf paths kept, D1 before launch, D2
  counts); B16c's `3178226` (BACKLOG §1, B16d's contract-keeper re-reads it); the demo's owed runs; rule 11.
- **Owed before launch:** BACKLOG §3 — the demo: B16's gate + perf, one quiet perf for B16c + B16a, B18a's perf, a
  full `make verify`, rule 11; the pilot: B18's A/B, B21's knee; real money: B16's residual, safer play, age
  check, B09l; launch: B12, reserved and look-alike names.
- **Waiting on others:** AfroMessage sender ID → B16b; drop-frontend's 0.13.4 and 0.13.5 syncs (told 27 Nov 2026)
  → its phone sign-up, V14's demo top-up; V5 / V5a → B21 / B26, V14 → B25's, B26's admin create; telebirr → phase 2.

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
