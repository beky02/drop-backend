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
    account. `pendingClaim` is one claim not ended: the oldest waiting on you (UNCLAIMED, UNREACHABLE) comes first,
    else the oldest waiting on DROP (review fix); an UNCLAIMED or UNREACHABLE claim past its deadline stays until
    the job forfeits it. `handleChangeableAt` covers the 30 days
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
- **`app/modules/claims`**: `pending_claim(conn, winner)` and `repo._PENDING`. One statement: the award open and
  the claim row not final; the claims waiting on the winner first (`_YOURS`, the statuses
  `core.claims.forfeits_at_deadline` forfeits), then by `closed_at` and drop id; the drop's code and the product's
  name. Then `claim_status`, the one rule. It reads no personal column.
- **`app/modules/auth`**: `require_consent(request, user)`, the consent gate's one check. `consented_user` now calls
  it.
- **Docs**: the users, claims and core READMEs. TDD §0's mask line gets a note pointing to O15, and TDD §1 item 5
  gets the withdrawal exception. Also the B22d spec's status, and the new B22e and B22f specs.
- **Tests**:
  - New: `tests/integration/test_me_fields_api.py` (9), `tests/unit/test_preferences_patch.py` (16) and
    `tests/unit/test_me_schemas.py` (1).
  - Added to: `tests/integration/test_preferences_api.py` (+23 cases: the opt-out ×10, the other patches ×7, bad
    bodies ×5, no session), `tests/unit/core/test_phone.py`, `tests/property/test_phone_props.py`,
    `tests/integration/test_no_pii_in_logs.py` (the own mask added to the secrets),
    `tests/integration/test_rate_limits.py` (the opt-out is rate limited),
    `tests/meta/test_write_routes_gated.py` (`CONSENT_BY_BODY` and its two tests), and
    `tests/contract/test_b17_v2_contract.py` (C37, C39, C41, `test_no_b22d_mark_left`).

## 2. Criteria ↔ evidence (plan §5)

| # | Criterion | Evidence |
|---|---|---|
| 1 | `own_phone_mask`: first digit + last 3, the pattern, refusals never echoed | `tests/unit/core/test_phone.py` (4 new tests, 9 refusals), `tests/property/test_phone_props.py` (2 new properties): passed, in `make check` |
| 2 | The own mask only in its owner's `/me`; not in another's `/me`, the public reads, the logs | `test_own_mask_only_in_the_owners_me` and `test_own_mask_in_no_public_read` (drop, bids, result, `/drops/{id}/me`, winners, my drops, the viewer's `/me`, the public CSV; the winner's 2-digit mask seen there, so the reads were looked at); `test_auth_flow_logs_contain_no_pii` (the own mask in its secrets): passed |
| 3 | `verification` | `test_verification_by_how_the_account_was_made` (sign-up and code login: SMS; telebirr mock: TELEBIRR_KYC): passed |
| 4 | `handleChangeableAt` | `test_handle_changeable_at_follows_the_rename` (never renamed: between two DB clock reads; after the rename: the 200's own value; 10 days ago: +30 days exactly; 31 days ago: now): passed |
| 5 | `pendingClaim` follows the claim, the one waiting on you first, the oldest open one, null for a loser and once ended | `test_pending_claim_follows_the_claim` (UNCLAIMED with code, name, deadline; DETAILS_CONFIRMED; null after the admin's FORFEITED), `test_pending_claim_is_the_oldest_open_one` (still shown past its deadline until the job; then the second; then null), `test_pending_claim_waits_on_you_first` (a newer UNCLAIMED before an older DETAILS_CONFIRMED; both waiting on DROP: the oldest; the older DELIVERED: the newer), `test_pending_claim_null_for_a_loser_and_without_awards`: passed |
| 6 | No personal field in `pendingClaim` | `test_pending_claim_has_no_personal_fields` (exactly 5 keys; the claim's contact and typed name nowhere in `/me`): passed |
| 7 | `Me` against the contract (phone, telebirr, with and without a claim) | every `/me` in `test_me_fields_api.py` goes through the contract's validator; `test_b04_bodies_match_contract`: passed |
| 8 | `only_turns_off()` | `tests/unit/test_preferences_patch.py` (16): passed |
| 9 | Stale consent: the opt-out passes (rate limited), others 403 with nothing written, a bad body 422 | `test_off_only_patch_needs_no_consent` ×10 (never consented and an old version; written, audited for the mask, replayed, again when already off), `test_other_patches_still_need_consent` ×7 (no change, no key row, no audit), `test_bad_body_is_422_before_the_consent_check` ×5, `test_off_only_patch_needs_a_session`; `test_consent_free_opt_out_is_rate_limited` (200, then 429 with nothing written); `test_writes_before_consent_403` (`{"locale": "en"}` still 403): passed |
| 10 | Every session write is consent-gated or in `CONSENT_BY_BODY` | `tests/meta/test_write_routes_gated.py` (9; new: `test_routes_whose_body_decides_take_a_session`, `test_routes_whose_body_decides_call_the_consent_check`): passed |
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
  B16e contract suites: **202 passed** (6 min 6 s). Before this run, `ps … | grep -c pytest` counted 2, but both
  were this shell's own command line (it contains the word); no other test run was going.
- `bandit -c pyproject.toml` on `users`, `claims`, `auth` and `core/phone.py`: no issue.
- **`python -m tools.timing_scan`**: no entry for the new tests. They add no new clock read or deadline: the awards
  come from the listed `tests/_claims.py::awarded_drop`, and the faked times are days, passed as a `timedelta`.
- **`make gate DRY=1`** (prints only), on `816f5f4`: slow tests **140 of 171 files, 2,273 of 2,785 tests**. Most
  rigs call `/v1/me`, so `users/router.py` reaches them. **perf: no perf path changed.**
- **After the review fixes (`02ad991`):**
  - `make check`: **4,080 passed**, 1 skipped, 2 xfailed (82 s).
  - `make openapi`: drift OK (marks: B22e 5, B22f 2).
  - `timing_scan`: clean.
  - Slow suites: `test_rate_limits.py`'s `/me` cases plus the new opt-out case, **7 passed**;
    `test_me_fields_api.py`, `test_preferences_api.py`, `test_b18_responses_match_contract.py` and
    `test_b04_responses_match_contract.py`, **58 passed**. That includes the new
    `test_pending_claim_waits_on_you_first`, which walks a claim to DELIVERED.
  - `make gate DRY=1`: 140 of 171 files, **2,275 of 2,787 tests**, perf: no perf path changed.
- No timing was judged anywhere (B13).

## 4. Reviews

The reviews ran on `816f5f4`. The panel was the plan's (§7): security-privacy and contract-keeper. ledger-money
was not on it (no money), and neither was concurrency-clock (no lock, lock order or deadline change; `/me` stays one
snapshot). **No BLOCKER or MAJOR from either.** The fixes are in `02ad991`; no reviewer re-read them.

| Reviewer | B / M / m / n | Fixed | Left |
|---|---|---|---|
| security-privacy | 0 / 0 / 1 / 4 | MINOR-1: no test that the opt-out is rate limited (`test_consent_free_opt_out_is_rate_limited`). NIT-1: a fast guard that the handler calls `require_consent` (`test_routes_whose_body_decides_call_the_consent_check`). NIT-2: the bare "642" assertion could fail by chance; it is now "••• 642". NIT-3: the reused key's 422 comes last (the contract's order). | NIT-4, which predates this task: a SUSPENDED or CLOSED account can't withdraw `showMaskedPhone`, and `public_identities` still shows that account's opted-in mask (a BACKLOG row, §7) |
| contract-keeper | 0 / 0 / 6 / 7 | MINOR 1: CHANGELOG **Retires** line, deploy order "the API first, or together". MINOR 2: `verification`'s words (made by phone; dev/test seed and mock accounts are `TELEBIRR_KYC`; a code login keeps it). MINOR 3: `pendingClaim` puts the claims waiting on the winner (UNCLAIMED, UNREACHABLE) first, then the oldest; the contract says "one claim only"; plan D3 as built. MINOR 4: the route's own 403 description. MINOR 5: "Not breaking", with the two behaviour changes. MINOR 6: the full order (401/403 `FORBIDDEN` first). NITs: "Only the 30-day rule", the waiting-on wording, "sent only in its owner's /me", `PendingClaimOut.status` a `Literal` (`tests/unit/test_me_schemas.py`) and `code` its pattern, plan D3, §5's file list and test name, and a DELIVERED case | none |

What the reviews confirmed:
- The own mask is built only in `_profile` and sent only by `GET /me`. The redaction treats a `phone…` key as
  sensitive, Sentry sends no locals or bodies, and `/me` is `no-store`.
- `_PENDING` reads no personal column and only the caller's awards.
- The opt-out predicate refuses `0`, `"false"`, `null`, `{}`, snake_case names, unknown fields and
  `homeChecklistHidden` (422 or consent).
- The check order matches FastAPI's `solve_dependencies`.
- The patch bump is right (`contracts/README.md`).
- The forfeit wording matches `forfeit_expired` (UNCLAIMED, UNREACHABLE, every minute at second 30).

## 5. Gates not run, owed

- **`make gate`** (the owner's word, 27 Nov 2026): 140 of 171 slow files. `make gate DIFF=<merge>^1..<merge>`.
- **No `make perf`**: no perf path (`make gate DRY=1`).
- `make verify`: at the owner's word, as always.

## 6. Deviations and follow-ups

- **One change to the plan, from the review:** D3's order. `pendingClaim` puts the claims waiting on the winner
  first (contract-keeper MINOR 3), recorded in the plan as built. D3's separate defensive check wasn't built: the
  SQL already keeps no final status. `PendingClaimOut.status` is a `Literal` of the open statuses (a unit test keeps
  it equal to `core.claims`), and `code` carries the pattern. `test_consent_gate.py` and
  `test_b04_responses_match_contract.py` hold as written, so they were run unchanged (plan §5 as built).
- **Follow-ups** (in §7's board changes):
  - **B22e** (spec here): 0021 with the `registrations` index (the launch blocker, before the stats ship),
    `stats`, `onboarding`, `homeChecklistHidden`, `smsReminders`' default (D1, the backfill, is the owner's) and
    `AckTrue`, with every perf test. BACKLOG §4's three "### B22d" rows move to "### B22e".
  - **B22f** (spec here): the inbox's CLAIM_UPDATE and DEMO_CREDIT.
- **Noted for B22e:** `pendingClaim` scans `awards` by winner (no index by `winner_user_id`; one row per awarded
  drop). B22e's spec asks its plan to weigh an index with `stats.wins`.
- **Hand-over** for B22e, B22f and drop-frontend: `side-session-notes/…/B22d-handover.md`.

## 7. Board changes for the merge (the project-lead's close, as text: /pm applies them)

From `project-lead` mode `close B22d` (read-only, 29 Nov 2026), with the review results and fixes filled in.
`<merge>` is the merge commit. The project-lead agrees with plan §4: neither of its two scope asks is open (the
carve-out is contract 0.13.0's rule with the named protection kept; the 3 digits are O15). The one behaviour change
for drop-frontend (422 before 403) is in the §2 row.

**Merge message:**
`Merge task/B22d: part 1, Me's own fields and the consent-free opt-out (Me.phoneMaskedOwn by core.phone.own_phone_mask: the first digit and the last 3, O15, only in its owner's /me and never logged; verification: SMS, TELEBIRR_KYC for a telebirr-made account; pendingClaim: one award whose claim hasn't ended, the oldest waiting on the winner (UNCLAIMED, UNREACHABLE) first, else the oldest waiting on DROP, by claims.interface.pending_claim and the shared status rule, no personal field; handleChangeableAt from the rename's 30-day rule or the snapshot's clock; PATCH /me/preferences that only turns the four switches off needs no consent (require_consent, CONSENT_BY_BODY; 422 before 403, rate limited)); contract 0.13.26 (patch, not breaking; the rest retagged B22e/B22f), no migration (head 0020), no golden, no perf path; review fixes (contract-keeper MINOR 1-6 and NITs; security-privacy MINOR-1, NITs 1-3); B22e's and B22f's specs (the stats with the registrations index, the inbox's two types) (make gate owed at the owner's word)`

**BACKLOG.md**

- **§1, a new B22d row** (after the B21h row):
  ```
  - [ ] **B22d** (part 1) — reviews on `816f5f4`: contract-keeper 0 BLOCKER, 0 MAJOR, 6 MINOR, 7 NIT;
    security-privacy 0, 0, 1, 4; ledger-money and concurrency-clock not on the panel (plan §7: no money; no lock,
    lock order or deadline change, `/me` stays one REPEATABLE READ snapshot).
    - **Fix:** `02ad991`: contract MINOR 1–6 (Retires and deploy order; `verification`'s words; `pendingClaim`
      waiting-on-you first; the route's own 403; not breaking; the full order) and NITs; security MINOR-1 (the
      opt-out's rate-limit test), NITs 1–3. No reviewer re-read the fixes.
    - **Runs:** see B22d's report §3 (`make check` 4,078 passed on `816f5f4`, 4,080 on `02ad991`, 1 skipped, 2
      xfailed; the new and changed slow files 54 cases on `816f5f4` (53 on the first run, the rename's 10-day fake
      fixed to a `timedelta`), 58 and 7 after the fixes; the reached suites 189 and 202 passed; bandit clean;
      `timing_scan`: no new clock read; `make gate DRY=1`: 140 of 171 slow files, "perf: no perf path changed").
      No timing judged.
    - Merged `<merge>`; `make gate` owed (§3), no perf path. No BLOCKER or MAJOR open.
    - **Left:** security NIT-4 (pre-existing: a suspended account's opted-in mask, §4 No task yet);
      `pendingClaim`'s scan of `awards` by winner (§4 B22e)
  ```
- **§1 pointer fixes:** the B20b row's "`isAdult`'s `Literal[True]` (pre-existing, §4 B22d)" → "(pre-existing, §4
  B22e)"; the B22b row's "(the index into B22d's scope, a launch blocker, §4 B22d)" → "(… §4 B22e since B22d's
  split)"; its "`registrations/service.py` (§4 B22d)" → "(§4 B22e)"; its "stays B22d scope 4 (no row)" → "stays
  B22d scope 4 (no row; done in B22d part 1, `<merge>`)".
- **§2, a new row** (after the 0.13.25 row):
  ```
  - [ ] drop-frontend syncs contract 0.13.26 (B22d part 1, merged `<merge>`, after B21h's 0.13.25). Not breaking: no
    field or `ErrorCode` goes, no WS or golden change. **Mini-app:** `Me` gains four required fields:
    `phoneMaskedOwn` (your own number, its first digit and last 3, `+251 9•• ••• 642`, O15, for Settings and Me; only
    `GET /me` sends it, others still see the 2-digit mask, opt-in); `verification` (`SMS` for an account made by
    phone, every production account in phase 1; `TELEBIRR_KYC` for one made by the telebirr login, and in dev/test
    for the mock's and `make seed`'s accounts); `pendingClaim` (one prize whose claim hasn't ended, or null: the
    oldest waiting on you, UNCLAIMED or UNREACHABLE, first, else the oldest waiting on DROP; `status` is
    `Claim.status`, never DELIVERED or FORFEITED: show it by status, as the claim screen does; one claim only, My
    drops' `claimStatus` shows each; an UNCLAIMED or UNREACHABLE one past its `claimDeadline` stays until the
    every-minute job forfeits it; no personal claim field; `code` has `DropSummary.code`'s pattern);
    `handleChangeableAt` (the last rename + 30 days while they run, else this answer's time: not in the future means
    allowed now; the 409 `HANDLE_LOCKED_LIVE` of a LIVE or PAUSED drop isn't shown by it). `PATCH /me/preferences`
    with only `showMaskedPhone`, `smsReminders`, `remindersEnabled` and/or `newDropAlerts`, each `false`, answers 200
    without the current rules version (one already off passes too; the `/me/*` rate limit still applies); any other
    patch is still 403 `CONSENT_REQUIRED`, nothing changed, with its own 403 description. **The order changed:**
    after the session, an invalid body is 422 `VALIDATION` with or without the consent (it was 403 without it),
    then 403, then 429: check Settings' error handling and the mock's order. **Not yet:** `Me.stats`,
    `Me.onboarding`, `homeChecklistHidden`, `smsReminders`' default (B22e); the inbox's CLAIM_UPDATE and DEMO_CREDIT
    (B22f): keep the mock's fields. **Mocks:** the four fields are required, so add them to the mock `Me`. Marks
    table: the B22d rows for the four fields and the two pendings go; the other B22d rows read B22e (`stats`,
    `onboarding`, `homeChecklistHidden` ×2, `Preferences`' pending) or B22f (the two `Notification.type` values).
    **Retires:** tolerating a `Me` without the four fields; any client rule that kept the opt-outs behind the
    consent screen. Admin: none. Requests answered: none. Deploy: the API first, or together (no migration).
    Told by /pm, ⟨date told⟩ — B22d report §1, CHANGELOG 0.13.26 — before the Me tab, Settings' opt-outs or Home's
    prize card read the server (assumed)
  ```
- **§3, a new row** (after the B21h part A row):
  ```
  - [ ] **B22d** part 1 (merged `<merge>`): `make gate` owed at the owner's word (27 Nov 2026).
    - **Selection:** `make gate DRY=1` on `02ad991`'s tree: 140 of 171 slow files, 2,275 of 2,787 slow tests. Wide
      because most rigs call `/v1/me` (`app/modules/users/router.py` reaches them). "perf: no perf path changed";
      no migration.
    - **Gate command:** `make gate DIFF=<merge>^1..<merge>`, or the combined `make gate DIFF=c6e974d..<merge>`
      (which also covers the rows from B21d's to B21h's).
    - **No perf row:** no perf path (users, claims, auth's deps and interface, `core/phone.py`, contracts; no
      `api.py`, bids, registrations, lifecycle or live code). `pendingClaim` adds one unlocked read of `awards` by
      winner to `GET /me` (no index: §4 B22e); harmless at launch size is assumed, not measured.
    - **Ran instead:** see B22d's §1 row.
    - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B22d report §3, §5 — before
      the demo (assumed, as B21h's)
  ```
- **§3 pointer fix:** the B22b row's "the index is §4 B22d" → "the index is §4 B22e".
- **§4: replace `### B22d` in place** (after `### B21j`, before `### B23b`) with `### B22e` holding the three rows
  moved from it, reworded as below, plus one new row:
  ```
  ### B22e

  - [ ] **A launch blocker:** a `registrations (user_id, drop_id)` index. `GET /me/drops`
    (`app/modules/users/my_drops.py`) reads the caller's registrations by `user_id`, and `registrations` has only its
    `(drop_id, user_id)` key (Postgres 16: no skip scan), so every page is a sequential scan whose Finished cost grows
    with all history (fine at demo and pilot size: assumed, not measured). B22e's `stats` and `onboarding.dropJoined`
    would put the same lookup on `GET /me`, on every app open. A migration on a table the bid transaction uses (B13d:
    every perf test, `make perf AB=main`); the plan says how it is built on a live table (a plain `CREATE INDEX`
    holds off joins while it runs; `CONCURRENTLY` needs its own autocommit block) and shows `EXPLAIN (ANALYZE,
    BUFFERS)` of both tabs and the stats read, before and after, on a launch-size table; if it slips past launch, an
    in-flight cap on the route as `public_log_in_flight` — B22b plan D8, security-privacy MINOR-1, report §4; moved
    from "### B22d" at B22d's split (B22d plan §2) — B22e (scope 1, 0021), before B22e's Me stats ship and before
    launch at the latest
  - [ ] `registrations/service.py` `my_state` and `member_state` still write the gross formula inline
    (`entry + spent_santim`); use `core.fees.gross_spend` (B22b moved it there from `public_log`; My drops and
    `DropResult` use it) — B22b ledger-money NIT 4 (in part), report §4; moved from "### B22d" at B22d's split —
    B22e scope 6 (it changes `app/modules/registrations` for `AckTrue`, a perf task anyway; B22g if split off)
  - [ ] `POST /me/consent`'s and `POST /auth/signup`'s `isAdult` are `Literal[True]` (`app/modules/users/schemas.py`,
    `app/modules/auth/schemas.py:69`), which takes `1` and `1.0` (they equal True in Python) where the contract says a
    wrong JSON type is 422. Move B20b's `AckTrue` (`app/modules/registrations/schemas.py:23`: a `StrictBool` that must
    be true, schema `const: true`) to `app/shared/schemas.py` and use it in all three and in place of B22a's
    `_StrictTrue` (`app/modules/notifications/schemas.py:33`, the read body's `all`), with a test per route for `1`,
    `1.0` and `"true"`; review: contract-keeper, security-privacy (the 18+ tick) — B20b's tests (pre-existing, left),
    report §7; moved from "### B22b" at B22b's split (B22b plan §2) and from "### B22d" at B22d's split (B22d plan
    §2) — B22e scope 6 (a perf task: `registrations/schemas.py`; B22g if split off), or the next task that changes
    either schema first
  - [ ] `awards` has no index by `winner_user_id`: B22d's `pendingClaim` (`claims.interface.pending_claim`) scans it
    by winner on every `GET /me` (one row per awarded drop: fine at launch size, assumed, not measured), and
    `stats.wins` / `monthWins` would too. Weigh `awards (winner_user_id, closed_at)` in 0021; `awards` is written by
    the engine's close (a perf path: the plan says whether the close stays neutral) — B22d plan D3, report §6, B22e
    spec scope 1 — B22e (0021), before launch at the latest
  ```
- **§4 `### No task yet`, a new row** (security-privacy NIT-4, pre-existing):
  ```
  - [ ] A SUSPENDED or CLOSED account can't withdraw `showMaskedPhone` (`current_user` answers 403 for it), and
    `users.service.public_identities` / `bid_identity` have no status filter, so its opted-in 2-digit mask stays in
    the public log, the winners list and live views. Either hide the mask for a non-ACTIVE account in
    `public_identities` (and `bid_identity`), or let support turn it off — B22d security-privacy NIT-4 (pre-existing,
    next to the contract's "withdrawing is never gated"), report §4 — the next task that changes `public_identities`,
    before launch at the latest
  ```
- **§4 `### B22f`:** nothing (no finding left in the inbox's files).
- **Optional, the No task yet rename row (B16e N4):** append "(B22e's `registrations (user_id, drop_id)` index serves
  that read)".

**README.md "## Next up"** (the whole section):
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 29 Nov 2026, main `<merge>` (contract 0.13.26, migration head 0020; next 0021). M1 left: B16b (the sender
ID). M2: B26b (V14). M3: B22e, B22f, B25 (V14); B23b, B23c. Before paid production: B20e (top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B22f](B22f/spec.md) — the inbox's CLAIM_UPDATE and DEMO_CREDIT rows (M, ~2 h + gates). No migration
  (0019 allows both types), no perf path (assumed): the one ready B22 part not waiting on the perf on main.
- **Then:** [B22e](B22e/spec.md) — 0021's `registrations` index (launch blocker), Me's stats and onboarding (M + perf;
  `AckTrue` and `gross_spend` split off as B22g, S), after the perf on main; [B21j](B21j/spec.md) — the leave, after it.
- **Alongside, own session:** none. B22f, B22e and B21j each bump the contract; B16b waits on the sender ID; B20e is
  held with phase 2.
- **Your asks:** one quiet slot: `make gate DIFF=c6e974d..<merge>`, then `make perf AB=788b43c` (B22e and B21j wait
  on it); B22e's D1; B21j's D1 or its top-up held; verify's wrong-try recount; rule 2, PRD; `endedAt`; join burst; KYC; `.env`.
- **Owed before launch:** §3 — demo: gates B21d…B22d, perf B20b…B20d, full verify, rule 2/11, PRD, B27b's `make dev`;
  staging: deploys, 0017, 0020, break count; paid production: B20e, KYC; pilot: B18 A/B, B21a knee; launch: B12, the
  `registrations` index (B22e).
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.26 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.26 told 29 Nov 2026); V5 → B21's deploy; V14 → B26b, B25; sender ID → B16b; 022 → B23c.
```
"0.13.26 told 29 Nov 2026" assumes /pm tells drop-frontend on the merge day. The B22f spec's Depends-on line no
longer names B22e (fixed in `02ad991`), so the board shows B22f ready at the merge. Optional, the owner's edit: the
Parked section's B22 line, "B22d (merged `<merge>`), B22e and B22f".

**The lead's close report:** BACKLOG +5 rows (§1 B22d; §2 the 0.13.26 sync; §3 B22d's `make gate`; §4 B22e the
`awards` index; §4 No task yet, security NIT-4); 0 ticked, 0 removed (the three "### B22d" rows move to "### B22e").
New tasks: none drafted beyond B22e and B22f (this task wrote both specs); **B22g** (`AckTrue` and `gross_spend`,
S) is proposed as B22e's split at its scope, unlinked until its spec exists. **Next:** B22f (M; risk: if a `ref_id`
per claim change needs a new column, B22f is L and DEMO_CREDIT splits off). **Then:** B22e (after the quiet slot's
perf on main; its D1 is the owner's), B21j. **Alongside:** none (each bumps the contract). **Asks for the owner:**
B22d's merge (chain mode); one quiet slot (`make gate DIFF=c6e974d..<merge>`, then `make perf AB=788b43c`); B22e's
D1 (the `smsReminders` backfill; recommended: the column default only); B21j's D1; the carried-over asks.
