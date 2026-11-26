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

Updated 26 Nov 2026, main `747b297`. Order from the [V2 joint plan](../v2-joint-plan.md) §5.

- **In flight:** [B13b](B13b/spec.md) — finished, `make gate` green; waits for your merge word (MAJOR 3 and 5 open,
  criterion 3 not met on a bid-path diff: BACKLOG §3), so chain mode doesn't merge it.
- **Next:** [B18a](B18a/spec.md) — paid bids only (018), contract 0.13.2 (M, ~2 h + gates, an estimate from its six
  criteria). Demo blocker; after B13b's merge, the first task on `make gate` with perf (bid path).
- **Then:** M1 [B16](B16/spec.md) phone login (after B17a) → [B16a](B16a/spec.md) → [B16b](B16b/spec.md); M2
  [B19](B19/spec.md) → [B26](B26/spec.md) → [B20](B20/spec.md) → [B21](B21/spec.md), one at a time.
- **Alongside, own session:** [B17a](B17a/spec.md) — ADR-018–021, ADR-016 and ADR-013, `docs/decisions/` only: no file
  shared with B18a (B18a amends ADR-009, not in B17a's list). Blocks B16 and B26. Never two gate runs at once.
- **Your asks:** B13b: merge as is, or widen the perf paths / cut the route rule first? B18a's D1–D4; start B17a;
  CLAUDE.md's wording (rules 5, 9 with B18a, 11) and project-lead.md's gate prose; AfroMessage → B16b; O13 → B16.
- **Owed before launch:** BACKLOG §3 — the demo: one full `make verify` after B18 and B13b (your word), CLAUDE.md's
  wording; the pilot: B18's HTTP perf A/B, B21's knee; B09l perf before paid bidding; B12's chaos, runbooks, load at
  size, 200 bids/s; safer play before real money; B16 D1/D4; B13b's gate calls at its merge.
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
