# B22d plan — part 1: Me's own fields and the consent-free preferences patch

**auto-approved** (`/task B22d auto`, chain mode from /pm). The split and the D-answers below are the recommended
ones (the project-lead's scope brief, 29 Nov 2026), taken under **the owner's standing approval (27 Nov 2026)**
("Yeah lets accept there recommendations"). None is a money rule, a golden file, a breaking contract change, a
change to what existing players receive, or a long run. On the brief's two asks (a protection removed, and the
mask's digits), see §4: both are answered by recorded decisions, so neither stops the task.

Branch `task/B22d` from main `677553c` (contract 0.13.25, migration head 0020). No peer task runs.

## 1. What it builds
Part 1 of B22d. Four `Me` fields come from the server, read in `/me`'s one REPEATABLE READ snapshot:
`phoneMaskedOwn`, `verification`, `pendingClaim` and `handleChangeableAt`. `PATCH /me/preferences` now works
without the current consent when it only turns notices or the mask off (spec scope 1 without `stats` and
`onboarding`, and scope 4). Contract **0.13.26** (patch, additive). No migration, no golden file, no `ErrorCode`, no
WS change, no perf path.

## 2. The split (the project-lead's, standing approval)
- **B22d part 1 (this):** the above.
- **B22e** (spec written here, `docs/tasks/B22e/spec.md`): migration 0021 holds the `registrations (user_id,
  drop_id)` index (a launch blocker, due before Me's stats ship), `users.home_checklist_hidden` and the
  `smsReminders` default. B22e also builds `Me.stats` and `Me.onboarding` (both read `registrations` by user),
  `homeChecklistHidden` (spec scopes 2, 3, 6 and the rest of 1) and `AckTrue` (scope 7, with BACKLOG §4's
  `gross_spend` NIT). It runs every perf test (B13d). If its scope grows past M, `AckTrue` and the NIT split off
  as B22g.
- **B22f** (spec written here, `docs/tasks/B22f/spec.md`): the inbox's CLAIM_UPDATE and DEMO_CREDIT rows (scope 5).
- **Why `stats` waits:** without the index, `stats` would put a scan of `registrations` on every `GET /me`, which
  runs on every app open. BACKLOG §4 "### B22d" row 1 (B22b security-privacy MINOR-1) puts the index "before B22d's
  Me stats ship". Carrying the index here would make part 1 an L and a perf task, and it would run perf twice
  (B22e's 0021 runs it anyway). `stats` is one required object, so it can't be split, and `onboarding.dropJoined`
  is the same read.

## 3. Decisions (recommended, standing approval)
- **D1 — `phoneMaskedOwn`.** New pure `core.phone.own_phone_mask(msisdn)`: `+251912345642` → `+251 9•• ••• 642`
  (the first national digit and the last three, O15: "your own screens show the last 3"), matching the
  contract's pattern. Non-E.164 input raises `ValueError` with a fixed message and is never echoed, as
  `mask_msisdn`. It is computed in `users.service._profile` into `Profile.phone_masked_own` (`repr=False`: never in
  a log line). `Profile` is the owner's own view, and only `GET /me` (`MeOut`) sends the field. Every other
  response builds identities through `bid_identity` / `public_identities` (`public_phone_mask`, 2 digits, opt-in),
  so nothing else can carry it.
- **D2 — `verification`.** `TELEBIRR_KYC` when the account has a `telebirr_open_id` (made or refreshed by
  `POST /auth/telebirr`, which copies telebirr's KYC name, level and birth date). Otherwise `SMS` (the phone login:
  sign-up or a sign-in by code). **Today** every production account is `SMS`: `POST /auth/telebirr` is phase 2. Dev
  and test accounts made by the telebirr mock, and any account from before 0014, are `TELEBIRR_KYC`. Not
  `kyc_level`: a telebirr account at level 1 is still proved by telebirr.
- **D3 — `pendingClaim`.** Your oldest award whose `Claim.status` hasn't ended (not DELIVERED or FORFEITED), or
  null. This matches the contract's enum and the spec ("`Claim.status` not ended"), and it is My drops' rule
  (`claims.service.claim_status`, the one rule). "Oldest" is `awards.closed_at`, then `drop_id`. The fields are
  `dropId`, `code` (`drops.code`), `productName` (`products.name`), `status` and `claimDeadline`
  (`awards.claim_deadline`). A new `claims.interface.pending_claim(conn, winner)` reads only
  `awards.{drop_id, closed_at, claim_deadline, fulfilment_status}`, `prize_claims.status`, `drops.code` and
  `products.name`, never `recipient_name`, `contact_phone`, `agreed_slot` or `proof`. It filters in SQL on the
  award's stored status: UNCLAIMED or CLAIMED, because the award follows the claim (`award_status_for`; 0011's
  guard), so FULFILLED and FORFEITED are exactly "ended". Then it applies `claim_status`. *As built:* no
  separate defensive check, because the SQL already keeps only statuses that aren't final. *After contract-keeper
  MINOR 3*, the ones waiting on the winner come first: UNCLAIMED and UNREACHABLE, the statuses
  `core.claims.forfeits_at_deadline` forfeits at the deadline. So an older claim waiting on DROP never hides a
  newer one whose 14 days are running. Within each group the oldest comes first. An UNCLAIMED or UNREACHABLE award past its `claimDeadline` that the 14-day
  job hasn't forfeited yet stays shown with its status. The job runs every minute (`forfeit_expired_claims`,
  second 30), and `GET /awards/{dropId}` shows the same status, so one rule holds: the client reads
  `claimDeadline`. `awards` has no index by `winner_user_id` (one row per awarded drop). That is fine at launch size
  (assumed); B22e weighs an index for `stats.wins` in its 0021.
- **D4 — `handleChangeableAt`.** `core.handles.next_handle_change(handle_changed_at_ms, now_ms)`, which is the
  rename's own rule, or `now` when that returns None (never renamed, or the 30 days are over). `now` is `/me`'s
  snapshot clock (`db_now_ms`, read first), so it is never after the answer. The description says it covers the
  30 days only: a rename is also refused while you're in a LIVE or PAUSED drop (409 `HANDLE_LOCKED_LIVE`).
- **D5 — the consent-free patch.** `PreferencesPatch.only_turns_off()` holds when every field sent is one of
  `showMaskedPhone`, `smsReminders`, `remindersEnabled`, `newDropAlerts` and every value is `false`. Turning off
  something already off passes. `locale` never passes; neither will B22e's `homeChecklistHidden` unless B22e
  decides otherwise. The route takes a session (`CurrentUserDep`) and calls the one consent check,
  `auth.interface.require_consent` (shared with `consented_user`), unless `only_turns_off()` holds. The order is
  401 (session), 422 (body: FastAPI parses it before the handler), 403 `CONSENT_REQUIRED`, 429 (the `/me/*`
  bucket, as today after the gate), then the transaction as today: `lock_key_nowait`, `users FOR NO KEY UPDATE`,
  replay, write, store, audit last. A stale session sending a bad body now gets 422 where it got 403; the
  contract says so. Audit is as today (`user.show_masked_phone_changed` on a change). The consent version is read
  at auth, unlocked, as `consented_user` does. Consent only moves forward, so a stale read can only refuse a patch
  that would pass a moment later. `tests/meta/test_write_routes_gated.py` gains an explicit
  `CONSENT_BY_BODY = {("PATCH", "/v1/me/preferences")}` set. A route listed there must take `current_user`, and a
  write route outside it still needs `consented_user`.
- **D6 — the contract (0.13.26).** The four fields lose `x-implemented: false` / `x-task: B22d` and join
  `Me.required`, as `unreadNotifications` did. Adding required fields to a response is additive. The root's B22d
  `x-pending` goes, and its consent bullet reads in the present tense. `PATCH /me/preferences` loses its
  `x-pending`, says the order (422 before 403) and what passes, and its 403 description says which patches still
  need consent. `Me.pendingClaim`'s description becomes "the oldest prize whose claim hasn't ended" (D3). Retags:
  `Me.stats`, `Me.onboarding`, `Preferences.homeChecklistHidden`, `PreferencesPatch.homeChecklistHidden` and
  `Preferences`' `x-pending` (`smsReminders`) go from B22d to **B22e**; `Notification.type`'s CLAIM_UPDATE and
  DEMO_CREDIT go from B22d to **B22f**. No mark names B22d afterwards.
- **D7 — no `stats`, no `onboarding`, no migration** (§2). `Me` omits both until B22e, as today.

## 4. Doc conflicts and the brief's asks (listed, each with its answer)
1. **The mask's digits.** TDD §0 (`docs/tdd.md:40`, a design-review note on the old screens) says "Use the last 2
   everywhere". O15 (`docs/v2-joint-plan.md:103`, decided by the owner on 25 Nov 2026) says others see the last 2
   when you opt in and your own screens show the last 3. Contract 0.13.0's `Me.phoneMaskedOwn` has 3 digits, and
   `app/core/README.md` calls the 2-digit `mask_msisdn` "(own number)". **O15 and the contract win:** O15 is the
   owner's later decision and the contract is the source of truth for shapes. TDD §0's line gets a note pointing
   to O15, and the core README says which mask is which. This is not an owner ask: the owner answered it in O15.
2. **The consent gate.** TDD §1 item 5 (`docs/tdd.md:122`) and the `users/router.py` docstring say every write
   answers `CONSENT_REQUIRED` until consent is accepted. Contract 0.13.0 (agreed with drop-frontend in the joint
   plan, B17) says "Withdrawing is never consent-gated", naming this patch. **The contract wins**, and the TDD line
   and the docstring gain the exception. On the brief's ask 1 ("a removed protection"): the carve-out is the
   contract's agreed rule since 0.13.0. The protection /pm's brief names is "the consent-free patch may only turn
   things off", and D5 keeps it: a closed list of four switches, false only, with a test for every other case. So
   no protection beyond the agreed rule is weakened, and the task goes on. The owner can still overrule this at the
   merge.
3. **`pendingClaim`'s words.** The contract's description says "waiting for the winner's action", but its enum lists
   every non-final status, including CALLING, DELIVERY_AGREED and OUT_FOR_DELIVERY, which wait on DROP. The spec
   says "not ended". **The enum and the spec win** (D3), and the description is reworded in 0.13.26 (wording only).
4. **The spec's gates** (`make gate` + `make perf AB=main`) vs the owner's 27 Nov testing word. After the split,
   part 1 has no perf path (checked with `make gate DRY=1`), and `make gate` is owed (report §7).

## 5. Acceptance criteria → tests
New: `tests/integration/test_me_fields_api.py` (slow), `tests/unit/test_preferences_patch.py`,
`tests/unit/test_me_schemas.py`. Changed: `tests/unit/core/test_phone.py`, `tests/property/test_phone_props.py`,
`tests/integration/test_preferences_api.py`, `tests/integration/test_no_pii_in_logs.py`,
`tests/integration/test_rate_limits.py`, `tests/meta/test_write_routes_gated.py`,
`tests/contract/test_b17_v2_contract.py`. *As built:* `test_consent_gate.py` and
`test_b04_responses_match_contract.py` hold as written and were run unchanged.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | `own_phone_mask`: first national digit and last 3, the contract's pattern; non-E.164 refused with a fixed message, never echoed | unit `test_own_mask_shows_the_last_three`, `test_own_mask_rejects_non_e164_without_echoing_input`; property `test_own_mask_reveals_only_first_and_last_three` |
| 2 | `phoneMaskedOwn` in `GET /me` for its owner only; never in another user's `/me`, the public reads (drop, bid log, winners, my drops) or the logs | `test_own_mask_only_in_the_owners_me`, `test_own_mask_in_no_public_read`; `test_auth_flow_logs_contain_no_pii` (the own mask added to its secrets) |
| 3 | `verification`: SMS for an account made by sign-up and one signed in by code; TELEBIRR_KYC for one made by `POST /auth/telebirr` | `test_verification_by_how_the_account_was_made` |
| 4 | `handleChangeableAt`: now (the snapshot clock) when never renamed; the rename + 30 days after one; now once that is past (B13a: compared to `clock_timestamp()` reads before and after, no time bound) | `test_handle_changeable_at_follows_the_rename` |
| 5 | `pendingClaim`: null with no award; UNCLAIMED with code, product name and deadline after a win; the claim's status after `POST …/claim`; null once DELIVERED or FORFEITED; the oldest of two; one waiting on you first; null for a loser | `test_pending_claim_follows_the_claim`, `test_pending_claim_is_the_oldest_open_one`, `test_pending_claim_waits_on_you_first`, `test_pending_claim_null_for_a_loser_and_without_awards` |
| 6 | `pendingClaim` carries exactly its five keys: no recipient name, contact phone, slot or proof | `test_pending_claim_has_no_personal_fields` |
| 7 | `Me` validates against the contract for a phone account and a telebirr account, with and without a pending claim | `test_me_matches_the_contract` (new file); `test_b04_bodies_match_contract` (unchanged flow, now with the required fields) |
| 8 | `only_turns_off()`: true only for the four switches set to false (alone or together) | unit `test_only_turns_off` (parametrized: each switch false, all four, each true, `locale`, mixed) |
| 9 | Stale consent: an off-only patch passes (200, written, the mask's change audited, replayable); any other patch is 403 `CONSENT_REQUIRED` with nothing written (no preference change, no key row, no audit); a bad body is 422 | `test_off_only_patch_needs_no_consent`, `test_other_patches_still_need_consent` (parametrized), `test_bad_body_is_422_before_the_consent_check`; `test_writes_before_consent_403` (still 403 for `{"locale": "en"}`) |
| 10 | Every write route with a session is consent-gated or listed in `CONSENT_BY_BODY` | `tests/meta/test_write_routes_gated.py` |
| 11 | Contract 0.13.26: the four marks removed, the fields required, the pendings gone, the rest retagged B22e/B22f; no mark names B22d | `tests/contract/test_b17_v2_contract.py` (C37, C39, C41, `test_no_b22d_mark_left`), `tests/unit/test_contract_marks.py`, `make openapi` |
| 12 | No migration, no golden, no perf path | `git diff --stat main`; `make gate DRY=1` (prints only) |

## 6. Files
- `contracts/openapi.yaml`, `contracts/CHANGELOG.md` (0.13.26, first).
- `app/core/phone.py` (`own_phone_mask`), `app/core/README.md`.
- `app/modules/users/{repo,service,schemas,router}.py`, `app/modules/users/README.md`.
- `app/modules/claims/{repo,service,interface}.py`, `app/modules/claims/README.md` (`pending_claim`).
- `app/modules/auth/{deps,interface}.py` (`require_consent`, the one check).
- Tests as §5.
- Docs: `docs/tdd.md` (§0 line 40, §1 item 5), `docs/tasks/B22e/spec.md`, `docs/tasks/B22f/spec.md` (new),
  `docs/tasks/B22d/spec.md` (status line).

## 7. Backlog rows, gates, panel
- **Taken:** none. Every open row under "### B22d" touches the migration or `app/modules/registrations` (a perf
  path), and all three move to "### B22e" at the close.
- **Gates, at the owner's word (27 Nov):** `make check`, plus the new and changed test files
  (`-o faulthandler_timeout=600`, output to a file). `make gate` is owed (report §7). No `make perf`: users,
  claims, auth's deps, `core/phone.py` and the contract are not perf paths; `make gate DRY=1` confirms it.
- **Review panel:** security-privacy (the own mask: only its owner and never logged; `pendingClaim` carries no
  personal fields; the consent carve-out's predicate) and contract-keeper (0.13.26, the marks, `Me.required`, the
  retags, CHANGELOG). Not ledger-money (no money). Not concurrency-clock (no lock, lock order or deadline change;
  `/me` stays one snapshot).

## 8. Risks
- **Privacy:** the own mask is 4 of 9 digits. It must reach only its owner: one field on `MeOut`, `repr=False` on
  `Profile`, and a scan of the public reads and the logs.
- **Consent:** a predicate bug would open every preference write to stale sessions. Every negative is tested,
  `only_turns_off` is unit-tested, and the meta test pins the one exception.
- **Clock (B13a):** the `handleChangeableAt` test compares to DB clock reads taken before and after (an ordering,
  not a bound). `tools/timing_scan.py` checks it.
- **Scale:** `pendingClaim` scans `awards` by winner (D3), which is small. Note it for B22e.
