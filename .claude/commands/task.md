---
description: Run a backlog task end-to-end — pick (project-lead), plan, implement, verify, report, merge on a yes, hand over the next one
argument-hint: <TASK_ID | next> [auto]
---
You are working on task **$ARGUMENTS** in drop-backend. The first word is the task ID (`B16`; `b16` means
`B16`) or `next`; no ID, or `auto` alone, also means `next`. A later word `auto` means don't stop for plan
approval.

The `project-lead` agent (`.claude/agents/project-lead.md`) is the project manager and senior backend engineer:
it picks the task (step 0), scopes it before the plan (step 1) and closes it out after (step 5). You build it;
the reviewers review it. Never end a task without saying what comes next.

**Chain mode.** When `/pm` started this session (its first message says so): run as `auto`, and the owner's
answers in that message count as gate answers. Stop only where auto mode stops (below); then ask and end your
turn, since `/pm` hears of you only when your turn ends. Step 6 merges without asking when `make gate` is
green, `make perf AB=main` ran where required, and no BLOCKER or MAJOR is open. Never start another task. The
first sentence of your last message is the outcome: "<ID> done, merged into main `<sha>`.", "<ID> waiting for
you: <question>." or "<ID> blocked: <why>."

**Stop and ask, even in auto mode,** when: docs disagree (CLAUDE.md: list it in plan.md, don't pick), the spec
has open D-decisions or isn't approved and no answer was given, a product or money rule is undecided, the task
needs a breaking contract change, a golden CSV changes, or something irreversible is needed.

0. **Pick** (only for `next`). Launch `project-lead` with mode `next` in the foreground. Its OPEN line comes
   first: a finished branch → ask the owner to merge it (or go on without it); a task in progress → that is
   the pick, resumed. Otherwise take its NEXT. Not `auto`: show the pick in one line and ask "Start <ID>" /
   "<its THEN 1> instead" / "Stop". `auto`: take it. Carry its ASKS FOR THE OWNER to the plan gate.
   **Resume:** if `task/<ID>` exists, switch to it, read the plan, the report and `git log main..HEAD`, and
   continue where they stop. **Fresh:** from a clean `main`, every dependency done on the board
   (`make board`), create `task/<ID>`.
1. **Scope, then read.** Launch `project-lead` with mode `scope <ID>` in the foreground. `READY TO PLAN: no` →
   stop and show the owner what is missing. Its brief feeds the plan. Then read `CLAUDE.md`,
   `docs/tasks/<ID>/spec.md`, the TDD sections it names, `contracts/openapi.yaml`,
   `contracts/ws-events.schema.json`, relevant `contracts/golden/*.csv`, and the READMEs of modules you will
   touch. For broad exploration use the Explore subagent.
2. **Plan** → write `docs/tasks/<ID>/plan.md` with:
   - a table mapping **every acceptance criterion → test name(s)**;
   - files to add/change; migrations; contract changes (if any — contract first);
   - the lead's backlog rows taken, its gates and review panel;
   - risks, and **any conflicts between docs** (do not resolve silently), and the D-decisions for the owner.
   Not `auto`: **stop here and ask for approval.** `auto`: write "auto-approved" at the top and go on.
   Commit `<ID>: plan`.
3. **Implement** on branch `task/<ID>`: tests first for `app/core`, money, locking and engine code; small
   commits `<ID>: <what>`.
4. **Verify**: run `make gate` on AC power (check `pmset -g batt`, `df -h`, `uptime` first): the static steps,
   every fast test, the slow tests the diff reaches, and, when the task touches a perf path (the bid path, the
   engine, the gateway, the webhook, the HTTP stack: CLAUDE.md "How to work"), `make perf AB=main` on the perf
   tests it reaches, after pytest (B13, B13b). Fix until green. Put the gate's selection, its table and the perf
   numbers in the report: timing is never judged from `make verify` or the gate's pytest. The full
   `make verify` runs only at the owner's word. For changes touching wallet, registrations, bids, engine,
   telebirr, auth or privacy, run the reviewer agents (`ledger-money`, `concurrency-clock`, `security-privacy`,
   `contract-keeper` as relevant; the lead's panel) and address findings. Run reviewers before or after
   `make gate`, never alongside it: they load the machine and its timing guards fail. One `make gate` on the
   final commit.
5. **Report** → `docs/tasks/<ID>/report.md`: what changed, criteria ↔ evidence (test output, numbers),
   deviations, follow-ups, and every gate that didn't run. Then launch `project-lead` with mode `close <ID>`
   in the foreground, and check its edits (`git diff --stat`): only `docs/tasks/BACKLOG.md`, README's Next up,
   and any new follow-up spec. Undo anything else. Commit `<ID> report`.
6. **Finish.** Tell the owner briefly: what was built, the evidence (gate, perf), the findings fixed or
   left, **Next:** the lead's pick in one line, and **Your asks**. Then ask one question: "Merge `task/<ID>`
   into main?" ("Merge" / "Not yet"); in chain mode, merge when the rule above holds. On a yes:
   `git switch main`, `git merge --no-ff task/<ID> -m "Merge task/<ID>: <summary>"`, then `make check`. A
   conflict or a red check stops you (`git merge --abort` for a conflict). Never push.

Never: hand-edit golden CSVs, edit applied migrations, add bots/simulated bidders, log PII, or broadcast before commit.
