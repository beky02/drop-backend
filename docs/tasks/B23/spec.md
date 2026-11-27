# B23 — Winners, claim changes, the share page

**Status:** proposed 25 Nov 2026 by the V2 joint plan (`docs/v2-joint-plan.md`), whose owner decisions (§3) it follows. Approved at its plan gate.
**Depends on:** B19b
**Read first:** `docs/v2-joint-plan.md` §3.2 O16, O17, O23–O25, §5 (B23), Appendix A6, A7; requests 011, 013, 017 (receipts);
`app/modules/awards`, `app/modules/claims`, ADR-017, CLAUDE.md rule 11

## Goal
The Winners tab, the claim screens for phone-login players and a share link that previews well in messengers.

## Scope
- `GET /winners?cursor&q=` (product name or code, never phone); forfeited wins listed (O23).
- Delivery photo: admin `publicPhotoUrl`, separate from `proof.photoUrl` (never published); the winner's opt-in
  `PUT /awards/{dropId}/photo-consent {show}`; `/winners` carries it only while shown (O24).
- Claim: `recipientName` typed at claim for accounts without a KYC name, editable until DELIVERY_AGREED (O16);
  `nameEditable`, `detailsEditable`, `confirmedAt`.
- `MyDropState.bids` (the caller's receipts, 017).
- The share page `https://<share host>/d/{code}`: OG HTML from the drop's state, no sharer (O25), 302 to the app,
  cached 60 s, English by default (O8); a new public ingress route.
- The reality check (015) waits with safer play (O20).

## Gates
`make verify`; security-privacy review; the ingress config (ADR-017).
