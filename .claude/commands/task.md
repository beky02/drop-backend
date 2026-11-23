---
description: Run a backlog task end-to-end — plan, implement, verify, report
argument-hint: <TASK_ID> [auto]
---
You are working on task **$ARGUMENTS** in drop-backend.

1. **Read**: `CLAUDE.md`, `docs/tasks/<ID>/spec.md`, the TDD sections it names, `contracts/openapi.yaml`, `contracts/ws-events.schema.json`, relevant `contracts/golden/*.csv`, and the READMEs of modules you will touch.
2. **Plan** → write `docs/tasks/<ID>/plan.md` with:
   - a table mapping **every acceptance criterion → test name(s)**;
   - files to add/change; migrations; contract changes (if any — contract first);
   - risks, and **any conflicts between docs** (do not resolve silently).
   If the second argument is not `auto`, **stop here and ask for approval.**
3. **Implement** on branch `task/<ID>`: tests first for `app/core`, money, locking and engine code; small commits.
4. **Verify**: run `make verify`. Fix until green. If the task touches the bid path, the engine, the gateway or the webhook, also run `make perf AB=main` on AC power and put the numbers in the report (B13): timing is never judged from `make verify`. For changes touching wallet, registrations, bids, engine, telebirr, auth or privacy, run the reviewer agents (`ledger-money`, `concurrency-clock`, `security-privacy`, `contract-keeper` as relevant) and address findings.
5. **Report** → `docs/tasks/<ID>/report.md`: what changed, criteria ↔ evidence (test output, numbers), deviations, follow-ups. Open a PR titled `<ID>: <title>`.

Never: hand-edit golden CSVs, edit applied migrations, add bots/simulated bidders, log PII, or broadcast before commit.
