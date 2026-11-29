# B22d report: part 1, Me's own fields and the consent-free preferences patch

This ran in chain mode (/pm) and was auto-approved under **the owner's standing approval (27 Nov 2026)**: the split
and every plan answer are the recommended ones (plan §2, §3 D1–D7). On the scope brief's two asks (a protection
removed, the mask's digits), plan §4 records the decisions that answer them. Spec: `docs/tasks/B22d/spec.md`. Plan:
`docs/tasks/B22d/plan.md`. The rest of B22d is **B22e** and **B22f** (`docs/tasks/B22e/spec.md`,
`docs/tasks/B22f/spec.md`, both written here). Contract **0.13.26**. No migration (head stays 0020), no golden
change, no new `ErrorCode`, no WS change, no perf path.

## 1. What changed

- **Contract 0.13.26** (`contracts/openapi.yaml`, `CHANGELOG.md`):
  - `Me.phoneMaskedOwn`, `verification`, `pendingClaim` and `handleChangeableAt` lose their marks and join
    `Me.required`, as `unreadNotifications` did.
  - Their descriptions now say what each one is. The own mask is for its owner only. `SMS` covers every phase-1
    account. `pendingClaim` is the oldest claim not ended, and may be waiting on you or on DROP; an UNCLAIMED or
    UNREACHABLE claim past its deadline stays until the job forfeits it. `handleChangeableAt` covers the 30 days
    only.
  - `pendingClaim.code` gains `DropSummary.code`'s pattern.
  - The root's B22d `x-pending` goes, and its consent bullet now reads in the present tense.
  - `PATCH /me/preferences` loses its `x-pending` and states the opt-out rule and the order (422, then 403, then
    429).
  - Retags: `Me.stats`, `Me.onboarding`, both `homeChecklistHidden`s and `Preferences`' `smsReminders` pending go
    to B22e. `Notification.type` CLAIM_UPDATE and DEMO_CREDIT go to B22f.
- **`app/core/phone.py`** `own_phone_mask`: the first national digit and the last 3 (O15). Non-E.164 input gets
  `mask_msisdn`'s fixed message, never echoed. Tests came first, with a property test beside the 2-digit one.
- **`app/modules/users`**:
  - The profile SQL also reads `telebirr_open_id IS NOT NULL` (never the id) and `handle_changed_at`.
  - `Profile` gains `phone_masked_own` (`repr=False`), `verification` and `handle_changed_at`.
  - `MeOut` gains the four fields (`PendingClaimOut`).
  - `GET /me` reads `pending_claim` in its snapshot and computes `handleChangeableAt` with
    `core.handles.next_handle_change`, or `now`.
  - `PATCH /me/preferences` takes a session and calls `require_consent` unless `PreferencesPatch.only_turns_off()`
    holds (`OPT_OUTS`: the four switches, `False` only).
- **`app/modules/claims`**: `pending_claim(conn, winner)` and `repo._PENDING`. One statement: the award open, the
  claim row not final, oldest by `closed_at` then drop id, the drop's code and the product's name. Then
  `claim_status`, the one rule. It reads no personal column.
- **`app/modules/auth`**: `require_consent(request, user)`, the consent gate's one check. `consented_user` now calls
  it.
- **Docs**: the users, claims and core READMEs. TDD §0's mask line gets a note pointing to O15, and TDD §1 item 5
  gets the withdrawal exception. Also the B22d spec's status, and the new B22e and B22f specs.
- **Tests**:
  - New: `tests/integration/test_me_fields_api.py` (8) and `tests/unit/test_preferences_patch.py` (16).
  - Added to: `tests/integration/test_preferences_api.py` (+23 cases: the opt-out ×10, the other patches ×7, bad
    bodies ×5, no session), `tests/unit/core/test_phone.py`, `tests/property/test_phone_props.py`,
    `tests/integration/test_no_pii_in_logs.py` (the own mask added to the secrets),
    `tests/meta/test_write_routes_gated.py` (`CONSENT_BY_BODY` and its test), and
    `tests/contract/test_b17_v2_contract.py` (C37, C39, C41, `test_no_b22d_mark_left`).

## 2. Criteria ↔ evidence (plan §5)

| # | Criterion | Evidence |
|---|---|---|
| 1 | `own_phone_mask`: first digit + last 3, the pattern, refusals never echoed | `tests/unit/core/test_phone.py` (4 new tests, 9 refusals), `tests/property/test_phone_props.py` (2 new properties): passed, in `make check` |
| 2 | The own mask only in its owner's `/me`; not in another's `/me`, the public reads, the logs | `test_own_mask_only_in_the_owners_me` and `test_own_mask_in_no_public_read` (drop, bids, result, `/drops/{id}/me`, winners, my drops, the viewer's `/me`, the public CSV; the winner's 2-digit mask seen there, so the reads were looked at); `test_auth_flow_logs_contain_no_pii` (the own mask in its secrets): passed |
| 3 | `verification` | `test_verification_by_how_the_account_was_made` (sign-up and code login: SMS; telebirr mock: TELEBIRR_KYC): passed |
| 4 | `handleChangeableAt` | `test_handle_changeable_at_follows_the_rename` (never renamed: between two DB clock reads; after the rename: the 200's own value; 10 days ago: +30 days exactly; 31 days ago: now): passed |
| 5 | `pendingClaim` follows the claim, the oldest open one, null for a loser and once ended | `test_pending_claim_follows_the_claim` (UNCLAIMED with code, name, deadline; DETAILS_CONFIRMED; null after the admin's FORFEITED), `test_pending_claim_is_the_oldest_open_one` (still shown past its deadline until the job; then the second; then null), `test_pending_claim_null_for_a_loser_and_without_awards`: passed |
| 6 | No personal field in `pendingClaim` | `test_pending_claim_has_no_personal_fields` (exactly 5 keys; the claim's contact and typed name nowhere in `/me`): passed |
| 7 | `Me` against the contract (phone, telebirr, with and without a claim) | every `/me` in `test_me_fields_api.py` goes through the contract's validator; `test_b04_bodies_match_contract`: passed |
| 8 | `only_turns_off()` | `tests/unit/test_preferences_patch.py` (16): passed |
| 9 | Stale consent: the opt-out passes, others 403 with nothing written, a bad body 422 | `test_off_only_patch_needs_no_consent` ×10 (never consented and an old version; written, audited for the mask, replayed, again when already off), `test_other_patches_still_need_consent` ×7 (no change, no key row, no audit), `test_bad_body_is_422_before_the_consent_check` ×5, `test_off_only_patch_needs_a_session`; `test_writes_before_consent_403` (`{"locale": "en"}` still 403): passed |
| 10 | Every session write is consent-gated or in `CONSENT_BY_BODY` | `tests/meta/test_write_routes_gated.py` (8, `test_routes_whose_body_decides_take_a_session` new): passed |
| 11 | Contract 0.13.26, no mark names B22d | `tests/contract/test_b17_v2_contract.py`, `tests/unit/test_contract_marks.py`: passed; `make openapi`: "contract drift: OK" (marks per task: B22e 5, B22f 2) |
| 12 | No migration, golden or perf path | `git diff --stat main` (no `migrations/`, no `contracts/golden/`); `make gate DRY=1`: "perf: no perf path changed" |

## 3. Runs (at the owner's word, 27 Nov 2026: no `make gate`, `make perf` or `make verify`)

Every run used `-o faulthandler_timeout=600` with output to a file. No other pytest was running when each slow run
started. The Mac was on battery.
- **`make check`** on `816f5f4`'s tree: ruff, ruff format, mypy (strict, changed files), import-linter (6 contracts
  kept). **4,078 passed**, 1 skipped, 2 xfailed (79 s).
- **The new and changed slow files**:
  - `test_me_fields_api.py`, `test_preferences_api.py` and `test_consent_gate.py`: **54 cases** (8 + 31 + 15); 53 passed on the
    first run. The rename's 10-day fake was refused because a string was passed for an interval parameter (fixed:
    a `timedelta`), and it then passed.
  - The suites the profile query, the claims read and the `/me` body reach: `test_no_pii_in_logs.py`,
    `test_b04_responses_match_contract.py`, `test_b06_responses_match_contract.py`, `test_users.py`,
    `test_handle_rename_api.py`, `test_my_drops_api.py`, `test_claims_api.py`, `test_signup_api.py`,
    `test_phone_account_identity.py` and `test_idempotency.py`: **189 passed** (3 min 27 s).
- **More reached suites** (run while the reviewers worked): `test_admin_claims_api.py`, `test_claim_jobs.py`,
  `test_b23d_claim_name.py`, `test_inbox_api.py`, `test_auth_api.py`, `test_otp_api.py` and the B10, B16, B16c and
  B16e contract suites: **202 passed** (6 min 6 s). `ps` showed two other pytest processes when this run started
  (gone when it ended: the reviewers' own checks, by their timing). Nothing in these suites is timed beyond the
  listed helpers.
- `bandit -c pyproject.toml` on `users`, `claims`, `auth` and `core/phone.py`: no issue.
- **`python -m tools.timing_scan`**: no entry for the new tests. They add no new clock read or deadline: the awards
  come from the listed `tests/_claims.py::awarded_drop`, and the faked times are days, passed as a `timedelta`.
- **`make gate DRY=1`** (prints only), on `816f5f4`: slow tests **140 of 171 files, 2,273 of 2,785 tests**. Most
  rigs call `/v1/me`, so `users/router.py` reaches them. **perf: no perf path changed.**
- No timing was judged anywhere (B13).

## 4. Reviews

(filled in below)

## 5. Gates not run, owed

- **`make gate`** (the owner's word, 27 Nov 2026): 140 of 171 slow files. `make gate DIFF=<merge>^1..<merge>`.
- **No `make perf`**: no perf path (`make gate DRY=1`).
- `make verify`: at the owner's word, as always.

## 6. Deviations and follow-ups

- **No deviation from the plan.** The plan's files are all touched. `PendingClaimOut.status` is a `str`, like
  `MyDropOutcomeOut.claim_status`; its value comes from `claim_status` over `prize_claims`' CHECK.
- **Follow-ups** (in §7's board changes):
  - **B22e** (spec here): 0021 with the `registrations` index (the launch blocker, before the stats ship),
    `stats`, `onboarding`, `homeChecklistHidden`, `smsReminders`' default (D1, the backfill, is the owner's) and
    `AckTrue`, with every perf test. BACKLOG §4's three "### B22d" rows move to "### B22e".
  - **B22f** (spec here): the inbox's CLAIM_UPDATE and DEMO_CREDIT.
- **Noted for B22e:** `pendingClaim` scans `awards` by winner (no index by `winner_user_id`; one row per awarded
  drop). B22e's spec asks its plan to weigh an index with `stats.wins`.
- **Hand-over** for B22e, B22f and drop-frontend: `side-session-notes/…/B22d-handover.md`.

## 7. Board changes for the merge (the project-lead's close, as text: /pm applies them)

(filled in below)
