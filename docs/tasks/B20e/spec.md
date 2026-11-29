# B20e — The safer-play guard on top-ups: production starts no payment while safer play is off

**Status:** split from B20d at its plan gate (29 Nov 2026, the owner's standing approval); the top-up half of
B20d's spec. Proposed; **held with phase 2's top-ups** (`TOPUP_ENABLED` stays OFF until then). **A blocker before
`TOPUP_ENABLED` goes on in production** (B20d's report §7, the BACKLOG §3 row).
**Depends on:** B20d (the guard on the paid join and the bid: `Settings.paid_play_allowed`).
**Read first:** ADR-021 (Decision 4, and B20d's amendment: the mechanism), B20d's plan and report
(`docs/tasks/B20d/`), ADR-009 (the top-up flag in the database, and why a paid order is credited after the flag goes
OFF), ADR-015 and ADR-016 (no returns: money that telebirr took can only come into the balance),
`app/modules/topups/service.py` (`_assert_may_pay`, `_sheet_allowed`, `_replayed`: R9, B09e),
`app/modules/topups/payments.py` (`settle`: `TOPUP_ENABLED` is never checked there), `waiting.py` (BALANCE_CAP's
WAITING), B20c's security-privacy MINOR 5 (B20c report §4).

## Goal
ADR-021 §4's property for top-ups: in production, a process whose `SAFER_PLAY_ENABLED` is off starts no top-up
payment, whatever the flag rows say and whichever changed first, and **never loses money telebirr has already
taken**. Staging and dev don't: they keep today's rules.

## Scope
1. **A new top-up order** (`POST /wallet/topups`, new key): production with safer play off → 409 `FLAG_OFF`, no
   order, no stored key. B20d's mechanism: the router passes `settings_of(request).paid_play_allowed`, and the check
   sits in `_assert_may_pay` beside `require(TOPUP_ENABLED)`, so the order of the 409s stays the contract's
   (`FLAG_OFF` first).
2. **A replayed sheet (R9):** an order made while it was allowed, then a restart with safer play off. The replay's
   `telebirrPayload` is null (never "allowed now"), so no new payment starts. `_sheet_allowed` calls
   `_assert_may_pay`, so scope 1's check covers it; a test proves it.
3. **A webhook (or reconciliation) for an order telebirr has already paid is never refused** (ADR-016: refusing it
   strands the money). Decide, **the owner's money decision**:
   - (a) credit it as today (the money was taken before or during the switch; the guard is about starting payments),
     or
   - (b) park it as not credited, as BALANCE_CAP's WAITING does, until safer play is on, and say what credits it then
     and what the user and finance see meanwhile.
   Either way: no row is lost, the invariants hold, and `notCreditedReason` (if (b)) is a contract change.
4. **Both orders**, as B20d: the setting off at the start and `TOPUP_ENABLED` switched on later by the migrator; the
   flags on and a restart with the setting off.
5. **The runbook** (`docs/runbooks/paid-flags.md`, B20d) gains the top-up flag's line, and the API's start-up line
   (`paid_play.off_at_start`, "paid joins and bids") names top-ups too.
6. **Whose setting decides off the request path** (B20d security review): if scope 3 parks, reconciliation and the
   waiting credits run in the **worker** (`app/entrypoints/worker.py`), so say which process's `SAFER_PLAY_ENABLED`
   decides there, pass it the same way (the worker's `Settings`), and have the runbook cover worker processes.
7. **The structural test** pins the top-up's guard per function, as B20d's does for the join and the bid (by AST:
   every caller of `_assert_may_pay`, and every function that reads `TOPUP_ENABLED` outside `flags/` and
   `client_config/`, refuses unless allowed), not by file (B20d security review MAJOR 1).

## Criteria (for the plan to finish)
- Production, setting off: a new top-up answers 409 `FLAG_OFF` and writes no order or stored key, in both orders.
- Production, setting off: a replayed sheet's `telebirrPayload` is null; the stored answer is otherwise unchanged.
- A top-up order paid at telebirr before or during the switch is credited or parked (scope 3's answer), never lost;
  the invariants pass.
- Production, setting on, and staging and dev with it off: unchanged.
- The structural test of B20d (`tests/unit/test_b20d_paid_play_guard.py`) pins the top-up's reader of
  `TOPUP_ENABLED` and its guard.
- `make gate` and `make perf AB=main` if the webhook (`app/modules/topups/webhooks.py`, `router.py`) changes.

## Gates
`make gate`; `make perf AB=main` on the webhook path if it changes; ledger-money, security-privacy, contract-keeper if
scope 3 takes (b) or any 409 text changes.
