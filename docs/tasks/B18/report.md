# B18 report — config, CORS, server time (part A)

**Branch:** `task/B18` from main `26f3677`. **Gate:** the owner's G1–G6, given up front through `/pm` (plan §1):
B18 split (this is part A; paid bids only is B18a), `SAFER_PLAY_ENABLED` off and read by `/config` only, the
default drop terms in settings, dev placeholders refused in deployments, an exact-origin CORS allowlist,
`X-Server-Time` from a cached database-clock offset. **Contract:** 0.13.0 → **0.13.1** (patch, nothing breaking).
**Golden:** unchanged. **Migration:** none. **New dependency:** none.

## What changed

- **`GET /config`** (`app/modules/client_config/`, new): the `Config` body from the process's settings and the
  `TOPUP_ENABLED` / `PAID_BIDDING_ENABLED` rows (the flags' 5 s cache), canonical JSON, a strong ETag (SHA-256,
  128 bits), `If-None-Match` → 304. Public: no session dependency, so an Authorization header is never read.
  `Cache-Control: public, max-age=60` and `Vary: Origin` on its 200 and 304 only (`no-store` on an error).
- **Settings** (`app/shared/config.py`, a B18 block): `SAFER_PLAY_ENABLED` (off), `CORS_ORIGINS`,
  `API_CLOCK_SYNC_S`, the terms and privacy URLs (am, en), `SUPPORT_CALLS_FROM`, `SUPPORT_CHAT_URL`, `WEB_HOST`,
  `SHARE_HOST`, `MIN_APP_BUILD`, the OTP numbers (B16 enforces them), `BID_DECISION_CEILING_MS` and
  `LIVE_MIN_PING_INTERVAL_MS` (B21 enforces them), the default drop terms (`DEFAULT_DROP_ENTRY_FEE_SANTIM`,
  `_LADDER_SANTIM`, `_PHASES` with kinds). Checked at start-up: the default terms pass today's ladder and phase
  guardrails without the safety stop and the kind rule; URLs are http(s) with a host and no userinfo; hosts are
  `host[:port]`; origins are exact lower-case `http(s)://host[:port]`; staging and production refuse http, an
  unset value, a local or private host (loopback, private, link-local or unspecified IP literals, `localhost`,
  `*.local`) in an origin, URL or host, a support number that isn't `+` and digits, and a share template that
  doesn't link to `WEB_HOST`. Every environment refuses an origin with its default port (`:443`, `:80`).
- **`X-Server-Time`** on every API answer: `ResponseHeadersMiddleware` (it replaces `NoStoreMiddleware`, one layer
  as before) adds it with the cache headers. It reads the gateway's `DbClock` (monotonic + the best sampled offset,
  the host clock until the first sample), which the API process now samples every `API_CLOCK_SYNC_S` (10 s) with
  `run_clock_sync` on one pooled connection. Only the process's own resources sample (`AppResources.sample_clock`);
  injected test resources don't, so statement-counting tests see no stray query. No file in `app/modules/live`
  changed (imported through its interface).
- **CORS:** Starlette's `CORSMiddleware`, added only when `CORS_ORIGINS` is set, inside the response headers and
  outside the guards, so every problem answer (401, a guard's 404, 422, 500, 503 with `Retry-After`) is readable
  cross-origin. GET, POST, PUT, PATCH, DELETE; `Authorization`, `Content-Type`, `Idempotency-Key`, `Signup-Token`;
  exposes `Retry-After, X-Server-Time`; no credentials; preflight max-age 600 s. The anonymous drop reads now send
  `Vary: Authorization, Origin`.
- **Core:** `core.schedule.validate_phases(…, None)` skips the three safety-stop rules (admin create unchanged: it
  passes an int); `PHASE_KINDS` and `validate_phase_kinds` (A3's rule, for B26 to wire into admin create);
  `core.text_rules` (new): `HANDLE_RULE` (O13) and `CLAIM_NAME_RULE` (O16), served by `/config`, patterns in
  `\uXXXX` ranges that Python's `re` and JavaScript's `u` flag read alike (pure ASCII in the JSON).
- **Contract 0.13.1:** B18's marks removed (`GET /config`, `Config`, `LocaleUrls`, `TextRule`, the root
  `x-pending`); the paid-bids-only marks re-tagged `B18a`; 001's shared responses (`Unauthenticated` on 23 user
  401s, `AdminUnauthenticated` on 14 admin 401s, `ConsentRequired` on 10 and `Forbidden` on 9 403s; the other
  403s stay inline); 006's `$defs/base.properties.type`; the server-time and CORS rule, the cached-answer caveat,
  the ingress caveat, `Vary`; `/config`'s description says where each value comes from. CHANGELOG 0.13.1.
- **Ingress:** `location = /v1/config` on the public template. **`.env.example`:** the new settings, and
  `CORS_ORIGINS=http://localhost:3000` for dev.
- **Tests that changed with it:** `test_b17_v2_contract.py` (C1 and C50 built, C27 and C45 now B18a; a "built"
  row also asserts no `x-task`), `test_b05_responses_match_contract.py` (`_listed_codes` reads a shared response's
  codes: the 401/403 code checks get stronger, not weaker), `test_schedule.py` (None is no safety stop),
  `test_drops_api.py` (`Vary`), `test_shared_basics.py` (deployments set the B18 values), `test_api_surface.py`
  and the app version (0.13.1).

## The values `/config` serves (for the owner to check, G3/G4)

| Key | Value | From |
|---|---|---|
| `defaultDrop.entryFeeSantim` | 1000 (ETB 10) | O42; `DEFAULT_DROP_ENTRY_FEE_SANTIM` |
| `defaultDrop.ladderSantim` | ETB 2, 3, 5, 8, 10, 15, 20, 25, 30, 40 | `core.fees.DEFAULT_LADDER_SANTIM` (PRD §4.2) |
| `defaultDrop.phases` | WARMUP 5:00 from 0 · HEATING 3:00 from 20 min · HOT 1:00 from 35 · FINAL 0:30 from 45 | `core.clock.DEFAULT_PHASES` (TDD §5.1) + kinds; "Last call" 0:10 from 60 comes with B26 |
| `defaultDrop.maxSpendSantim` | 16,800 (ETB 168) | entry + the ladder (`core.fees.max_spend`) |
| `flags` | otpLogin false (until B16), telebirrLogin false (`TELEBIRR_MODE=real` only), topup / paidBidding = the rows, saferPlay false | plan §6 conflict 5 |
| `money.demo` | true outside production | the database allows TEST_CREDIT exactly there |
| `consent` | `CONSENT_VERSION` (2026-11-19), terms and privacy URLs: dev placeholders `http://localhost:3000/legal/{terms,privacy}?lang={am,en}` | G4 |
| `support` | phone `SUPPORT_PHONE`, callsFrom `SUPPORT_CALLS_FROM` (both empty in dev), chatUrl null | G4 (see conflict 4) |
| `links` | webHost / shareHost `localhost:3000` in dev | G4 |
| `otp` | 6 digits, 300 s, resend after 60 s, 3 tries, 600 s lock, no voice | O10, O35 |
| `handle` | 3–16, A–Z/a–z or Ethiopic letters (one script), digits, `_`, starts with a letter, no 6-digit run | O13 (B16 also refuses taken and blocked) |
| `claimName` | 3–60, Latin or Ethiopic letters, spaces, `. ' -`, starts with a letter | O16 |
| `bid.decisionCeilingMs` / `live.minPingIntervalMs` | 3000 / 2000 | A1 (B21 enforces) |
| `minAppBuild` | 0 | G4 |

## Criteria ↔ evidence

_(filled in after the gates)_

## Deviations from the plan

- **CORS is a guarded subclass** (`GuardedCORSMiddleware`), not Starlette's middleware as it is: a preflight for a
  path a guard refuses goes on to the guard's 404 (security M1), so ADR-017's "404 to every admin path" holds for
  `OPTIONS` too.
- **`/config` serves the last flags it read** when they can't be read (security M4: they are display only); a
  process that never read them answers the 503. The body and its ETag are built once per flag pair.
- **Three more `x-pending` marks** in 0.13.1 (contract-keeper 7, 13): `Config.bid` (B21 enforces the ceiling),
  `Config.links.shareHost` (B23 serves the page), `Config.defaultDrop` (B26 adds "Last call").
- **`/drops/{dropId}/result` keeps its own 401** (optional bearer: "call without one"), so 23 user 401s, not 24,
  use `Unauthenticated`.
- **Tests:** an autouse fixture now clears the flags' 5 s process-wide cache before every test (contract-keeper
  MAJOR 1: `/config`'s answer depended on test order). `_listed_codes` reads a shared response's description.
- **`SUPPORT_PHONE` and `SUPPORT_CALLS_FROM` stay empty in dev** (G4's "placeholders" for them): a dev value would
  show in claim answers and SMS lines; deployments must set both, `+` and digits.

## Gates

_(filled in after the gates)_

## Reviews

All three on `67e11da`, before `make verify`; the fixes are `81d1539` and `650f71f`.

- **security-privacy:** no BLOCKER, no MAJOR, 7 MINOR. Fixed: M1 (preflights skipped the guards), M2 (local and
  private hosts, default ports, support numbers), M3 and M5 (the console reads `/config` from the public address;
  cross-origin revalidation is the browser cache's), M4 (last flags on a blip), M7 (the LAN origin for the phone
  demo), the nit on `/config`'s path match. Left: M6, CORS on the ingress's own answers → BACKLOG B12b. Re-read B17's
  `63ecf55` and `e93c3bb`: nothing wrong; two notes for later tasks (B16: route-specific redaction of verify's
  `code`, already a BACKLOG row; B25: postpone has no cap on how often or how far, the owner's call).
- **concurrency-clock:** no BLOCKER, no MAJOR, 9 MINOR, all fixed: never take the offset from a cached `/config`
  (contract), a test that the process's own resources sample, a time bound on a sample, `app.state.server_clock`
  gone, the 304's `X-Server-Time` tested, the sampler task inside the lifespan's `try`, `asyncio.wait` instead of
  swallowing `CancelledError`, the warm-up uses the clock statement (one timed round trip), a property pinning
  `validate_phases(…, None)` to the int mode. Confirmed: display only, no query per answer, no lock, admin create
  unchanged, and the sampler can't hurt the bid path (one waiter, holds nothing; on the app pool on purpose).
- **contract-keeper:** no BLOCKER, 4 MAJOR, 9 MINOR. Fixed: the test-order dependency on the flags' cache, `/result`'s
  optional-bearer 401, the consent advice (compare with the shown text's version), the admin form's advice until
  B26 and B25; the claim-name hyphen (the `v` flag), `telebirrLogin`'s text, the three marks, the body built once,
  the dev origins, four text fixes; B17: ajv `strict` needs the four mark keywords registered (CHANGELOG), and
  `handleChangeableAt`'s prose said B16 (B22). Checked: 0.13.1 is a patch; openapi-typescript 7.13.0 reads `$ref`
  with a sibling `description`; 006 compiles under the frontend's ajv.
- **Re-reads of the fixes:** _(below)_

## Follow-ups

_(filled in at close)_
