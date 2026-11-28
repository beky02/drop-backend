# B21 — Live gateway V2: lobby, no spectators, the bid decision ceiling

**Status:** proposed 25 Nov 2026 by the V2 joint plan (`docs/v2-joint-plan.md`), whose owner decisions (§3) it follows. Approved at its plan gate.
**Split** (28 Nov 2026, the project-lead, the owner's standing approval): [B21a](../B21a/spec.md) the players-only
room (session tickets, room or lobby, `lobby.tick`), [B21b](../B21b/spec.md) the bid log for players only while
live and `paused` with its times (after B23e), [B21c](../B21c/spec.md) the bid decision ceiling and 020. Each part's
spec carries its criteria and its Gates (`make gate`, B13b); this one stays as the parent.
**Depends on:** B19a, B20a
**Read first:** `docs/v2-joint-plan.md` §3.1 O5, §4, §5 (B21), Appendix A5, A6; requests 005, 020; `app/modules/live`,
`app/entrypoints/gateway.py`, `app/modules/bids`, ADR-014

## Goal
No watching without paying: the live room is only for players in the drop; everyone else sees a card's clock
through a reduced lobby view. A bid always gets a decision within a written ceiling.

## Scope
- Session-only tickets. `sub`: registered → room snapshot; not registered and LIVE/PAUSED → `lobby` +
  `lobby.tick` (≤ 1/s, only on change, with `seq` and `serverTime`; the gap rule is for room subs only) + the
  lifecycle messages; SCHEDULED → lifecycle only (`started`, `cancelled`, `postponed`).
- `paused` gains `pausedAt` and `remainingMs`; times with ms; client pings allowed down to 2 s.
- The bid log and `log.csv` refused while LIVE/PAUSED to anyone not registered (O5).
- The bid decision ceiling: a `statement_timeout` on the bid transaction and the contract sentence "decided within
  3 s of arriving, or 503 with nothing stored".
- 020's in-progress rule written for every keyed route.
- **Lands together with drop-frontend's V5** (today's mini-app can't read lobby views).

## Gates
`make verify`, **`make perf AB=main`** (gateway, bid path), the capacity knee (B12 scenario K) re-measured with
lobby connections or owed in BACKLOG §3; concurrency-clock review.
