# B17a report — the V2 decision records: ADR-018 to ADR-021, ADR-016 and ADR-013 amended

**Branch** `task/B17a` (worktree `.claude/worktrees/b17a-576988`, from `main` `abbbabd`), run in parallel with B18a
(the owner, 26 Nov 2026). **Plan** approved by the owner, 26 Nov 2026: "Approve as recommended" (D1–D4 = a).
Doc-only: `docs/decisions/` and this folder. Not merged here: /pm merges it into local `main` after B18a.

## What changed

| File | Change |
|---|---|
| `docs/decisions/ADR-018-phone-login.md` | new: phone login is permanent; the account is the number proved by an SMS code; `SmsPort`, AfroMessage first; the code's rules; the sign-up token; a replay mints and never re-sends a secret (live first family, ACTIVE account); demo money only where TEST_CREDIT is allowed; the 18+ tick, a real age check before the paid flags in production (written, not enforced); the telebirr link and the cap after the demo, recycled numbers in phase 2 |
| `docs/decisions/ADR-019-join-while-live.md` | new: joins open until the deadline, closed while paused (O3, O31); no watching without paying; the lobby stream; the bid log while live for players only (O5); a late join isn't in the public log or the day's root |
| `docs/decisions/ADR-020-no-hard-stop.md` | new: no hard stop (O4); "Last call" 0:10 from 60 min, the default last phase (O18, D2); why every drop still ends, as a bound in bids, not time; no funding gate; admin postpone with entries carried over, nothing refunded (O6); two admins; postpone's open calls left to B25 (D3) |
| `docs/decisions/ADR-021-safer-play-off.md` | new: `SAFER_PLAY_ENABLED` off in phase 1 (O20), a setting, not a flag; its polarity; what "off" does; **the guard is production only** and names `PAID_BIDDING_ENABLED`, `TOPUP_ENABLED` and B20; decided again before real money (P5); turning it off again is the owner's call (D4); production runs no join or bid until it is on |
| `docs/decisions/ADR-016-no-returns.md` | one appended amendment, 26 Nov 2026: never, in any phase (O1); long exclusions leave finance's by-hand cases (D1); a postpone refunds nothing from B25 (O6) |
| `docs/decisions/ADR-013-two-admin-approvals.md` | one appended amendment, 26 Nov 2026: postpone as a two-admin command, as 0.13.0 has it; open calls for B25's gate (D3) |
| `docs/tasks/B17a/plan.md`, `report.md` | the plan (approved) and this report |

No contract, migration, golden, code or test change. No new dependency.

## Criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| 1 | ADR-018–021 in ADR-017's shape, each naming its O-numbers, dates and building tasks | A scratch check (not committed) on `5407184`: `ok ADR-018: O8, O9, O10, O11, O34, O35, O36; 25 Nov 2026; built by B16, B16a, B16b` · `ok ADR-019: O3, O5, O31; 24, 25 Nov; B20, B21` · `ok ADR-020: O4, O6, O7, O18, O28; 25, 26 Nov; B25, B26` · `ok ADR-021: O19, O20, O36; 25, 26 Nov; B20`. Each has the title line, `<date> · B17a (…) · Status: accepted, built by …`, Context, Decision, Consequences, Rejected. contract-keeper: criterion 1 holds |
| 2 | ADR-021: the guard is production only, names both flags and B20; ADR-013's postpone matches 0.13.0 | ADR-021 Decision 4: "**production refuses `PAID_BIDDING_ENABLED` and `TOPUP_ENABLED` while safer play is off.** … B20 builds it". ADR-013's amendment was checked by contract-keeper against `POST /admin/drops/{dropId}/postpone` (`openapi.yaml` 2340–2414) and `AdminApproval` (3979–4012): everything matches except `pendingApprovals`' own description, which ADR-013 now names for B25's patch (plan §5 conflict 11) |
| 3 | ADR-016 and ADR-013: one dated amendment, nothing else changed | The check: `ADR-013: original kept byte for byte; 28 lines appended; ## Amendment · 26 Nov 2026 (B17a, contract 0.13.0): …` and `ADR-016: original kept byte for byte; 10 lines appended; ## Amendment · 26 Nov 2026 (B17a, V2 joint plan O1): …`; `git diff --numstat main` shows 0 deletions for both |
| 4 | Every statement matches 0.13.0 and the joint plan; disagreements in the plan; no unmade owner choice as an ADR sentence | Plan §5 (12 conflicts, 3 of them found by the reviews), §6 (D1–D4, answered by the owner 26 Nov 2026). Both reviews: no BLOCKER; their MAJORs fixed in `e1af602`, `f0c993c` and `5407184` (Reviews). contract-keeper: "Nothing in the six sections decides an open owner choice" |
| 5 | Only `docs/decisions/` and this folder; the gate green | `git diff --name-only main...task/B17a`: the six ADR files and `docs/tasks/B17a/{plan,report}.md`. `make gate` green (Gates) |

## Deviations from the plan

- **The gate is `make gate`, not `make verify`** (plan §5 conflict 7, approved with the plan): B13b's rule.
- **The reviews changed the records' wording, not their decisions:**
  - ADR-018 now says:
    - no account is reached without the SMS proof: wherever phone accounts exist, the mock telebirr sign-in isn't
      served, and a telebirr login never reaches or changes a phone account until the link is decided;
    - the plain code goes only to the SMS provider;
    - what a recycled number exposes, as a question for the owner;
    - nothing in code stops paid flags before the age check.
  - ADR-020 counts resumes and paused time in the termination bound, and adds `resume_cases.csv` to B26's golden
    files.
  - ADR-021 states the guard's property (no paid play in production while off, whatever the flags say, fail
    closed) and leaves the mechanism to B20.
  - ADR-013 adds:
    - the approver's reason, with the start checked again at approval;
    - B25's migration;
    - the repeated-postpone risk.
- **Five conflicts were added to plan §5 after the gate** (10–14): the third golden file, `pendingApprovals`, the
  SMS retry route, ADR-021 narrowing B20's spec, and ADR-018's interim rules. The last one goes to the owner
  (Follow-ups); the others need no owner choice.

## Gates

`make gate` on `5407184`, the final records commit (the report commit after it changes only this folder), **on
battery** (36 %, discharging). CLAUDE.md asks for AC power; this is a docs-only diff, and no timing guard failed.
B18a's session gave its OK first: its slow tests had ended at 11:57, and its perf waits for the owner. An earlier run
on `f0c993c`, before the re-checks' fixes, was green too (225 s). Selection, as printed:

```
make gate: 8 changed paths (the working tree against its merge base with main)
slow tests: 0 of 115 files, 0 tests
perf: no perf path changed
select no slow test: docs/decisions/ADR-013-…, ADR-016-…, ADR-018-…, ADR-019-…, ADR-020-…, ADR-021-…, docs/tasks/B17a/plan.md, docs/tasks/B17a/report.md
```

| step | result | time |
|---|---|---|
| ruff | ok | 0.1 s |
| format | ok | 0.0 s |
| mypy | ok | 0.7 s |
| import-linter | ok | 0.3 s |
| contract drift | ok | 2.9 s |
| golden | ok | 0.1 s |
| bandit | ok | 2.2 s |
| pip-audit | ok | 1.4 s |
| fast tests | ok: 2821 passed, 1 skipped, 17 xfailed, 1913 deselected; `app/core` 100 % | 147.3 s |
| slow tests | skipped: no slow test reaches the diff | — |
| perf | skipped: no perf path changed | — |

Total 155 s. Not run, and not required: the full `make verify` (only at the owner's word), `make perf`, load,
chaos. No new clock read (B13a). Golden untouched.

## Reviews

Both reviews were read-only and ran on `5215ea6`, outside any test run. Each re-checked its fixes afterwards.

- **contract-keeper:** no BLOCKER, 3 MAJOR, 12 MINOR.
  - M1: `log.csv` is public only once the drop ends (ADR-019).
  - M2: a resume also moves the deadline, and paused time doesn't count (ADR-020's termination bound).
  - M3: `resume_cases.csv` also encodes the hard stop (ADR-020, plan §5 conflict 10).
  - The minors: `pendingApprovals`' description; LAST's reset as a default; "no paid join and no bid"; the reality
    check and the `/config` keys as P5's work; TDD §11.2 "gains" the setting; the recycled-number citation; "for
    long"; the mock sign-in only until B16; ADR-003 "is amended by B25"; the B17 plan §8 citation scope; "10 by
    default"; fuller "say otherwise" lists.

  All were fixed in `f0c993c`, and the re-check confirmed it. The re-check found one new MAJOR: "the owner accepts
  both" (recycled numbers) had no source. It was fixed in `5407184`: the point is now a question for the owner
  (Follow-ups). Its three new minors were fixed in the same commit:
  - ADR-020: "the hard stop or the default phases";
  - ADR-021: the guard "takes no paid play";
  - plan §5 conflicts 13 (ADR-021 narrows B20's spec) and 14 (ADR-018's interim rules).

  Its last re-check (on `5407184`) confirmed the new MAJOR fixed, with no new BLOCKER or MAJOR.
- **security-privacy:** no BLOCKER, 5 MAJOR, 13 MINOR.
  - M1: the mock telebirr sign-in would skip the SMS proof (ADR-018).
  - M2: the plain code's route (ADR-018).
  - M3: what a recycled number exposes (ADR-018).
  - M4: "can't" for the age check, which no code enforces (ADR-018).
  - M5: where ADR-021's guard sits, now stated as the property it must hold, failing closed.
  - The minors are fixed in the records: the same 202 for suspended numbers; the lock as a lever and the per-IP
    limits; the replay sentence split; the Rejected reason; AfroMessage's trust boundary; "where demo money is
    allowed"; the approver's reason and the start re-checked; B25's migration; the repeated-postpone risk; D4 (b)
    in Rejected.
  - Two minors went to B16 (Follow-ups): a replay's code check counting toward the lock, and UUIDv4 keys.

  The re-check confirmed all five MAJORs fixed and no new BLOCKER or MAJOR. Its one note, that the mock refusal
  holds wherever phone accounts exist whatever `OTP_LOGIN_ENABLED` says, is in ADR-018 (`5407184`).
- concurrency-clock: not run (plan §7). B20's and B26's reviews read the clock and join wording they build.

## Follow-ups

- **For the owner (before B16's plan gate):** ADR-018's interim readings (plan §5 conflict 14):
  - until B16's old D1, a telebirr login never reaches or changes a phone account, and the mock sign-in isn't
    served where phone accounts exist;
  - the age check covers the accounts that only ticked.

  Also, whether a recycled number's two effects are acceptable until phase 2: the previous holder's balance and
  personal data reach the new holder, and the new holder of a suspended or closed account's number is locked out.
  The joint plan (§8) only says "handled in phase 2".
- **For the owner, at B25's gate (D3):** with no cap and no refund window, two admins can postpone a drop again and
  again while its entry fees stay held.
- **For the owner, information:**
  - B26 regenerates a third golden file, `resume_cases.csv` (CLAUDE.md rule 8; drop-frontend ships it too).
  - Production runs no paid join and no bid until safer play is on (ADR-021); the demo runs on staging.
  - Nothing in code stops paid flags in production before the age check (ADR-018).
- **B16:**
  - the mock refusal and the telebirr/phone separation, with tests;
  - a replay's code check counts toward the lock;
  - consider refusing non-UUIDv4 keys on verify and sign-up;
  - the plain code never in the notification pipeline;
  - its spec's `make verify` line, and B13d on its Depends line;
  - its mock-based `/auth/telebirr` tests wire the mock adapter directly, since a deployment with phone accounts
    no longer serves the mock sign-in (contract-keeper's re-check).
- **B16b:** how a failed code SMS is retried (plan §5 conflict 12).
- **B20:** the guard's property and its tests in both orders (plan §5 conflict 13).
- **B25:**
  - the migration (`kind`, the start among the frozen columns);
  - the approver's reason and the re-check;
  - `pendingApprovals`' description in its patch.
- **B26:** `resume_cases.csv`; drop-frontend told before the merge.
- **B09f (parked):** G3 loses "long exclusion" (D1).
- **drop-frontend:** its ADR-F10 says joins close on postpone and that the funding gate is still checked. O6
  changes both. Whoever merges B17a tells it. The owner's 25 Nov note says the task session tells peers, but this
  session ends before the merge.
- `make board` run from a worktree doesn't find drop-frontend: set `DROP_FRONTEND_DIR` or run it from the main
  checkout.

## Board changes for the merge

This is the project-lead's close (mode `close B17a`, text only), written against **task/B18a's** README and BACKLOG,
since /pm applies it after B18a merges. I adjusted it for `5407184`: the recycled-number point is a question, not an
acceptance, and the mock refusal holds wherever phone accounts exist.

**README "## Next up"**
1. `Updated …, main \`abbbabd\`.` → the date and B17a's merge sha.
2. In flight: `none`, or B13d if it has started.
3. Next: unchanged (B13d).
4. Then: `M1 [B16](B16/spec.md) phone login (after B17a, B13d) →` → `… (after B13d) →`.
5. Alongside: `[B16](B16/spec.md)'s scope and plan once B17a merges:` → `… (B17a merged):`.
6. Your asks:
   ```
   - **Your asks:** B13d's D1–D3 and CLAUDE.md's fallback words; ADR-018's interim rules and recycled numbers (before
     B16's plan); ledger-money MINORs 3/4; CLAUDE.md rules 5, 11, project-lead.md's gate prose; AfroMessage; O13.
   ```
   Keep B18a's perf clause if B18a merged with perf still owed.
7. Owed before launch:
   ```
   - **Owed before launch:** BACKLOG §3 — the demo: a full `make verify` after B18, B13b, B18a; B18a's perf; rules 5, 11;
     the pilot: B18's HTTP A/B, B21's knee, B18a's prod checks; real money: safer play, an age check; B09l; B12; B16 D1/D4.
   ```
   Drop "B18a's perf" if it ran before the merge.

**BACKLOG.md**

*Remove* (B18a ticked them): §3 "B13b MINOR 9 … **B18a**", §3 "CLAUDE.md rule 9 without `FREE_TOKENS_ENABLED` …
**B18a**", §4 `### B18a` with its row, and §4 No task yet "`slow` on `tests/integration/test_bid_round_trips.py` …
**B18a**".

*§3, edit* the safer-play row:
```
- [ ] Safer play decided again (limits, breaks, self-exclusion, reality check: `SAFER_PLAY_ENABLED`, request
  015) — plan O20, P5, ADR-021 Decision 5 (B20's guard refuses the paid flags in production while it is off).
  Before it is turned on, the reality check (O19, request 015) and the safer-play `/config` keys (a contract patch)
  are built, else turning it on lifts the guard with no reality check; turning it off again once people played with
  it on is the owner's call, running breaks and self-exclusions then unhonoured (ADR-021 Decision 6, B17a D4) —
  before real money (`PAID_BIDDING_ENABLED` or `TOPUP_ENABLED` in production), or sooner if Ethio Telecom asks
```
*§3, add* after it:
```
- [ ] A real age check (telebirr KYC or another), covering the accounts that only ticked 18+, before
  `PAID_BIDDING_ENABLED` or `TOPUP_ENABLED` go on in production — ADR-018 Decision 8 (B17 D4: written down, not
  enforced; no code stops it, so it rests with whoever switches the flags, the migrator, ADR-009) — before real money
- [ ] The owner's word on ADR-018's interim readings (B17a plan §5 conflict 14): until B16's old D1, a telebirr login
  never reaches or changes a phone account and the mock sign-in isn't served where phone accounts exist; the age
  check covers the accounts that only ticked; and whether a recycled number's two effects are acceptable until phase
  2 (the previous holder's balance and personal data reach the new holder; a suspended or closed number's new holder
  is locked out), which the joint plan (§8) states only as "handled in phase 2" — before B16's plan gate
```
*§4 B16, add:*
```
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
```
*§4, new section after B16:*
```
### B16b

- [ ] How a failed code SMS is retried: B16b's spec ("Retries through the notifications worker") and the joint plan's
  B16b row send it through the worker, but the plain code can't go into a job or the outbox (0.13.0, ADR-018
  Decision 3). B16's plan settles the route with `SmsPort`, B16b builds it and rewords its spec line — B17a plan §5
  conflict 12
```
*§4 B20, edit* the guard row:
```
- [ ] The safer-play guard, **production only** (the owner, 25 Nov 2026): production refuses `PAID_BIDDING_ENABLED`
  / `TOPUP_ENABLED` while safer play is off; staging keeps the paid flags on with demo money. It must hold a
  property: in production (fail closed: a deployment not known to be dev, test or staging), a process whose setting
  is off takes no entry fee, bid or top-up, whatever the flag rows say and whichever changed first; a check at
  startup alone or at the flag switch alone doesn't hold it (B20's spec allows either); tests for both orders — B17
  plan D4, ADR-021 Decision 4, B17a security-privacy, plan §5 conflict 13
```
*§4 B25, edit* row 1:
```
- [ ] The two-admin postpone (the owner, 25 Nov 2026): 202 + `approvalId`, `AdminApproval.action` `postpone` with
  `startAt` — B17 report, 0.13.0, ADR-013's amendment (B17a) — in B25's spec
```
*§4 B25, add* after it:
```
- [ ] The migration: `admin_approvals`' closed `kind` CHECK takes `postpone`, the requested start is stored and joins
  the columns 0005's write guard keeps unchanged, so the approver's start is bound in the database, not only in
  code — ADR-013's amendment, B17a contract-keeper — B25's plan (a new migration)
- [ ] The approver sends a reason of their own (5–500, audited, the personal-data check, not shown to users), and the
  start is checked again at approval on the database clock (still later than the current start, admin create's
  schedule rules); the approver applies the requested start, never another — ADR-013's amendment, B17a reviews
- [ ] `AdminDropRow.pendingApprovals`' description widened to postpone requests (it names pause, resume and cancel;
  `AdminApproval` already says pending postpones are listed), in B25's 0.13.x patch — B17a contract-keeper, plan §5
  conflict 11
```
*§4 B25, edit* the owner's-call row:
```
- [ ] The owner's call: postpone has no cap on how often or how far ahead, and entries are never refunded; a cap, or
  a refund window after N days? Does cancel's creator rule (D29) apply to postpone? With neither, two admins can
  postpone a drop again and again while its entry fees stay held — B18 security-privacy (on `63ecf55`), ADR-013's
  amendment (open for B25's gate, B17a D3) — at B25's gate
```
*§4 B26, edit* row 1:
```
- [ ] concurrency-clock didn't read 0.13.0's A3–A6 wording (optional in B17, not run), nor ADR-019 and ADR-020 (B17a
  plan §7: contract-keeper and security-privacy only): B26's and B20's reviews read the clock and join text they
  build — B17 plan §9, report Reviews
```
*§4 B26, add:*
```
- [ ] `resume_cases.csv` regenerated too: its header has `max_duration_s=10800` and `min(…, hard_stop)`, and its row
  `capped_at_hard_stop` encodes the stop O4 removes; B26's spec (Scope), the joint plan and CHANGELOG 0.13.0 name only
  `clock_cases.csv` and `phase_cases.csv`. drop-frontend ships the same file (`contracts/golden/`): it is told before
  the merge and its V5a syncs all three; the owner is told (CLAUDE.md rule 8) — ADR-020 Consequences, B17a
  contract-keeper, plan §5 conflict 10
```
*§4, new section before "No task yet":*
```
### B09f (parked)

- [ ] G3 loses "long exclusion": the balance waits in DROP, spendable when the exclusion ends; finance's by-hand
  payout stays for closed or suspended accounts and legal or regulator orders — ADR-016's amendment (B17a D1 = a,
  the owner, 26 Nov 2026) — at B09f's scope, when the owner unparks it
```
*§4 No task yet, add:*
```
- [ ] Tell drop-frontend: its ADR-F10 says joins close when a drop is postponed and "the funding gate (PRD §9) is
  still checked at the start"; O6 changes both (joins open until the new start, no funding gate from B25: ADR-019,
  ADR-020), and V5a syncs `resume_cases.csv` with B26 too — B17a plan §5 conflicts 8 and 10 — at B17a's merge
- [ ] Seven specs' Gates still say `make verify` (B16 criterion 4, B16a, B16b, B19, B20, B25, B26): read as `make gate`
  (B13b; the full verify at the owner's word), each reworded at its plan — B17a plan §5 conflict 7 — each task's scope
```
New follow-up specs: none (every item fits B16, B16b, B20, B25, B26 or B09f).

**Next** (the lead's pick): B13d. A new migration's gate runs only its own tables' slow tests. It blocks B16, then B16
phone login (ready once B17a merges, its gate after B13d's).
