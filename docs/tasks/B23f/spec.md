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
  re-encoded bytes itself from the database behind the public ingress, cached at most 60 s. **The source store must
  not be publicly readable** (the raw upload keeps its EXIF and GPS, at the very URL the call desk records), and is
  not the product images' CDN, `WEB_HOST` or `SHARE_HOST` (B23c security review M6a).
- **The re-encode:** fetch the source (`awards.public_photo_url`, only from `MEDIA_HOST`, no redirects, a size and
  time cap) outside any transaction, decode and re-encode it without EXIF, XMP or ICC data (no GPS position), with
  the orientation applied and a pixel cap (decompression bombs). An image library is a new dependency: the plan
  says which and why (pip-audit). **Fetch hardening** (M6e): re-check the host and the path rule
  (`app.shared.photo_urls`) at fetch time, not only when the URL was written; resolve `MEDIA_HOST` and refuse
  non-global addresses (`_reachable` takes names like `2130706433`, `0x7f.1`, `127.1` that resolve to loopback);
  verify TLS.
- **Never an ID check, by content** (M1, M6b): B23c refuses a URL that names any recorded proof however spelled;
  the same object under another key or a CDN alias still passes. At publish, compare the source's content hash with
  the proofs' (or keep proofs and public photos in stores that can't overlap).
- **Only an ACTIVE winner's photo** (M3, M6d): a SUSPENDED or CLOSED account can't call the consent route (403), so
  it can't withdraw: publish only while `users.status = 'ACTIVE'`, and/or clear `show_delivery_photo` when an
  account is closed.
- **A takedown** (M5, M6c): `public_photo_url` is set once (0022's trigger: no NULL either), so a wrongly recorded
  photo (a third party, an ID card) can only be hidden by the winner today. Add an OPS takedown (an audited flag that
  publishing honours, or a guarded NULL), and decide with V14 whether a photo may be added or replaced after
  DELIVERED (B23c: only with the DELIVERED transition; later 409).
- **Publish while consented:** an unguessable key per publication (a new one after each re-consent, so a URL from
  an earlier consent never comes back); `Winner.deliveryPhotoUrl` set only while `show_delivery_photo` and the
  award FULFILLED (never a forfeited win); the `x-pending` comes off (contract patch).
- **Unpublish within a minute** of `show: false`: the object deleted or moved, or the serving route refusing at
  once, with the cache at most 60 s (the ingress's rule and its test).
- Request 011 is then answered in full.

## Also weigh (B23c review notes)
- `show: false` shares the `claims` rate-limit bucket (20 a minute with the claim and the callback): a withdrawal can
  get 429; exempt it or give it its own bucket (security NIT).
- `deliveryStatus` flips to DELIVERED at the handover: a poller learns the handover time for a handle (the owner
  chose B knowingly, 30 Nov 2026); if wanted, show it some hours after `delivered_at` (security NIT).

## Gates
`make gate` (B13b); security-privacy (a photo of a person, the fetch, the decoder), contract-keeper; the ingress
config (ADR-017) if a public route is added.
