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

Updated 27 Nov 2026, main `b35ab73` (contract 0.13.10, migration head 0015). M1 left: B16b (the sender ID). M2:
B26a → B20 → B21 (B26b with V14). M3: B22 → B25; B23b–e; B24.

- **In flight:** B26a — review, own worktree (migration 0016, contract 0.13.11); your two plan-gate answers are in.
- **Next:** [B24](B24/spec.md) — ledger presentation: `group`, `reference`, `dropCode`, `productName`, `bidNumber`,
  `?group=&q=` (M, ~1.5 h + gates). Beside B26a: wallet only, no migration or perf path; contract 0.13.12.
- **Then:** [B20](B20/spec.md) — join while live, once B26a merges (blocks B21, B22, B25); [B23e](B23e/spec.md) —
  the share page, after B26a (shares `config.py`); [B23b](B23b/spec.md), [B23d](B23d/spec.md), [B23c](B23c/spec.md).
- **Alongside, own session:** none (B26a and B24 are the two sessions).
- **Your asks:** park B23 as split (a Parked line like B19's); B26a's merge once its report and gates are in;
  delete `.env`'s two empty key-path lines (main's `make check` is red until then).
- **Owed before launch:** BACKLOG §3 — demo: `make gate DIFF=12a1bd2..b35ab73`, B16's, B16/B16c/B16a/B18a/B19a perf,
  a full `make verify`, rule 11; staging: B19a's deploy; pilot: B18 A/B, B21 knee; launch: handles; B12.
- **Waiting on others:** drop-frontend's V5a sync of B26a's golden patch → B26a's merge; its 0.13.9 and 0.13.10
  syncs (told 27 Nov 2026); V14 → B26b, B25; AfroMessage sender ID → B16b; request 021 (proposed) → B22.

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
