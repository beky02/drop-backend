# Backlog

Kept by the `project-lead` agent (mode `close`), started 25 Nov 2026. One row per item: `- [ ] what — source
(task, finding or commit) — what it unblocks`. A row is ticked `- [x] … **<ID>**` by the task that did it, and
removed once that task is merged. `make board` counts the open rows per section.

Follow-ups written before 25 Nov 2026 stay where they are: each report's `## Follow-ups`, and the follow-up
specs (B09h–B09m, B12a–B12c, B13a). Mode `scope` greps those reports for the files a task touches.

## 1. Review fixes no reviewer saw again

A fix made after a review, proven by a test that failed without it, that no reviewer re-read. One row per
merge: the task, the commit the review ran on, the verdicts then, the fix commits.

- [ ] **B18** — reviews on `67e11da`: security-privacy 0 BLOCKER, 0 MAJOR, 7 MINOR; concurrency-clock 0, 0, 9;
  contract-keeper 0, 4 MAJOR, 9 MINOR. Fixes `81d1539` and `650f71f`, each re-read by its reviewer (all closed). Not
  re-read: `c41e52f` (the re-reads' seven nits)
- [ ] **B13b** — review on `a56f898`: concurrency-clock 1 BLOCKER, 4 MAJOR, 4 MINOR, 2 NIT, 1 question (Q3). Fix
  `ffdcb28`, re-read on `ffdcb28`: BLOCKER 1, MAJOR 2 and MAJOR 4 closed; the re-read added 2 MINOR, 1 NIT. Not
  re-read: `013b334` (the re-read's minors: `logging.py`'s perf reach, a perf path with no perf id is red),
  `dd23943` (CLAUDE.md names `ratelimit.py` and `json_body.py`). MAJOR 3 and MAJOR 5's `uv.lock` half open, the
  owner's (§3); MAJOR 5's migration half done by B13d (D2)
- [ ] **B18a** — reviews on `4957436` (assumed: the report names no commit; the last one before the fixes), per the
  report's table: ledger-money 0 BLOCKER, 0 MAJOR, 4 MINOR; contract-keeper 0, 0, 2; concurrency-clock 0, 0, 1; NITs.
  Fix `3c2ef7b`, not re-read (its static steps, fast tests and 203 slow tests ran green). MINORs 3 and 4 left (§3)
- [ ] **B13d** — review on `1e37988` (assumed: the report names no commit; the last one before the fixes):
  concurrency-clock 0 BLOCKER, 7 MAJOR, 3 MINOR. Fixes `b1c2904` (the `tools/` table owners) and `a4a0feb` (M1–M7,
  m1–m3), not re-read; `make gate` green on `a4a0feb` (fast tests incl. `test_selection.py`, 24 slow tests). m2 half
  left: [B13e](B13e/spec.md)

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
  "Gates"). B13b ran no full `make verify` either (its D2), though it changed `tools/gate.py`, which verify runs —
  one full `make verify` on main after B18's, B13b's and B18a's merges before the demo, at the owner's word; the
  HTTP-stack perf tests A/B against `26f3677` before the pilot
- [ ] B18a: `make perf AB=main`, **owed at the owner's word** ("lets leave the make perf, we will handle it later",
  26 Nov 2026, through /pm): B18a merged without it. The selection: all 18 perf tests (the bid path reaches every
  perf file through `app.entrypoints.api`; the version bump in `api.py` adds the 6 HTTP ones), `ROUNDS=2`, ~15–20 min
  plus up to 3 min settle, on AC power with nothing else running. The bid lost a statement (14 → 13), so no
  slowdown is expected; that is not measured. Run it with `AB=abbbabd` (main before B18a's merge; main has moved
  since) — the owner's "later", before the demo at the latest. Its full `make gate`
  selection (1,881 of 1,883 slow tests; 390 + 203 ran, report "What ran") — the full `make verify` above covers it
- [ ] B18a, the owner's calls on ledger-money MINORs 3 and 4 (report "Reviews", Follow-ups): revoke `drop_app`'s
  INSERT/UPDATE on `free_tokens` in a new migration ("no grant" is code-enforced only; token test helpers then
  write as the migrator); a `usable_free_token` invariant (an unused, unvoided row after 0013); `cancel_refund_missing`'s
  token clause back, scoped to cancels before 0013's `changed_at` — with B12c if yes — before the pilot (assumed:
  the report names no point)
- [ ] B18a, before its first production deploy: `SELECT count(*) FROM free_tokens` = 0 (the report's and CSV's
  zeros then hide no past); deploy the code with or before 0013, the old worker and engine stopped first (0013's
  docstring) — into `docs/runbooks/` with the owner's runbook review (B12 criterion 3 below)
- [ ] B13b: the owner's calls that hold its merge (report "Reviews", Follow-ups 1; chain mode doesn't merge with a
  MAJOR open): widen the perf paths to the bid transaction's code (drops, wallet, limits, flags, free_tokens, users,
  `shared/db.py`, outbox, idempotency: concurrency-clock MAJOR 3); a `uv.lock` change runs every perf test (MAJOR
  5's other half); criterion 3 (B09l took 26.5 min under load 4–8, not ~15): cut the route rule's helper symbols
  (−22 files, −427 tests on B09l, and the tests that bid through `post_bid`) or keep them ([B13e](B13e/spec.md)'s
  plan gate can take it) — before the first task that changes that code with no perf path in its diff
- [x] B13b MAJOR 5, the migration half: a new migration on a table in `BID_TABLES`, an edited applied one, or one
  `tools/selection.py` can't read runs every perf test — B13b review, B13d D2 — **B13d**
- [ ] B13d D2's cost, the owner's to revisit: with `BID_TABLES` widened by review M1 (22 tables), nearly every
  migration on a core table runs every perf test (~15–20 min, `make perf AB=main`, at the owner's yes in chain
  mode); B16's 0014 (`users`) is the first — B13d report Follow-ups 2 — after B16's gate, before B19's (its
  `drops.code` migration; assumed the next one on a core table)
- [ ] B13b: the owner's calls on the perf trigger's minors (report "Reviews", Follow-ups 1): the reconcile's files
  (MINOR 7) and the outbox relay (MINOR 8) as perf paths; changed perf tests and perf helpers run (MINOR 6); a
  cross-session lock in `build/` for verify, gate, perf, load and chaos (Q3); optionally, perf's walk cut at
  `tests._api` → `app.entrypoints.api` — the report names no point
- [ ] B13b: `.claude/agents/project-lead.md:37–39` still says "`make verify` takes about 30 minutes … Both are
  required before a report", stale since `make gate` — the owner's wording (report "Not reworded", Follow-ups 4);
  until then the lead plans by the GATES line and CLAUDE.md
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
  015) — plan O20, P5, ADR-021 Decision 5 (B20's guard refuses the paid flags in production while it is off).
  Before it is turned on, the reality check (O19, request 015) and the safer-play `/config` keys (a contract patch)
  are built, else turning it on lifts the guard with no reality check; turning it off again once people played with
  it on is the owner's call, running breaks and self-exclusions then unhonoured (ADR-021 Decision 6, B17a D4) —
  before real money (`PAID_BIDDING_ENABLED` or `TOPUP_ENABLED` in production), or sooner if Ethio Telecom asks
- [ ] A real age check (telebirr KYC or another), covering the accounts that only ticked 18+, before
  `PAID_BIDDING_ENABLED` or `TOPUP_ENABLED` go on in production — ADR-018 Decision 8 (B17 D4: written down, not
  enforced; no code stops it, so it rests with whoever switches the flags, the migrator, ADR-009) — before real money
- [ ] The owner's word on ADR-018's interim readings (B17a plan §5 conflict 14): until B16's old D1, a telebirr login
  never reaches or changes a phone account and the mock sign-in isn't served where phone accounts exist; the age
  check covers the accounts that only ticked; and whether a recycled number's two effects are acceptable until phase
  2 (the previous holder's balance and personal data reach the new holder; a suspended or closed number's new holder
  is locked out), which the joint plan (§8) states only as "handled in phase 2" — before B16's plan gate
- [ ] CLAUDE.md's wording, the owner's to approve: rule 5's replay exceptions gain "a replayed OTP verify or sign-up
  mints a new session"; rule 11's copy "Verified · number hidden" (drop-frontend's rule 9) — B17 report, joint
  plan §7 — before the demo (rule 5's with B16, which builds the replay)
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
- [ ] No account without the SMS proof: on a deployment that holds phone accounts (from B16 on), whatever
  `OTP_LOGIN_ENABLED` says, the telebirr mock's sign-in (any `test-<msisdn>` gets in) isn't served, and until B16's
  old D1 a telebirr login never reaches or changes a phone account (no match on `msisdn`, no `msisdn` overwrite);
  B16's plan says how, a test proves both — ADR-018 Decision 1, B17a security-privacy
- [ ] A replayed verify's code check counts toward the 3-wrong-tries lock (O10), so the replay path is no way around
  it — B17a security-privacy (left for B16)
- [ ] Refuse an `Idempotency-Key` that isn't a UUIDv4 on `/auth/otp/verify` and `/auth/signup`? The key works like a
  credential there (ADR-018 Decision 5) — B17a security-privacy (to consider) — B16's plan decides; a contract change
  if yes
- [ ] The plain code never takes the notification pipeline (outbox → notice → worker): never in a log, a notice, an
  outbox row or a job's arguments; the PII test (criterion 3) also covers `/auth/otp/request` — ADR-018 Decision 3,
  0.13.0, B17a security-privacy

### B16b

- [ ] How a failed code SMS is retried: B16b's spec ("Retries through the notifications worker") and the joint plan's
  B16b row send it through the worker, but the plain code can't go into a job or the outbox (0.13.0, ADR-018
  Decision 3). B16's plan settles the route with `SmsPort`, B16b builds it and rewords its spec line — B17a plan §5
  conflict 12

### B13e

The spec ([B13e](B13e/spec.md)) takes B13d's Follow-ups 1 and 3; these rows go to its plan gate.

- [ ] A finer fallback rule for `pyproject.toml` (a `[tool.*]` table that isn't pytest's runs no slow test), if
  shared ground stays common: five of the last nine merges touched `tests/conftest.py` or `pyproject.toml`, and so
  would run every slow test — B13b report Follow-ups 5; the owner left it out of B13d (D3) — the owner's call;
  `tools/selection.py`
- [ ] A fixture defined inline in a `conftest.py` (not imported from a helper) isn't walked for routes or tables;
  trigger links are one level (a trigger's own writes aren't followed) — B13d report Follow-ups 4 (inherited from
  B13b) — `tools/selection.py`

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
  / `TOPUP_ENABLED` while safer play is off; staging keeps the paid flags on with demo money. It must hold a
  property: in production (fail closed: a deployment not known to be dev, test or staging), a process whose setting
  is off takes no entry fee, bid or top-up, whatever the flag rows say and whichever changed first; a check at
  startup alone or at the flag switch alone doesn't hold it (B20's spec allows either); tests for both orders — B17
  plan D4, ADR-021 Decision 4, B17a security-privacy, plan §5 conflict 13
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
  `startAt` — B17 report, 0.13.0, ADR-013's amendment (B17a) — in B25's spec
- [ ] The migration: `admin_approvals`' closed `kind` CHECK takes `postpone`, the requested start is stored and joins
  the columns 0005's write guard keeps unchanged, so the approver's start is bound in the database, not only in
  code — ADR-013's amendment, B17a contract-keeper — B25's plan (a new migration)
- [ ] The approver sends a reason of their own (5–500, audited, the personal-data check, not shown to users), and the
  start is checked again at approval on the database clock (still later than the current start, admin create's
  schedule rules); the approver applies the requested start, never another — ADR-013's amendment, B17a reviews
- [ ] `AdminDropRow.pendingApprovals`' description widened to postpone requests (it names pause, resume and cancel;
  `AdminApproval` already says pending postpones are listed), in B25's 0.13.x patch — B17a contract-keeper, plan §5
  conflict 11
- [ ] Admin create's request changes (B26 refuses `maxDurationS`, B25 refuses `minRegistrations`) land in patches together
  with drop-frontend's V14 admin console — B17 contract-keeper (lockstep) — B26 first, then B25
- [ ] The owner's call: postpone has no cap on how often or how far ahead, and entries are never refunded; a cap, or
  a refund window after N days? Does cancel's creator rule (D29) apply to postpone? With neither, two admins can
  postpone a drop again and again while its entry fees stay held — B18 security-privacy (on `63ecf55`), ADR-013's
  amendment (open for B25's gate, B17a D3) — at B25's gate

### B26

- [ ] concurrency-clock didn't read 0.13.0's A3–A6 wording (optional in B17, not run), nor ADR-019 and ADR-020 (B17a
  plan §7: contract-keeper and security-privacy only): B26's and B20's reviews read the clock and join text they
  build — B17 plan §9, report Reviews
- [ ] "Last call" (LAST 0:10 from 60 min) into `DEFAULT_DROP_PHASES` and `Config.defaultDrop`'s `x-pending` removed;
  `validate_phase_kinds` into admin create; `validate_phases(…, None)` everywhere; an upper cap on `fromS` / `resetS`
  once the safety stop is gone — B18 report Follow-ups, plan §6 conflict 1
- [ ] `resume_cases.csv` regenerated too: its header has `max_duration_s=10800` and `min(…, hard_stop)`, and its row
  `capped_at_hard_stop` encodes the stop O4 removes; B26's spec (Scope), the joint plan and CHANGELOG 0.13.0 name only
  `clock_cases.csv` and `phase_cases.csv`. drop-frontend ships the same file (`contracts/golden/`): it was told (/pm,
  26 Nov 2026) and its V5a syncs all three; the owner is told at B26 (CLAUDE.md rule 8) — ADR-020 Consequences, B17a
  contract-keeper, plan §5 conflict 10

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

### B09f (parked)

- [ ] G3 loses "long exclusion": the balance waits in DROP, spendable when the exclusion ends; finance's by-hand
  payout stays for closed or suspended accounts and legal or regulator orders — ADR-016's amendment (B17a D1 = a,
  the owner, 26 Nov 2026) — at B09f's scope, when the owner unparks it

### No task yet

- [ ] 014: the top-up's final status (`mayStillBePaid`) — plan Appendix B — phase 2, with telebirr top-ups
- [ ] 015: the reality-check flag — plan Appendix B — waits with safer play (P5, §3); the shape agreed in topic 4
  is kept for then
- [ ] drop-frontend's V14 admin console reads `/config` from the public address (the contract says so); serving it
  on the admin surface too would change ADR-017's "admin serves `/admin/*` only" — B18 report Follow-ups — the owner's
  call, with V14
- [ ] **B13c:** the timing scan's blind spots: `asyncio.sleep` used to let something happen (88 calls), sleep-paced
  polls, and server-side bounds (the join's 50 ms `statement_timeout`, the 2 s `lock_timeout`, rate-limit windows,
  in-flight caps, the rigs' Redis timeouts) aren't scanned; start at the `server` entries — B13a report Follow-ups 1
  (its plan called it "B13b"; that ID went to the change-scoped gate) — no spec yet
- [x] `slow` on `tests/integration/test_wallet_wait.py` (10 tests), so `make check` needs no Docker, and a meta test
  that requires `slow` on every test asking for a DB fixture — B13b report Follow-ups 2 (found in passing) — done:
  both files (`test_b15_clock_step.py` too) and `tests/meta/test_slow_marks.py` (D3) — **B13d**
- [ ] The next major contract version removes the free-token fields (`useFreeToken`, `Me.freeTokens`,
  `Wallet.freeTokens`, WS `you.freeTokens`, `AdminDropReport.tokenBids` / `.tokenFaceValueSantim`, `FREE_TOKEN` in
  the enums) and the CSV's `free_tokens` rows (D3 = B) — request 018, B18a report Follow-ups — with that version;
  the `free_tokens` table and `bids.paid_with = 'FREE_TOKEN'` stay as history
- [ ] `make board` shows a branch with a draft `report.md` as "finished: the owner's merge is next" (B16's report
  says "DRAFT", its gate and reviews not run, 26 Nov 2026): a report whose Status says DRAFT counts as in progress —
  B13d's close — `tools/board.py`, with the next task that changes it
- [ ] Seven specs' Gates still say `make verify` (B16 criterion 4, B16a, B16b, B19, B20, B25, B26): read as
  `make gate` (B13b; the full verify at the owner's word), each reworded at its plan — B17a plan §5 conflict 7 —
  each task's scope
