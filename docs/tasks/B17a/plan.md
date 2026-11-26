# B17a plan — the V2 decision records: ADR-018 to ADR-021, ADR-016 and ADR-013 amended

**Gate:** **approved by the owner, 26 Nov 2026: "Approve as recommended"**, so D1–D4 are each (a), §5's proposed
readings stand and my calls (§7) stand. (`/task B17a auto` stopped here: the spec is approved at this gate, docs
disagree (§5) and four choices were the owner's (§6).)
Run in parallel with B18a (the owner, 26 Nov 2026: "we need to run 2 task parallelly that do not conflict"), in the
worktree `.claude/worktrees/b17a-576988` on `task/B17a` from `main` `abbbabd`.

Scoped by the project-lead (26 Nov 2026): READY TO PLAN yes, size **M (~1.5 h + `make gate` ~3 min + two reviews)**,
no contract, no migration, no golden, no perf path.

## 1. What B17a delivers

Six files under `docs/decisions/`, nothing else outside this folder:

| File | Change | Built by |
|---|---|---|
| `ADR-018-phone-login.md` | new | B16, B16a, B16b (B16's criterion 4 updates it) |
| `ADR-019-join-while-live.md` | new | B20 (the join), B21 (no spectators, the lobby, the bid log while live) |
| `ADR-020-no-hard-stop.md` | new | B26 (the clock, "Last call"), B25 (postpone, no funding gate) |
| `ADR-021-safer-play-off.md` | new | B20 (the setting's effects and the production guard); B18 added the setting |
| `ADR-016-no-returns.md` | one dated amendment section at the end | — (O1 only restates) |
| `ADR-013-two-admin-approvals.md` | one dated amendment section at the end | B25 |

Shape (criterion 1): ADR-017's. `# ADR-0NN — Title`, then `Nov 26, 2026 · B17a (<sources>) · Status: accepted, built by
<tasks>`, then Context, Decision, Consequences, Rejected. Each record names the owner decisions it records (O-numbers
and dates) and the tasks that build it. The amendments use the existing form (`## Amendment · <date> (<source>):
<title>`, as ADR-002), appended after the last line. ADR-016's own older header stays (criterion 3).

Each record says what the V2 joint plan and contract 0.13.0 already say, in decision form, and says which older
TDD/PRD sections it overrides until the task that builds it rewrites them (spec, "Not in this task").

## 2. What each record says (sources in brackets)

**ADR-018, phone login** [B16 spec "Doc change", O8–O11, O34, O35, P4, 0.13.0 auth operations and the Idempotency
exception (`openapi.yaml` 59–60, 417, 489), joint plan §7, §8, B17 plan D4, B17 report]
- Permanent, production too: the owner, 25 Nov 2026 (B16 spec), not a demo shortcut. The account is the phone number
  proved by an SMS code (`msisdn` unique; `telebirr_open_id` and `display_name` nullable).
- The SMS provider is swappable behind `SmsPort`; AfroMessage first (O11 D2, `docs/sms-providers.md`, B16b).
- The code: 6 digits, 5 minutes; 3 wrong tries lock the number 10 minutes (O10); no voice codes in phase 1 (O35);
  the same 202 whether or not the number has an account; a right code for a suspended or closed account → 403.
- The sign-up token: 15 minutes, single use, hashed, bound to the number; sign-up creates the account, its consent
  and (B16a) the demo credit in one transaction.
- **A replay of verify or sign-up never re-sends a secret:** it mints a fresh session and revokes the first one's
  family (or a fresh sign-up token, voiding the first), only while that family is live and the account ACTIVE;
  otherwise it answers as a spent code or token. The key is scoped to the number, works like a credential (never
  logged), and its replay state is kept with the code or token, hashed with a server secret, deleted at expiry.
  CLAUDE.md rule 5's wording of this exception is the owner's (BACKLOG §3), not written here.
- Sessions: 30-day sliding refresh, 90-day cap (O34). English by default (O8).
- **Demo money only where TEST_CREDIT is allowed:** dev, test and staging (migration 0001's guard, fail closed);
  production refuses it. Every bid is paid (O36, B18a), so in phase 1 every bid is paid from demo money.
- **Age:** the 18+ tick now (`isAdult: true`, no date of birth, O9). A real age check (telebirr KYC or another) is a
  condition before `PAID_BIDDING_ENABLED` or `TOPUP_ENABLED` go on in production: written down, not enforced (B17
  D4), because no such check exists to enforce yet.
- **After the demo** (O11, P4): how a telebirr login links to a phone account (B16 D1), the balance cap (D4; ETB
  1,000 for the demo), recycled numbers (joint plan §8: handled in phase 2 with telebirr KYC).
- Rejected: phone login as a demo shortcut; voice codes (O35: only Twilio has it, data would leave Ethiopia); a date
  of birth at sign-up (A2's `dob`, O9); a replay that hands back the stored session (a secret in the key table).

**ADR-019, join while live** [O3, O5, O31, ADR-F10 and request 019 (drop-frontend), 0.13.0's breaking list, B17 plan
§8, joint plan §7, §8]
- Join open until the end (O3, B20): while SCHEDULED from `registrationOpensAt` (also past `startAt` until the engine
  starts it) and while LIVE before `deadlineAt`; decided under the drop's lock on the database clock; a join that
  meets 0:00 is JOIN_CLOSED with nothing charged (O31). Closed while PAUSED (O3), CANCELLED or over. A postponed
  drop takes joins until its new start (ADR-020). `joinOpen`; the 409 order as 0.13.0; a live join can answer 503 +
  `Retry-After` (retry with the same key). How the join holds the drop row is ADR-012's amendment (B20); the
  entry-fee tick is ADR-003's (joint plan §7).
- No watching without paying (B21; joint plan §1, §4): live tickets need a session. A registered `sub` gets the room;
  a LIVE or PAUSED drop you aren't in gets `lobby`, then `lobby.tick` (at most once a second, only on change) and the
  lifecycle messages, never bids, the leader or `you`; a SCHEDULED one its lifecycle messages only. The lobby shows
  what the public drop card shows (status, deadline, phase, counts). The gap rule is for room subs only. After a
  join, `sub` again.
- The bid log while live is for players only (O5, B21): `GET /drops/{dropId}/bids` while LIVE/PAUSED → 401 without a
  session, 403 NOT_REGISTERED without a registration; `log.csv` → 409 until the drop ends; both public after.
- A late join is not in the public bid log or the day's root, like a join before the start: the chain covers bids
  only (TDD §8.1, request 019's question, B17 plan §8).
- Consequences: JOIN_CLOSED narrowed (breaking); live joins on the hot row (`make perf AB=main` in B20); the
  registered count grows during a drop, and each late joiner adds up to 10 bids (ADR-020); the gateway's knee with
  lobby sockets (B21 or BACKLOG §3); B21 lands with drop-frontend's V5; TDD §0 row 7, §5.5, §6 superseded until
  B20/B21 rewrite them.
- Rejected: a cut-off before the end, e.g. the final phase (request 019's question; O3: until the end); joins while
  paused (O3); spectators; a public bid log while live (O5).

**ADR-020, no hard stop, "Last call", admin postpone** [O4, O6, O7, O18, O28, B26 and B25 specs, 0.13.0, joint plan
§2 rule 10, §8]
- No maximum length and no safety stop (O4): `maxDurationS` null and deprecated; the `min(…, hard_stop)` clamp
  leaves `core.clock`, the engine and the sweeper; resume's deadline isn't capped. Admins can still pause or cancel.
- "Last call" (O4, O18): a fifth phase kind LAST, red like FINAL, resetting to 0:10, by default from 60 minutes (the
  five defaults of O18). 10 s, not the owner's first 3 s, so a bid on slow 3G still arrives. The minimum reset
  30 s → 10 s. `Phase.kind` in order, each at most once, 1–5 phases, the last FINAL or LAST (D2). `kind` is never
  hashed (`hash_0` keeps `[[fromS,resetS],…]`); B26 regenerates `clock_cases.csv` and `phase_cases.csv` from
  `tools/gen_golden.py` and tells drop-frontend first.
- **Why every drop still ends**, stated exactly: the deadline moves only when a bid is accepted, each bid moves it
  to at most that bid's time plus its phase's reset (a bid never shortens it), and a player has at most `maxBids`
  (10) bids; so a drop has at most 10 × (its registrations) bids and ends at most its longest reset (5:00 with
  the defaults) after the last of them. With joins open while LIVE and no cap on registrations, late joiners
  raise that bound: it is a bound in bids, not in time. Mitigations: the 0:10 phase, pause and cancel, B12a's
  metric and alert on drop length (risk table).
- Admin postpone, no funding gate (O6, B25): the T−30 gate and its refunds go; `minRegistrations` is refused from
  B25 (with V14). `POST /admin/drops/{dropId}/postpone`: SCHEDULED only, any time before the start, to any later
  start (admin create's schedule rules); the drop stays SCHEDULED with `postponedFromStartAt`; registrations and
  entry fees carry over, **nothing is refunded**; joins stay open until the new start; DROP_POSTPONED to every
  registrant (SMS by their settings, and the inbox; the copy says the entry carries over and isn't refunded, O28,
  money lines approved by the owner); WS `postponed` carries the new start and no longer ends the drop; POSTPONED
  is no longer produced; the genesis hash uses the start the drop actually starts at. **Two admins** (the owner,
  25 Nov 2026): ADR-013's amendment.
- Consequences: the golden change; long drops with many late joiners; 0:10 on slow 3G (the synced clock, B21's 3 s
  decision ceiling, the TOO_LATE rate per phase); a player who can't make the new date loses the entry (O6, said
  plainly); no gate means DROP carries a drop with too few bidders for its prize (PRD's cost-overrun risk; an admin
  postpones by hand; NO_WINNER entries aren't refunded, O7, ADR-003's amendment); ADR-008, ADR-012, ADR-003, TDD
  §3.2, §5.1, §5.3, PRD lines 150, 154, 454 superseded until B25/B26 rewrite them.
- Rejected: a safety stop of any length (O4); a 3 s last phase; an automatic funding gate; refunds on a postpone or
  joining again for the new date (TDD v1.1's POSTPONED).

**ADR-021, safer play off in phase 1** [O19, O20, P5, B17 plan D4 and the owner's correction after the reviews, B18
plan G2, B20 spec, `app/shared/config.py` `safer_play_enabled`, ADR-009, 0.13.0]
- One server setting, `SAFER_PLAY_ENABLED`, off in phase 1 (O20; added by B18, read only by `GET /config` until
  B20). A deployment setting, not a `feature_flags` row (ADR-009): it changes when the processes restart. `/config`
  says `flags.saferPlay`; the guard below isn't written into `/config`.
- **Polarity, said plainly:** unlike ADR-009's flags (OFF = no money moves, the safe side), OFF here turns
  protections off. Its default is the phase-1 choice, not a safe default; the guard exists because of that.
- While off (B20): joins and bids check no daily or monthly limit and no break (never LIMIT_REACHED_* or ON_BREAK);
  `PUT /me/limits` and `POST /me/break` → 409 FLAG_OFF (no break or self-exclusion can start); spend is still
  counted in `spend_counters`; EXCLUDED, set by DROP operations, still applies; no reality check (O19's rule waits,
  request 015). `app/core/limits.py` and its golden cases don't change; the screens are hidden (`flags.saferPlay`).
- **The guard, production only** (the owner, 25 Nov 2026): production refuses `PAID_BIDDING_ENABLED` and
  `TOPUP_ENABLED` while safer play is off; staging and dev don't (the demo runs on staging with the paid flags on and
  demo money). B20 builds it; its plan says where it sits (startup, the flag switch, or both).
- Decided again before real money, or when Ethio Telecom asks (P5).
- Consequences: phase 1 has no protections, acceptable only because its money is demo money (ADR-018); **production
  can run no join or bid until safer play is on**, since ADR-009 gates every entry fee and bid on
  `PAID_BIDDING_ENABLED` and every bid is paid (O36), so the demo and anything before P5 runs on staging; D4's
  consequence; B22 suppresses reminders during a break (matters again once breaks return); TDD §11.2 and PRD §7.2
  superseded until B20 rewrites them.
- Rejected: deleting the code (O20: it stays); the guard in staging too (would block the demo: the owner's
  correction of B17 D4); limits on in phase 1 (O20); writing the guard into `/config`.

**ADR-016 amendment** (O1, the owner, 25 Nov 2026): "never, in any phase": no later phase brings returns to telebirr
back. O1's consequences: the balance stays in DROP, spendable when an exclusion ends; closing an account is a finance
case outside DROP (D1 for the exception list). It also notes, for this record's "refunds of cancelled or postponed
drops" line, that from B25 a postpone refunds nothing (O6, ADR-020) (§5 conflict 1).

**ADR-013 amendment** (the owner, 25 Nov 2026; 0.13.0; built by B25): postpone joins pause, resume and cancel as a
two-admin command, on its own path because its body differs (B17 plan §8): `POST /admin/drops/{dropId}/postpone
{startAt, reason, approvalId?}`, roles ADMIN and OPS; the first admin's call → 202 PENDING `AdminApproval`
(`action` `postpone`, its `startAt`); another admin's call with the same `startAt` and that `approvalId` → applied,
200 `AdminDropRow`; another `startAt` → 422; approving your own request → 409 NEEDS_APPROVAL; one PENDING per
(drop, kind, requester), expiry and SUPERSEDED as above; SCHEDULED only, else 409 INVALID_STATE; `reason` required
(5–500), audited, refused with personal data, **not shown to users** (unlike pause and cancel); applied in one
transaction like the others, with no money moving; `pendingApprovals` lists it; the approvals guard takes the new kind
and the requested start (B25's plan says whether that needs a migration). Until B25 today's `/{action}` route answers
the path 422 or 401. What stays open for B25's gate: D3.

## 3. Acceptance criteria → evidence

No test reads `docs/decisions/` and none is added (criterion 5 keeps code and tests out). Evidence is a check run on
the final commit, the two reviews and a criterion → line checklist in the report.

| # | Criterion | Evidence |
|---|---|---|
| 1 | ADR-018–021 exist in ADR-017's shape, each naming its O-numbers, dates and building tasks | `ls docs/decisions/ADR-0{18,19,20,21}-*.md`; a scratch script (not committed) checks each: line 1 `# ADR-0NN — `, line 3 `<date> · B17a (…) · Status:`, the four headings, at least one `O<n>`, a date, the building tasks; output in the report |
| 2 | ADR-021: guard production only, both flags, B20; ADR-013's postpone matches the postpone operation and `AdminApproval` in 0.13.0 | `grep` lines quoted in the report; contract-keeper's review of ADR-013's amendment against `openapi.yaml` 2340–2410 and `AdminApproval` |
| 3 | ADR-016 and ADR-013: one dated amendment, nothing else changes | `git diff main -- docs/decisions/ADR-013* ADR-016*`: additions only, all after each file's last original line (`git diff --numstat` shows 0 deletions) |
| 4 | Every statement matches 0.13.0 and the joint plan; disagreements in this plan; no owner choice written as an ADR sentence | §5 and §6 here; contract-keeper (all six files against 0.13.0); security-privacy (ADR-018, ADR-021, ADR-013's reason and two admins); each review finding answered in the report |
| 5 | Only `docs/decisions/` and this folder change; the gate green | `git diff --name-only main...task/B17a`; `make gate` (reading in §5 conflict 7) |

## 4. Files, migrations, contract, backlog

- Files: §1 and this folder (`plan.md`, `report.md`). Not `docs/tasks/README.md` or `BACKLOG.md` (B18a's session
  rewrites them): the report carries "Board changes for the merge", which /pm applies after merging.
- Migrations: none (head `0012_public_log_support`; B18a adds 0013). Contract: none (0.13.0 is cited as the version
  that brought these shapes; B18a's 0.13.2 doesn't touch postpone, `AdminApproval` or `saferPlay`). Golden: none.
  No new dependency.
- Backlog rows: none ticked. At the merge: §4 B25 "The two-admin postpone … ADR-013's text is B17a's" keeps its build
  part; §3 "Safer play decided again … (B17a drafts it …)" stays owed before real money, now citing ADR-021. If the
  owner answers D3 here, §4 B25 "The owner's call: postpone has no cap …" folds into ADR-013/020.
- Citations: B18a's ADR-009 amendment is cited by O36 and B18a, not by its heading, so `main` never cites a section
  it doesn't have yet whatever the merge order.

## 5. Conflicts between docs (listed, not resolved silently)

1. **ADR-016 vs O6 on postponed drops.** ADR-016's second Decision bullet says refunds of "cancelled or postponed
   drops" go into the DROP balance; O6 and 0.13.0 say a postpone refunds nothing from B25. O6 is the owner's later
   decision. Proposed: the ADR-016 amendment notes it (criterion 3 allows only that amendment).
2. **ADR-016's finance exceptions vs O1.** ADR-016 lists "long exclusions" with closed or suspended accounts and legal
   orders as finance's by-hand cases outside DROP; O1 says the balance is "spendable when an exclusion ends" and
   "closure is a finance case outside DROP". **D1.**
3. **"Last call" on every drop, or by default?** O4 says drops are forced to end by "a last phase after Final that
   resets to 0:10"; the joint plan's own B26 row and A3, B26's spec and 0.13.0's admin create say 1–5 phases with the
   last FINAL **or** LAST, 0:10 being the default. **D2.**
4. **Postpone's open calls.** ADR-013 (D29) bars a drop's creator from approving its cancel; 0.13.0's postpone says
   only "approving your own request → NEEDS_APPROVAL". BACKLOG §4 B25 leaves to the owner whether the creator rule
   applies to postpone, and whether postpone gets a cap (how often, how far ahead) or a refund window. **D3.**
5. **Safer play switched off after it was on.** PRD §7.2: self-exclusion "cannot be undone early"; 0.13.0: while the
   setting is off, joins and bids never answer ON_BREAK. In phase 1 the setting starts off everywhere and no break
   can start, so nothing is affected now; but turning it off again after it was on would stop honouring running
   breaks and self-exclusions. **D4.**
6. **Superseded TDD and PRD sections** (already B17 plan §6.1–6.2): TDD §2.1 (login with no OTP), §3.2/§5 (funding
   gate, POSTPONED), §5.1 (the hard-stop clamp), §0 row 7 and §6 (spectators), §11.2; PRD "zero sign-up", §7.2's
   "18+ checked against telebirr KYC … restriction to Level 2", line 150 (the 3-hour safety stop), line 154 (30 s
   minimum reset), line 454 (the T−30 gate). The owner's V2 decisions beat them; each ADR names the sections it
   overrides and the task that rewrites each (B16, B20, B21, B25, B26). CLAUDE.md still calls TDD v1.2 the source of
   truth; TDD v1.4 has no owner task (B17 plan §6.1).
7. **The gate:** this spec's criterion 5 and Gates say `make verify`; B13b (merged, `abbbabd`) made `make gate`
   every task's gate, the full verify only at the owner's word. Read as `make gate`. On a docs-only diff it picks no
   slow tests and no perf (`docs/` matches none of `tools/selection.py`'s rules): the static steps and every fast
   test, ~3 min. B16's, B20's, B25's and B26's specs have the same stale words (left to their scopes).
8. **Older texts the owner's later answers overrode** (no decision needed, followed as answered): the joint plan's
   B25 row ("whether it needs two admins is in its spec") and B17 plan §8 ("B25 decides one or two admins") → two
   admins (the owner, 25 Nov 2026, 0.13.0); B17 plan D4's "staging and production" → production only; O9's
   "ADR-018 makes telebirr KYC … a condition" → written down, not enforced (D4 as answered). drop-frontend's ADR-F10
   says joining closes when a drop is postponed and the funding gate is still checked at the start; O6 changes both
   (drop-frontend's to amend; a follow-up for /pm).
9. **Wording:** the spec's "not in `/config`" for ADR-021 means the guard: the setting itself is in `/config` as
   `flags.saferPlay`.

Found by the reviews (26 Nov 2026, after the gate; listed, not resolved silently; none needs an owner choice):

10. **A third golden file.** The joint plan (§1, §2 rule 10, the B26 row, V5a), CHANGELOG 0.13.0 and B26's spec say
    B26 regenerates `clock_cases.csv` and `phase_cases.csv`. `contracts/golden/resume_cases.csv` also encodes the
    hard stop (its header has `max_duration_s=10800` and `min(…, hard_stop)`; row `capped_at_hard_stop`), and O4
    removes it, so B26 regenerates it too. ADR-020 names all three; B26's scope and drop-frontend (it ships the same
    file) are told through /pm (report, Board changes).
11. **`AdminDropRow.pendingApprovals`** says "pause, resume and cancel requests"; `AdminApproval` says 202 responses
    and `pendingApprovals` carry postpone requests too (B25). ADR-013's amendment follows `AdminApproval` and says
    B25's patch widens the field's description.
12. **SMS retries vs the plain code.** The joint plan's B16b row: "retries through the notifications worker";
    0.13.0 (`POST /auth/otp/request`): the plain code goes "only to the SMS provider, never into a log, a notice, the
    outbox or a job's arguments". So a login code can't be retried through the worker; ADR-018 states the contract's
    rule, and B16's and B16b's plans settle how a failed code SMS is retried.
13. **ADR-021 narrows B20's spec.** B20's spec lets its plan put the guard "at startup, the flag switch, or both";
    ADR-021 states what the guard must hold, the owner's reason in B17 plan D4 (paid money never moves with
    protections off): no entry fee, bid or top-up in production while the setting is off, whatever the flags say,
    fail closed, so a startup-only or switch-only check doesn't hold it. B20's plan picks the mechanism (report,
    Board changes).
14. **Interim rules in ADR-018 that 0.13.0 doesn't state:** until the telebirr link is decided (O11), a telebirr
    login never reaches or changes a phone account, and the mock sign-in isn't served where phone accounts exist;
    the real age check must also cover accounts that only ticked. Both are safe readings of 1 and 8 that keep every
    later answer possible; B16 builds the first, and both go to the owner with the recycled-number question
    (report, Follow-ups).

## 6. Decisions for the owner

- **D1 — ADR-016's exception list under O1** (conflict 2). (a) **Recommended:** O1's words decide it: finance's
  by-hand payout outside DROP (B09f) stays for closed or suspended accounts and legal or regulator orders, and long
  exclusions leave the list: the balance waits in DROP, spendable when the exclusion ends. (b) Keep ADR-016's list as
  it is (long exclusions stay a finance case). (c) No payout of any kind, finance's by hand included.
- **D2 — "Last call" by default or on every drop** (conflict 3). (a) **Recommended:** the default last phase; an
  admin may end a drop with FINAL (0:30), as the joint plan's B26 row, B26's spec and 0.13.0 say. Every drop still
  ends either way (10 bids per player). (b) Required: B26 refuses phases whose last kind isn't LAST (a 0.13.x patch
  to admin create).
- **D3 — postpone's open calls** (conflict 4). (a) **Recommended:** leave them to B25's gate, where BACKLOG has them;
  ADR-013's amendment says only what 0.13.0 says and lists them as open for B25. (b) Answer now (the creator rule
  for postpone: yes/no; a cap on how often or how far ahead; a refund window after N days) and ADR-013/020 record it.
- **D4 — safer play off again after it was on** (conflict 5). (a) **Recommended:** ADR-021 writes the consequence
  down: once safer play has been on where people play, turning it off again is your decision, made knowing running
  breaks and self-exclusions stop being honoured. (b) B20 keeps honouring a break or self-exclusion already running
  while the setting is off (ON_BREAK still answered for it; a 0.13.x patch line in B20).
- **Not a decision, for your information:** ADR-021 will say that production can run no join or bid until safer
  play is back on (the guard, ADR-009's debit gating, every bid paid). The demo, and anything before P5, runs on
  staging with demo money, as you set for the guard.

## 7. My calls (technical; object at the gate if you disagree)

- Amendment form `## Amendment · <date> (<source>): <title>` (ADR-002's), dated 26 Nov 2026 with the owner's 25 Nov
  date in the source.
- File names: `ADR-018-phone-login.md`, `ADR-019-join-while-live.md`, `ADR-020-no-hard-stop.md`,
  `ADR-021-safer-play-off.md` (only the numbers are cited elsewhere).
- No concurrency-clock review: the spec's panel is contract-keeper and security-privacy; B20's and B26's reviews read
  the clock and join wording they build (BACKLOG §4 B26 row).
- The ADRs record decisions and their reasons, not the code: lock details, migrations and module names stay with
  the building tasks' plans.

## 8. Gates, reviewers, coordination

- `make gate` on AC power on the final commit, not while B18a runs slow tests or perf: B18a's session is asked first
  and gives its OK. No `make perf`, load or chaos; no new clock read (B13a); golden untouched.
- Reviewers after `make gate`, never alongside it or B18a's perf run: contract-keeper (all six files against 0.13.0
  and the joint plan), security-privacy (ADR-018, ADR-021, ADR-013's reason and two admins). BLOCKER and MAJOR fixed
  before the report.
- No merge here: when the gate is green and no BLOCKER or MAJOR is open, the report is committed and /pm and B18a
  are told `task/B17a` is ready. /pm merges after B18a. Never pushed.

## 9. Risks

- **Overreach:** an ADR sentence that decides what the owner hasn't (D1–D4) or what a building task's plan should
  (lock details, where the guard sits). Mitigation: §2 is the whole content; the reviews check it against 0.13.0.
- **The termination claim:** "every drop ends" must not read as a time bound (§2, ADR-020).
- **Privacy:** ADR-018 must not loosen 0.13.0's replay rule (live first family, ACTIVE account, no secret re-sent,
  the key never logged). security-privacy checks it.
- **Merge order:** none needed for text (no shared file); B16, B20, B25 and B26 depend on these records existing.
