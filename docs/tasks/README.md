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

Updated 28 Nov 2026, main `4bf5bab` (contract 0.13.15, migration head 0016). M1 left: B16b (the sender ID).
M2: B21b, B21c, B20b, B20c (B26b with V14). M3: B22 → B25; B23b–d.

- **In flight:** [B23d](B23d/spec.md) — own worktree (`task/B23d`, 0017, 0.13.16): its slow run hung over an hour,
  /pm stopped it at 16:53 with a stack dump; B23d is finding the hanging test. [B21a](B21a/report.md) merged `4bf5bab`.
- **Next:** [B21b](B21b/spec.md) — the bid log for players while live, `paused` with `pausedAt` / `remainingMs`, the
  pause on `bid_now`'s floor (M, ~2 h + gates, assumed). Blocks M2 (V5's pause, request 005); no migration.
- **Then:** [B21c](B21c/spec.md) — the decision ceiling, 020 (its D1 the owner's at plan; never beside B21b);
  [B20b](B20b/spec.md) — 0018 after B23d's 0017, perf, unblocks B22; [B20c](B20c/spec.md); [B23b](B23b/spec.md)
  after B26a's perf; [B23c](B23c/spec.md) (022 the owner's).
- **Alongside, own session:** B21b beside B23d: it shares only the contract chain (0.13.17 after B23d's 0.13.16) and
  `tests/contract/test_b17_v2_contract.py`; its `make gate` and perf wait for B23d's gate to finish.
- **Your asks:** the owed perf, alone, `make dev` stopped: B26a's `make perf AB=cf43158`, B20a's `AB=363ad2a`, then
  B21a's `AB=22602bb`; `.env`'s `SHARE_URL_TEMPLATE` → `https://localhost:3000/d/{code}` (or delete the line);
  B27b's by-hand `make dev` on an empty dev database, then `make seed-drop`.
- **Owed before launch:** BACKLOG §3 — demo: `make gate DIFF=12a1bd2..4bf5bab`, B16's, B16/B16c/B16a/B18a/B19a/
  B26a/B20a/B21a perf, a full `make verify` (with B20a's and B21a's timed margins), rule 11; staging: B19a/B23e/B26a
  deploys; pilot: B18 A/B, B21a's knee (load viewers on sessions first), share previews; launch: handles; B12.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.15 (0.13.11 with F37, 0.13.13 with F14; 0.13.15 told 28
  Nov 2026, with V5); V5 → B21's deploy; V14 → B26b, B25; AfroMessage sender ID → B16b; 021 → B22; 022 → B23c.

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
