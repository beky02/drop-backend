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

Updated 25 Nov 2026, main `52d8ed6`. Order from the [V2 joint plan](../v2-joint-plan.md) §5.

- **In flight:** [B17](B17/spec.md) — plan written, waiting for your gate (D1–D4 in its plan): the V2 contract 0.13.0,
  contract only (L, ~3–3.5 h + gates); the ADR-018–021 drafts proposed as B17a.
- **Next:** [B18](B18/spec.md) — config, CORS, server time, paid bids only (S, ~1–1.5 h + gates). Phase-1 demo
  blocker, first on 0.13.0.
- **Then:**
  - **M1, phone login (checked backend-only):** [B16](B16/spec.md) phone login (L, split at scope), then
    [B16a](B16a/spec.md) demo money, [B16b](B16b/spec.md) AfroMessage (needs your account).
  - **M2, the first phone demo:** [B19](B19/spec.md) → [B26](B26/spec.md) → [B20](B20/spec.md) → [B21](B21/spec.md), never
    beside each other or another bid-path or engine task (`make perf AB=main`). B21 lands with drop-frontend's V5, B26's golden with V5a.
  - **M3, V2 complete:** [B22](B22/spec.md) → [B25](B25/spec.md), [B23](B23/spec.md), [B24](B24/spec.md).
  - **Before the pilot:** [B12a](B12a/spec.md) metrics and alerts; [B12b](B12b/spec.md) security, its rate limits now
    with the OTP routes (after B16); [B12c](B12c/spec.md) money and capacity (after B25: its refund trigger changes).
- **Alongside, own session:** B17a — the ADR-018–021 drafts, `docs/decisions/` only (if you approve the split); risk:
  the contract cites the ADR numbers. After B17: B18 or B16 beside B19 (other modules); each patch-bumps
  `info.version` and B16/B19 both add migration 0013: merge in order, one `make verify` at a time.
- **Your asks:** B17's gate (the marks' form, `/config topup`, the B17a split and who amends the ADRs and the TDD,
  the conditions before real money); open the AfroMessage account, register the sender ID, ask
  [sms-providers.md](../sms-providers.md)'s last questions → B16b; O13's blocked words → B16
- **Owed before launch:** BACKLOG §3 — B09l perf (before paid bidding), B12 chaos rerun, runbook review, load at size,
  the 200 bids/s call; safer play again before real money (P5); B16 D1/D4 after the demo (P4); B21's knee if skipped
- **Waiting on others:** AfroMessage sender ID → B16b; drop-frontend's V5 / V5a → M2 (with B21 / B26); Ethio Telecom
  and telebirr → the parked phase-2 tasks, and safer play (P5)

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
