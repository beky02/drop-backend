# modules/awards

Winner awards after the close. Owns `awards`. **Task:** B07 (the award row) · B10 (claims, fulfilment) ·
**Status:** the award is written; the claim flow is B10. Import `app.modules.awards.interface` only.

- `create_award(conn, drop_id, winner_user_id, winning_bid_id, closed_at)`: called by `modules/lifecycle`'s close,
  in its transaction, under the drop's `FOR UPDATE`. The winner is the bidder of the `seq = last_seq` bid;
  `claim_deadline = closed_at + 14 days` (PRD §4.5); `fulfilment_status` starts UNCLAIMED. `awards.drop_id` is
  the primary key: a second award for a drop is impossible (criterion 3).
- The `award_winner_wrong` and `award_missing` invariants check the award against the bids and the drop status.
- B10 builds the winner API, the claim state machine and the 14-day FORFEITED job on this (the drop status guard
  allows AWARDED → FULFILLED / FORFEITED).
