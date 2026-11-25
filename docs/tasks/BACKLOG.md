# Backlog

Kept by the `project-lead` agent (mode `close`), started 25 Nov 2026. One row per item: `- [ ] what — source
(task, finding or commit) — what it unblocks`. A row is ticked `- [x] … **<ID>**` by the task that did it, and
removed once that task is merged. `make board` counts the open rows per section.

Follow-ups written before 25 Nov 2026 stay where they are: each report's `## Follow-ups`, and the follow-up
specs (B09h–B09m, B12a–B12c, B13a). Mode `scope` greps those reports for the files a task touches.

## 1. Review fixes no reviewer saw again

A fix made after a review, proven by a test that failed without it, that no reviewer re-read. One row per
merge: the task, the commit the review ran on, the verdicts then, the fix commits.

- none recorded yet

## 2. Waiting on someone outside this repo

- [ ] Ethio Telecom accepts the proposal and the demo — B16 spec, 25 Nov 2026 — unblocks telebirr phase 2
  (B09f, B09i, B09k, B09m, login with telebirr)
- [ ] telebirr's answers to Q1–Q4 (`docs/telebirr.md`) and the legal check — B09 — unblock the real adapter
  (`app/adapters/telebirr/real.py`)

## 3. Owed runs and the owner's reviews

Gates that were skipped or dropped at the owner's word. Each one is owed before the point it names.

- [ ] B09l: `make perf AB=main` (not run, on battery, 25 Nov 2026), with B09c's quiet A/B — before
  `PAID_BIDDING_ENABLED`
- [ ] B12: one `make chaos` run on the final checks (5d34b41 made `Run.check` stricter after the recorded
  run at 75cdc50) — before launch
- [ ] B12 criterion 3: the owner's review of `docs/runbooks/` — before launch
- [ ] B12: load runs at size, dropped 25 Nov 2026 to save time: S3 (criteria 4b, 4c and D9's audit-lock
  decision), S4 (B12c's batched cancel), S2, K; S1 and S2 need a Linux host for 20,000 viewers — before launch
- [ ] B12: the owner's call on the 200 bids/s target (one drop tops out near 185 bids/s on the laptop, report
  "Gap plan") — before launch

## 4. Follow-ups by the task that should take them

- [ ] Triage drop-frontend's contract requests (`make board` lists them): 17 are `proposed` there and none has
  an answer recorded here. For each: already in the contract (tell the frontend which version), take into a
  task, or decline with the reason — the owner, then a contract task
