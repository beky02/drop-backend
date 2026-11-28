# ADR-019 — Join while live, no watching without paying, the lobby

Nov 26, 2026 · B17a (V2 joint plan O3, O5, O31; the owner, 24 and 25 Nov 2026; drop-frontend's ADR-F10 and request
019; B17 plan §8) · Status: accepted, built by B20 (the join) and B21 (no spectators, the lobby, the bid log while
live)

## Context
Joining closes at the start today: TDD §5.5 checks `status = 'SCHEDULED' AND clock_timestamp() < start_at`, and PRD
§1.1 says "registration closes at start". Anyone may watch a live drop: TDD §0 row 7 and §6 give spectators a
ticket, the snapshot and every bid, and the public bid log is readable while the drop runs. On 24 Nov 2026 the owner
asked that a user can join a drop while it is live (drop-frontend's ADR-F10, request 019); on 25 Nov 2026 the owner
answered the joint plan's questions: open **until the end, closed only while paused** (O3), the bid log **only for
players in the drop** while it is LIVE or PAUSED (O5), and a join that meets 0:00 is refused under the lock with
nothing charged (O31). V2 also has no watching without paying: someone who hasn't joined sees a card's clock, not
the room (joint plan §1, §4; contract 0.13.0's breaking list, approved by the owner as written).

## Decision
1. **Joining is open until the end** (O3, B20). A join is accepted while the drop is SCHEDULED from
   `registrationOpensAt` (also past `startAt`, until the engine starts it) and while it is LIVE before its
   `deadlineAt`. It is decided under the drop's lock on the database clock, like a bid: a join that arrives as the
   clock hits 0:00 is `JOIN_CLOSED` and nothing is charged (O31). Joining is closed while PAUSED (O3), CANCELLED or
   over; a postponed drop takes joins until its new start (ADR-020). `joinOpen` on the drop says whether joining is
   open now.
2. The join's 409s come in 0.13.0's order: FLAG_OFF → JOIN_CLOSED → ON_BREAK / EXCLUDED → ENTRY_FEE_ACK_REQUIRED
   → INSUFFICIENT_FUNDS → LIMIT_REACHED_*; ALREADY_JOINED and replays answer first. A live join that finds the
   wallet busy answers 503 with `Retry-After`: retry with the same key. A late joiner bids like everyone else: bid
   number 1 at the ladder's first fee, at most `maxBids` bids, the same clock.
3. **No watching without paying** (B21). A live ticket needs a session. A `sub` to a drop you are registered in gets
   the room (snapshot, bids, `you`, lifecycle messages). A `sub` to a LIVE or PAUSED drop you aren't in gets the
   **lobby**: a `lobby` message, then `lobby.tick` (at most once a second, only when something changed) and the
   lifecycle messages; never bids, the leader or `you`. The lobby carries what the public drop card already shows:
   status, deadline (and `pausedAt` while paused), phase, the next phase's time, the registered and bid counts,
   `joinOpen`. A SCHEDULED drop you aren't in gives its lifecycle messages only (`started`, `cancelled`,
   `postponed`), then the lobby once it starts; an ended drop gives its snapshot to anyone. After a join, `sub`
   again for the room. The gap rule is for room subs only.
4. **The bid log while live is for players only** (O5, B21): `GET /drops/{dropId}/bids` while LIVE or PAUSED
   answers 401 without a session and 403 `NOT_REGISTERED` without a registration, and is public before the start
   and after the end. `log.csv` answers 409 `INVALID_STATE` until the drop ends (SCHEDULED, LIVE, PAUSED; a drop
   cancelled before its start gives the header alone) and is public once it ends, so anyone can still verify every
   bid once a drop is over.
5. **A late join is not in the public bid log or the day's root**, like a join before the start: the hash chain
   covers bids only (TDD §8.1; request 019's question, B17 plan §8).

## Consequences
- Breaking for clients (0.13.0): `JOIN_CLOSED` no longer covers "already started"; spectator tickets are gone; the
  bid log is refused while live to anyone not registered. B21 lands together with drop-frontend's V5, on both mains,
  because today's mini-app can't read lobby views.
- Live joins take the drop row that every bid locks: B20 runs `make perf AB=main` (risk table). How the join holds
  the drop row and the wallet is ADR-012's amendment, written by B20; the entry-fee tick
  (ENTRY_FEE_ACK_REQUIRED) is ADR-003's (joint plan §7).
- The registered count can grow until the deadline, and each late joiner brings up to 10 more bids: every drop
  still ends, bounded in bids, not in time (ADR-020).
- Every browsing user may hold a lobby socket: the lobby is a projection of the drop's existing feed (no new Redis
  traffic), at most 10 subs per socket by default (`GATEWAY_MAX_SUBSCRIPTIONS`), and B21 re-measures the
  gateway's capacity knee with lobby connections (or BACKLOG §3 owes it).
- TDD §0 row 7, §3.2's line on spectators, §5.5 and §6, and PRD §1.1 (Joining), §4.1 rule 1 ("Join for free
  before the drop starts") and §4.4 ("registered before the start") say otherwise; this record replaces
  them until B20 and B21 rewrite them. drop-frontend's ADR-F10 still says joining closes when a drop is postponed
  and that the funding gate is checked at the start; ADR-020 changes both (drop-frontend's record to amend).

## Rejected
- **A cut-off before the end** (e.g. no joins in the final phase; request 019's open question): the owner chose
  until the end (O3).
- **Joins while paused:** the owner closed them (O3).
- **Spectators** (watching the room without a paid entry): V2's "no watching without paying"; the lobby keeps the
  card's clock live without the bids.
- **A public bid log while live:** only players in the drop (O5); it is public again once the drop ends.

## As built (B20a, 28 Nov 2026)
B20 was split at its plan gate (the owner's standing approval): **B20a** built Decision 1 and 2's order without
the tick, **B20b** builds ENTRY_FEE_ACK_REQUIRED (ADR-003's amendment), **B20c** safer play off (ADR-021).
- `core.schedule.join_open(status, opens_at, deadline_at, now)` is the rule for the join (twice: the unlocked
  peek, then under the drop lock, which decides) and for `DropSummary.joinOpen`. 0:00 itself is closed, as a bid
  there would be TOO_LATE; the old POSTPONED status is closed (B25 keeps a postponed drop SCHEDULED).
- **How a join holds the drop** is ADR-012's amendment (the owner, 28 Nov 2026: "choose the best", the
  recommended answer): `FOR SHARE` before the start time, `FOR UPDATE` from it, never waiting on the wallet or the
  user's row while it holds the drop exclusively (NOWAIT, two retries, 503). CLAUDE.md rule 3 says so.
- The order: replay, then ALREADY_JOINED (also once joining has closed), FLAG_OFF, JOIN_CLOSED, EXCLUDED, ON_BREAK,
  (B20b's tick), INSUFFICIENT_FUNDS, LIMIT_REACHED_*. 0.13.0's text listed ON_BREAK before EXCLUDED; the server
  always checked EXCLUDED first, and 0.13.13's text says so.
- The join's time is B15's (`core.clock.bid_now` under the lock): never earlier than the drop's last bid. A
  deadline is always later than the last bid, so it decides as the raw clock (and the close) would.
- `maxBids` (the ladder's length) on `MyDropState`, WS `snapshot` and `you`; WS `registered` while LIVE, with the
  drop's `last_seq`. Contract 0.13.13 answers request 019.
- PRD §1.1 (Joining), §4.1 rule 1 and §4.4, and TDD §5.5 now say this; TDD §0 row 7, §3.2 and §6 (spectators)
  wait for B21.

## As built (B21a, 28 Nov 2026)
B21 was split at its plan gate (the owner's standing approval): **B21a** built Decision 3 (no watching without
paying), **B21b** builds Decision 4 (the bid log for players only while live) and `paused`'s times, **B21c** the
bid decision ceiling and request 020's in-progress rule. Contract 0.13.15.
- `POST /live/ticket` needs a session (401 without); spectator tickets are gone, one left in Redis from before
  the deploy closes 4401.
- `sub`: a player gets the room at every status; a non-player gets a LIVE or PAUSED drop's `lobby` then
  `lobby.tick` and the lifecycle messages, a SCHEDULED drop's `started` / `cancelled` / `postponed` only (and a
  `lobby` after `started`), an ended drop's snapshot (`isRegistered` false) and then lifecycle messages only. No
  `registered` to a lobby: the count rides on `lobby.tick`. A lobby gets the lifecycle messages, so `closed`
  names the winner to it (the drop is over and its result public, as its snapshot is). After a join, `sub` again.
- `lobby.tick`: at most one a second per drop, only when a field changed for that socket, also when the clock
  alone reaches a phase or 0:00 (`joinOpen` false); none after `closed` or `cancelled`. `lobby.phase.kind` is
  B26b's (phases carry no kind yet): marked, and not required until then.
- How the gateway does it is ADR-014's amendment. TDD §0 row 7, §3.2 and §6 now say this.

## As built (B21b, 28 Nov 2026)
Decision 4, and request 005's rest on the live socket. Contract 0.13.17.
- `GET /drops/{dropId}/bids` while LIVE or PAUSED: no Authorization header 401, a header that doesn't verify (or an
  ended session) 401, a suspended or closed account 403 `FORBIDDEN`, no ACTIVE registration 403 `NOT_REGISTERED`. The
  header is checked before the read (its session on its own connection, given back first) and its answer kept; the
  drop's status in the read's snapshot decides whether it counts, so the page and the status that allowed it are one
  view. At every other status the header is ignored, a bad one too. `security: [{}, { bearer: [] }]`.
- `log.csv`: 409 `INVALID_STATE` while SCHEDULED, LIVE or PAUSED, for everyone; a drop that ended without starting
  (cancelled before its start, the old POSTPONED status) gives the header alone. After B25 a postponed drop stays
  SCHEDULED, so it is 409 until it ends.
- `paused` carries `pausedAt` and `remainingMs` (required). A pause takes the drop's time (`core.clock.bid_now`),
  and a resume read while the database clock is behind its pause is 503 (ADR-002's amendment).
- The joint plan's §4 line and B21 row say the bid log and `log.csv` are refused "to anyone not registered" while
  LIVE; this record (409 for everyone until the end) is what was built (B21b plan §5 C1).

## As built (B20b, 28 Nov 2026)
Decision 2's ENTRY_FEE_ACK_REQUIRED, ADR-003's amendment. Contract 0.13.18, migration 0018.
- The order as built: replay, ALREADY_JOINED, FLAG_OFF, JOIN_CLOSED, EXCLUDED, ON_BREAK, **ENTRY_FEE_ACK_REQUIRED**,
  INSUFFICIENT_FUNDS, LIMIT_REACHED_*. Asked on any first join, a free entry's too (B20b plan D2).
- The account's tick is read unlocked before the drop lock (a set tick never changes). A join without the
  body from an un-ticked account is answered there (EXCLUDED, ON_BREAK, then the tick), never queueing on the
  drop row, as the unlocked FLAG_OFF and JOIN_CLOSED are. The tick is written with the
  registration, under the drop lock, the user's row `FOR NO KEY UPDATE NOWAIT`: a held row (the user's own login,
  consent, preferences or rename) is a busy try, retried twice, then 503, as a busy wallet. Only a join that
  registers records it; of two first joins racing, the first to commit sets it (it can be later than the other's
  `registered_at`).

