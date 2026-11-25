# B17a — The V2 decision records: ADR-018 to ADR-021, ADR-016 and ADR-013 amended

**Status:** split from B17 at its plan gate (D3, the owner, 25 Nov 2026), who approved the split; the owner starts
it. Doc-only. Not approved yet: approved at its plan gate.
**Depends on:** B17
**Blocks:** B16 (its criterion 4 updates ADR-018), B20 (ADR-019's live join, ADR-021's guard), B25 (ADR-020's
postpone, ADR-013), B26 (ADR-020's clock)
**Read first:** CLAUDE.md, `docs/v2-joint-plan.md` §3 (O1, O3, O4, O6, O9, O11, O20, O36), §7 and its risk table,
`docs/tasks/B17/plan.md` (the gate, §6 conflicts, §7 D3–D4, §8), `docs/tasks/B17/report.md` (Deviations,
Follow-ups), `contracts/CHANGELOG.md` 0.13.0, ADR-013, ADR-016, ADR-017 (the shape)

## Goal
The decisions the V2 joint plan and B17's gate made are written as decision records before the tasks that build
them start, so each of those tasks amends a record that exists (D3). The numbers 018–021 are fixed: the joint
plan and the specs cite them.

## Scope (`docs/decisions/` only)
- **ADR-018, phone login:** permanent, production too; the account is the phone number proved by an SMS code, the
  provider swappable behind `SmsPort` (AfroMessage first); the single-use sign-up token; a replay of verify or
  sign-up mints a fresh session only while the first family is live and the account active, and never re-sends a
  secret; demo money only where TEST_CREDIT is allowed (the database refuses it in production); the 18+ tick now
  (O9), a real age check before the paid flags in production, written down, not enforced (D4); recycled numbers
  and the telebirr link (B16 D1) after the demo.
- **ADR-019, join while live:** open until the deadline, closed while paused (O3); no watching without paying;
  the lobby stream (`lobby`, `lobby.tick`); the bid log while live; a late join is not in the public bid log or
  the day's root (B17 plan §8).
- **ADR-020, no hard stop:** `maxDurationS` gone, the 0:10 "Last call" phase, and why every drop still ends (10 bids
  per player) (O4); admin postpone with entries carried over and nothing refunded, replacing the T−30 funding gate
  (O6); postpone needs two admins (the owner, 25 Nov 2026).
- **ADR-021, safer play off in phase 1:** one server setting (`SAFER_PLAY_ENABLED`, off), the code and its golden
  cases kept, spend still counted, EXCLUDED still applied (O20); **the guard is production only** (the owner,
  25 Nov 2026): production refuses `PAID_BIDDING_ENABLED` and `TOPUP_ENABLED` while safer play is off, staging
  keeps the paid flags on with demo money for the demo; B20 builds it; not in `/config`; decided again before
  real money or when Ethio Telecom asks (P5). The setting's polarity (OFF turns protections off) is said.
- **ADR-016 amended:** "never, in any phase" (O1, the owner, 25 Nov 2026).
- **ADR-013 amended:** postpone joins pause, resume and cancel as a two-admin command: 202 + `approvalId`,
  `AdminApproval.action` `postpone` with `startAt`, a required `reason`, the one-PENDING-per-requester rule;
  built by B25.

## Acceptance criteria
1. `docs/decisions/ADR-018-*.md` to `ADR-021-*.md` exist in ADR-017's shape (date · source · status; Context,
   Decision, Consequences), each naming the owner decisions (O-numbers, dates) it records and the tasks that
   build it.
2. ADR-021 says the guard is production only and names both flags and B20; ADR-013's postpone matches
   `POST /admin/drops/{dropId}/postpone` and `AdminApproval` in 0.13.0.
3. ADR-016 and ADR-013 carry a dated amendment line; nothing else in them changes.
4. Each statement matches 0.13.0 and the joint plan; a disagreement goes in plan.md for the owner, never resolved
   silently. A choice the owner hasn't made is a D-decision in the plan, not a sentence in an ADR.
5. Only `docs/decisions/` and this task's folder change. `make verify` green.

## Not in this task
The amendments each V2 task makes when it builds (B18: ADR-009; B20: ADR-012's live join; B25: ADR-003,
ADR-012; B26: ADR-008, ADR-012), TDD v1.4 and the PRD (each task its sections), CLAUDE.md (the owner's wording,
BACKLOG §3), code, `contracts/`.

## Gates
`make verify` (no code, but never beside another task's run); no `make perf`, load or chaos. Reviews:
contract-keeper (the ADRs against 0.13.0), security-privacy (ADR-018, ADR-021).
