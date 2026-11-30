# B23f — Publishing the delivery photo (re-encode, serve, unpublish)

**Status:** split from B23c by the project-lead (30 Nov 2026, the owner's standing approval); proposed, not started.
**Depends on:** B23c (the consent, `awards.show_delivery_photo`, the call desk's `awards.public_photo_url`,
`MEDIA_HOST`; contract 0.13.30)
**Read first:** `docs/tasks/B23c/plan.md` §1 and its report, `contracts/openapi.yaml` (`PUT
/awards/{dropId}/photo-consent`'s description, `PATCH /admin/claims/{dropId}` `publicPhotoUrl`,
`Winner.deliveryPhotoUrl`'s `x-pending: B23f`), `docs/v2-joint-plan.md` O24, ADR-017 (the ingress),
`app/modules/awards`, `app/modules/public_log`, `app/shared/ports.py`, CLAUDE.md rules 3, 6 and 11

## Goal
A delivered winner who consents sees their delivery photo on the Winners tab; withdrawing the consent takes it down
within a minute (O24). The photo is never public before it is re-encoded without its metadata.

## Scope
- **Where DROP's media lives** (an owner or ops question first): the source store the call desk uploads to
  (`MEDIA_HOST`), and where the public copy is served from ("served from DROP's host only"). Options to weigh at
  the plan: a media store port (`app/shared/ports.py`) with mock, dev and deployed adapters; or the API serving the
  re-encoded bytes itself from the database behind the public ingress, cached at most 60 s.
- **The re-encode:** fetch the source (`awards.public_photo_url`, only from `MEDIA_HOST`, no redirects, a size and
  time cap) outside any transaction, decode and re-encode it without EXIF, XMP or ICC data (no GPS position), with
  the orientation applied and a pixel cap (decompression bombs). An image library is a new dependency: the plan
  says which and why (pip-audit).
- **Publish while consented:** an unguessable key per publication (a new one after each re-consent, so a URL from
  an earlier consent never comes back); `Winner.deliveryPhotoUrl` set only while `show_delivery_photo` and the
  award FULFILLED (never a forfeited win); the `x-pending` comes off (contract patch).
- **Unpublish within a minute** of `show: false`: the object deleted or moved, or the serving route refusing at
  once, with the cache at most 60 s (the ingress's rule and its test).
- Request 011 is then answered in full.

## Gates
`make gate` (B13b); security-privacy (a photo of a person, the fetch, the decoder), contract-keeper; the ingress
config (ADR-017) if a public route is added.
