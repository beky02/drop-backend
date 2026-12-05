# B32 — The close and the cancel on the socket, with no read per player

**Status:** proposed 5 Dec 2026 by /pm, from drop-frontend's contract request 026 (`requested_by: F75`, written
against 0.13.38): "The close and the cancel without a REST read, at 10,000 players". Until F75 merges, the request
lives in drop-frontend's worktree:
`../drop-frontend/.claude/worktrees/f28a-live-room-resume-e71013/docs/contract-requests/026-close-and-cancel-without-reads.md`.
After that it moves to `../drop-frontend/docs/contract-requests/026-close-and-cancel-without-reads.md`.
It answers /pm's privacy point of 5 Dec 2026: no phone mask on any broadcast.
**Depends on:** B31a (merged `5810133`: the `drops` rows written before the socket event in every lifecycle change).
**Read first:**
- CLAUDE.md: rules 3, 4, 6, 7 and 11; the perf paths.
- Request 026 (above): its field table and its example.
- `contracts/ws-events.schema.json`: `closed`, `cancelled`, `you`, `lobby`.
- `contracts/openapi.yaml` `DropResult`: `winningBid`, `bidderCount`, `winnerBidsUsed`, `winnerSpentSantim`, `mine`,
  `refundedSantim`.
- `app/modules/lifecycle/service.py`: `close_in`, `_cancel`, `_refund_drop`.
- `app/modules/public_log/service.py`: `result` and `_winner`, which compute today's values.
- `app/modules/bids/you.py`: `you_payload`, the outbox topic `user.<id>`.
- `app/modules/outbox/relay.py`: `relay_once` publishes one row at a time, in id order.
- `app/modules/live/hub.py`: `_on_user_message`, `last_you`, `_covered`, lobby subs.
- `app/modules/live/messages.py`: each type's allowed keys, `guard_masks`.
- The B31 report: the result is shared only while it carries no mask.

## Why
At the end of a drop, every player learns it in the same second, from `closed` or `cancelled`. Each player then
makes their own REST reads:
- **The close:** about 10,000 private `GET /drops/{id}/result` reads, plus the lost view's
  `GET /bids?order=desc&limit=3`.
- **The cancel:** about 20,000 reads (`GET /drops/{id}/me` and the wallet).

drop-frontend's architecture review for 10,000 players (F75 §4.3) wants both ends to need no read:
- the result's public part on `closed`;
- the player's own part in a final private `you`.

Until this lands, the mini-app spreads those reads over a random 0–10 s per player.

## Scope
1. **`closed`'s public fields:** optional `winningBid`, `bidderCount`, `winnerBidsUsed`, `winnerSpentSantim` and
   `lastBids`, as request 026 gives them.
   - Built in the close transaction, with the same values `GET /drops/{id}/result` gives for that drop. Prefer one
     builder both use, reached through `public_log`'s `interface.py`, over a second copy of the queries.
   - `lastBids` is the last 3 accepted bids, newest first, with `bidNumber`, as `PublicBid` gives them.
   - **No phone mask anywhere on `closed`:** none in `lastBids` rows, and `messages.py`'s allowed keys and
     `guard_masks` keep it so.
   - **Cost:** the close holds the drop's lock. The plan says what `bidderCount` and the last 3 bids cost on a
     10,000-player drop with about 3,400 bids, and which index serves each.
2. **The final private `you` after `closed` and after `cancelled`:** it carries `mine` (and after a cancel
   `refundedSantim`) and the balance after any refund. It goes to every player registered when the drop ended who
   is still subscribed. This is the task's main design question. The plan weighs three designs with numbers:
   - **(a) One outbox row per registrant** (topic `user.<id>`) in the close or cancel transaction: up to 10,000 rows,
     from one `INSERT … SELECT`.
     - The relay publishes rows one at a time in id order, so one close puts up to 10,000 publishes ahead of
       every other live drop's bids. Measure that, and say what fixes it if it's too slow (pipelined publishes, a
       separate lane for user rows).
     - Offline players' rows are published for nobody.
   - **(b) The gateway builds the final `you`** for the registrants it holds, on `closed` or `cancelled`, from one
     batched read per gateway process. This puts no rows in the outbox and reaches only subscribed players, but adds
     a read in the gateway at the close: bounded, batched, off the event loop's hot path. The plan says how
     `balanceSantim` stays true after the cancel's commit.
   - **(c) No new message for the close.** `mine` is what the player's last `you` already says: `bidsUsed` and
     `spentSantim` change only on their own bids, and the bidder's `you` commits with the bid. The balance doesn't
     move at a close. Only the cancel then needs a final `you`.
     - **`won` never comes from comparing handles** (drop-frontend's PM, 5 Dec 2026). Their F08a AC 2 forbids it:
       a handle can be renamed, and the winning bid carries the handle as it was hashed then. drop-frontend accepts
       either of two ways:
       - (c1) `won` = `closed.winningBid.seq` equals the player's own last accepted bid's seq. The app holds it from
         the bid's 201 (`BidAccepted.seq`). For a reopened page, `you` gains an optional `lastBidSeq` (the player's
         own last accepted bid; null without one). The plan says where `you_payload` reads it without a new lock or
         a slow query.
       - (c2) a tiny final `you` after `closed` carrying only `mine.won`. That brings back (a) or (b)'s fan-out cost
         for one field.
     - drop-frontend has agreed the rest of (c): `bidsUsed` and `spentSantim` from the last `you`, and a cold open of
       an ended drop reads `GET /result` once. The cancel's final `you` stays as request 026 writes it.
     - The plan checks every case: a player who never got a `you`, a stale `isLeader`, a replaced socket.
     - If the plan picks (c), the task session tells drop-frontend's PM before the plan gate, with the way it picks
       for `won`, because request 026 then changes on their side.
   - A mix is fine, for example (c) for the close and (a) or (b) for the cancel. **Recommended:** the plan picks the
     cheapest design that meets criterion 3 and says why.
3. **The cancel's numbers:**
   - The final `you`'s state fields equal `GET /drops/{id}/me` after the refund: not registered, zero counts.
   - `mine` stays gross.
   - `refundedSantim` equals what `_refund_drop` gave back to that player, and what `GET /result`'s
     `refundedSantim` says for them.
   - `balanceSantim` is their balance after the refund.

   This is read only: no new ledger row, no change to the refund itself.
4. **The order on one socket:**
   - The final `you` comes after `closed` or `cancelled`, with the drop's last seq. `last_you` must not drop a
     `you` whose seq equals the last bid's.
   - Lobby subs never get a `you`.
   - A subscription still syncing at the end gets the end and then its `you`, through the buffer's rules
     (`_covered`).
   - After a cancel the player is no longer registered. The plan checks the hub still delivers to their room sub
     and doesn't flip it to the lobby first.
5. **Contract:** the additive change request 026 writes:
   - the optional properties on `closed` and `you`;
   - the `you` description's two sentences;
   - `cancelled`'s refetch line ("only if it doesn't come");
   - `messages.py`'s allowed keys and the validator;
   - a `CHANGELOG` entry.

   If the plan picks (c) for the close, the descriptions say so instead. The version is the next free patch at plan
   time: 0.13.41 if this lands before B21j, else 0.13.42, and the plan updates the README line. Request 026 goes to
   `accepted` at the plan gate and `in-contract` on merge. The task session tells drop-frontend's PM.

## Not in scope
- A phone mask on any broadcast: the winner's mask stays on `GET /drops/{id}/result`, read now.
- `GET /result`'s shape.
- The claim screens.
- The mini-app's 0–10 s spread, which is drop-frontend's.
- The refund rules.
- The result after a prize state change.

## Acceptance criteria
1. A drop's `closed` carries the five fields, equal to `GET /result`'s for that drop. Tests cover:
   - a winner, no bids, and 1–3 bids;
   - no bids: `winningBid` null, `bidderCount` 0, `lastBids` [].

   With the winner opted in to `show_masked_phone`, no mask appears anywhere on `closed` (a test).
2. The final `you`, as the plan designs it:
   - Every registered, subscribed player gets theirs after `closed` / `cancelled`, with `mine` and `refundedSantim`
     equal to `GET /result`'s for them, and the balance equal to the wallet's.
   - A lobby sub or an unregistered user gets none, and no player ever gets another's.
   - If the close uses (c), a test shows `mine` is derivable from the last `you` + `closed` in each case scope 2
     lists. `won` comes from a seq (c1) or the server (c2), never from a handle. With (c1), a test covers a winner
     who renamed their handle after their last bid.
3. **Another live drop's bids aren't held behind a 10,000-player end.** The plan states the bound, and a perf test
   measures it. Its run follows the owner's word: by file if under ~15 min, else owed in BACKLOG §3.
4. Contract drift and the WS schema check pass. The `CHANGELOG` says what the mini-app sees: nothing changes for a
   client that ignores the new fields.

## Gates
- `make check`, the task's own tests, and the slow files it touches, by file (lifecycle close and cancel, the live
  hub, the WS schema).
- This touches perf paths: the engine (`app/modules/lifecycle`) and the gateway (`app/modules/live`). So
  `make perf AB=main` and `make gate` are owed under the owner's standing word (BACKLOG §3), and the report carries
  criterion 3's numbers.
- **Reviews:**
  - contract-keeper (required);
  - concurrency-clock (required: the close and cancel transactions' added work, the relay's lane, the hub's
    order);
  - ledger-money (`refundedSantim` and the balance are money figures shown to a player);
  - security-privacy (a broadcast's fields: nothing beyond what an anonymous `GET /result` already shows).

**Size:** M if the close takes (c) and the cancel one batched path. L with a final `you` per registrant at the close
and a relay change. The plan gate says which.
**Owner decisions:** none expected. The design and the version take the recommended answers under the standing
approval of 27 Nov 2026: no money moves, the contract change is additive, no protection is removed. If the plan
finds a field the broadcast would carry that an anonymous `GET /result` keeps private, it stops and asks.
