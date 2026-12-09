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

Updated 9 Dec 2026 (contract 0.13.46, migration head 0028). B37 merged into main (contract
0.13.46, no migration): `/winners` gains category/kit chips and the stats row. Staging
runs 0.13.44; 0028, 0.13.46 and the placeholder support link wait for your next redeploy (migrate first, between
drops). M1 built: your AfroMessage test send left (B16b). M2: V14 / F11 builds on B26c. M3: B23f (the photo).

- **In flight:** [B38](B38/spec.md) — each bid's clock in the bid log (S–M, ~2–3 h; drop-frontend's request 029 for
  the Winner detail page). Started 9 Dec on your go.
- **Next:** [B35](B35/spec.md) part 1 — Telegram sign-in: the account link and status (L in all, ~5–6 h + gates;
  split at its plan gate: the account and status first, then the bot and webhook). On your go.
- **Then:** [B32](B32/spec.md) — close and cancel on the socket with no read per player (drop-frontend's 026), on your
  go; [B21j](B21j/spec.md) — after your D1; [B12h](B12h/spec.md) after B21j.
- **Alongside, own session:** [B12i](B12i/spec.md) criterion 1 — the placement's order checks in the invariants
  (S–M): no migration, contract or perf path, no file B35 touches (assumed); its gate runs after B35's.
- **Not to pick yet:** [B23f](B23f/spec.md) — after the media answer. [B12e](B12e/spec.md) — your go for every perf
  test (it would cover B33's, B34a's, B34b's and B36's owed perf, and gives `/winners` its index); [B12f](B12f/spec.md)
  after it; [B12g](B12g/spec.md) — the timeout value; [B16f](B16f/spec.md) — until B12a or V14 reads delivery state.
- **Your asks:** (1) B37's review fixes weren't re-read (BACKLOG §1), like B36's: say if you want a re-read before
  the merge. (2) Pick for BACKLOG §4's `HTTP_STACK` row (B37 met its trigger): add `shared_reads.py` to
  `tools/selection.py` plus a CLAUDE.md line, or narrow CLAUDE.md. (3) Redeploy staging: 0028 first, with no drop
  live or paused (drops run 8–15 Dec evenings), then the code with 0.13.46; drop-frontend ships F90b and F100's stats
  row once staging answers. (4) A quiet slot on AC power for the owed gates and perf (B36's every perf test covers
  B37's). (5) Your go for B35 and B32; B21j's D1. (6) Vercel's DROP_IMAGE_ORIGINS lacks images.unsplash.com.
  (7) Staging: the gateway's Health Check Path `/livez`?; B25e's deploy steps; the 4 Dec checks.
- **Owed before launch:** §3 — demo: the owed gates (B21d…B31a, B25d–e, B26c, B27c, B12c–d, B16g, B28a, B28b, B33,
  B34a, B34b, B36, B37) and perf (B20b…B31a, B25d–e, B28b, B33, B34a, B34b, B36 every test, B37), the timed entries
  (B25, B30, B28b), full verify, rule 2/11, PRD; staging: the smoke checklist, the day-30 Postgres, 0017, 0020–0028,
  0.13.46; paid production: B20e, KYC; pilot: B18 A/B, B21a knee; launch: B12.
- **Waiting on others:** drop-frontend: 0.13.45 for F90b and 0.13.46 for F100 (after B37's merge and staging's
  redeploy), their 027 and 028 → `in-contract`; 0.13.43 with 0.13.44 at the start of F81 (not types-only); their 024
  → `in-contract`; F75's merge. Your admin UI design → V14's plan. AfroMessage's sender name → production SMS. The
  media host → B23f.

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
- [B20e](B20e/spec.md) — deferred: held with phase 2's top-ups (`TOPUP_ENABLED` OFF), B20d plan D6, 29 Nov 2026.
- [B21](B21/spec.md) — superseded: split into B21a (merged 4bf5bab), B21b and B21c, the owner, 28 Nov 2026.
- [B22](B22/spec.md) — superseded: split into B22a (merged 6cd6c49), B22b (merged 6f05447), B22c (merged 7aca598),
  B22d (merged 1cfb168), B22f (merged a9e0d75), B22e (merged ee72fc5) and B22g, the owner, 29 Nov 2026.
- [B23](B23/spec.md) — superseded: split into B23a (merged b35ab73), B23b (merged daffd9f), B23c (merged fce2cd9), B23d, B23e and
  B23f, the owner, 28 Nov 2026.
- [B25c](B25c/spec.md) — superseded: folded into B26c (merged `26c1eed`, 3 Dec 2026) at B26c's plan gate, under the
  owner's standing approval; the owner started B26c and chose its version (0.13.36).
- [B26](B26/spec.md) — superseded: split into B26a (merged f6b45b0), B26b (merged b85a3b8) and B26c, the owner, 28 Nov 2026.
- [B34](B34/spec.md) — superseded: split into B34a (merged `63d452f`) and B34b at its plan gate (the lead's proposal,
  drop-frontend's PM agreed), under the owner's "Yes, start B34", 5 Dec 2026.
- The starter drop (no task ID yet) — deferred: no starter drop for now, the owner, 25 Nov 2026 (plan O2, P3);
  kept parked when the V3 Home design showed one, the owner, 5 Dec 2026 (`docs/v3-joint-plan.md`).
  No drop `kind`, eligibility, `starterDrop` config, Home card or airtime prize in phase 1.
