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

Updated 28 Nov 2026, main `172945e` (contract 0.13.12, migration head 0016). M1 left: B16b (the sender ID).
M2: B20a → B21 (B26b with V14). M3: B22 → B25; B23b–e.

- **In flight:** B20a — join while live, at its slow tests, own worktree (D1 = (a), the owner, 28 Nov 2026; no
  migration; contract 0.13.13 at its merge; perf and gate owed at your word); splits B20 into B20a–c.
- **Next:** [B23e](B23e/spec.md) — the share page `/d/{code}`: OG HTML, a 302 to the app, its ingress route, the
  share `url`, `shareHost`'s `x-pending` (M, ~2 h + gates, assumed). Your order's first part beside B20a; 0.13.14.
- **Then:** [B21](B21/spec.md) once B20a merges (M2's path); B20b (the tick, 0017 on `users`) and B20c (safer play,
  the guard) after B20a; [B23b](B23b/spec.md) after B26a's perf; [B23d](B23d/spec.md), [B23c](B23c/spec.md).
- **Alongside, own session:** none (B20a and B23e are the two sessions; they share only `openapi.yaml`, CHANGELOG
  and `test_b17_v2_contract.py`: B20a takes 0.13.13, B23e 0.13.14; gates one after the other).
- **Your asks:** merge `task/B20a` once its report is in; Parked lines for B23 and B26 (split, like B19's; B20's at
  B20a's merge); B26a's `make perf AB=cf43158` on AC power (B23b and B20a's A/B wait); `.env`'s two empty lines, if there.
- **Owed before launch:** BACKLOG §3 — demo: `make gate DIFF=12a1bd2..172945e`, B16's, B16/B16c/B16a/B18a/B19a/
  B26a perf, a full `make verify`, rule 11; staging: B19a's and B26a's deploys; pilot: B18 A/B, B21 knee; launch:
  handles; B12.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.11 (0.13.11 with F37) and 0.13.12 (told 28 Nov 2026;
  its `DEMO-7K2Q9A` fixture fails the pattern); V14 → B26b, B25; AfroMessage sender ID → B16b; 021 → B22.

## Parked

The owner's calls only, one line each: `- <IDs> — superseded | deferred | blocked: why, who, when`. The board
reads these lines. A parked task is never picked. Remove its line to bring it back.

- [B09a](B09a/spec.md) — superseded: by B09g (DROP makes no refunds at telebirr, ADR-016), the owner, 22 Nov
  2026. Don't merge or resume `task/B09a`, and never combine its migration 0008 with main's.
- [B09f](B09f/spec.md), [B09i](B09i/spec.md), [B09k](B09k/spec.md), [B09m](B09m/spec.md) — deferred: telebirr
  payments are phase 2, after Ethio Telecom accepts the proposal and the demo, the owner, 23 Nov 2026
  (confirmed 25 Nov 2026). `TOPUP_ENABLED` stays OFF.
- [B19](B19/spec.md) — superseded: split into B19a (merged d337806) and B19b, the owner, 27 Nov 2026.
- The starter drop (no task ID yet) — deferred: no starter drop for now, the owner, 25 Nov 2026 (plan O2, P3).
  No drop `kind`, eligibility, `starterDrop` config, Home card or airtime prize in phase 1.
