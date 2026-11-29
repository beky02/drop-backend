# ADR-021 — Safer play is switched off in phase 1, and production takes no paid flag while it is off

Nov 26, 2026 · B17a (V2 joint plan O19, O20, P5: the owner, 25 Nov 2026; B17 plan D4 and its correction after the
reviews: the owner, 25 Nov 2026; B17a plan D4: the owner, 26 Nov 2026) · Status: accepted, built by B20 (the
setting's effects and the production guard); B18 added the setting

## Context
The PRD has safer play "on by default" (§7.2, S7 My limits): daily and monthly spend limits (ETB 300 and ETB
2,000), breaks of 24 h, 7 or 30 days, a 6-month self-exclusion that "cannot be undone early", and a reality check
after 3 lost drops in a row with over ETB 100 spent (O19). The code exists (`app/core/limits.py` with its golden
cases, `modules/limits`, `PUT /me/limits`, `POST /me/break`). On 25 Nov 2026 the owner switched it off for phase 1,
whose money is demo money only: no reality check, no breaks, no self-exclusion, no daily or monthly limits ("we
will add if Ethio Telecom asked us"), switched off by one server setting, the code kept, the screens hidden, and
decided again before real money (O20, P5). At B17's gate the owner had the condition before real money enforced
(D4), and after the reviews limited that guard to production, so the demo can run on staging with the paid flags
on.

## Decision
1. **One server setting, `SAFER_PLAY_ENABLED`, off in phase 1** (O20). B18 added it (`Settings.safer_play_enabled`,
   default false); until B20 only `GET /config` reads it (`flags.saferPlay`). It is a deployment setting, not a
   `feature_flags` row (ADR-009): it changes when the processes restart. `/config` says whether it is on; the guard
   in 4 isn't written into `/config`.
2. **Its polarity, said plainly:** ADR-009's flags are OFF on the safe side (nothing moves). This setting's OFF
   turns protections off. Its default is the phase-1 choice, not a safe default, and the guard in 4 exists because
   of that.
3. **While it is off** (B20): joins and bids check no daily or monthly limit and no break, so they never answer
   `LIMIT_REACHED_*` or `ON_BREAK`; `PUT /me/limits` and `POST /me/break` answer 409 `FLAG_OFF`, so no limit change,
   break or self-exclusion can start; there is no reality check (request 015 waits). Spend is still counted in
   `spend_counters`, so the history is there when the setting goes on. `EXCLUDED`, set by DROP operations, still
   applies. `app/core/limits.py` and its golden cases don't change; drop-frontend hides the screens behind
   `flags.saferPlay` (V11 waits for P5).
4. **The guard is production only** (the owner, 25 Nov 2026): **production refuses `PAID_BIDDING_ENABLED` and
   `TOPUP_ENABLED` while safer play is off.** Staging and dev don't: the demo runs on staging with the paid flags on
   and demo money (ADR-018). **What it must hold** is the owner's reason for it (B17 plan D4): paid money never
   moves with protections off. So, in production, a process whose setting is off takes no entry fee, bid or top-up,
   whatever the flag rows say and whichever changed first. "Production" fails closed: a deployment not known to be
   dev, test or staging counts as production (as for `TEST_CREDIT`, migration 0001). B20 builds it and its plan
   picks the mechanism; a check at startup alone (a flag switched later by the migrator) or at the flag switch
   alone (a restart with the setting off while the flags are on) doesn't hold it.
5. **Decided again before real money**, or sooner if Ethio Telecom asks (P5). Turning it on makes the limits,
   breaks and self-exclusion apply again and shows their screens. The reality check (O19's rule, request 015) has
   no code yet, and the safer-play `/config` keys need a contract patch: both are P5's work, so until they exist,
   turning the setting on lifts the guard with no reality check.
6. **Turning it off again** where people have played with it on is the owner's decision, made knowing that any
   break or self-exclusion running then stops being honoured while it is off (no `ON_BREAK`, see 3) (the owner,
   26 Nov 2026, B17a plan D4). Phase 1 starts with it off everywhere, so no break is running now. With the guard
   holding, production takes no paid play while the setting is off, so the gap lands where demo money is played
   (staging, dev) and on free-entry drops.

## Consequences
- Phase 1 has no spend limits, breaks or reality check. That is acceptable only because its money is demo money,
  which production refuses (ADR-018). A regulator or Ethio Telecom may ask for them sooner (joint plan §8).
- **Production can run no paid join and no bid until safer play is on:** ADR-009 gates every entry fee and bid on
  `PAID_BIDDING_ENABLED`, every bid is paid (O36, B18a), and the guard takes no paid play while the setting is off
  (only a free-entry drop's join goes through, and it can't be bid on). The demo, and anything before P5, runs on
  staging. Real money in production also needs a real age check first (ADR-018).
- B22 suppresses drop reminders during a break or exclusion; with breaks off that matters again once they return.
- PRD §7.2 ("on by default") and S7 say otherwise; this record replaces them until B20 rewrites them, and TDD
  §11.2 gains the setting (B20, joint plan §7). The setting isn't one of CLAUDE.md rule 9's flags.

## Rejected
- **Deleting the safer-play code for phase 1:** the owner keeps it (O20); one setting brings it back.
- **The guard in staging too** (B17 plan D4's first text): it would block the demo, whose joins and bids need paid
  bidding (the owner's correction, 25 Nov 2026).
- **Safer play on in phase 1:** the owner switched it off (O20).
- **Honouring a break or self-exclusion already running while the setting is off** (B17a plan D4 (b), a 0.13.x
  patch in B20): the owner chose to write the consequence down instead (6).
- **The guard written into `/config`:** it is the server's rule, not something the app shows (B17's contract
  review).

## Amendment: the guard's mechanism (29 Nov 2026, B20d) · built for the join and the bid; top-ups are B20e
Decision 4 left the mechanism to the plan. B20d's plan (D1, the owner's standing approval of 27 Nov 2026) puts it in
the process:

- **`Settings.paid_play_allowed`**: `SAFER_PLAY_ENABLED`, or a deployment known to be dev, test or staging
  (`DROP_ENV`). Anything else is production (fail closed, as 0001's `TEST_CREDIT` guard). Start-up already refuses a
  `deployment` row that disagrees with `DROP_ENV`, or a missing one (`assert_deployment_env`, all four processes), so
  a running process's deployment is its database's. An unset `DROP_ENV` is `dev` in the process (the setting's
  default), so on a production database the guard rests on that start-up check, which refuses it.
- **Checked on every request**: the join's and the bid's routers pass it, and while it is false a paid join (entry
  fee > 0: at the unlocked pre-check, next to the paid flag's, and again on the locked row's fee) and every bid (at
  the flag pre-check) answer 409 `FLAG_OFF`. It reads neither the flag rows nor their cache, so it holds in both
  orders: a flag switched on later by the migrator, and a restart with the setting off while the flags are on. A
  free-entry join goes through.
- **Replays**: a join's stored answer and `ALREADY_JOINED` still answer (they move nothing); a bid's refusal is
  recorded under its key as a flag-off bid's is, and a key's stored decision stays final.
- **Not in `/config`** (Decision 1 and Rejected): `flags.paidBidding` still reports the row; a write it refuses
  answers `FLAG_OFF` whatever `/config` says, as the contract already states. No contract change.
- **Ops**: a public production API process with the setting off logs `paid_play.off_at_start`; each refusal with
  the paid flag on logs `paid_play.guard_refused` (route, drop id); `docs/runbooks/paid-flags.md` says the order.
- **No paid path can skip it in `app/`**: the two spend sites refuse too (the join's `_pay_entry`, whose
  `paid_play_allowed` has no default, and the bid's `_accept`), and a structural test (AST) checks that every
  function in `app/` calling `wallet.spend` or reading `PAID_BIDDING_ENABLED` refuses unless paid play is allowed,
  and that every caller of the join and every `BidCommand` passes the guard from the settings.
- **Rejected for now**, kept as the hardening a later task may take: the database as well (a per-transaction
  `set_config('drop.safer_play', …, true)` from the paid paths and a trigger refusing `BID_DEBIT` / `ENTRY_FEE_DEBIT`
  in production unless it says on). The value would be the process's own claim, so it adds a second reader of the
  same fact; it would need a migration on `ledger_entries` and new SQL in the drop-locked transactions, for a state
  production can't reach today. It would also see a `deployment` row changed by the migrator under running
  processes, which this guard sees only at their restart.
- **Top-ups (B20e)**: a new order, a replayed sheet and a paid webhook (credited or parked, never refused, ADR-016)
  are B20e's, held with phase 2; `TOPUP_ENABLED` doesn't go on in production before it.
