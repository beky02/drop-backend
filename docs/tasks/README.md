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

Updated 27 Nov 2026, main `d337806` (contract 0.13.7, migration head 0015). M1 left: B16e → B16b. M2: B19 split
into B19a (done) and B19b; B20, B22, B24, B25 need B19a only, B23 needs B19b; B26 → B20 → B21.

- **In flight:** none
- **Next:** [B16e](B16e/spec.md) — the rename, `PATCH /me/handle` (M, ~1.5–2 h + gates), main checkout, chain
  mode. M1's order (B16d → B16e → B16b; D1, D2 answered); its plan gate asks B13b MAJOR 3 again (`users`).
- **Then:** [B19b](B19b/spec.md) — results and the bid log's order (blocks B23; MAJOR 3 again); [B26](B26/spec.md) —
  no hard stop, "Last call" (blocks B20 → B21, B22, B25; golden). [B16b](B16b/spec.md) when the sender ID comes.
- **Alongside, own session:** [B27](B27/spec.md) — `make dev` starts: key paths checked early, mock defaults, the
  Postgres port (S, worktree). No contract, migration or shared file; drop-frontend's real-backend e2e waits on it.
- **Your asks:** B27's D1, D2 and B16e's MAJOR 3 at their plan gates; your word on the owed gates (B16d + B19a: one `make gate DIFF=12a1bd2..d337806`).
- **Owed before launch:** BACKLOG §3 — demo: B16/B16d/B19a gates, B16/B16c/B16a/B18a/B19a perf, a full `make verify`,
  rule 11; staging: B19a's deploy; pilot: B18 A/B, B21 knee; real money: B16 residual, safer play, age, B09l; B12.
- **Waiting on others:** AfroMessage sender ID → B16b; drop-frontend's 0.13.4–0.13.7 syncs (all told; 0.13.7 with
  B19a's deploy) → its sign-up, V14, code links; V5 / V5a → B21 / B26; V14 → B25's, B26's admin create.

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
