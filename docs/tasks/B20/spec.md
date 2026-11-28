# B20 — Join while live, the entry-fee tick, the safer-play setting

**Status:** proposed 25 Nov 2026 by the V2 joint plan (`docs/v2-joint-plan.md`), whose owner decisions (§3) it follows. Approved at its plan gate.
**Split** at B20a's plan gate (28 Nov 2026, the owner's standing approval): **B20a** (join while live: the lock,
`_PEEK`, `joinOpen`, `maxBids`; `docs/tasks/B20a/`), **B20b** (the entry-fee tick, migration 0017) and **B20c** (safer
play off, the production guard). This spec stays the whole picture; each part's spec says what it builds.
**Depends on:** B19a, B26a
**Read first:** CLAUDE.md (rules 2–5), `docs/v2-joint-plan.md` §3.1 O3 and O20, §5 (B20), Appendix A4; request 019;
`app/modules/registrations`, `app/modules/bids`, `app/modules/limits`, TDD §5.2, §5.5, ADR-003, ADR-012, ADR-019 and
ADR-021 (B17a)

## Goal
A player can join a live drop until its deadline (ADR-F10, O3), the "entry fees aren't refunded" tick is stored
per account, and the owner's O20 switch turns safer play off for phase 1.

## Scope
- LIVE joins: drop FOR SHARE, the deadline check on the B15 clock, registration insert, wallet NOWAIT with the bid
  path's two retries then 503 Busy. A join that loses the race with the close is JOIN_CLOSED, nothing charged.
  Closed while PAUSED. `joinOpen` on DropSummary/DropDetail. WS `registered` after a late join while LIVE (0.13.0).
- The first-join tick: optional body `{acknowledgeNonRefundable: true}`, 409 ENTRY_FEE_ACK_REQUIRED until the
  account acknowledged once, `users.entry_fee_ack_at`, `Me.entryFeeAcknowledged`.
- The check order: FLAG_OFF → JOIN_CLOSED → ON_BREAK / EXCLUDED → ENTRY_FEE_ACK_REQUIRED → INSUFFICIENT_FUNDS →
  LIMIT_REACHED_*.
- `maxBids` in WS `snapshot` and `you` and in MyDropState (marked B20 in 0.13.0); NO_BIDS_LEFT at the ladder's length.
- **The safer-play setting** (`SAFER_PLAY_ENABLED`, off in phase 1): when off, join and bid skip the limit and
  break checks but still count spend in `spend_counters`; `PUT /me/limits` and `POST /me/break` answer 409
  FLAG_OFF; EXCLUDED (set by DROP operations) still applies. `app/core/limits.py` and its golden cases don't change.
- **The guard, production only** (the owner, 25 Nov 2026, after B17's reviews; ADR-021): production refuses
  `PAID_BIDDING_ENABLED` and `TOPUP_ENABLED` while safer play is off; staging and dev don't (the demo runs on
  staging with the paid flags on and demo money). The flags live in the database (ADR-009): the plan says where
  the guard sits (startup, the flag switch, or both). Not written into `/config`.

## Gates
`make verify`, **`make perf AB=main`** (bid path, registrations); concurrency-clock and ledger-money reviews; tests
for join vs closer at the deadline, join vs bid, both settings of the safer-play switch, and the guard in
production and in staging.
