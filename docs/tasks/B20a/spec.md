# B20a — Join while live: the lock, the early refusal, `joinOpen`, `maxBids`

**Status:** split from B20 at its plan gate (28 Nov 2026, the owner's standing approval of 27 Nov 2026: the
project manager's pick, B20 part a). Built first; B20b (the entry-fee tick, migration 0017) and B20c (safer play
off, the production guard) follow.
**Depends on:** B19a, B26a
**Read first:** `docs/tasks/B20/spec.md`, ADR-019, ADR-012, ADR-002 (B15's amendment), `docs/v2-joint-plan.md` §3
O3 and O31, §5 (B20), request 019, BACKLOG §4 "### B20"

## Goal
A player can join a drop until its clock runs out (O3, ADR-019 §1), the join's lock never starves bids, the closer
or the start, and the app can show whether joining is open and how many bids a player has.

## Scope
- **Joins open until the end:** SCHEDULED from `registrationOpensAt` (also past `startAt`, until the engine starts
  it) and LIVE before `deadlineAt`, decided under the drop's lock on the database clock (B15's `bid_now`). A join
  that loses to the closer is `JOIN_CLOSED` with nothing charged (O31). Closed while PAUSED, CANCELLED, over.
- **The live-join lock** (BACKLOG §4 B20, the B26a concurrency-clock MAJOR): the owner's choice at the plan gate
  (plan D1). A join holding the drop never waits for anything while it holds it exclusively.
- **The unlocked pre-check** (`_PEEK`) refuses a LIVE-past-deadline, PAUSED or ended join before any lock.
- **The check order** FLAG_OFF → JOIN_CLOSED → EXCLUDED / ON_BREAK → INSUFFICIENT_FUNDS → LIMIT_REACHED_*
  (ENTRY_FEE_ACK_REQUIRED is B20b's, between the play gate and the funds).
- **A live join's wallet:** NOWAIT with the bid path's two retries, then 503 + `Retry-After`, nothing charged.
- `joinOpen` on DropSummary / DropDetail; WS `registered` after a late join while LIVE; `maxBids` (the ladder's
  length) in `MyDropState`, WS `snapshot` and `you`; NO_BIDS_LEFT at the ladder's length, tested.
- A perf case: a join burst against bid p99 in a 10 s phase (`tests/concurrency/test_bid_perf.py`).
- Docs: ADR-012's amendment (how a join holds the drop and the wallet), ADR-019's "As built", TDD §5.5 and §0
  row 7's join half, the registrations README (a late join is still an INSERT: B16e NIT 7), CLAUDE.md rule 3's
  wording (the owner's, at D1).

## Not in scope
The entry-fee tick and migration 0017 (B20b); `SAFER_PLAY_ENABLED`'s effects and the production guard (B20c);
the lobby and no-spectators (B21); POSTPONED staying SCHEDULED (B25).

## Gates
`make gate` and **`make perf AB=main`** (bid path, registrations, live), after B26a's owed `make perf AB=cf43158`,
at the owner's word (owed in BACKLOG §3 otherwise); concurrency-clock, ledger-money and contract-keeper reviews;
tests for join vs closer at the deadline and join vs bid.
