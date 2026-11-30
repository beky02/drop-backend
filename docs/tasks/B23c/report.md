# B23c report — the photo consent and the admin's `publicPhotoUrl` (part 1 of the delivery photo, O24)

Branch `task/B23c` from main `b1b932d` (contract 0.13.29, migration head 0021), in worktree `b23c-cb4265`, run beside
B22g (merged first as `0e04f1b` with no contract bump; main merged in at `@@MERGE@@`). Contract **0.13.30**, migration
**0022**. Plan auto-approved under **the owner's standing approval (27 Nov 2026)**; request 022 asked at the plan gate.
Not pushed, not merged.

## 1. What changed

- **The split** (the project-lead's scope, D1): this branch builds the consent and the admin's URL and **publishes
  nothing** (`Winner.deliveryPhotoUrl` stays null). The media pipeline (fetch from DROP's media host, re-encode
  without metadata, publish under an unguessable key, unpublish within a minute) is **B23f** (`docs/tasks/B23f/spec.md`).
- **`PUT /awards/{dropId}/photo-consent {show}`** (`app/modules/claims/router.py`, `service.set_photo_consent`):
  - the winner only (403 `FORBIDDEN` from the unlocked read of the award, before any lock or key);
  - `show: true` needs the current rules (403 `CONSENT_REQUIRED`), `show: false` never does (a withdrawal): the
    route takes a session and calls `require_consent` itself (`CONSENT_BY_BODY`, now a map to each route's deciding
    line);
  - the `claims` rate limit, `lock_key_nowait` (BACKLOG row 7), replay, the claim flow's `_lock` (drop → award →
    claim), `_claim_now`, then `awards.show_delivery_photo` through `modules/awards`;
  - any time: UNCLAIMED, past the deadline, forfeited; the same value is a 200 no-op without an audit row; a change
    audits `claim.photo_consent {show}`; no status change, so no CLAIM_UPDATE.
- **`Claim.showDeliveryPhoto`** on every `Claim` (required); a replay of a body stored before 0.13.30 reads it now.
- **`PATCH /admin/claims/{dropId}` `publicPhotoUrl`** (`ClaimPatchIn`, `public_photo_problem`, `same_photo`):
  only with DELIVERED; a plain path on **`MEDIA_HOST`** (new setting, host[:port], required and reachable in staging
  and production), printable ASCII, no user info, query, fragment, backslash or empty / `.` / `..` segment; never the
  proof's photo however spelled. Stored on the award the same transaction made FULFILLED; audited as
  `publicPhoto: true`, never the URL; the request hash includes it only when sent (old keys hash as before).
- **Migration 0022** (`awards`): `show_delivery_photo` (false), `public_photo_url` (CHECKs: https ≤ 500, FULFILLED
  only), set once by its own trigger (`awards_public_photo_guard`; 0011's `guard_award()` untouched), and
  `drop_readonly` reads every `awards` column but `public_photo_url`.
- **`Winner.deliveryStatus`** (request 022, **the owner's B**): DELIVERED when the drop is FULFILLED, else null.
- **`DropResult`'s `_AWARD` join** keeps the winner's own bid in this drop (B23a security NIT 3; BACKLOG row 4).
- **Contract 0.13.30** and its CHANGELOG entry; **docs**: the awards, claims and public_log READMEs, TDD §0 / §4 /
  §4.1 (BACKLOG row 6's O16 notes, the new columns), `.env.example` (`MEDIA_HOST`), B23f's spec.

@@REST@@
