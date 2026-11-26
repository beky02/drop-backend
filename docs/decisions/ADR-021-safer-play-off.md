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
   and demo money (ADR-018). B20 builds it; its plan says where it sits (at startup, at the flag switch, or both,
   since the flags live in the database, ADR-009).
5. **Decided again before real money**, or sooner if Ethio Telecom asks (P5). Turning it on brings back the
   limits, breaks, self-exclusion and the reality check (O19's rule), their `/config` keys and their screens.
6. **Turning it off again** where people have played with it on is the owner's decision, made knowing that any
   break or self-exclusion running then stops being honoured while it is off (no `ON_BREAK`, see 3) (the owner,
   26 Nov 2026, B17a plan D4). Phase 1 starts with it off everywhere, so no break is running now.

## Consequences
- Phase 1 has no spend limits, breaks or reality check. That is acceptable only because its money is demo money,
  which production refuses (ADR-018). A regulator or Ethio Telecom may ask for them sooner (joint plan §8).
- **Production can run no join or bid until safer play is on:** ADR-009 gates every entry fee and bid on
  `PAID_BIDDING_ENABLED`, every bid is paid (O36, B18a), and the guard keeps that flag off. The demo, and anything
  before P5, runs on staging. Real money in production also needs a real age check first (ADR-018).
- B22 suppresses drop reminders during a break or exclusion; with breaks off that matters again once they return.
- PRD §7.2 and S7, and TDD §11.2, say otherwise; this record replaces them until B20 rewrites them. The setting isn't
  one of CLAUDE.md rule 9's flags.

## Rejected
- **Deleting the safer-play code for phase 1:** the owner keeps it (O20); one setting brings it back.
- **The guard in staging too** (B17 plan D4's first text): it would block the demo, whose joins and bids need paid
  bidding (the owner's correction, 25 Nov 2026).
- **Safer play on in phase 1:** the owner switched it off (O20).
- **The guard written into `/config`:** it is the server's rule, not something the app shows (B17's contract
  review).
