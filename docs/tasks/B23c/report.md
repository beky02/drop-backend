# B23c report — the photo consent and the admin's `publicPhotoUrl` (part 1 of the delivery photo, O24)

Branch `task/B23c` from main `b1b932d` (contract 0.13.29, migration head 0021), in worktree `b23c-cb4265`, run beside
B22g. B22g merged first (`0e04f1b`, no contract bump); main `6cfbffa` was merged in at `a360800`. Contract
**0.13.30**, migration **0022**. Plan auto-approved under **the owner's standing approval (27 Nov 2026)**; request 022
asked at the plan gate (§5). Not pushed, not merged.

## 1. What changed

- **The split** (the project-lead's scope, plan D1): this branch builds the consent and the admin's URL and
  **publishes nothing** (`Winner.deliveryPhotoUrl` stays null). The media pipeline (fetch from DROP's media host,
  re-encode without metadata, publish under an unguessable key, unpublish within a minute) is **B23f**
  (`docs/tasks/B23f/spec.md`, which also carries the review findings left for it, §4).
- **`PUT /awards/{dropId}/photo-consent {show}`** (`app/modules/claims/router.py`, `service.set_photo_consent`):
  - the winner only (403 `FORBIDDEN` from the unlocked read of the award, before any lock or key: another user, an
    unknown drop, a drop without an award);
  - `show: true` needs the current rules (403 `CONSENT_REQUIRED`), `show: false` never does (a withdrawal): the
    route takes a session and calls `require_consent` itself; `tests/meta/test_write_routes_gated.py`'s
    `CONSENT_BY_BODY` is now a map from each such route to its deciding line;
  - the `claims` rate limit, `lock_key_nowait` (BACKLOG row 7), replay, the claim flow's `_lock` (drop → award →
    claim), `_claim_now`, then `awards.show_delivery_photo` through `modules/awards` (`set_photo_consent`);
  - any time: UNCLAIMED, past the deadline, forfeited; the same value is a 200 no-op without an audit row; a change
    audits `claim.photo_consent {show}`; no status change, so no CLAIM_UPDATE.
- **`Claim.showDeliveryPhoto`** on every `Claim` (required). **Every replay reads it now** (security M4), like the
  personal fields, also of a body stored before 0.13.30.
- **`PATCH /admin/claims/{dropId}` `publicPhotoUrl`**, only with DELIVERED, set once:
  - the schema (`ClaimPatchIn`): with DELIVERED only, not null, never this request's proof photo (`same_photo`);
  - before any transaction (`app/shared/photo_urls.public_photo_problem`, the admin router): a plain path on
    **`MEDIA_HOST`** (new setting, host[:port], required and reachable in staging and production): the host and port
    exactly, printable ASCII, no user info, query or fragment, the path an allow-list (segments of letters, digits
    and `_ ~ - .`, none empty or starting with a dot; no percent-encoding: security M2);
  - under the locks (`service._never_a_proof`): never any claim's recorded proof photo, however spelled (security
    M1; `same_photo` reads the host without user info or `:443`, the path decoded until stable, `\` as `/`, `..`
    resolved, case-folded, no query);
  - stored on the award the same transaction made FULFILLED; audited as `publicPhoto: true`, never the URL; the
    request hash includes it only when sent (`ClaimPatchIn.hashed`: keys stored before 0.13.30 hash as before).
- **`ProofIn.id_checked`** is `AckTrue` (B22g's row, taken after merging main): its generated schema now matches the
  contract's `{type: boolean, const: true}`.
- **Migration 0022** (`awards`, one ALTER): `show_delivery_photo` (false), `public_photo_url` (CHECKs: https ≤ 500,
  FULFILLED only), set once by its own trigger (`awards_public_photo_guard`; 0011's `guard_award()` untouched), and
  `drop_readonly` reads only the columns it uses (not `public_photo_url`, nor the unused `delivery` / `proof`).
- **`Winner.deliveryStatus`** (request 022, **the owner's B**): DELIVERED when the drop is FULFILLED, else null.
- **`DropResult`'s `_AWARD` join** keeps the winner's own bid in this drop (B23a security NIT 3; BACKLOG row 4).
- **Contract 0.13.30** and its CHANGELOG entry (the answer order for drop-frontend's mock, the deploy note, the B23f
  mark). **Docs:** the awards, claims and public_log READMEs, TDD §0 / §4 / §4.1 (BACKLOG row 6's O16 notes, the
  new columns), `.env.example` (`MEDIA_HOST`, not served publicly), B23f's spec, `app/shared/ratelimit.py`'s comment.

## 2. Criteria ↔ evidence (plan §7)

| # | Criterion | Evidence |
|---|---|---|
| 1 | Show and withdraw; 200 `Claim` with `showDeliveryPhoto` | `tests/integration/test_b23c_photo_consent.py::test_show_and_withdraw` |
| 2 | Anyone else 403, before any lock or key | `::test_only_the_winner` (a loser, an unknown drop; nothing stored) |
| 3 | `show: true` needs the rules, `show: false` doesn't | `::test_show_needs_consent_withdraw_doesnt`; `tests/meta/test_write_routes_gated.py` (`CONSENT_BY_BODY`) |
| 4 | Any time | `::test_any_time` (UNCLAIMED, past the deadline, FORFEITED) |
| 5 | Audit only on a change; no inbox row | `::test_audit_only_on_change` |
| 6 | Replay, another body 422, the busy key 503 | `::test_replay_and_key_rules` (the consent read now: M4); `tests/concurrency/test_key_in_progress.py` (`photo-consent` case) |
| 7 | The body is exact | `tests/unit/test_claim_schemas.py::test_photo_consent_body_*` |
| 8 | `publicPhotoUrl`'s rules | `tests/unit/test_claim_schemas.py::test_public_photo_*`; `tests/unit/test_photo_urls.py` (32 URL cases, 14 `same_photo` pairs both ways, the decoding bound); `test_b23c_photo_consent.py::test_public_photo_rules` (6 cases), `::test_public_photo_is_never_another_claims_proof` (M1) |
| 9 | Stored once; audited without the URL | `::test_public_photo_stored_once` (the DB guard too) |
| 10 | Nothing published | `::test_winners_still_without_photo` |
| 11 | 0022 | `tests/integration/test_b23c_migration.py` (CHECKs, set once, the consent free, the read-only grant, up / down / up over an award with 0011's guard byte-identical); `tests/integration/test_migrations.py` |
| 12 | `MEDIA_HOST` when deployed | `tests/unit/test_shared_basics.py` (set explicitly, not local), `tests/unit/test_client_config.py` (the host form) |
| 13 | A pre-0.13.30 replay has `showDeliveryPhoto` | `tests/unit/test_claim_replay.py::test_a_replay_reads_show_delivery_photo_now` |
| 14 | Contract | `tests/contract/test_b17_v2_contract.py` (C32–C35, `test_no_b23c_mark_left`, `test_changelog_lists_every_mark`), `tests/contract/test_b23c_responses_match_contract.py` (every new answer against its schema), `test_routes_match_contract.py`; `tools.contract_drift` OK |
| 15 | 022: DELIVERED / null | `test_b23c_photo_consent.py::test_winners_still_without_photo`, `::test_any_time` (forfeited null); `test_b23c_responses_match_contract.py` |
| 16 | `_AWARD`'s join | `test_b19b_results_api.py`, `test_result_api.py` (unchanged answers, run); the broken-row case reads as no award by construction (a JOIN condition), no new test |
| — | `ProofIn.id_checked` is `AckTrue` | `tests/unit/test_ack_true.py` (`ProofIn.idChecked` in every case, the schema the contract's) |

## 3. Runs (at the owner's word, 30 Nov 2026: no `make gate`, `make perf` or `make verify`)

All with `-o faulthandler_timeout=600`, output to files, on battery (no timing judged), no other pytest running.

- **The new slow files** on `ab31815`: `test_b23c_photo_consent.py` + `test_b23c_migration.py`, **23 passed**.
- **The affected slow set** on `ab31815` (all of `tests/contract`, `test_migrations.py`, `test_b23a_winners_api.py`,
  `test_b19b_results_api.py`, `test_result_api.py`, `test_claims_api.py`, `test_admin_claims_api.py`,
  `test_b23d_claim_name.py`, `test_b23d_migration.py`, `test_claim_jobs.py`, `test_inbox_claim_credit.py`, and
  `test_key_in_progress.py::test_a_repeat_while_the_first_runs_is_503_at_once`, 18 cases): **708 passed, 1 failed, 1
  skipped, 1 xfailed**. The failure was `test_changelog_lists_every_mark` (the CHANGELOG lacked the B23f mark's
  line): fixed in `7415977`, then `tests/contract/test_b17_v2_contract.py` passed.
- **After the review fixes, the merge of main and `AckTrue`** (`02c7c4e`): `test_b23c_photo_consent.py`,
  `test_b23c_migration.py`, `test_b23c_responses_match_contract.py`, `test_b10_responses_match_contract.py`,
  `test_b23d_responses_match_contract.py`, `test_migrations.py`, `test_b23d_migration.py`, `test_admin_claims_api.py`,
  `test_claims_api.py`, `test_b23d_claim_name.py`, `test_b23a_winners_api.py` and `test_key_in_progress.py` (`-k "not
  join"`: the four live-join cases, which B23c doesn't reach, deselected): **209 passed** in 9:01.
- **`make check`** on `02c7c4e`: green, **4,461 passed, 1 skipped, 1 xfailed** (ruff, format, mypy on the changed
  files, the fast tests, import-linter: 6 contracts kept).
- `tools.contract_drift`: OK (1 operation unbuilt: B25's postpone; marks B21h 1, B23b 2, B23f 1, B25 16, B26c 4).
  `bandit` on the changed app files: clean. `ruff check .` and `ruff format --check .`: clean.

## 4. Reviews

| Reviewer | BLOCKER | MAJOR | MINOR | NIT | Fixed in `7415977` (and `f89fdc3`, `02c7c4e`) | Left |
|---|---|---|---|---|---|---|
| security-privacy | 0 | 0 | 6 | 4 | M1 (any recorded proof, under the locks), M2 (the allow-list path; `same_photo` decodes until stable, `\` as `/`), M4 (replays read the consent now); NITs: the CHANGELOG's guard wording, `drop_readonly` off `delivery` / `proof` | M3 (a SUSPENDED or CLOSED winner can't withdraw), M5 (no takedown: set once), M6 (the source store not public, fetch hardening, a content re-check): all into B23f's spec, which is where a photo first becomes public. NITs: `deliveryStatus` shows the handover time to a poller (the owner chose B; noted in B23f's spec), `show: false` shares the `claims` bucket (B23f's spec) |
| contract-keeper | 0 | 0 | 3 | 5 | MINOR 1 (the takedown promise scoped to B23f), MINOR 2 (no media store yet; can't add after DELIVERED: 409; not served as-is), MINOR 3 (`AckTrue`, after merging main); NITs 4–8 (since 0.13.30, the old API's 422, the limited routes list and the ratelimit comment, unknown drop ids, the answer order and the mock notes) | — |
| concurrency-clock | 0 | 0 | 1 | 3 | MINOR 1 (deploy note: outside a drop's closing window, retry on 55P03), NIT 2 (one ALTER), NIT 3 (the docstring's count) | NIT 4 (a race test of the consent against the forfeit job or DELIVERED: correct by construction, all serialize on the drop row) |

No reviewer re-read the fixes. No BLOCKER or MAJOR is open.

## 5. Decisions

- **Request 022, the owner's answer (30 Nov 2026, at the plan gate, word for word):** "B: DELIVERED only
  (Recommended)". `Winner.deliveryStatus: DELIVERED | null`.
- **The owner's standing approval (27 Nov 2026)** for plan D1–D9 (the split, the columns on `awards`, DELIVERED
  only and set once, `MEDIA_HOST`, the CHECKs and guard, the read-only grant, `showDeliveryPhoto` required, the lock
  order, the stored copy) and for the review fixes above.

## 6. Deviations and follow-ups

- **As built vs the plan:** the set-once rule is its own trigger, not a redefined `guard_award()` (0011's guard
  stays exactly as it was; tested); `deliveryStatus` reads `drops.status`, which the contract names; the URL rules
  live in `app/shared/photo_urls.py` (shared by the schema and the service; `app/core`'s purity allow-list has no
  `urllib.parse`); the replay reads `showDeliveryPhoto` now instead of keeping the stored one (M4).
- **`_never_a_proof`** scans every recorded proof URL (`prize_claims.proof`) on a DELIVERED with `publicPhotoUrl`: one
  row per delivered claim, fine at launch size; an index or a hash column is B23f's if it grows.
- **BACKLOG rows not taken:** row 5 (a host-like recipient name: a new 422 on the claim with false positives, outside
  the photo's review; proposed for B12b) and row 8 (the structural test on claim writes: no new `repo.insert` /
  `repo.update` here; it stays with the next task that adds a claim write).
- **For drop-frontend** (in the CHANGELOG): the consent mock's answer order; a test deleting `showDeliveryPhoto`
  won't type-check; keep the runtime fallback until production runs 0.13.30; V14 should leave `publicPhotoUrl` out
  outside dev until B23f says where DROP's media lives.

## 7. Board changes for the merge (the project-lead's close, as text: /pm applies them)

From `project-lead` mode `close B23c` (read-only, 30 Nov 2026; nothing edited). `<merge>` is the merge commit. Line
numbers are `docs/tasks/BACKLOG.md` at `02c7c4e`: match on the quoted strings and rewrap to 120 columns. `make gate
DRY=1` on `02c7c4e` plus this report (the lead ran it): 39 changed paths, 158 of 178 slow files, 2,600 of 2,870 slow
tests; perf paths 0022 and `app/shared/ratelimit.py` (a comment): 19 perf tests.

**Merge message:**
`Merge task/B23c: part 1 of the delivery photo (O24; the media pipeline split off as B23f): PUT /awards/{dropId}/photo-consent {show} (the winner only, 403 before any lock or key; show: true needs the current rules, show: false never does; any time, a forfeited win too; the claims rate limit, lock_key_nowait, replay, drop → award → claim, audited only on a change, no CLAIM_UPDATE); Claim.showDeliveryPhoto required on every Claim (every replay reads it now); PATCH /admin/claims/{dropId} publicPhotoUrl only with DELIVERED, set once (a plain path on the new MEDIA_HOST setting, an allow-list path, never any claim's recorded proof photo however spelled; stored and audited without the URL, not published: Winner.deliveryPhotoUrl stays null until B23f); Winner.deliveryStatus DELIVERED | null (request 022, the owner's "B: DELIVERED only"); DropResult's _AWARD join keeps the winner's own bid (B23a security NIT 3); ProofIn.id_checked is AckTrue (B22g security NIT 7); migration 0022 on awards (show_delivery_photo, public_photo_url with its CHECKs, its own set-once trigger awards_public_photo_guard, 0011's guard_award() untouched; drop_readonly reads only the columns it uses); contract 0.13.30 (patch, not breaking; no ErrorCode, WS or golden change); TDD O16 notes; B23f's spec; review fixes (security-privacy M1, M2, M4, NITs; contract-keeper MINOR 1-3, NITs 4-8; concurrency-clock MINOR 1, NITs 2, 3) (make gate and make perf AB=main owed at the owner's word, 30 Nov 2026)`

### BACKLOG §1 (append after B22g's row, before "## 2.")
```
- [ ] **B23c** — reviews on `f89fdc3` (security-privacy, contract-keeper) and `e14e21f` (concurrency-clock):
  security-privacy 0 BLOCKER, 0 MAJOR, 6 MINOR, 4 NIT; contract-keeper 0, 0, 3 MINOR, 5 NIT; concurrency-clock 0, 0,
  1 MINOR, 3 NIT; ledger-money not on the panel (no santim moves).
  - **Fix:** `f89fdc3` (the plain path; `same_photo` compares the object), `7415977` (security M1: never any
    recorded proof, under the locks; M2: the allow-list path, decoded until stable; M4: every replay reads the
    consent now; NITs: the CHANGELOG's guard wording, `drop_readonly` off `delivery` / `proof`; contract MINORs 1,
    2, NITs 4–8; concurrency MINOR 1, the deploy note: outside a closing window, retry on 55P03; NITs 2, 3),
    `516b979` (line length), `02c7c4e` (contract MINOR 3: `ProofIn.id_checked` is `AckTrue`, after main merged in
    at `a360800`). No reviewer re-read the fixes.
  - **Runs:** see B23c's report §3 (on `ab31815`: the new slow files 23 passed; the affected slow set 708 passed,
    1 failed, 1 skipped, 1 xfailed, the failure `test_changelog_lists_every_mark` fixed in `7415977`; on `02c7c4e`:
    `make check` 4,461 passed, 1 skipped, 1 xfailed, and the post-fix slow re-run, see the report §3;
    `tools.contract_drift` OK, bandit and ruff clean; `make gate DRY=1` on `02c7c4e` plus the report, 39 changed
    paths: 158 of 178 slow files, 2,600 of 2,870 slow tests, 19 perf tests). On battery; no timing judged.
  - Merged `<merge>`; `make gate` and `make perf AB=main` owed (§3). No BLOCKER or MAJOR open.
  - **Left:** security M3 (a SUSPENDED or CLOSED winner can't withdraw), M5 (no takedown), M6 (the source store,
    fetch hardening, a content check) and two NITs (`deliveryStatus` tells a poller the handover time; `show: false`
    shares the `claims` bucket): all in B23f's spec (§4 B23f); concurrency NIT 4, a race test, correct by
    construction (§4 B23f, optional)
```

### BACKLOG §2
**(a) New row, right after the 0.13.29 sync row (ends line 771, before the F12e row):**
```
- [ ] drop-frontend syncs contract 0.13.30 (B23c, merged `<merge>`, after B22e's 0.13.29; B22g changed no contract).
  Not breaking: one declared operation and one optional request field built, only output added; no `ErrorCode`,
  WS or golden change; migration 0022. **Mini-app:** `PUT /awards/{dropId}/photo-consent {show}` + Idempotency-Key
  → 200 `Claim` (V7's toggle): the winner only (403 `FORBIDDEN` for anyone else, an unknown drop id too); `show:
  true` needs the current rules (403 `CONSENT_REQUIRED`), `show: false` never does (don't gate the withdrawal behind
  the consent screen); any time (UNCLAIMED, past `claimDeadline`, forfeited); the same value is a 200 no-op; 429 in
  the claim routes' bucket; 503 `KeyBusy` at once (retry with the same key). The mock's answer order changes (today
  it answers 403 before 422 and never `CONSENT_REQUIRED`): CHANGELOG 0.13.30 lists the server's.
  `Claim.showDeliveryPhoto` required on every `Claim`; a replay reads it now. `Winner.deliveryStatus` required,
  `DELIVERED | null` (the owner's B for 022: the "Delivered" pill only, no "Delivery booked"). `Winner.deliveryPhotoUrl`
  stays null until B23f: keep the card without the photo. **Types and mocks:** every mock `Claim` needs
  `showDeliveryPhoto`, every `Winner` `deliveryStatus`; a test deleting `showDeliveryPhoto` won't type-check. Marks
  table: the consent operation, `Claim.showDeliveryPhoto` and `publicPhotoUrl` go; `Winner.deliveryPhotoUrl`'s
  pending row names B23f. **Admin (V14):** `PATCH /admin/claims/{dropId}` takes `publicPhotoUrl` only with `status:
  DELIVERED`, set once (later 409 `INVALID_STATE`), a plain https path on `MEDIA_HOST`, never an ID-check photo (422
  `VALIDATION`); stored, not published; leave it out outside dev until B23f says where DROP's media lives.
  **Requests:** 022 answered (B): its front matter `proposed` → `in-contract`, then `synced`; 011 stays `accepted`
  (the consent here, the photo B23f's). **Retires** (once the server answers 0.13.30): the consent route's and
  `showDeliveryPhoto`'s mocks, the claim screen's fallback. **Deploy:** set `MEDIA_HOST`, migrate outside a drop's
  closing window, then the API; until every API runs 0.13.30 a `Claim` can come without `showDeliveryPhoto`, a
  `Winner` without `deliveryStatus`, the consent route answers 404 and a PATCH with `publicPhotoUrl` 422: keep the
  fallback until then. Told by /pm, 30 Nov 2026 — B23c report §6, CHANGELOG 0.13.30 — before V7's photo toggle or
  the Winners tab's pill reads the server
```
(Keep "Told by /pm" only if /pm tells drop-frontend; otherwise "To tell".)

**(b) New row at the end of §2 (after the F12e row):**
```
- [ ] Where DROP's media lives: the call desk's source store (`MEDIA_HOST`; not publicly readable, the raw upload
  keeps its EXIF and GPS; not the product images' CDN, `WEB_HOST` or `SHARE_HOST`) and where the re-encoded public
  copy is served from (a store port with adapters, or the API behind the ingress, cached ≤ 60 s) — the owner or ops
  (a hosting call), B23f spec Scope 1, B23c security-privacy M6a, CHANGELOG 0.13.30 — blocks B23f's plan and any
  staging deploy from `<merge>` on (staging and production refuse to start without `MEDIA_HOST` set explicitly);
  until then V14 leaves `publicPhotoUrl` out outside dev
```

### BACKLOG §3
**(a) Two rows after B22g's three rows (after line 1222, before the ticked "Ran 28 Nov 2026 inside `AB=abbbabd`" B19a row):**
```
- [ ] **B23c** (merged `<merge>`): `make gate` owed at the owner's word (30 Nov 2026).
  - **Selection:** `make gate DRY=1` on `02c7c4e` plus the report (39 changed paths, run at the close): 158 of 178
    slow files, 2,600 of 2,870 slow tests. Wide because 0022 is a new migration on `awards` (its tests and the
    tables its triggers guard) and `admin/claims_router.py` and `public_log` reach every rig that creates a drop or
    bids. Perf paths: `migrations/versions/0022_delivery_photo.py`, `app/shared/ratelimit.py` (a comment): the row
    below.
  - **Gate command:** `make gate DIFF=<merge>^1..<merge>`, or the combined `make gate DIFF=c6e974d..<merge>`
    (which also covers the rows from B21d's to B22g's and B27c's).
  - **Ran instead:** see B23c's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B23c report §3 — before the demo
- [ ] **B23c** (merged `<merge>`): `make perf AB=main` **required, owed** (the owner, 30 Nov 2026): 0022 is a
  migration on `awards`, a bid-transaction table (B13d: every perf test, 19). It must show `test_engine_close_latency`
  unchanged (the close only INSERTs an award; the new trigger is BEFORE UPDATE, 0022's docstring; two defaulted
  columns) and the bid's p95 and the join's drop hold in line with main. **Reusing the A/B:** the quiet slot's
  `make perf AB=788b43c` on main after `<merge>` measures B23c too, and a neutral result closes this row; otherwise
  `make perf AB=<merge>^1` (B23c alone). AC power, `make dev` stopped, alone, after the gate — B23c report §3 —
  before the demo
```
**(b) Staging row after B22e's staging row (ends line 1316, before B20c's row):**
```
- [ ] **B23c, at its first staging deploy:** set `MEDIA_HOST` first (staging refuses to start without it; §2's
  media row), then migrate 0022 outside a drop's closing window (no LIVE drop near its deadline: 0022 waits at most
  2 s for `awards`, a close meanwhile waits behind it and late bids may get 503 for those seconds; on 55P03 retry),
  then the API (a 0.13.29 API runs on the new schema). To undo: roll the code back first, then downgrade. Into
  `docs/runbooks/` with the owner's runbook review (B12 criterion 3) — CHANGELOG 0.13.30's deploy order,
  concurrency-clock MINOR 1 — before B23c reaches staging
```

### BACKLOG §4
**(a) Delete `### B23c`** (lines 1405–1439, the heading through the ProofIn row): rows 3 (022), 4 (`_AWARD`), 6 (TDD
O16), 7 (`lock_key_nowait` and its case) and 9 (ProofIn `AckTrue`) are done; rows 1 and 2 are done in part, their
rest in `### B23f`; row 5 moves to `### B12b`, row 8 to `### No task yet`.

**(b) New `### B23f`, in the place of `### B23c` (after `### B23b`):**
```
### B23f

- [ ] 011, rest: the delivery photo on `Winner.deliveryPhotoUrl` (the consent is served since 0.13.30, B23c) — plan
  Appendix B — request 011 then answered in full
- [ ] The delivery photo re-encoded without metadata (EXIF, XMP, ICC, GPS), served from DROP's host only,
  unpublished within a minute of a withdrawn consent (the host and never-a-proof-URL halves done in B23c) — B17
  security-privacy, 0.13.0's photo rules — B23f's scope; its plan waits on §2's media row
- [ ] B23c's review findings left for the publish, each in B23f's spec: security-privacy M3 (a SUSPENDED or CLOSED
  winner can't withdraw: publish only while ACTIVE, or clear the consent at close), M5 (no takedown:
  `public_photo_url` is set once), M6 (the source store not public, fetch hardening, a content check against the
  proofs); NITs: `deliveryStatus` tells a poller the handover time (the owner chose B knowingly), `show: false`
  shares the `claims` bucket — B23c report §4 — B23f
- [ ] `_never_a_proof` reads every recorded proof URL on each DELIVERED with `publicPhotoUrl` (one row per
  delivered claim, fine at launch size): an index or a hash column if it grows — B23c report §6 — B23f, with the
  content check
- [ ] Optional: a race test of the photo consent against the forfeit job and DELIVERED (all serialize on the drop
  row: correct by construction) — B23c concurrency-clock NIT 4 (left), report §4 — B23f, with its publish path
```
**(c) Append to `### B12b` (after the inbox-role row, before `### B12c`):**
```
- [ ] Optional: a host-like recipient name (`www.example.com`, a TLD-like `.xx` tail) passes `CLAIM_NAME_RULE`
  (recorded in `tests/unit/test_claim_schemas.py::test_a_name_that_looks_like_a_host_is_allowed`): a server-only
  refusal in `ClaimIn` (`app/modules/claims/schemas.py`), no change to the contract's pattern; V14's console never
  renders the name as a link — B23d security-privacy NIT 1 (left), report §7.3; B23c left it (a new 422 on the
  claim, with false positives, outside the photo's review: its report §6) — B12b's hardening, or the next task
  that changes `ClaimIn`
```
**(d) Append to `### No task yet` (end of file):**
```
- [ ] Optional: a structural test that `claims/service.py` reaches `repo.insert` / `repo.update` only on the way
  to `_follow`, so a future claim write can't change `Claim.status` without its CLAIM_UPDATE row (all pass it
  today; the purge writes without a status change; B23c added no claim write) — B22f security-privacy NIT-2 (left,
  the reviewer's "optionally"), report §4; B23c report §6 — the next task that adds a claim write
```

### BACKLOG pointer fixes
1. Line 72 (§1 B23a): "NIT 3's `_AWARD` half (B23c)" → "NIT 3's `_AWARD` half (done in B23c, `<merge>`)".
2. Line 119 (§1 B23d): "NIT 1 (§4 B23c)" → "NIT 1 (§4 B12b; B23c left it)".
3. Line 347 (§1 B22f): "security NIT-2's optional structural test (§4 B23c)" → "security NIT-2's optional
   structural test (§4 No task yet; B23c left it)".
4. Line 426 (§1 B22g): "(`ProofIn.id_checked`, §4 B23c)" → "(`ProofIn.id_checked`, done in B23c, `<merge>`)".
5. Line 498 (§2, 0.13.10): "(the photo consent B23c's)" → "(the photo consent B23c's, served in 0.13.30; the photo
   B23f's)"; "022 stays proposed." → "022 stays proposed (answered in 0.13.30, the B23c row below).".
6. Line 627 (§2, 0.13.22): "(B23c's photo consent once built)" → "(B23c's photo consent, served in 0.13.30, the row
   below)".
7. Line 1837 (§4 No task yet, contract_drift): "`const: true` (the row in ### B23c) passes it." → "`const: true`
   passed it (B22g's NIT 7; that field fixed in B23c, `<merge>`).".
Left unchanged on purpose: line 219 (B21e's row describes the contract at the time).

### README — replace "## Next up" (up to "## Parked")
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 30 Nov 2026, main `<merge>` (contract 0.13.30, migration head 0022; next 0023, B25's). M1 built: the
owner's AfroMessage test send left (B16b: am, om, a Safaricom number). M2: B26c (V14). M3: B23b, B25 (V14), B23f
(the photo). Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B23b](B23b/spec.md) — bid receipts, `MyDropState.bids` (S, ~1 h + gates, assumed: one field already in
  the contract, one read, no migration; a perf path). The owner's order; B23c's 0.13.30 is in, so its bump is free.
- **Then:** [B25](B25/spec.md) — admin postpone (migration 0023; its admin-create change after B26c's);
  [B21j](B21j/spec.md) later, with perf. One contract bump at a time.
- **Not to pick yet:** [B23f](B23f/spec.md) — the photo's publish (L, assumed: split at its scope), after the media
  answer; [B26c](B26c/spec.md) — with V14 (on hold); [B16f](B16f/spec.md) — when something reads delivery state.
- **Alongside, own session:** none beside B23b: every other ready feature bumps the contract (B25 adds a migration
  too); B12a–c are hardening (later, the owner's order).
- **Your asks:** where DROP's media lives (`MEDIA_HOST`, the public copy) → B23f and any staging deploy; `make sms-test
  STATUS_AFTER=20 LOCALE=am|om` (a Safaricom `07…` if any); the two SMS budgets and the staging token; one quiet
  slot: `make gate DIFF=c6e974d..<merge>`, then `make perf AB=788b43c` (B22g's and B23c's too); B16b's M1; B21j's D1;
  wrong-try recount; rule 2, PRD; `endedAt`; join burst; KYC; `.env`; B23's Parked line. FYI: `smsReminders` (§4).
- **Owed before launch:** §3 — demo: gates B21d…B23c and B27c, perf B20b…B20d, B26b, B22e, B16b, B22g and B23c, full
  verify, rule 2/11, PRD, B27b's `make dev`; hosted phone demo: B16b's am/om sends; staging: deploys, 0017,
  0020–0022 (`MEDIA_HOST`), break count; paid production: B20e, KYC; pilot: B18 A/B, B21a knee; launch: B12,
  B16b's M1 share.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.30 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.30 told, the last four 30 Nov 2026; 022 answered in 0.13.30); V5 → B21's deploy; V14 → B26c, B25's
  admin create; AfroMessage's sender-name approval → production SMS; the media host (owner, ops) → B23f.
```

### Also for /pm
- B23c's spec Status line: set to "merged `<merge>` (30 Nov 2026)" after the merge (close mode doesn't edit it).
- README Parked's B23 line (the owner's section) names B23b–B23e: an ask to add B23f and B23c's merge.
- The lead's **NEXT:** B23b — `MyDropState.bids`, the bid receipts · S (~1 h + gates) · the owner's order; B23c's
  bump has landed · `/task B23b`. **THEN:** B25 (migration 0023, a contract bump), B21j. **ALONGSIDE:** none (B23b
  and B25 both bump the contract). B23f after the media answer; at its scope the lead proposes splitting the
  no-media part (the takedown, ACTIVE-only, the withdrawal's own bucket) from the pipeline.

