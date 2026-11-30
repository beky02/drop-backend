# modules/awards

Winner awards after the close. Owns `awards`. **Task:** B07 (the award row) · B10 (claims, fulfilment) ·
**Status:** done. Import `app.modules.awards.interface` only. The claim flow lives in `modules/claims`.

- `create_award(conn, drop_id, winner_user_id, winning_bid_id, closed_at)`: called by `modules/lifecycle`'s close,
  in its transaction, under the drop's `FOR UPDATE`. The winner is the bidder of the `seq = last_seq` bid;
  `claim_deadline = closed_at + 14 days` (PRD §4.5); `fulfilment_status` starts UNCLAIMED. `awards.drop_id` is
  the primary key: a second award for a drop is impossible (criterion 3).
- The `award_winner_wrong` and `award_missing` invariants check the award against the bids and the drop status.
- **B10:** `get_award` (unlocked: the winner and the deadline never change, so it decides who may ask),
  `lock_award` (`FOR UPDATE`, after the drop's lock), `awards_of`, `set_fulfilment`, `unclaimed_past_deadline`.
  `fulfilment_status` ∈ UNCLAIMED → CLAIMED → FULFILLED, UNCLAIMED / CLAIMED → FORFEITED (0011: CHECK and
  `awards_guard`, which also freezes the winner, the bid, `closed_at` and `claim_deadline`).
- **B23c (0022), the delivery photo:** `show_delivery_photo` (the winner's consent, `Claim.showDeliveryPhoto`;
  `AwardState.show_delivery_photo`) changes any time, either way (`set_photo_consent`, on a locked award).
  `public_photo_url` is the call desk's publishable photo (`set_public_photo`, with DELIVERED, on the award that
  transaction made FULFILLED): only on a FULFILLED award (CHECK), https and at most 500 (CHECK), set once
  (`awards_public_photo_guard`), hidden from `drop_readonly`, and never read by this module's reads. Nothing
  is published: B23f re-encodes the photo and serves it while the winner consents. The engine's close INSERT
  is unchanged.
