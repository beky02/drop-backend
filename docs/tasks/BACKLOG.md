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
- [ ] The owner's AfroMessage account and its registered sender ID (approval time unverified, may take days; ask
  the questions at the end of `docs/sms-providers.md`) — plan O11, 25 Nov 2026 — unblocks B16b and M1's real SMS
- [ ] Ethio Telecom's word on safer play: limits, breaks, self-exclusion and the reality check are off in phase 1
  (the owner, O20: "we will add if Ethio Telecom asked us") — plan O20 — decides P5 (§3) and request 015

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
- [ ] B21: the capacity knee (B12 scenario K) re-measured with lobby connections, if B21 doesn't run it — B21
  spec, plan §8 — before the pilot (the plan names no point; B12's own K is owed before launch)
- [ ] Safer play decided again (limits, breaks, self-exclusion, reality check: `SAFER_PLAY_ENABLED`, request
  015) — plan O20, P5, ADR-021 (B17 drafts it) — before real money (`PAID_BIDDING_ENABLED` or
  `TOPUP_ENABLED` in production), or sooner if Ethio Telecom asks
- [ ] B16 D1 (how a telebirr login links to a phone account) and D4 (the ETB 1,000 balance cap): the owner's
  call — plan O11, P4 — after the demo (M2); D1 before telebirr login is built (phase 2)

## 4. Follow-ups by the task that should take them

drop-frontend's contract requests (`../drop-frontend/docs/contract-requests/`) go to the task the V2 joint plan
names (Appendix B, 25 Nov 2026). 004, 007 and 016 are done and closed there.

### B17

- [ ] Answer every request by number in CHANGELOG 0.13.0: 001, 002, 003 already in the contract (001's shared
  responses tidied in B18); 008 moot (free tokens locked off, O36; no returns, O1); 014 phase 2; 015 waits with
  safer play; the rest by task as below — plan Appendix B — drop-frontend closes them (the board lists all 17)

### B18

- [ ] 001: the shared 401/403 responses tidied — plan Appendix B
- [ ] 006: `$defs/base.type` (problem and WS base) — plan Appendix B
- [ ] 009: `/config` carries the consent version and links — plan Appendix B
- [ ] 010: `X-Server-Time` on REST and CORS exposing it — plan Appendix B
- [ ] 018: paid bids only (free-token fields deprecated, the flag locked OFF) — plan Appendix B

### B19

- [ ] 012: `imageSmall` / `imageMedium` — plan Appendix B
- [ ] 017, part: `endedAt` on the result (the receipts are B23's) — plan Appendix B

### B20

- [ ] 019: join while live (the phase kinds it relies on come from B26) — plan Appendix B

### B21

- [ ] 005: `paused` with `pausedAt` / `remainingMs`, times with ms, the ping rule — plan Appendix B
- [ ] 020: the in-progress rule for a repeated key, written for every keyed route — plan Appendix B

### B23

- [ ] 011: recent winners and the winner's photo consent — plan Appendix B
- [ ] 013: the https share page — plan Appendix B
- [ ] 017, part: bid receipts (`MyDropState.bids`) — plan Appendix B

### B12a

- [ ] A drop-length metric and alert (no hard stop, B26), and the TOO_LATE rate per phase (the 0:10 "Last call"
  on slow 3G) — plan §8 — before the pilot

### B12b

- [ ] The rate-limit work covers the OTP routes too (`/auth/otp/request`, `/auth/otp/verify`, `/auth/signup`),
  next to B16's own per-number and per-IP caps — plan §5 — take after B16 merges

### B12c

- [ ] The refund trigger: after B25 a postponed drop refunds nothing (O6) and the T−30 gate is gone, so an
  `ENTRY_FEE_REFUND` belongs to a cancelled drop only — plan O6, B25 spec — take after B25, or write it to B25's rule

### No task yet

- [ ] 014: the top-up's final status (`mayStillBePaid`) — plan Appendix B — phase 2, with telebirr top-ups
- [ ] 015: the reality-check flag — plan Appendix B — waits with safer play (P5, §3); the shape agreed in topic 4
  is kept for then
