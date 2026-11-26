# B16c report — phone login, part 2: making the account

**Status:** built and reviewed; `make gate` run (its 3 red steps fixed and re-run green); `make perf AB=main`
**owed at the owner's word**. Branch `task/B16c` (worktree `b16c-2547eb`), from `main` `bfcbfe7`, with `main` `c707c4f` (B13e) merged in.
Not merged, not pushed. No BLOCKER or MAJOR open.

## What changed
The owner split B16c at its plan gate (26 Nov 2026): **B16c** makes the account; **B16d** changes it (the rename,
support's session revoke). The owner's answers: D1 no blocked words for the demo; D2 the first rename may come
right after sign-up; after the security review, **at most 5 digits in a handle** in all; `make gate` now,
`make perf AB=main` owed.

- **Contract 0.13.4** (patch, contract-keeper confirmed): `POST /auth/signup`, `GET /handles/check`,
  `GET /handles/suggest` served; `SIGNUP_TOKEN_INVALID`, `HANDLE_TAKEN`, `HANDLE_INVALID` and the five
  `Problem.reason` values unmarked; sign-up's key tightened to `IdempotencyKeyV4`, its 404 and 503 written out, an
  `x-pending` for B16a's demo credit (a new account starts at 0); 403 on `/handles/*` for a suspended or closed
  account's session; `flags.otpLogin` described as served; `PATCH /me/handle`, the admin revoke,
  `HANDLE_CHANGE_TOO_SOON`, `HANDLE_LOCKED_LIVE` and `Problem.nextChangeAt` retagged **B16d**. `GET /config`'s
  `handle` pattern now refuses a 6th digit anywhere, and both text patterns list only assigned Ethiopic letters.
- **`app/core`** (tests first, 100 %): `handles.handle_reason` (the O13 rule in the contract's order, at most 5
  digits), `SUGGESTION_WORDS` / `suggestion` / `suggestion_number_range`; `blocked_handles.BLOCKED_HANDLE_WORDS`
  (empty, D1); `text_rules`: `ETHIOPIC_LETTERS` = the assigned letters of the four Ethiopic blocks (the old ranges
  let 51 unassigned code points through, which `hashchain.is_canonical_handle` refuses: such a handle could never
  bid) and `HANDLE_RULE`'s digit lookahead `(?!(?:[^0-9]*[0-9]){6})`.
- **`app/modules/auth`:** `signup.py` (one transaction: the token `FOR UPDATE NOWAIT`, the 15-minute replay, then
  the handle and consent checks, the account, the session, the token used with its number dropped, the number's
  other live tokens voided `SKIP LOCKED`, the audit rows `user.consent_accepted` and `user.signed_up` last),
  `signup_repo.py`, `hashing.py` (`signup_key`, `signup_body`), the route, `SignupIn`, `deps.handle_caller` (a
  `Signup-Token` header or a session, per IP then per token or user), `settings_policy`;
  `otp.audit_replay(..., action=)`.
- **`app/modules/users`:** `create_phone_account`, `handle_taken`, `suggest_handles`, the `/handles/*` routes;
  `ClaimIdentity.display_name` and `NotifyContact.open_id` are `None` for an account made by phone (they were the
  text "None").
- **Others:** `/config` `otpLogin = otp_login_served`; claims: confirming without a name answers 422 (until B23);
  notifications: a PUSH notice without an open id is skipped `NO_CHANNEL`; `ErrorCode` +3; the `Signup-Token`
  header redacted in Sentry; settings `RATE_LIMIT_SIGNUP_IP_*`, `RATE_LIMIT_HANDLES_IP_*`, `RATE_LIMIT_HANDLES_*`;
  `api.py`'s version `0.13.4`.
- **Docs:** PRD §1.1, §5.1, §7.1, §7.2 and TDD §8.3, §11 rewritten to ADR-018; ADR-018 "As built" for B16c; the
  auth, users and core READMEs; `.env.example`; CHANGELOG 0.13.4.
- **No migration** (0014 holds every column). `tools/selection.py`, `docs/tasks/README.md` and `BACKLOG.md` untouched.

## Criteria ↔ evidence
| Criterion (B16c's share) | Evidence |
|---|---|
| 1. The operations as described, no B16c mark left, the B17 xfails pass, no drift | `tools.contract_drift`: OK; `tests/contract/test_routes_match_contract.py` (3 xfails now pass), `test_b17_v2_contract.py` (C4 here + pending B16a, C5, C6 here; C7, C9 B16d; C11; `test_no_b16c_mark_left`), `test_b09e_schema.py`, `test_contract_valid.py` in `make check`; `tests/contract/test_b16c_responses_match_contract.py` (every body against its schema, the five reasons asserted) (gate: passed) |
| 2. Tests first for the rule, both scripts, mixed, the digits, the blocked list, the property against `HANDLE_RULE`, 100 % | `tests/unit/core/test_handle_rule.py` (written before the rule: they failed on import first), `test_blocked_handles.py`, `test_text_rules.py` (`test_ethiopic_letters_are_exactly_the_assigned_letters`); `app/core` 100 % in the fast-test coverage run |
| 3. Sign-up and its replay (integration) | `tests/integration/test_signup_api.py`: 30 cases (account + consent + preference + session; a failure in the last step leaves nothing and the token live; used/voided/expired/unknown → 400; taken in any case → 409 with the token usable; reasons → 422; bad bodies; the number NULL once used; non-v4 keys; the number taken meanwhile; other live tokens voided; 404; the per-IP limit; the replay mints and revokes `REPLAYED`, is audited, ends after the window, after logout, for an inactive account; another body → 422; another key → 400; a failed key retried; the replay across a consent bump; the sweep keeps a used token through its window) (gate: passed) |
| 4. Concurrency (B16c's half) | `tests/concurrency/test_signup_races.py`, forced with a holder connection and `pg_locks`: one token twice (503 at once, then one account), the same key in parallel, one handle in any case (held insert → 409, the loser's token usable), two tokens of one number (held insert → 400; rollback → 201), the replay waiting on a logout (400) and on a held session (mints, the first family 401), the sweep against a token used at its expiry (kept; rollback → deleted); `tests/unit/auth/test_signup_repo.py` pins `FOR UPDATE NOWAIT` and `SKIP LOCKED` (gate: passed) |
| 5. Check and suggest (B16c's half) | `tests/integration/test_handles_api.py`: a token or a session, 401 without, a bad session 401 whatever the token, used/expired/voided/unknown/too long → 401, a token in the query → 401, the reasons, taken in any case, your own handle exact vs a case change, the rule before taken, checking doesn't use the token up, 422 bounds, limits per token, per user and per IP; suggest gives three free valid handles, with a session, 401 without, skips taken ones (gate: passed) |
| 7. `otpLogin` where `otp_login_served`; no "None" | `tests/unit/test_client_config.py::test_otp_login_follows_otp_login_served` (7 cases); `tests/integration/test_phone_account_identity.py` (claim identity and contacts None, the claim view's `recipientName` null, confirming → 422 with nothing written); `tests/unit/test_notification_open_id.py` |
| 8. No number, sign-up token or key in a log line | `tests/integration/test_no_pii_in_logs.py::test_phone_login_logs_contain_no_pii` (+ sign-up 422/409/201, its replay, another body, check and suggest with the header, a token in a query; no plain token, key or refresh token stored; the used token's row keeps no number) (gate: passed) |
| 9. PRD, TDD §8.3 and §11, ADR-018, the READMEs as built | `docs/prd.md`, `docs/tdd.md`, `docs/decisions/ADR-018-phone-login.md`, `app/modules/{auth,users}/README.md`, `app/core/README.md` |

Criteria 4 (the rename, the revoke), 5 (the rename) and 6 are B16d's (the split).

## Runs
Each alone on the machine, by agreement with B13e (its "go" / "ended" messages).
- `make check` on `98ea306` (3,029 passed), and on the final tree after merging `main` `c707c4f`: 3,067 passed,
  lint, mypy, golden and import-linter green.
- Every fast test with coverage, `--cov-fail-under=100` (`app/core` 100 %): green before the reviews, and again
  inside the gate.
- B16c's own slow files once on `962dc17`–`536fdd2` (signup, handles, races, identity, PII): all passed.
- **`make gate PERF=0`** on `3e462e8` (main `c707c4f` merged in; the report and spec edits uncommitted), 00:54–01:22
  on 27 Nov 2026, AC power, load ~1. Its selection: **1,901 of 2,079 slow tests** in 119 of 131 files (auth, users
  and the contract reach almost every API test, even with B13e's symbol rule) and the 6 HTTP perf tests.
  **1,898 passed, 2 failed**; bandit red; perf not run (PERF=0).
- The 3 red steps, fixed (`2f198ab`) and re-run green: bandit B105 on the error code `SIGNUP_TOKEN_INVALID` (a
  `nosec`); `test_config_api.py::test_config_reads_settings_and_flags` still expected `otpLogin` false (this task's
  change); `test_result_api.py::test_loser_mine` expected a loser's 3 bids to cost 0 ("free tokens"), stale since
  B18a's paid bids only (pre-existing on `main`; it now reads the spend from the registration, as the winner's
  test does). The two tests re-run: 2 passed. bandit: exit 0.

## Gates
| Step | Result |
|---|---|
| ruff, format, mypy, import-linter, contract drift, golden, pip-audit | ok |
| bandit | red on `3e462e8` (B105, a false positive on an error code) → fixed, exit 0 |
| fast tests (coverage 100 %) | ok, 144.8 s |
| slow tests (1,901 selected) | 1,898 passed, 2 failed (above) → both fixed and re-run green; 1,523 s |
| perf (`make perf AB=main`, 6 HTTP perf tests) | **not run, owed at the owner's word** (26 Nov 2026): only `api.py`'s version string changed |
| `make verify` | not run (the owner's word only) |

The gate's slow step didn't run again in full after the three fixes (a comment, two test files): `make check` and the
two tests re-run cover them.

## Reviews (on `98ea306`; every finding addressed by `3178226` (contract-keeper's) and `619ced9` (the rest), none re-read by a reviewer)
- **contract-keeper:** 0.13.4 as a patch confirmed. MAJOR 1: sign-up promised B16a's demo credit → an `x-pending`
  (B16a), the text and the CHANGELOG say a new account starts at 0. MINOR 2 (403 on `/handles/*`), 3 (the five
  reasons asserted), 4 (suggestions are 2–4 digits), 5 (staging on the mock waits for B16b, not B16c): fixed. NITs
  6–11: fixed.
- **security-privacy:** 0 BLOCKER, 0 MAJOR. MINOR 1: one `_` let a 10-digit number into a handle → **at most 5
  digits in all** (the owner, 26 Nov 2026), in the server and the served pattern. MINOR 2: sealing's cost was
  overstated (no new secret: a key derived from the token; but a `bytea` column, migration 0015) → ADR-018
  reworded, a BACKLOG row; the number's other live tokens are now voided at sign-up. MINOR 3: the ingress
  allowlist → a BACKLOG row for B16b. NIT 1 (impersonation, look-alikes): the owner's, a follow-up. NIT 2
  (`signup-token` in Sentry's header list): fixed. NIT 3 (the replay before the body checks; a
  `user.consent_accepted` row): fixed.
- **concurrency-clock:** 0 BLOCKER, 0 MAJOR. MINOR 1 (the sweep race didn't force anything), 2 (NOWAIT unproven),
  3 (no forced replay-session race), 4 (the two-tokens race not forced): forced tests added (above). MINOR 5 (the
  plan said no perf path, but `api.py`'s version is one): the plan corrected; the owner chose perf owed. NITs
  (the lock-order wording, a test docstring, the replay before the body checks): fixed.

## Deviations from the plan
- Plan §2's files: the sweep test is in `test_signup_api.py` (not `test_otp_sweep.py`); the identity tests in
  `test_phone_account_identity.py` (not `test_users.py` / `test_claims_api.py`); the push test in
  `tests/unit/test_notification_open_id.py`. `tests/_signup.py` holds the shared sign-up helpers.
- After the reviews: the handle and consent checks moved from the route into the transaction, after the replay;
  sign-up writes `user.consent_accepted` too, and voids the number's other live tokens; at most 5 digits (the
  owner).
- `GET /config`'s Ethiopic letters narrowed to assigned code points (found while writing the property test; plan
  §8's "Ethiopic range" risk).
- `api.py` changed (its version string): the plan said it wouldn't, so perf became required (owed, the owner).

## Follow-ups
- `make perf AB=main` on the 6 HTTP perf tests, owed at the owner's word (only `api.py`'s version string changed).
- B16d: the rename and support's revoke (plan §4's design; the users README's note that a handle UPDATE is a key
  update).
- Seal the sign-up token's number (the token-derived key, a `bytea` column in 0015), before launch.
- The public ingress allowlist: `/v1/auth/otp/*`, `/v1/auth/logout`, `/v1/auth/signup`, `/v1/handles/*`, with its
  ingress tests, before any hosted phone login (B16b).
- Impersonation: a reserved-brand list (`DROP_Support`, `Telebirr`, `Admin`, `Official`) apart from the offensive
  words, and look-alike handles (`SeIam_42` beside `Selam_42`: a skeleton index) — the owner's, before launch.
- Push for accounts without an open id (phase 2): a NEW_DROP alert queued as PUSH is skipped `NO_CHANNEL`, not
  sent by SMS instead.
- The contract version out of `app/entrypoints/api.py`, so a contract bump doesn't select perf tests.
- drop-frontend: sync 0.13.4.

## Board changes for the merge
For /pm to apply after merging `task/B16c`. These come from the project-lead's close. B16d's spec is new (`54e1e38`). B16a's `Depends on` stays `B16, B16c`. B13e's close commits its own board rows on main; these rows only add to §4 "No task yet", so they shouldn't clash.

**BACKLOG §1, add:**
- [ ] **B16c** — reviews on `98ea306`: contract-keeper 0 BLOCKER, 1 MAJOR, 4 MINOR, 6 NIT; security-privacy 0, 0,
  3 MINOR, 3 NIT; concurrency-clock 0, 0, 5 MINOR, 3 NIT. Fixes `3178226` (contract-keeper's) and `619ced9` (the
  rest, with the owner's 5-digit cap), none re-read by a reviewer; `make gate` on `3e462e8`: 1,898 of 1,901 slow tests passed first time, the 2 failures (B16c's config test, B18a's stale result test) and bandit fixed and re-run green. No BLOCKER or MAJOR
  open; security MINOR 2's sealing, MINOR 3 and NIT 1 left as rows (§3, §4)

**§2, add:**
- [ ] drop-frontend syncs contract 0.13.4: sign-up served (its Idempotency-Key a random UUIDv4, 422 otherwise; the
  15-minute replay; 503 for the same token in flight; 404 where the phone login isn't served), `flags.otpLogin`
  true in dev and test, the handle rule's reasons in order, at most 5 digits and only assigned Ethiopic letters in
  `handle.pattern` (and `claimName`'s letters), `/handles/check` and `/handles/suggest` with a `Signup-Token`
  header or a session (403 for a suspended or closed account), suggestions a Latin word + `_` + 2–4 digits, no demo
  credit at sign-up until B16a (balance 0); a staging build on the telebirr mock has no sign-in until B16b — B16c
  report Follow-ups, CHANGELOG 0.13.4 — before its phone sign-up calls the served routes

**§2, reword** the 0.13.3 row: "`flags.otpLogin` false until B16c (told by /pm, 26 Nov 2026)" → "`flags.otpLogin`
false (true from 0.13.4: the row below) (told by /pm, 26 Nov 2026)"

**§3, add:**
- [ ] B16c: `make perf AB=main` on the 6 HTTP perf tests, **owed at the owner's word** (26 Nov 2026): only
  `app/entrypoints/api.py`'s version string changed (0.13.4); nothing under bids, registrations, lifecycle, live or
  `ratelimit.py`. `make gate` ran without it (PERF=0). ~10 min on AC power, alone on the machine; run on `main` with
  `make perf AB=c707c4f` (main before B16c's merge), or inside B16's owed run if that runs after this merge
  (`AB=823d7aa` then spans B16 and B16c) — before the demo at the latest
- [ ] The owner's call on impersonation: reserved names (`DROP_Support`, `Telebirr`, `Admin`, `Official`) refused at
  sign-up and rename, apart from O13's blocked words (empty for the demo, B16c D1), and look-alike handles
  (`SeIam_42` beside `Selam_42`: a skeleton column and index, a migration) — B16c security-privacy NIT 1 — before
  launch; B16d's plan gate takes the reserved list if the owner gives it now (its D1)

**§4, remove** the whole "### B16c" section (its one line: the spec is done).

**§4, add "### B16a"** (before "### B16b"):
- [ ] The demo credit goes into `app/modules/auth/signup.py`'s transaction between the token's use and the audit
  rows (B16c plan §3.3, steps 6–7), a sign-up replay credits nothing again; the `x-pending` (B16a) on
  `POST /auth/signup` comes off with its CHANGELOG line — B16c contract-keeper MAJOR 1 — B16a

**§4 "### B16b", add:**
- [ ] The public ingress allowlist (`infra/deploy/nginx/templates/drop-public.conf.template`, deny by default)
  lists none of the phone login's paths: `/v1/auth/otp/*`, `/v1/auth/logout`, `/v1/auth/signup`, `/v1/handles/*`
  (`/v1/me/handle` is under `/v1/me/`), with its ingress tests — B16c security-privacy MINOR 3, plan §8 — before
  any hosted phone login (B16b)

**§4 "### B16b", reword** the last row: "a staging or hosted phone demo waits for B16b and B16c" → "a staging or hosted
phone demo waits for B16b and B16d (support's revoke first: ADR-018 Consequences, the M1 order; B16c is done)"

**§4, add "### B16d"** (after "### B16b"):

The spec ([B16d](B16d/spec.md)) takes B16c's plan §4 (the rename, support's revoke) and the rest of B16c's criteria
4, 5, 6 and 8.

- [ ] The contract version out of `app/entrypoints/api.py` (`version="0.13.4"`), so a contract bump selects no HTTP
  perf test (B16c's did, for one string) — B16c concurrency-clock MINOR 5, report Follow-ups — B16d's plan gate (it
  bumps the contract next; its spec names it), else the next contract task

**§4 "### B12b", reword** the first row: "(`/auth/otp/request`, `/auth/otp/verify`, `/auth/signup`)" →
"(`/auth/otp/request`, `/auth/otp/verify`, `/auth/signup`, `/handles/check`, `/handles/suggest`)"

**§4 "### No task yet", add:**
- [ ] Seal the sign-up token's number: AES-GCM with a key derived from the token (HKDF, no new secret), a `bytea`
  column on `signup_tokens` (migration 0015), so the table holds no plain number while a token lives (≤ 15 min,
  NULL at use or void) — B16c security-privacy MINOR 2, ADR-018 "As built" (B16c), plan §3.3 — before launch
- [ ] Notices for an account with no telebirr open id (every phone sign-up): a PUSH notice (a NEW_DROP alert) is
  skipped `NO_CHANNEL`, not sent by SMS instead — B16c report Follow-ups, plan §3.7 — phase 2

**Specs (/pm's call):** `docs/tasks/B16b/spec.md`'s `Depends on` names only B16, so the board shows B16b ready
before B16d; `B16, B16d` would make it follow the M1 order.

**README "## Next up"** (replace the whole section; `<sha>` is B16c's merge):

```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 27 Nov 2026, main `<sha>` (B16c merged). M1 order: B16 → B16c → B16a → B16d → B16b ([V2 joint
plan](../v2-joint-plan.md) §5).

- **In flight:** none (B13e's close is /pm's: B13f's spec and its rows).
- **Next:** [B16a](B16a/spec.md) — demo money in B16c's sign-up, the admin test credit and user search (M, ~2 h +
  gates). The phone demo (M1) needs it; ready now.
- **Then:** [B16d](B16d/spec.md) — the rename and support's revoke (M); [B16b](B16b/spec.md) — AfroMessage (waits on
  the sender ID); M2 [B19](B19/spec.md) → [B26](B26/spec.md) → [B20](B20/spec.md) → [B21](B21/spec.md).
- **Alongside, own session:** none: B16a and B16d both bump the contract and touch `auth` and `admin`; B19 and B26
  bump it too. B13f (`tools/selection.py`) once B13e's close writes its spec.
- **Your asks:** tell drop-frontend 0.13.4; B16c's perf (~10 min, or inside B16's owed run) and B16's gate + perf;
  B16a's plan gate; B16d D1 (reserved names) when it starts; the rest in BACKLOG §3.
- **Owed before launch:** BACKLOG §3 — the demo: B16's gate + perf, B16c's and B18a's perf, a full `make verify`,
  rule 11; the pilot: B18's A/B, B21's knee; real money: B16's residual, safer play, age check, B09l; launch: B12.
- **Waiting on others:** AfroMessage sender ID → B16b; drop-frontend's 0.13.4 sync → its phone sign-up; V5 / V5a →
  B21 / B26, V14 → B25's and B26's admin create; Ethio Telecom and telebirr → phase 2 and safer play (P5).
```

**NEXT (the lead):** B16a — demo money: `TEST_CREDIT` in B16c's sign-up transaction, the admin test credit and user
search · M (~2 h + gates; its scope pass confirms no migration) · it is next in the M1 order and the phone demo
needs it · `/task B16a` after B16c merges.
