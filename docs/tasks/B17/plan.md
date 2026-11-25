# B17 plan — the V2 contract 0.13.0, contract first

**Gate:** approved by the owner, 25 Nov 2026 (`/task B17 auto` stopped at the gate: docs disagree, §6). The answers
to §7: **D1** the three marks; **D2** no `topup` in `/config` until phase 2; **D3** the ADR drafts move to **B17a**
and each V2 task amends the ADR and TDD/PRD sections it changes; **D4** the safer-play condition is enforced
(staging and production refuse the paid flags at startup while safer play is off, a guard B20 adds), the age
condition is written down. My calls (§8) stand.
**After the reviews** (the owner, 25 Nov 2026): the safer-play guard is **production only** (staging keeps the paid
flags on with demo money for the demo; my D4 text said "staging and production", which would have blocked it), and
**postpone needs two admins**, as pause, resume and cancel (202 + `approvalId`).

Scoped by the project-lead (25 Nov 2026): READY TO PLAN yes, size **L ~3–3.5 h + gates** (README said ~2.5 h, the
joint plan §5 said M). No migration, no bid-path, engine, gateway or webhook code, so no `make perf`. Golden files
unchanged.

## 1. What B17 delivers

One bump, **0.12.2 → 0.13.0** (minor: breaking while < 1.0; decided by the owner, O12), holding every phase-1 shape
of the joint plan's Appendix A (A1–A9) and §4, with the not-built parts marked so that:
- drop-frontend builds every V2 screen against MSW mocks (its V0 syncs 0.13.0 once) and gates live mode and e2e on
  the marks;
- this repo's tests keep proving that **today's server matches the contract minus its marks** ("the implemented
  view"), so every later task removes its marks in a patch and the tests then hold it to the shape.

The spec has no acceptance criteria; §3 proposes them (approving this plan adds them to the spec).

## 2. The marks (D1 asks you to confirm this form)

| Mark | Where | Means | Implemented view |
|---|---|---|---|
| `x-implemented: false` + `x-task: B19` | an operation, a response status, a parameter, a request body, a property, a WS message (its `oneOf` entry and its `$defs`), a WS property | Not built yet. A marked response property is optional; a marked request field or parameter must not be sent in live mode (bodies are exact: 422). | removed (and from the parent's `required`) |
| `x-unimplemented-values: {VALUE: task}` | an enum (`ErrorCode`, `Problem.reason`) | These values aren't produced yet | removed from `enum` |
| `x-pending: [{task, change}]` | an operation, schema, property or WS message that is served today and **changes** later: a rule (JOIN_CLOSED), a tightening (`share.url` https only), a removal (admin create's `maxDurationS`) | The schema keeps today's shape where the server would otherwise be refused or refuse; the description states the V2 rule with an "Until B2x: …" sentence; `change` says what the task changes | unchanged (the schema already is today's) |

Removals stay in 0.13.0 as today's shape plus `deprecated: true` and an `x-pending` entry (admin create's
`maxDurationS` until B26, `minRegistrations` until B25; `BidRequest.useFreeToken` stays required until B18 makes it
optional). A key inside a `$ref` object can't carry an extension (OpenAPI 3.1), so a marked response is written
inline.

**Tooling** (`tools/contract_marks.py`, new, pure): `implemented_view(doc)`, `marks(doc)` (every mark with its
location, label and task), and a CLI that prints the field → task list for the CHANGELOG. **The drift tool**
(`tools/contract_drift.py`) reads the marks instead of "declared minus served": an operation served and still marked
is drift ("remove its mark"), an operation declared, unmarked and not served is drift, a marked one not served is
reported (its test xfails). `make openapi` prints the marks per task.

**Tests that compare code with the contract use the implemented view:** the `contract` fixture
(`tests/conftest.py`) returns it, a new `contract_full` fixture returns the file as written. That covers the
B04–B11 response and request tests, `test_error_codes_match_contract`, `test_allowed_fields_are_the_schemas` and
`server_message_types` (the gateway's runtime validator `app/modules/live/validate.py` reads the full schema, where
every new WS field is optional, so today's messages stay valid).

## 3. Acceptance criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| 1 | Every item C1–C50 (§4) is in 0.13.0 with its mark and task | `tests/contract/test_b17_v2_contract.py::test_item_is_in_the_contract[C1…C50]` (one case per item: pointers that must exist, marks and tasks that must be set) |
| 2 | The drift tool reads the marks: served and marked → drift; declared, unmarked, not served → drift; marked, not served → xfail | `tests/meta/test_gates_catch_violations.py::test_drift_check_flags_a_served_route_still_marked`, `::test_drift_check_flags_an_unmarked_route_not_served`, `::test_drift_check_accepts_contract_route` (kept); `tests/contract/test_routes_match_contract.py::test_contract_route_implemented` (xfails only marked ones), `::test_every_route_is_marked_or_served` |
| 3 | `implemented_view` strips exactly the marks (operations, responses, parameters, bodies, properties and `required`, `oneOf` entries, enum values) and leaves `x-pending` nodes alone | `tests/unit/test_contract_marks.py` (tests first: `test_view_drops_a_marked_operation`, `…_property_and_its_required_entry`, `…_response`, `…_parameter`, `…_request_body`, `…_oneof_entry`, `…_enum_values`, `test_view_keeps_pending_nodes`, `test_every_mark_names_a_task`, `test_marks_only_on_markable_nodes`) |
| 4 | Today's server matches the implemented view of 0.13.0 | the B04–B11 contract tests, unchanged except the fixture; `tests/contract/test_contract_valid.py::test_error_codes_match_contract` (app codes = view's enum); `tests/unit/live/test_messages.py::test_allowed_fields_are_the_schemas` (view); `tests/contract/test_b08_ws_messages_match_schema.py` (types from the view); the gateway tests' `invalid == 0` |
| 5 | Both files are valid, as written and as viewed | `test_contract_valid.py::test_openapi_yaml_is_valid` and `::test_ws_schema_is_valid`, each for `contract_full` and the view |
| 6 | No new required field in any response or WS message; every new response field is optional and marked | `test_b17_v2_contract.py::test_new_response_fields_are_optional` (compares `required` lists with 0.12.2's, read from `git show 52d8ed6:contracts/openapi.yaml`, falls back to a frozen copy if git is absent) |
| 7 | CHANGELOG 0.13.0: Frontend (mini-app) and Frontend (admin) notes, every breaking item and deprecation of §4 of the joint plan, every request 001–020 answered by number, and a field → task line for every mark | `test_b17_v2_contract.py::test_changelog_lists_every_mark` (every line `tools.contract_marks` renders for the current marks is in CHANGELOG), `::test_changelog_answers_every_request` (001–020), `::test_changelog_names_every_breaking_item` |
| 8 | `info.version` 0.13.0 and the app's version agree | `test_contract_valid.py::test_app_version_matches_contract`; `tests/unit/test_api_surface.py` (version in the start line) |
| 9 | Golden files unchanged | `make golden` clean; `git diff main -- contracts/golden` empty (in the report) |
| 10 | Gates | `make verify` green on the final commit; contract-keeper and security-privacy verdicts in the report |

## 4. The contract items (the lead's C-list; task that builds each)

A1 config — **C1** `GET /config` (B18): public, `Cache-Control: public, max-age=60`, ETag; `flags {otpLogin,
telebirrLogin, topup, paidBidding, saferPlay}`, `money {demo}`, `consent {currentVersion, termsUrl {am,en},
privacyUrl {am,en}}`, `phone {countryCode, nationalLength, leadingDigits}`, `otp {codeLength, ttlS, resendAfterS,
maxTries, lockoutS, voice}`, `handle {minLength, maxLength, pattern}`, `claimName {…}`, `bid {decisionCeilingMs}`,
`live {minPingIntervalMs}`, `support {phone, callsFrom, chatUrl}`, `links {webHost, shareHost}`, `defaultDrop
{entryFeeSantim, ladderSantim, phases [{fromS, resetS, kind}], maxSpendSantim}`, `minAppBuild`; `topup` per D2. No
strings but the per-locale URLs, no starter, no safer-play keys (P5).

A2 login and account (B16) — **C2** `POST /auth/otp/request`; **C3** `POST /auth/otp/verify` (tagged result, replay
mints, never 401); **C4** `POST /auth/signup` (`isAdult: true`, no `dob`: §6 conflict 5); **C5** `GET
/handles/check`; **C6** `GET /handles/suggest` (`Signup-Token` header or a session: a new `signupToken` security
scheme); **C7** `PATCH /me/handle`; **C8** `POST /auth/logout`; **C9** `POST /admin/users/{userId}/sessions/revoke`;
**C10** B16a's `POST /admin/users/search {phone}` and `POST /admin/users/{userId}/test-credit {amountSantim,
reason}` (B16a; shapes from its spec); **C11** `Problem.reason` one enum documented per code (+ PHONE_INVALID and
HANDLE_INVALID's reasons, marked), Problem `triesLeft`, `lockedUntil`, `nextChangeAt`; 12 new `ErrorCode`s marked:
CHANNEL_UNAVAILABLE, OTP_LOCKED, INVALID_CODE, CODE_EXPIRED, SIGNUP_TOKEN_INVALID, HANDLE_TAKEN, HANDLE_INVALID,
HANDLE_CHANGE_TOO_SOON, HANDLE_LOCKED_LIVE (B16), ENTRY_FEE_ACK_REQUIRED (B20), NAME_REQUIRED, NAME_LOCKED (B23);
**C12** the session rule (30-day sliding refresh, 90-day cap; pending B16), `Me.displayName` nullable.

A3 drops — **C13** DropSummary `code` (B19), `joinOpen` (B20), `postponedFromStartAt` (B25), `product {imageSmall,
imageMedium, category, referencePriceSantim}` (B19); **C14** `Phase.kind` (B26, never hashed), `maxDurationS`
`[integer, null]` deprecated (pending B26), `registrationClosesAt` re-described (pending B20); **C15** `POST
/admin/drops/{dropId}/postpone {startAt}` (B25, a path of its own: §8); **C16** admin create: kinds and resets down
to 10 s (pending B26), `maxDurationS` (pending B26) and `minRegistrations` (pending B25) deprecated; **C17** `GET
/drops/by-code/{code}` (B19); **C18** DropStatus → V2 words (POSTPONED and CLOSED never produced: pending B25).

A4 join (B20) — **C19** join while LIVE before `deadlineAt`, JOIN_CLOSED re-described (pending B20); **C20** optional
body `{acknowledgeNonRefundable: true}` (marked), 409 ENTRY_FEE_ACK_REQUIRED; **C21** the 409 check order; **C22** a
live join's 503; **C44** safer play off: `PUT /me/limits`, `POST /me/break` → 409 FLAG_OFF, no LIMIT_REACHED_* or
ON_BREAK on join and bid while off, EXCLUDED stays (pending B20).

A5 live (B21 unless named) — **C23** tickets need a session (pending B21); **C24** `sub` → room snapshot (+
`maxBids`, B20) or `lobby` then `lobby.tick` (new messages, marked) or lifecycle only; **C25** lobby `seq` and
`serverTime`, the gap rule for room subs only (root description); **C26** `paused.pausedAt`, `paused.remainingMs`
(marked), `postponed.startAt`, `postponed.postponedFromStartAt` (B25, marked; no longer ends the drop: pending B25),
times with ms, pings ≥ 2 s; **C27** `you.freeTokens` deprecated (pending B18), `you.maxBids` (B20).

A6 bids and the log — **C28** the 3 s decision ceiling and the in-progress rule for every keyed route (request
020, pending B21, in the Idempotency bullet and the top-up 503); **C29** `GET /drops/{id}/bids` `order`, `beforeSeq`
(B19, marked), 401 and 403 NOT_REGISTERED while LIVE/PAUSED (B21, marked responses), `log.csv` 409 INVALID_STATE
until the end (B21, marked); **C30** `MyDropState.bids` (B23), `maxBids` (B20).

A7 results, winners, claim, share — **C31** DropResult `code`, `endedAt`, `winningBid`, `bidderCount`,
`winnerBidsUsed`, `winnerSpentSantim`, `winnerPhoneMask` (B19); **C32** `GET /winners` (B23); **C33** claim
`recipientName` request field, NAME_REQUIRED / NAME_LOCKED, re-POST until DELIVERY_AGREED, `Claim.recipientName`
nullable, `nameEditable`, `detailsEditable`, `confirmedAt`, `showDeliveryPhoto` (B23); **C34** `PUT
/awards/{dropId}/photo-consent` (B23); **C35** admin `publicPhotoUrl` (B23); **C36** the share page in prose (not a
`/v1` path: §8), `share.url` https only (pending B23), `share.text` deprecated.

A8 Me, inbox, preferences (B22 unless named) — **C37** Me `phoneMaskedOwn`, `verification`, `stats`, `onboarding`,
`pendingClaim`, `entryFeeAcknowledged` (B20), `handleChangeableAt` (B16), `unreadNotifications`; **C38** `GET
/me/drops`; **C39** `GET /me/notifications`; **C40** `POST /me/notifications/read`; **C41** `homeChecklistHidden`,
SMS reminders on by default (pending B22).

A9 ledger (B24) — **C42** LedgerEntry `group`, `reference`, `dropCode`, `productName`, `bidNumber`; **C43** `GET
/wallet/ledger?group=&q=`.

Across — **C45** deprecations (request 018; pending B18): `useFreeToken` (B18 makes it optional and ignored),
`paidWith: FREE_TOKEN` never sent, `freeTokens` on Me, Wallet and `you`, `tokenBids` and `tokenFaceValueSantim`
always 0, the compliance CSV's `free_tokens` rows always 0 (kept, not removed: a CSV consumer keeps its columns),
"used free tokens are given back" leaves the cancel texts; `share.text`; `maxDurationS`. **C46** the breaking items
(no spectators, JOIN_CLOSED, the bid log while LIVE, no hard stop, safer play off, postpone) and "B21 lands with
drop-frontend's V5". **C47** the CHANGELOG (§3 row 7). **C48** the marks and the drift tool (§2). **C49** 0.13.0,
golden unchanged. **C50** from B18 (§8): the `X-Server-Time` response header and `Access-Control-Expose-Headers:
Retry-After, X-Server-Time` in the conventions (marked B18 in a top-level `x-pending`, since a header convention has
no node of its own; drop-frontend's request 010).

## 5. Files

| File | Change |
|---|---|
| `contracts/openapi.yaml` | 0.13.0: §4, marked (§2) |
| `contracts/ws-events.schema.json` | `lobby`, `lobby.tick`, `paused`, `postponed`, `you`, `snapshot`, `phase`, the root description |
| `contracts/CHANGELOG.md` | 0.13.0 (§3 row 7), with the field → task list from the tool |
| `contracts/README.md` | the marks, the implemented view, how a task removes its marks (patch bump) |
| `tools/contract_marks.py` (new) | `implemented_view`, `marks`, the field → task CLI |
| `tools/contract_drift.py` | reads the marks; two new drift kinds |
| `tests/conftest.py` | `contract` = the view, `contract_full` = the file |
| `tests/unit/test_contract_marks.py` (new), `tests/contract/test_b17_v2_contract.py` (new) | §3 rows 1, 3, 6, 7 |
| `tests/meta/test_gates_catch_violations.py`, `tests/contract/test_routes_match_contract.py`, `test_contract_valid.py`, `tests/unit/live/test_messages.py`, `tests/contract/test_b08_ws_messages_match_schema.py` | read the view (§3 rows 2, 4, 5) |
| `app/entrypoints/api.py`, `tests/unit/test_api_surface.py` | the version string 0.13.0 (the only `app/` change) |
| `docs/tasks/README.md` | Next up (the lead's text) |

No migration (head stays `0012_public_log_support`), no new dependency, no golden change.

## 6. Conflicts between docs (listed, not resolved silently)

1. **TDD vs 0.13.0:** the funding gate and POSTPONED (§3.2, §5), `min_registrations` (§4), the hard-stop clamp
   (§5.1), spectators (§0 row 7, §6), login without an OTP (§2.1). The joint plan's owner decisions (O4, O5, O6, phone
   login) beat these sections; the plan schedules TDD v1.4 but no task owns it (D3). The TDD's header says v1.0 (with
   v1.1 changes), CLAUDE.md says v1.2, the plan cites v1.3.
2. **PRD:** the 30 s minimum reset (line 154; B26 changes it, A3 and O4 say 10 s), the T−30 funding gate (line 454,
   against O6), "zero sign-up, no OTP" (against phone login, ADR-018/B16).
3. **ADR amendments:** plan §7 amends ADR-016, 009, 003, 012 and 008; B17's spec drafts only the four new ADRs (D3).
4. **ADR count:** plan §5 has B17 drafting ADR-018–020; §7 and the spec say four (with ADR-021). Four.
5. **Sign-up's age field:** A2 has `isAdult | dob` and "403 AGE_RESTRICTED (if DOB)"; O9 chose the 18+ tick and B16
   sends `isAdult: true`. I follow O9: `isAdult: const true`, no `dob`, no AGE_RESTRICTED on sign-up.
6. **`/config topup`:** A1 has `topup {presetsSantim, defaultSantim, minSantim, stepSantim}`; §5 parks the top-up
   rules (minimum ETB 10, whole birr, presets) for phase 2 (D2).
7. **Requests vs Appendix A:** 011 (`productImage`, `deliveryPhoto` → A7's `imageSmall`, `imageMedium`,
   `deliveryPhotoUrl`), 009 (`Session.requiredConsentVersion` → `/config consent`), 005 (a heartbeat → the 2 s ping
   rule), 017 (`endedAt` required → optional until built). Appendix A is the later agreement; I use it and the
   CHANGELOG answers each request with what it got.
8. **CLAUDE.md rule 11:** plan §7 says its copy "Verified telebirr user" changes, but drop-backend's rule 11 has no
   such text (drop-frontend's rule 9 has). The CLAUDE.md wording (rules 5, 9, 11) is on your list, not made here.
   The WS `bidRow.phoneMask` description has the old copy and becomes "Verified · number hidden" (O15).
9. **Product fields for admins:** B19 says "admin create takes them" (category, image sizes), but products have no
   admin route today (seed only) and Appendix A defines none. 0.13.0 writes the product fields on responses only; B19
   adds an admin product route in an additive patch if it needs one (noted in the CHANGELOG as a gap for V14).

## 7. Decisions for the owner

- **D1 — the marks' form** (§2): `x-implemented: false` + `x-task` for additions, `x-unimplemented-values` for new
  enum values, `x-pending [{task, change}]` for rule changes, tightenings and removals (today's shape kept,
  deprecated where removed). Alternative: additions only, changes in prose ("from B2x"), nothing machine-readable for
  them. Recommended: the first; drop-frontend reads all three (told in the CHANGELOG's mini-app notes).
- **D2 — `/config topup`** (conflict 6): omit it until phase 2 (adding a key is a non-breaking patch; its rules are
  parked), or carry A1's shape as nullable, null while top-ups are off. Recommended: omit.
- **D3 — the ADR drafts and the doc amendments:** move ADR-018–021 to **B17a** (doc-only, `docs/decisions/`, its own
  session alongside: the numbers are fixed, so the contract can cite them), and let each implementing task amend the
  ADR and TDD/PRD sections it changes (B16: TDD §2.1, §11, PRD sign-up; B18: ADR-009; B20: ADR-012's live join,
  TDD §5.5; B21: TDD §6; B25: ADR-003, ADR-012, TDD §3.2; B26: ADR-008, ADR-012, TDD §5.1, PRD reset), while B17a
  also amends ADR-016 ("never, in any phase"). Alternative: keep the drafts in B17 (+1–1.5 h) and one doc task for
  every amendment and TDD v1.4. Recommended: B17a plus per-task amendments.
- **D4 — the conditions before real money** (ADR-018, ADR-021): only written down, decided again at phase 2; or
  enforced: staging and production refuse `PAID_BIDDING_ENABLED` / `TOPUP_ENABLED` at startup while safer play is
  off (B20 adds the guard; the demo's demo money doesn't need those flags in production, where TEST_CREDIT is refused
  anyway). The age-check condition can't be enforced until a real check exists (phase 2). Recommended: enforce the
  safer-play condition in production (rule 9's spirit: paid money never moves with protections off), write the age
  condition down.

## 8. My calls (technical; object at the gate if you disagree)

- **Postpone** is its own path, `POST /admin/drops/{dropId}/postpone {startAt}` (A3), not a fifth `{action}`: its
  body differs. B25 decides one or two admins; if two, it adds `approvalId` in a patch.
- **The share page** is prose in `GET /drops/{dropId}/share` and the info description, not a path: it isn't served
  under `/v1`, and the drift tool checks `/v1` only.
- **B18's items:** `X-Server-Time` and the CORS expose headers go in 0.13.0 (marked), because the client builds its
  clock offset on them. The tidy items (001's shared responses, 006's `base.type`) change no shape and stay in B18.
  `shortfallSantim` already has `minimum: 1`.
- **B16a's two admin routes** go in 0.13.0, marked, from B16a's spec (V14 builds on them).
- **`useFreeToken`** stays required in 0.13.0 (the server refuses a bid without it today); B18's patch makes it
  optional, which is not breaking for clients.
- **Request 019's question:** a late join is not in the public bid log or the day's root, like a join before the
  start: the chain covers bids only (TDD §8.1).
- `phoneMask`'s copy changes to "Verified · number hidden" (O15).

## 9. Backlog rows, gates, reviewers

- **Taken:** BACKLOG §4 "Answer every request by number in CHANGELOG 0.13.0" (§3 row 7).
- **Left:** the implementation rows of 001, 005, 006, 009, 010, 011, 012, 013, 017, 018, 019, 020 (their tasks);
  014 (phase 2) and 015 (P5), answered in the CHANGELOG; §3's safer-play row; B12a–c rows.
- **Gates:** `make verify` on AC power (contract drift, WS schema, the contract tests); no `make perf` (no bid path,
  engine, gateway, live or webhook code); no load or chaos; no new clock read (B13a); golden clean.
- **Reviewers** (after `make verify`, never alongside): contract-keeper (both files, CHANGELOG, marks, drift tool,
  breaking list, request answers); security-privacy (OTP, sign-up and session shapes, enumeration on otp/request and
  handles/check, the `Signup-Token` header, masks, public `/winners`, the share page without the sharer, nothing
  personal in `/config`). concurrency-clock is optional on the A4–A6 wording; I'll run it if time allows, since B20,
  B21 and B26 build what it says.

## 10. Risks

- **The view must strip exactly the marks:** a mark that hides a served field would let the tests pass on a wrong
  shape. `test_marks_only_on_markable_nodes` and the drift tool's "served and still marked" rule catch the obvious
  cases; the field-level tests of each later task catch the rest when it removes its marks.
- **The gateway's runtime validator** reads the full schema: a new *required* WS field would make it drop today's
  messages. Every new WS field is optional (§3 row 6).
- **Size:** ~80 marks and ~1,000 new contract lines; commits go section by section (marks + tooling first, then A1–A9,
  then the breaking text, then the CHANGELOG), so a stop leaves a coherent branch.
- **Clock wording:** without a hard stop, 0.13.0 promises no maximum length: every drop ends through the 0:10 "Last
  call" and at most 10 bids per player; a join at the deadline is decided under the lock on the database clock (O31).
- **Policy polarity:** the safer-play setting OFF disables protections, the opposite of rule 9's safe default (D4).
