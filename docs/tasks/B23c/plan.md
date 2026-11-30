# B23c plan — the photo consent and the admin's `publicPhotoUrl` (part 1 of the delivery photo, O24)

**auto-approved** (`/task B23c auto`, started by /pm in chain mode beside B22g). The D-answers below are the
recommended ones, taken under **the owner's standing approval (27 Nov 2026)**: "Yeah lets accept there
recommendations". None is money, a golden file, a breaking contract change or a removed protection: part 1
publishes no photo at all. The one owner question is **request 022** (§6), asked at this gate.

Branch `task/B23c` from `main` `b1b932d` (contract 0.13.29, migration head 0021). Contract **0.13.30** (B22g
expects no bump; whichever merges second rebases `info.version` and the CHANGELOG). Migration **0022**.

## 1. The split (D1, the project-lead's scope)
The spec as written needs a media pipeline that doesn't exist: no media store port or adapter, no media-host
setting, no image library, and the TDD names "object storage for images" only (`docs/tdd.md:96`). The contract
promises that the server re-encodes the photo without its metadata before it is public, and that after
`show: false` "its public URL stops resolving (the object is deleted or moved, cached at most 60 s)".

- **B23c (this branch), part 1:** the consent and the admin's URL. **Nothing is published:**
  `Winner.deliveryPhotoUrl` stays null, so an unscrubbed photo can't reach the public.
- **B23f (proposed, a spec in this branch), part 2:** the media pipeline. A media store port with adapters; a
  worker that fetches the source from DROP's media host, re-encodes it without metadata (an image library: a new
  dependency, its pixel cap) and publishes it at an unguessable key; the unpublish within a minute of a
  withdrawn consent; the ingress's cache rule; `/winners`' `deliveryPhotoUrl`; the `x-pending` comes off.

## 2. What part 1 does
- **`PUT /awards/{dropId}/photo-consent {show}`** + Idempotency-Key → 200 `Claim`. The winner only (403
  otherwise, from the unlocked read of the award, before any lock or key). `show: true` needs the current rules
  (403 `CONSENT_REQUIRED`); `show: false` never does (a withdrawal, contract 0.13.0). Allowed at any time: while
  UNCLAIMED, after `claimDeadline`, and for a forfeited win (which never shows a photo). Rate limited per user
  (`claims`, after the consent check). The same value again: 200, nothing written, no audit row.
- **`Claim.showDeliveryPhoto`** (required from 0.13.30): the award's `show_delivery_photo`.
- **`PATCH /admin/claims/{dropId}`'s `publicPhotoUrl`**: optional, only with `status: DELIVERED` (D3), https,
  at most 500, on **DROP's media host** only (`MEDIA_HOST`, D4), no user info, query or fragment, and never the
  proof's URL (the same URL as `proof.photoUrl` → 422). Stored on the award (`public_photo_url`), set once. Not
  published by part 1. The audit row says `publicPhoto: true`, never the URL.

## 3. Decisions (recommended answers, the owner's standing approval)
| # | Question | Answer |
|---|---|---|
| D1 | One task or split? | Split: part 1 here, the media pipeline in B23f (§1). |
| D2 | Where the photo and the consent live | **On `awards`** (0022): `show_delivery_photo boolean NOT NULL DEFAULT false`, `public_photo_url text`. Not `prize_claims`: its 0017 guard freezes an ended claim, and an UNCLAIMED win has no claim row, but the consent is "changeable any time". Not an own table: the claim flow already locks the award (no new lock, no new lock order), at the cost of a perf run owed (B13d: `awards` is a bid table). |
| D3 | With which status `publicPhotoUrl` is sent | Only with **DELIVERED** (the OUT_FOR_DELIVERY → DELIVERED transition, beside `proof`), optional; set once (the DB guard). Another status → 422. Replacing or adding it later is B23f's, if V14 asks. |
| D4 | "DROP's media host" | A setting, **`MEDIA_HOST`** (host[:port], as `WEB_HOST`); dev/test default `localhost:3000` (as `WEB_HOST`, `SHARE_HOST`); staging and production refuse to start without it set explicitly to a reachable host (as B18's hosts). The URL's host (lower case) and port must equal it. |
| D5 | The consent's DB rules | A CHECK: `public_photo_url` only on a FULFILLED award (so never on a forfeited win: `guard_award` makes FULFILLED final), https, ≤ 500. `guard_award()` redefined: 0011's rules verbatim, plus "`public_photo_url`, once set, never changes". The downgrade restores 0011's body exactly (tested). |
| D6 | Who may read the source URL | `drop_readonly` loses table-wide SELECT on `awards` and gets every column but `public_photo_url` (as `prize_claims.proof`, a photo of a person, is hidden from it since 0011). No code reads `awards.*` as that role (checked). |
| D7 | `Claim.showDeliveryPhoto` in `required` | Yes: the server always sends it. A replay of a `Claim` stored before 0.13.30 gets it read now (`with_personal`'s `setdefault`, as B23d did). |
| D8 | Locks | Key (`lock_key_nowait`, after the unlocked 403) → replay → drop `FOR UPDATE` → award `FOR UPDATE` → claim `FOR UPDATE` (the claim flow's `_lock`, unchanged) → the DB clock → UPDATE awards → store → audit last. No network call. |
| D9 | The Idempotency-Key's stored copy | `stored_json` as today (no personal field); `showDeliveryPhoto` is stored as answered. The request hash covers `{show}`. |

## 4. Contract (first): 0.13.30, patch, additive
- `PUT /awards/{dropId}/photo-consent`: marks off; the description says what part 1 does (the photo appears on
  `GET /winners` from B23f); 403 `CONSENT_REQUIRED` only for `show: true` (as now).
- `PATCH /admin/claims/{dropId}` `publicPhotoUrl`: marks off; "only with DELIVERED", DROP's media host, no user
  info, query or fragment, never `proof.photoUrl`, set once; the 422 list gains them.
- `Claim.showDeliveryPhoto`: marks off, into `required`.
- `Winner.deliveryPhotoUrl` and `/winners`' description: B23c → **B23f** (the `x-pending` retagged).
- `Winner.deliveryStatus` (022, the owner's B, §6): required, `DELIVERED | null`.
- CHANGELOG: the entry, the marks table (C34, C35 and `Claim.showDeliveryPhoto` built; `deliveryPhotoUrl`
  pending B23f), frontend notes (V7: the toggle, `show: false` never consent-gated, the 503 keeps the key; V14:
  `publicPhotoUrl` with DELIVERED; the Winners tab's photo stays null until B23f), requests 011 (the consent
  half) and 022.

## 5. Migration 0022 (`0022_delivery_photo`, on `awards`)
- `ADD COLUMN show_delivery_photo boolean NOT NULL DEFAULT false` (a constant default: catalogue only),
  `ADD COLUMN public_photo_url text`.
- CHECKs `awards_public_photo_url` (https, no whitespace, ≤ 500) and `awards_public_photo_fulfilled`
  (`public_photo_url IS NULL OR fulfilment_status = 'FULFILLED'`). Every existing row passes (the column is new).
- `CREATE OR REPLACE FUNCTION guard_award()`: 0011's body + the set-once rule. The engine's close only INSERTs
  an award (the guard is BEFORE UPDATE): the close's statement is unchanged.
- Grants (D6). `lock_timeout` 2 s on the migration's ALTERs (as 0018/0021: `awards` takes the close's INSERT).
- TDD §4 `awards` and §4.1 updated (with BACKLOG row 6's O16 note).

## 6. Request 022 — the owner's product call (asked at this gate)
drop-frontend (F26a, contract 0.13.5) asks for a public, non-personal `Winner.deliveryStatus` (`BOOKED |
DELIVERED`, never an address, a date or a phone), or a statement that the Winners board's pill isn't shown.
- **A, as asked:** `BOOKED` (DELIVERY_AGREED or OUT_FOR_DELIVERY) | `DELIVERED` | null.
- **B, DELIVERED only (recommended):** `deliveryStatus: DELIVERED | null`, from the award alone. "Delivered" is
  the trust signal; "Booked" tells everyone a valuable prize is about to change hands, tied to a handle (and a
  masked phone where the winner opted in).
- **C, not shown:** the contract says the pill isn't shown publicly.

**The owner's answer (30 Nov 2026, at this gate, word for word):** "B: DELIVERED only (Recommended)".

So `Winner.deliveryStatus` (required, `[string, null]`, enum `[DELIVERED, null]`): `DELIVERED` when the drop is
FULFILLED (the prize was handed over; the claim flow moves the award and the drop together), else null (not
delivered yet, and always for a forfeited win). Read from `drops.status` in the winners statement (no claim join,
nothing personal). Additive in 0.13.30; request 022 answered (B). BACKLOG row 4 (`_AWARD`'s join) is taken with
it.

**As built (deviations from §3/§5, recorded here):** the set-once rule is its own trigger (`awards_public_photo_
guard`, as 0018's) instead of a redefined `guard_award()`, so 0011's guard stays exactly as it is (no verbatim
downgrade to test); `deliveryStatus` reads `drops.status`, which the contract names, not the award's column.

## 7. Criteria → tests
| # | Criterion | Test(s) |
|---|---|---|
| 1 | The winner sets and withdraws the consent; 200 `Claim` with `showDeliveryPhoto` | `tests/integration/test_b23c_photo_consent.py::test_show_and_withdraw` |
| 2 | Anyone else 403 (another user, a drop without an award), before any lock or key | `::test_only_the_winner` |
| 3 | `show: true` needs the current rules; `show: false` doesn't | `::test_show_needs_consent_withdraw_doesnt`; `tests/meta/test_write_routes_gated.py` (`CONSENT_BY_BODY`) |
| 4 | Any time: UNCLAIMED, after the deadline, forfeited | `::test_any_time` |
| 5 | Same value: 200, no audit row; a change: one `claim.photo_consent` row `{show}` | `::test_audit_only_on_change` |
| 6 | Idempotency: a replay returns the stored answer; another body with the key 422; a busy key 503 at once | `::test_replay_and_key_rules`; `tests/concurrency/test_key_in_progress.py` (`photo-consent` case) |
| 7 | The body is exact (`show` a JSON boolean only, nothing else) | `tests/unit/test_claim_schemas.py::test_photo_consent_body_*` |
| 8 | `publicPhotoUrl` only with DELIVERED, media host only, no user info / query / fragment, never the proof URL | `tests/unit/test_claim_schemas.py::test_public_photo_*`; `tests/integration/test_b23c_photo_consent.py::test_public_photo_rules` |
| 9 | Stored on the award, set once; audit says `publicPhoto: true`, never the URL | `::test_public_photo_stored_once` |
| 10 | Nothing is published: `/winners`' `deliveryPhotoUrl` stays null with a photo and the consent | `::test_winners_still_without_photo` |
| 11 | 0022: the CHECKs, the guard (0011's rules kept + set-once), the readonly grant, the downgrade restores 0011's function | `tests/integration/test_b23c_migration.py`; `tests/integration/test_migrations.py` |
| 12 | `MEDIA_HOST` required and reachable when deployed | `tests/unit/test_config*.py` (the deployed-settings cases) |
| 13 | A replay of a `Claim` stored before 0.13.30 has `showDeliveryPhoto` | `tests/unit/test_claims_*` (`with_personal`) |
| 14 | Contract: marks off, `x-pending` → B23f, 0.13.30, routes match | `tests/contract/test_b17_v2_contract.py` (C34, C35, `test_no_b23c_mark_left`), `test_routes_match_contract.py`, the response-schema tests |
| 15 | 022 (B): `deliveryStatus` DELIVERED for a FULFILLED award, null while AWARDED and for FORFEITED | `tests/integration/test_b23a_winners_api.py::test_delivery_status` |
| 16 | `DropResult`'s award read keeps the winner's own bid only (row 4) | `tests/integration/test_b19b_*` / `test_b23a_winners_api.py::test_broken_awards_are_left_out` (a `DropResult` case) |

## 8. Files
- **New:** `migrations/versions/0022_delivery_photo.py`, `tests/integration/test_b23c_photo_consent.py`,
  `tests/integration/test_b23c_migration.py`, `docs/tasks/B23f/spec.md`.
- **Code:** `app/modules/awards/{repo,service,interface,README}`, `app/modules/claims/{schemas,service,router,
  interface,README}`, `app/modules/admin/claims_router.py`, `app/shared/config.py` (`MEDIA_HOST`);
  `app/modules/public_log/{repo,service}.py` (022's `deliveryStatus`, row 4's join).
- **Contract and docs:** `contracts/openapi.yaml`, `contracts/CHANGELOG.md`, `docs/tdd.md` (§0, §4, §4.1),
  `.env.example` if it lists the hosts.
- **Tests:** the files in §7, plus `tests/_claims.py` helpers.
- **Not touched (B22g's):** `app/shared/schemas.py`, the users / auth / registrations / notifications schemas,
  `registrations/service.py`, `app/core/fees.py`. The consent body's strict boolean uses pydantic's
  `StrictBool` inside `app/modules/claims/schemas.py`.

## 9. BACKLOG §4 "### B23c" rows
| Row | Taken? |
|---|---|
| 1. 011's rest (the consent) | **Taken**: the consent half; the photo itself with B23f. |
| 2. The photo rules | **Half**: DROP's host only and never a proof URL (the admin's validation). Re-encoding and the one-minute unpublish → B23f. |
| 3. 022 | **Taken**: the owner's B (§6). |
| 4. `_AWARD`'s join | **Taken** (022 changes `public_log/repo.py`). |
| 5. A host-like recipient name | **Left** (the lead's call): a new 422 on the claim with false positives on real names, outside the photo's review; V14 never renders the name as a link. Proposed for B12b (hardening). |
| 6. TDD §0 / §4.1's O16 note | **Taken** (doc only; §4.1 changes here anyway). |
| 7. The route's `lock_key_nowait` + the concurrency case | **Taken**. |
| 8. The structural test on claim writes | **Left**: no new `repo.insert` / `repo.update` in `claims/service.py` (the writes go to the award through its interface, with no status change); it stays with the next task that adds a claim write. |

## 10. Gates, reviews, risks
- **Gates (the owner's word, 30 Nov 2026):** `make check`, the new and changed tests, the migration tests, with
  `-o faulthandler_timeout=600`, output to a file. **Owed, not run:** `make gate`, and `make perf AB=main`
  (0022 is a migration on `awards`, a bid table under B13d: every perf test).
- **Reviews:** security-privacy (a photo of a person, the consent, the host rule, the readonly grant),
  contract-keeper (0.13.30, the marks, 022's shape), concurrency-clock (the route's locks and key; light).
- **Risks:** the guard's redefinition must keep 0011's rules exactly (a test compares the function before and
  after the downgrade); the consent gate must be read from the body (`show: true` only); the stored key copy
  holds no personal field (as today).

## 11. Doc conflicts (listed, with the answer taken)
1. TDD §0 (`docs/tdd.md:38`) and §4.1 (`recipient_name … not editable`) vs O16 and the contract (a phone
   account types the name): the contract and O16 win (TDD §0 says it beats older sections); notes added (row 6).
2. The spec's gates (`make gate`, no perf) vs CLAUDE.md's B13 rule (a migration on a bid-transaction table runs
   `make perf AB=main`): CLAUDE.md wins; perf is owed at the owner's word.
3. A gap: the contract's re-encode, "DROP's media host" and the deleted object have no ADR, TDD section, setting
   or port. Part 1 adds the setting; B23f's spec owns the rest.
4. Open by design in the contract ("B23c says with which status it is sent"): D3.
