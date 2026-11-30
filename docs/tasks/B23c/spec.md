# B23c — The delivery photo (`publicPhotoUrl`, photo consent)

**Status:** split from B23 by the project-lead (27 Nov 2026, the owner's standing approval); proposed, not started.
Done: part 1 merged into main `fce2cd9` (30 Nov 2026); the photo's publish is B23f.
**Depends on:** B23a
**Read first:** `docs/tasks/B23/spec.md`, `docs/v2-joint-plan.md` §3.2 O24, Appendix A7, request 011 (photo
consent), `contracts/openapi.yaml` (`PUT /awards/{dropId}/photo-consent`, `Claim.showDeliveryPhoto`,
`PATCH /admin/claims/{dropId}` `publicPhotoUrl`: `x-task: B23c`; `Winner.deliveryPhotoUrl`'s `x-pending`),
`app/modules/awards`, `app/modules/claims`, ADR-017

## Goal
A winner can show a second, publishable delivery photo on the Winners tab, and withdraw it any time (O24).

## Scope
- Admin `publicPhotoUrl`, separate from `proof.photoUrl` (the ID-check photo, never published).
- The winner's `PUT /awards/{dropId}/photo-consent {show}` + Idempotency-Key → 200 `Claim`; `Claim.showDeliveryPhoto`.
- `GET /winners`' `deliveryPhotoUrl` only while shown, never for a forfeited win; gone within a minute of a
  withdrawn consent.
- BACKLOG §4's photo rules: served from DROP's host only, re-encoded without metadata, never a proof URL.
- An awards migration (the public photo and the consent).

## Gates
`make gate` (B13b). Reviewers: security-privacy, contract-keeper.
