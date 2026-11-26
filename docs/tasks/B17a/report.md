# B17a report — the V2 decision records: ADR-018 to ADR-021, ADR-016 and ADR-013 amended

**Branch** `task/B17a` (worktree `.claude/worktrees/b17a-576988`, from `main` `abbbabd`), run in parallel with B18a
(the owner, 26 Nov 2026). **Plan** approved by the owner, 26 Nov 2026: "Approve as recommended" (D1–D4 = a).
Doc-only: `docs/decisions/` and this folder. Not merged here: /pm merges it into local `main` after B18a.

## What changed

| File | Change |
|---|---|
| `docs/decisions/ADR-018-phone-login.md` | new: phone login is permanent; the account is the number proved by an SMS code; `SmsPort`, AfroMessage first; the code's rules; the sign-up token; a replay mints and never re-sends a secret (live first family, ACTIVE account); demo money only where TEST_CREDIT is allowed; the 18+ tick, a real age check before the paid flags in production (written, not enforced); the telebirr link, the cap and recycled numbers after the demo |
| `docs/decisions/ADR-019-join-while-live.md` | new: joins open until the deadline, closed while paused (O3, O31); no watching without paying; the lobby stream; the bid log while live for players only (O5); a late join isn't in the public log or the day's root |
| `docs/decisions/ADR-020-no-hard-stop.md` | new: no hard stop (O4); "Last call" 0:10 from 60 min, the default last phase (O18, D2); why every drop still ends, as a bound in bids, not time; no funding gate; admin postpone with entries carried over, nothing refunded (O6); two admins; postpone's open calls left to B25 (D3) |
| `docs/decisions/ADR-021-safer-play-off.md` | new: `SAFER_PLAY_ENABLED` off in phase 1 (O20), a setting, not a flag; its polarity; what "off" does; **the guard is production only** and names `PAID_BIDDING_ENABLED`, `TOPUP_ENABLED` and B20; decided again before real money (P5); turning it off again is the owner's call (D4); production runs no join or bid until it is on |
| `docs/decisions/ADR-016-no-returns.md` | one appended amendment, 26 Nov 2026: never, in any phase (O1); long exclusions leave finance's by-hand cases (D1); a postpone refunds nothing from B25 (O6) |
| `docs/decisions/ADR-013-two-admin-approvals.md` | one appended amendment, 26 Nov 2026: postpone as a two-admin command, as 0.13.0 has it; open calls for B25's gate (D3) |
| `docs/tasks/B17a/plan.md`, `report.md` | the plan (approved) and this report |

No contract, migration, golden, code or test change. No new dependency.

## Criteria ↔ evidence

PENDING

## Deviations from the plan

PENDING

## Gates

PENDING

## Reviews

PENDING

## Follow-ups

PENDING

## Board changes for the merge

PENDING
