# B23e — The share page (`/d/{code}`)

**Status:** split from B23 by the project-lead (27 Nov 2026, the owner's standing approval); done, merged into main 2a0e1bf (28 Nov 2026).
**Depends on:** B23a
**Read first:** `docs/tasks/B23/spec.md`, `docs/v2-joint-plan.md` §3.2 O25, Appendix A7, request 013,
`contracts/openapi.yaml` (`GET /drops/{dropId}/share`'s and `Config.links.shareHost`'s `x-pending` B23e), ADR-017

## Goal
A share link that previews well in messengers and opens the app (O25: no sharer in the preview).

## Scope
- `https://<shareHost>/d/{code}`: OG HTML from the drop's state, no sharer, 302 to `<webHost>/drop?code=`, cached
  60 s, English by default (O8). A new public ingress route (ADR-017).
- `GET /drops/{dropId}/share`'s `url` is the share page (`pattern: ^https://`); `Config.links.shareHost`'s
  `x-pending` removed.

## Gates
`make gate` (B13b); the ingress config (ADR-017). Reviewers: security-privacy, contract-keeper.
