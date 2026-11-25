# B17 report — the V2 contract 0.13.0

**Branch:** `task/B17` from main `52d8ed6`. **Gate:** the owner answered D1–D4 as recommended (25 Nov 2026, plan §7);
the /pm session relayed the same answers (B17a split, the joint plan's §4 breaking list approved as written).
After the reviews the owner also decided: the safer-play guard is **production only**, and **postpone needs two
admins**.
**Contract:** 0.12.2 → **0.13.0** (minor: breaking while < 1.0). **Golden:** unchanged. **Migration:** none.
**`app/` change:** the version string only.

## What changed

- **The marks** (`tools/contract_marks.py`, new): `x-implemented: false` + `x-task` on what isn't built,
  `x-unimplemented-values` on new enum values, `x-pending [{task, change}]` on what is served today and changes
  later. `implemented_view()` strips the marks (and marked names from `required`, emptied paths, the enum values);
  `marks()` lists them with a label and a task; `mark_problems()` refuses a mark without a task, on an unmarkable
  node, on a required property, or one that would leave the view with a dangling reference; the CLI prints the
  CHANGELOG's field → task lines.
- **The drift tool** (`tools/contract_drift.py`) takes the marked operations as the not-implemented ones (instead of
  "declared minus served"): a served route still marked, or an unmarked one not served, is drift.
- **Tests compare the code with the view:** the `contract` and `ws_schema` fixtures are the view, `contract_full` /
  `ws_schema_full` the files as written; the gateway test helper validates frames against the view. The B04–B11
  response and request tests, `test_error_codes_match_contract`, `test_allowed_fields_are_the_schemas` and the B08 WS
  types now read the view without other changes. `test_b09e_schema` treats `deprecated` and `x-pending` as notes.
- **`contracts/openapi.yaml` 0.13.0:** 18 new operations (config; the phone login: otp request/verify, signup,
  logout, handles check/suggest, `PATCH /me/handle`; `/me/drops`, the inbox and its read; `/drops/by-code`;
  `/winners`; photo consent; postpone; session revoke, user search, test credit), the V2 rules on join, bids, the
  bid log, `log.csv`, the ticket, share, safer play and the conventions (server time, CORS, the replay and
  in-progress rules), 12 new `ErrorCode`s and the per-code `Problem.reason`, new fields on 15 schemas, six new
  schemas; deprecations; removals kept as today's shape with `x-pending`. Two 0.12.2 descriptions that a comma had
  split (`AdminDropReport.registrations`, `costCountedSantim`) are fixed.
- **`contracts/ws-events.schema.json`:** `lobby`, `lobby.tick` (and their shared `lobbyFields`), `phase.kind`,
  `snapshot.maxBids`, `paused.pausedAt` / `remainingMs`, `postponed.startAt` / `postponedFromStartAt`,
  `you.maxBids`, `you.freeTokens` deprecated, the root description (lobby, the gap rule for room subs only, the ping
  rule), "Verified · number hidden".
- **`contracts/CHANGELOG.md` 0.13.0**, **`contracts/README.md`** (the marks), **`docs/tasks/README.md`** (Next up).

## Criteria ↔ evidence

| # | Criterion | Evidence |
|---|---|---|
| 1 | C1–C50 in 0.13.0 with mark and task | `tests/contract/test_b17_v2_contract.py::test_item_is_in_the_contract[C1…C50]` pass; `test_every_item_has_a_row` |
| 2 | Drift tool reads the marks | `tests/meta/test_gates_catch_violations.py::test_drift_check_flags_a_served_route_still_marked`, `…_unmarked_route_not_served`, `…_xfails_a_marked_route_not_served`; `test_routes_match_contract.py::test_every_route_is_marked_or_served`; the 18 new operations xfail |
| 3 | The view strips exactly the marks | `tests/unit/test_contract_marks.py` (24 tests) |
| 4 | Today's server matches the view | `make verify` on `e93c3bb`: the B04–B11 contract tests, the WS schema tests and the gateway tests (`invalid == 0`) pass against the view |
| 5 | Valid as written and as viewed | `test_contract_valid.py::test_openapi_yaml_is_valid`, `::test_ws_schema_is_valid`, `::test_marks_are_well_formed` |
| 6 | No new required response or WS field | `test_b17_v2_contract.py::test_new_response_fields_are_optional` (against 0.12.2 from git); a structural diff of the view against 0.12.2 showed only the intended differences (below) |
| 7 | CHANGELOG | `test_changelog_lists_every_mark`, `::test_changelog_answers_every_request`, `::test_changelog_names_every_breaking_item` |
| 8 | 0.13.0 in the contract and the app | `test_app_version_matches_contract`, `tests/unit/test_api_surface.py` |
| 9 | Golden unchanged | `make golden` clean; `git diff main -- contracts/golden` empty |
| 10 | Gates | `make verify` green (below); both reviews below |

**The view against 0.12.2** (a structural diff ignoring descriptions, examples, `deprecated`, `x-pending`): the new
`UserId` parameter and `signupToken` security scheme (used only by marked operations), the join's `503` (served
today, 0.12.1), `maxDurationS`, `Me.displayName` and `Claim.recipientName` widened to nullable, `security` on the bid
log (optional bearer) and the ticket (bearer only; both described as V2 with "until B21"), the tags and the version.

## Deviations from the plan

- **Owner answers after the reviews:** the safer-play guard applies to production only (my D4 text said "staging and
  production", which would have blocked the staging demo: joins and bids need paid bidding); the guard isn't
  written into `/config` (it is B20's, with ADR-021). Postpone needs two admins (202 + `approvalId`,
  `AdminApproval.action` gains `postpone` and `startAt`).
- **Beyond Appendix A (security review):** a required `reason` on admin user search, session revoke and postpone
  (audited); user search is a read without an Idempotency-Key; verify answers 403 for a suspended or closed
  account; logout with a used token ends its family; the replay mints only while the first family is live and the
  account active; withdrawing consent is never gated; mask patterns; the share URL has no query; the delivery
  photo's rules; a typed claim name is deleted with the phone and never audited or logged.
- **Kept from Appendix A against a review:** verify's body stays `{phone, code}` (the contract-keeper; security
  asked for `otp`, so the log redaction's key list catches it): B16 redacts `code` on that route. The sign-up replay
  window stays 15 minutes (security asked for 2), now limited to a live first family and an active account.
- **Aligned with A6:** `log.csv` answers 409 until the drop ends (not only while LIVE/PAUSED).
- **drop-frontend's three fixes** (asked before the sync): `MyDropRow.mine.maxSpendSantim`; sign-up takes
  `smsReminders` (O14's A4 switch) instead of `newDropAlerts` (also corrected in the joint plan's A2 line and B16's
  spec item 3); `GET /drops/{dropId}/share` deprecated (the app builds the share link).
- `Me.handleChangeableAt` is marked B22 (the joint plan's B22 row and B22's spec list it), not B16.
- `test_new_response_fields_are_optional` reads 0.12.2 from git and skips without it (no frozen copy in the repo);
  it compares every `required` at every depth.
- Fixed in passing: two 0.12.2 descriptions that a comma had cut short (`AdminDropReport.registrations`,
  `costCountedSantim`); `test_no_stray_keys` now catches that.

## Gates

`make verify` on the final contract commit `e93c3bb`, **on battery** (the owner chose to run it without AC power;
CLAUDE.md asks for AC: timing guards can fail on battery, and none did):

| step | result | time |
|---|---|---|
| ruff | ok | 0.1 s |
| format | ok | 0.0 s |
| mypy | ok | 1.4 s |
| pytest | ok: 4487 passed, 18 xfailed (the 18 marked operations), 1 skipped (`test_reconcile_smoke`, run by `make smoke-reconcile`), 30 deselected (perf, load, chaos); `app/core` 100% | 1891 s |
| contract drift | ok (18 not implemented, every one marked) | 1.2 s |
| import-linter | ok | 0.1 s |
| bandit | ok | 1.2 s |
| pip-audit | ok, no known vulnerabilities | 12.8 s |

The report commit after it changes only `docs/tasks/`.

- **`make perf`:** not run, not required (no bid path, registrations, engine, gateway, live or webhook code).
- **Load, chaos:** not run, not required.
- **B13a:** no new clock read or deadline in a test.

## Reviews

- **security-privacy** (on `dbbe624`): no BLOCKER, 8 MAJOR, 12 MINOR. Fixed in `9498b4c` and `63ecf55`: the replay
  rule, 403 on verify, logout ending a used token's family, consent withdrawals, the delivery photo's rules, the
  typed name's deletion and log rules, the masks, the share URL, the admin reasons and the key rules of the new auth
  routes, the plain OTP never in a notice, the outbox or a job's arguments, `detail` never holding a number, code
  or token, the OTP pinned to 6 digits. MAJOR 3 (rename `code`) resolved the other way (above). MAJOR 8 (the guard
  vs the demo) went to the owner: production only. Left as follow-ups: the lockout DoS caps and the
  INVALID_CODE/CODE_EXPIRED activity hint (B16; O10 stands), the claim's `{contactPhone}` request hash in the
  append-only key table (pre-existing since B10).
- **contract-keeper** (on `dbbe624`, re-run on `9498b4c`): no BLOCKER, 4 MAJOR, ~30 MINOR. Fixed in `63ecf55`:
  today's `security` blocks restored on `/live/ticket` and the bid log (the view must be today's server), the WS
  snapshot rule for unregistered subs (no snapshot before the end; the lobby after `started`), `code` kept, the
  guard sentence out of `/config`; and the minors: the 404 exception for postpone, the join's optional body, CORS
  request headers, `X-Server-Time`'s clock, `upTo` by inbox order, the entry fee's cancel exception, references,
  0:10 as a default, the end reason, `endedAt`'s daily root, leave's 409, the lobby's `pausedAt`, WS `registered`
  after late joins, admin `postponedFromStartAt`, nullable image sizes, `pendingClaim.status`, the claim's check
  order, the phone's 9-digit form, the admin console's lockstep with B25/B26, the last sync (0.12.1), and in the
  tools: the CLI checks before it renders, path-level labels, `required` in `allOf` siblings, marks per task in
  `make openapi`, stronger B17 tests. Left: a test of the drift CLI's exit code (the report's `ok` is tested), the
  B24 `?q=` vs a typed drop code question, B20's spec to list `snapshot.maxBids`.
- concurrency-clock: not run (optional on the wording; no code).

## Follow-ups

- **B17a** (the owner starts it): ADR-018–021 and ADR-016's "never, in any phase"; ADR-021 says the guard is
  production only; ADR-013 gains postpone.
- **B16:** redact verify's `code` on that route; set the OTP caps so a stranger can't keep a number's owner out
  (per number and client IP, a repeat inside `resendAvailableAt` not counted); keep the replay state with the code or
  token, hashed with a server secret, deleted at expiry.
- **B20:** the production-only safer-play guard (the owner); `snapshot.maxBids` into B20's spec; WS `registered`
  while LIVE.
- **B23:** the delivery photo (DROP's host only, re-encoded without metadata, unpublished within a minute, never a
  proof URL); `recipient_name` into the log redaction's keys.
- **B25:** the two-admin postpone (its spec), `AdminApproval.startAt`.
- **B24:** ask drop-frontend whether `?q=` should also match a typed drop code (`DR-7K2Q9` vs `DRP-7K2Q9-…`).
- **B19:** an admin product route if V14 needs image sizes and categories before; request 012's sizes.
- **B25/B26 with V14:** admin create's request changes land in patches together with the admin console.
- **B12b:** the claim's `{contactPhone}` request hash in `idempotency_keys` (since B10): an HMAC with a secret.
- **For the owner:** CLAUDE.md's wording (rule 5's replay exception, rule 9 without `FREE_TOKENS_ENABLED`, rule 11's
  "Verified · number hidden" is drop-frontend's rule 9).
- A test of the drift CLI's exit code on the two new drift kinds (minor).
