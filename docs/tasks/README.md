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

Updated 25 Nov 2026, main `094cd3b`.

- **In flight:** none
- **Next:** [B16](B16/spec.md) part 1 — phone login with an SMS code (M, ~2 h + gates). Blocks the demo and
  every hosted build. Proposed split: part 1 here, demo money as B16a, the real SMS adapter as B16b.
- **Then:** B16a — demo money: sign-up credit, admin test-credit and user search (B16 part 2);
  [B12a](B12a/spec.md) — metrics, dashboards, alerts, purges (a pilot blocker in B12's view)
- **Alongside, own session:** triage of drop-frontend's 17 proposed contract requests (BACKLOG §4) — read-only,
  no code or gate; leaves `contracts/` alone while B16 holds the version bump
- **Your asks:** commit the board tooling and B16's spec to `main`; B16 D1, D2, D4, the ADR-018 doc change and
  the split; open the SMS provider account and register the sender ID (takes days)
- **Owed before launch:** BACKLOG §3 — B09l perf (before paid bidding), B12 chaos rerun, runbook review, load at
  size, the 200 bids/s call
- **Waiting on others:** SMS sender ID → B16b; drop-frontend's login screen (from B16's contract) → the demo;
  Ethio Telecom and telebirr → the parked phase-2 tasks

## Parked

The owner's calls only, one line each: `- <IDs> — superseded | deferred | blocked: why, who, when`. The board
reads these lines. A parked task is never picked. Remove its line to bring it back.

- [B09a](B09a/spec.md) — superseded: by B09g (DROP makes no refunds at telebirr, ADR-016), the owner, 22 Nov
  2026. Don't merge or resume `task/B09a`, and never combine its migration 0008 with main's.
- [B09f](B09f/spec.md), [B09i](B09i/spec.md), [B09k](B09k/spec.md), [B09m](B09m/spec.md) — deferred: telebirr
  payments are phase 2, after Ethio Telecom accepts the proposal and the demo, the owner, 23 Nov 2026
  (confirmed 25 Nov 2026). `TOPUP_ENABLED` stays OFF.
