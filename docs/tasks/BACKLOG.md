# Backlog

Kept by the `project-lead` agent (mode `close`), started 25 Nov 2026. One row per item: `- [ ] what — source
(task, finding or commit) — what it unblocks`. A row is ticked `- [x] … **<ID>**` by the task that did it, and
removed once that task is merged. `make board` counts the open rows per section.

Follow-ups written before 25 Nov 2026 stay where they are: each report's `## Follow-ups`, and the follow-up
specs (B09h–B09m, B12a–B12c, B13a). Mode `scope` greps those reports for the files a task touches.

## 1. Review fixes no reviewer saw again

A fix made after a review, proven by a test that failed without it, that no reviewer re-read. One row per
merge: the task, the commit the review ran on, the verdicts then, the fix commits.

- [x] **B17** — reviews on `dbbe624`: security-privacy no BLOCKER, 8 MAJOR, 12 MINOR; contract-keeper no BLOCKER,
  4 MAJOR, ~30 MINOR (re-run on `9498b4c`, which re-read the first security fixes). Not re-read: `63ecf55`
  (contract-keeper fixes, security fixes, the owner's two answers), `e93c3bb` (drop-frontend's three fixes). Closed:
  B18's contract-keeper and security-privacy re-read both, nothing at BLOCKER or MAJOR; their minors fixed in
  `650f71f` **B18**
- [ ] **B18** — reviews on `67e11da`: security-privacy 0 BLOCKER, 0 MAJOR, 7 MINOR; concurrency-clock 0, 0, 9;
  contract-keeper 0, 4 MAJOR, 9 MINOR. Fixes `81d1539` and `650f71f`, each re-read by its reviewer (all closed). Not
  re-read: `c41e52f` (the re-reads' seven nits)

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
- [ ] B18: the full `make verify` (stopped before its pytest step) and `make perf AB=main`, not run at the owner's
  word (25 Nov 2026); the change-scoped gate ran instead, and the three HTTP-stack perf tests once, no A/B (report
  "Gates") — one full `make verify` on main after B18's merge before the demo (or the first full run B13b's D2
  rule sets, if sooner); the HTTP-stack perf tests A/B against `26f3677` before the pilot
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
  015) — plan O20, P5, ADR-021 (B17a drafts it; B20's guard refuses the paid flags in production while it is off)
  — before real money (`PAID_BIDDING_ENABLED` or `TOPUP_ENABLED` in production), or sooner if Ethio Telecom asks
- [ ] CLAUDE.md's wording, the owner's to approve: rule 5's replay exceptions gain "a replayed OTP verify or sign-up
  mints a new session"; rule 9 without `FREE_TOKENS_ENABLED` (O36); rule 11's copy "Verified · number hidden"
  (drop-frontend's rule 9) — B17 report, joint plan §7 — before the demo (rule 9's text goes with B18a, which locks
  free tokens; rule 5's with B16, which builds the replay)
- [ ] B16 D1 (how a telebirr login links to a phone account) and D4 (the ETB 1,000 balance cap): the owner's
  call — plan O11, P4 — after the demo (M2); D1 before telebirr login is built (phase 2)

## 4. Follow-ups by the task that should take them

drop-frontend's contract requests (`../drop-frontend/docs/contract-requests/`) go to the task the V2 joint plan
names (Appendix B, 25 Nov 2026). 004, 007 and 016 are done and closed there.

### B16

- [ ] Redact verify's `code` on `/auth/otp/verify` (the body keeps `{phone, code}`, the contract-keeper's call
  against security's rename), route-specific: the PII test posts a known code and asserts it is in no log line and
  no stored key row — B17 security-privacy MAJOR 3, B18 security-privacy (on `63ecf55`)
- [ ] The OTP caps can't be used to keep a number's owner out: per number and per client IP, a repeat inside
  `resendAvailableAt` not counted — B17 security-privacy (left) — next to B12b's rate-limit row
- [ ] The replay state (verify, sign-up) kept with the code or token, hashed with a server secret, deleted at
  expiry — B17 security-privacy fixes, report Follow-ups
- [ ] INVALID_CODE vs CODE_EXPIRED tells a caller a code was asked for: kept (O10 stands); B16's plan writes the
  residual risk — B17 security-privacy (left)

### B18

- [x] 001: the shared 401/403 responses tidied — plan Appendix B **B18**
- [x] 006: `$defs/base.type` (problem and WS base) — plan Appendix B **B18**
- [x] 009: `/config` carries the consent version and links — plan Appendix B **B18**
- [x] 010: `X-Server-Time` on REST and CORS exposing it — plan Appendix B **B18**
- [x] A test of the drift CLI's exit code on B17's two new drift kinds (a served route still marked, an unmarked
  route not served; today only the report's `ok` is tested) — B17 contract-keeper (minor) **B18**
  (`test_contract_drift_cli.py::test_cli_exit_codes`)

### B18a

- [ ] 018: paid bids only (free-token fields deprecated, the flag locked OFF), contract 0.13.2 — plan Appendix B,
  B18 plan G1 — in [B18a's spec](B18a/spec.md), with what "refuses `FREE_TOKENS_ENABLED`" means (B18 plan §6,
  conflict 6: no admin flags route; `make flags-on` turns it on today): its D1

### B19

- [ ] 012: `imageSmall` / `imageMedium` — plan Appendix B
- [ ] 017, part: `endedAt` on the result (the receipts are B23's) — plan Appendix B
- [ ] An admin product route if drop-frontend's V14 needs image sizes and categories before admin create takes them;
  012's sizes as the request gives them — B17 report — B19's plan asks drop-frontend
- [ ] `/drops/by-code/{code}` joins the anonymous cacheable reads (`_PUBLIC_DROP_READ`; today it would be
  `no-store`, which fails safe), and the anonymous drop reads' errors get `no-store` (a 404 is heuristically
  cacheable; older than B18) — B18 report Follow-ups

### B20

- [ ] 019: join while live (the phase kinds it relies on come from B26) — plan Appendix B
- [ ] The safer-play guard, **production only** (the owner, 25 Nov 2026): production refuses `PAID_BIDDING_ENABLED`
  / `TOPUP_ENABLED` while safer play is off; staging keeps the paid flags on with demo money — B17 plan D4, ADR-021
- [ ] WS `snapshot.maxBids` and `you.maxBids` (marked B20), and `registered` sent after a late join while LIVE —
  B17 contract-keeper — in B20's spec

### B21

- [ ] 005: `paused` with `pausedAt` / `remainingMs`, times with ms, the ping rule — plan Appendix B
- [ ] 020: the in-progress rule for a repeated key, written for every keyed route — plan Appendix B
- [ ] One `sample_db_clock(engine, within_s)` in `modules/live`'s interface for the gateway and the API (the API has a
  copy today; the gateway's warms up with `SELECT 1`, so its timed read pays the prepare, and has no time bound) —
  B18 concurrency-clock — B21, or the next task that changes `modules/live`
- [ ] `Config.bid`'s `x-pending` removed when the bid decision ceiling is enforced — B18 contract-keeper

### B23

- [ ] 011: recent winners and the winner's photo consent — plan Appendix B
- [ ] 013: the https share page — plan Appendix B
- [ ] 017, part: bid receipts (`MyDropState.bids`) — plan Appendix B
- [ ] The delivery photo: served from DROP's host only, re-encoded without metadata, unpublished within a minute of
  a withdrawn consent, never a proof URL — B17 security-privacy, 0.13.0's photo rules
- [ ] `recipient_name` into the log redaction's keys (a typed claim name is never logged or audited, and deleted with
  the phone) — B17 security-privacy
- [ ] `Config.links.shareHost`'s `x-pending` removed when the share page is served — B18 contract-keeper

### B24

- [ ] Ask drop-frontend whether `?q=` also matches a typed drop code (`DR-7K2Q9` vs the reference `DRP-7K2Q9-…`) —
  B17 contract-keeper (left) — at B24's scope

### B25

- [ ] The two-admin postpone (the owner, 25 Nov 2026): 202 + `approvalId`, `AdminApproval.action` `postpone` with
  `startAt`, the approvals guard's new kind — B17 report, 0.13.0 — in B25's spec; ADR-013's text is B17a's
- [ ] Admin create's request changes (B26 refuses `maxDurationS`, B25 refuses `minRegistrations`) land in patches together
  with drop-frontend's V14 admin console — B17 contract-keeper (lockstep) — B26 first, then B25
- [ ] The owner's call: postpone has no cap on how often or how far ahead, and entries are never refunded; a cap, or
  a refund window after N days? Does cancel's creator rule apply to postpone? — B18 security-privacy (on `63ecf55`) —
  at B25's gate

### B26

- [ ] concurrency-clock didn't read 0.13.0's A3–A6 wording (optional in B17, not run): B26's and B20's reviews read
  the clock and join text they build — B17 plan §9, report Reviews
- [ ] "Last call" (LAST 0:10 from 60 min) into `DEFAULT_DROP_PHASES` and `Config.defaultDrop`'s `x-pending` removed;
  `validate_phase_kinds` into admin create; `validate_phases(…, None)` everywhere; an upper cap on `fromS` / `resetS`
  once the safety stop is gone — B18 report Follow-ups, plan §6 conflict 1

### B12a

- [ ] A drop-length metric and alert (no hard stop, B26), and the TOO_LATE rate per phase (the 0:10 "Last call"
  on slow 3G) — plan §8 — before the pilot

### B12b

- [ ] The rate-limit work covers the OTP routes too (`/auth/otp/request`, `/auth/otp/verify`, `/auth/signup`),
  next to B16's own per-number and per-IP caps — plan §5 — take after B16 merges
- [ ] The claim's `{contactPhone}` request hash in `idempotency_keys` (append-only, since B10): an HMAC with a server
  secret, so the key table can't be matched against phone numbers — B17 security-privacy (left, pre-existing)
- [ ] CORS headers on the ingress's own answers (400, 403, 404, 413, 429): an exact `map $http_origin` from the same
  allowlist, `add_header … always` in `problem.conf`, `Vary: Origin` — B18 security-privacy M6 — before any
  deployment where the mini-app's origin differs from the API's (the contract says they lack them today)

### B12c

- [ ] The refund trigger: after B25 a postponed drop refunds nothing (O6) and the T−30 gate is gone, so an
  `ENTRY_FEE_REFUND` belongs to a cancelled drop only — plan O6, B25 spec — take after B25, or write it to B25's rule
- [ ] `/config` under a saturated pool: each request still waits up to `DB_POOL_TIMEOUT_S` before it serves the last
  flags; a single-flight refill would spare the pool — B18 security-privacy (M4's nit)

### No task yet

- [ ] 014: the top-up's final status (`mayStillBePaid`) — plan Appendix B — phase 2, with telebirr top-ups
- [ ] 015: the reality-check flag — plan Appendix B — waits with safer play (P5, §3); the shape agreed in topic 4
  is kept for then
- [ ] drop-frontend's V14 admin console reads `/config` from the public address (the contract says so); serving it
  on the admin surface too would change ADR-017's "admin serves `/admin/*` only" — B18 report Follow-ups — the owner's
  call, with V14
