# B18 plan — config, CORS, server time (part A)

**auto-approved** (chain mode, `/pm`, 25 Nov 2026). The owner answered the gate up front (G1–G6, below); the spec
has no D-decisions. The spec had no acceptance criteria: this plan writes them (§2).

## 1. The gate (the owner, 25 Nov 2026, through `/pm`)

| # | Answer | What it means here |
|---|---|---|
| G1 | **Split.** B18 = `GET /config`, CORS, `X-Server-Time`, the 001/006 tidy, B17's drift-CLI exit-code test, contract 0.13.1, no migration. B18a = paid bids only (request 018), 0.13.2, `make perf AB=main`, ledger-money + contract-keeper; CLAUDE.md rule 9's wording moves to B18a | B18a's spec is written at this task's close (project-lead mode close). The free-token marks are re-tagged `B18` → `B18a` in 0.13.1 |
| G2 | `SAFER_PLAY_ENABLED` setting, default off; only `/config` reads it (`flags.saferPlay`). B20 wires join, bid and the production guard | A server setting, not a `feature_flags` row (ADR-021's "one server setting") |
| G3 | Default drop terms in settings, a kind per phase, today's PRD/TDD values (entry ETB 10 per O42, today's ladder, phases, max spend), validated at start-up with today's guardrails minus the hard-stop/duration check; the report lists the values | 4 phases WARMUP, HEATING, HOT, FINAL (today's `DEFAULT_PHASES`). LAST (0:10) needs B26's 10 s minimum, so it isn't a default until B26. `validate_phases` takes `max_duration_s=None` to skip the duration rules |
| G4 | Dev placeholders in settings for the consent version, terms/privacy URLs (am, en), support phone/hours/chat URL, web and share hosts, `minAppBuild`, validated at start-up; real values set per deployment before the pilot | Staging and production refuse a placeholder (unset, or http). "hours" is read as `support.callsFrom` (§6, conflict 4) |
| G5 | CORS: exact-origin allowlist from settings, empty by default; dev adds the frontend's local origin; no wildcard, no credentials | `CORS_ORIGINS`, comma-separated. Empty → no CORS middleware at all |
| G6 | `X-Server-Time` = the same database-clock estimate as WS `serverTime`, from a cached offset, no query per response; never a deadline | The API process runs the gateway's `DbClock` + `run_clock_sync` (imported through `modules/live`'s interface; no file in `app/modules/live` changes) |

## 2. Acceptance criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| AC1 | `GET /config` answers 200 with a body valid against `Config` (the implemented view of 0.13.1), times none, nothing personal. Values: `flags.topup` / `paidBidding` = the `TOPUP_ENABLED` / `PAID_BIDDING_ENABLED` rows (5 s cache), `saferPlay` = `SAFER_PLAY_ENABLED`, `otpLogin` false (B16 sets it), `telebirrLogin` = `TELEBIRR_MODE=real`; `money.demo` = not production (where the database allows TEST_CREDIT); `consent` from settings; `defaultDrop` from settings with `maxSpendSantim` = `core.fees.max_spend` | `tests/contract/test_b18_responses_match_contract.py::test_config_matches_contract`; `tests/integration/test_config_api.py::test_config_reads_settings_and_flags`, `::test_flags_follow_the_table`; `tests/unit/test_client_config.py::test_body_from_settings` |
| AC2 | Caching: `Cache-Control: public, max-age=60`, a strong `ETag`, `Vary: Origin`; `If-None-Match` with that tag (or `*`, or a list holding it, weak or strong) → 304, no body, same `ETag`; another tag → 200. An `Authorization` header changes nothing (an invalid token too: no 401) | `test_config_api.py::test_cache_headers_and_etag`, `::test_if_none_match`, `::test_authorization_is_ignored` |
| AC3 | Start-up validation (G3, G4): the default terms pass `core.fees.validate_ladder_santim` and `core.schedule.validate_phases(…, None)` and the kind rule (in order, each at most once, last FINAL or LAST); any break refuses `Settings`. URLs are http(s) with a host; hosts are `host[:port]`; staging and production refuse unset or http consent/terms/privacy/chat URLs, unset hosts, an empty support phone or callsFrom, and a share template whose host isn't `webHost` | `tests/unit/core/test_schedule.py::test_phases_without_a_safety_stop`, `::test_phase_kinds`; `tests/unit/test_client_config.py::test_settings_refuse_*` (one per rule), `::test_production_refuses_placeholders` |
| AC4 | CORS (G5): an allowlisted origin gets `Access-Control-Allow-Origin: <origin>`, `Access-Control-Expose-Headers: Retry-After, X-Server-Time`, `Vary: Origin`, no `Allow-Credentials`; its preflight allows GET, POST, PUT, PATCH, DELETE and `Authorization`, `Content-Type`, `Idempotency-Key`, `Signup-Token`; another origin gets no `Allow-Origin` (preflight 400). Problem answers carry them too (401, a guard's 404, 422, 429 with `Retry-After`, 500). Empty allowlist (the default) → no CORS header at all. Settings refuse `*`, `null`, a path, a trailing slash, upper case, userinfo, a non-http(s) scheme; staging and production refuse http | `tests/unit/test_api_headers.py::test_cors_allowlisted_origin`, `::test_cors_preflight`, `::test_cors_other_origin`, `::test_cors_on_problem_answers`, `::test_no_cors_by_default`; `test_client_config.py::test_cors_origins_refused` |
| AC5 | `X-Server-Time` (G6) on every API answer (2xx, 304, 4xx from the guards and the routes, 500, a CORS preflight, `/healthz`): epoch ms, `DbClock.now_ms()` (monotonic + best offset; the host clock until the first sample). The API process samples the DB clock every `API_CLOCK_SYNC_S` (default 10 s) on its own pooled connection, outside any request's transaction, and no answer runs a query for it | `test_api_headers.py::test_server_time_on_every_answer`, `::test_server_time_follows_the_db_clock_estimate` (injected wall/mono and a sample: B13a needs no entry); `tests/integration/test_config_api.py::test_the_api_samples_the_db_clock`, `::test_no_query_per_answer` |
| AC6 | Contract 0.13.1: B18's marks gone (`GET /config`, `Config`, `LocaleUrls`, `TextRule`, the root `x-pending`); the paid-bids-only marks re-tagged `B18a`; 001 shared `Unauthenticated` (401) and `ConsentRequired` / `Forbidden` (403) responses on every operation they fit; 006 `$defs/base.properties.type`; CHANGELOG 0.13.1; `app.version` 0.13.1; drift OK | `tests/contract/test_b17_v2_contract.py` (rows C1, C27, C45, C50 changed), `::test_changelog_lists_every_mark`; `tests/contract/test_b18_responses_match_contract.py::test_shared_auth_responses`, `::test_ws_base_declares_type`; `test_contract_valid.py::test_app_version_matches_contract`; `make openapi` |
| AC7 | The drift CLI exits 1 on B17's two new drift kinds (a marked operation that's served, a declared unmarked one that isn't), 0 on the real contract | `tests/unit/test_contract_drift_cli.py::test_cli_exit_codes` |
| AC8 | The public ingress serves `GET /v1/config` (ADR-017's allowlist) | `tests/ingress/test_ingress.py` (the routed list) |
| AC9 | `SAFER_PLAY_ENABLED` exists, off by default, read by `/config` only | `test_client_config.py::test_safer_play_is_off_by_default`; a grep in `::test_only_config_reads_safer_play` |

## 3. Design

- **`app/modules/client_config/`** (new; "what the app reads at boot"): `service.build_static(settings)` builds every
  part but the DB flags once per process; `router.py` `GET /config` reads the two flags with
  `flags.is_enabled_cached` (display only), serialises with sorted keys, `ETag = "<sha256 hex[:32]>"`, answers
  304 on a match. `security: []`, no session dependency: the `Authorization` header is never read.
- **`app/core/text_rules.py`** (new, pure): `HANDLE_RULE` (3–16, ASCII Latin or Ethiopic letters, one script per
  name, digits, `_`, starts with a letter, no run of 6+ digits; O13) and `CLAIM_NAME_RULE` (3–60, Latin or
  Ethiopic letters, spaces, `. ' -`, starts with a letter; O16) as `(min, max, pattern)`. The patterns use
  `\uXXXX` ranges, not `\p{…}`, so Python's `re` and JavaScript's `u` flag read them the same. B16 enforces the
  handle rule with it (plus uniqueness and the blocked words), B23 the claim name. Unit tests with examples.
- **`app/core/schedule.py`**: `validate_phases(phases, max_duration_s: int | None)` — None skips the three
  duration rules (G3; B26 passes None everywhere). `PHASE_KINDS` and `validate_phase_kinds(kinds)` (A3's rule;
  B26 wires it into admin create). Tests first.
- **`app/shared/config.py`**: `safer_play_enabled`, `cors_origins`, `api_clock_sync_s`, the terms/privacy URLs
  (am, en), `support_calls_from`, `support_chat_url`, `web_host`, `share_host`, `min_app_build`, the OTP numbers
  (`otp_code_ttl_s` 300, `otp_resend_after_s` 60, `otp_max_tries` 3, `otp_lockout_s` 600: B16 enforces them),
  `bid_decision_ceiling_ms` 3000 and `live_min_ping_interval_ms` 2000 (B21 enforces them), and the default drop
  terms (`default_drop_entry_fee_santim` 1000, `default_drop_ladder_santim`, `default_drop_phases` with kinds).
  Validators per AC3/AC4. `consent_version` and `support_phone` exist already.
- **`app/entrypoints/api.py`**: `NoStoreMiddleware` becomes `ResponseHeadersMiddleware` (one layer, as today):
  the cache headers plus `X-Server-Time` on every HTTP answer; `/config` gets `public, max-age=60` and `Vary:
  Origin`, the anonymous drop reads `Vary: Authorization, Origin`. Starlette's `CORSMiddleware` sits inside it and
  outside the guards (their 404s are readable), only when `CORS_ORIGINS` is set. The lifespan runs
  `run_clock_sync` on the app engine when the resources are the process's own (`AppResources.sample_clock`; tests
  that inject resources keep the host clock unless they ask for it, so statement-counting tests see no stray
  query). Version 0.13.1.
- **Ingress**: `location = /v1/config` in `drop-public.conf.template`.
- **No migration. No golden change. No new dependency.**

## 4. Contract 0.13.1 (first, before code)

- Remove B18's marks: `GET /config` (op), `Config`, `LocaleUrls`, `TextRule`; the root `x-pending` B18 entry.
- Re-tag to `B18a`: the `x-pending` on `POST /drops/{dropId}/bids`, `Me.freeTokens`, `BidRequest.useFreeToken`,
  `BidAccepted.paidWith`, `Wallet.freeTokens`, `AdminDropReport.tokenBids` / `.tokenFaceValueSantim`, WS
  `you.freeTokens`.
- 001: `components/responses` gains `Unauthenticated` (401 UNAUTHENTICATED, user operations: refresh, then retry
  once), `AdminUnauthenticated` (401 on `adminBearer` routes), `ConsentRequired` (403 CONSENT_REQUIRED | FORBIDDEN,
  the consent-gated writes) and `Forbidden` (403 FORBIDDEN, account suspended or closed). Each operation whose
  inline 401/403 says exactly that references it; the others (403s naming other codes, e.g. admin roles) stay
  inline. Documentation only: same status, same schema.
- 006: `$defs/base.properties.type: {type: string}`.
- `info.description`: "every response from the API carries `X-Server-Time`"; the ingress's own answers carry no
  `X-Server-Time` and no CORS headers (§6, conflict 2); an answer served from a cache (`/config` for 60 s) has an
  old time: take the offset from a fresh answer. `Vary: Authorization, Origin` on the drop reads, `Vary: Origin`
  on `/config`. `/config`'s description: which values come from where (`otpLogin` false until B16).
- CHANGELOG 0.13.1 (mini-app and admin notes, the marks retired, requests 001, 006, 009, 010 answered, B18a's
  marks listed). Frontend: sync 0.13.1; `/config` is live; `X-Server-Time` and `Retry-After` readable
  cross-origin; the WS schema test can turn `strictRequired` back on.

## 5. Backlog rows taken, gates, panel (project-lead scope brief)

- Taken (BACKLOG §4 B18): 001, 006, 009, 010, the drift-CLI exit-code test. Left: 018 → B18a. §1's B17 row: the
  contract-keeper and security-privacy reviews also re-read B17's `63ecf55` and `e93c3bb`, then the row closes.
- Gates: `make verify` (one run, final commit); **`make perf AB=main`** (the lead's call: the header and CORS
  middlewares sit in front of the bid route and the webhook, and the API now runs the gateway's `DbClock`);
  no load or chaos.
- Panel: contract-keeper (0.13.1, marks, 001/006, CHANGELOG, + B17's two commits), security-privacy (CORS
  allowlist, nothing personal in `/config`, placeholders refused outside dev, + B17's two commits),
  concurrency-clock (the API's DB-clock sampler is display only, never a deadline; pool use). No ledger-money (no
  money path).

## 6. Conflicts between docs, and how each is settled (none left open)

1. **Default phases: 4 or 5?** The contract's `Phase.kind` text and joint plan O18 give five defaults with "Last
   call 0:10 from 60"; today's guardrail (`MIN_RESET_S` = 30) refuses 0:10, and G3 says today's values and
   guardrails. **Settled by G3:** four phases until B26 lowers the minimum and adds LAST.
2. **"Every response carries `X-Server-Time`" vs the ingress's own answers** (nginx's 400/403/404/413/429 can't
   know the DB clock, and carry no CORS headers, so a cross-origin browser can't read the ingress's 429
   `Retry-After`). **Settled in the contract text:** "every response from the API"; the ingress's own answers say
   what they lack. Giving nginx the same allowlist for its own answers goes to BACKLOG §4 B12b (ingress hardening);
   the phone demo runs on `make dev`, without nginx. The owner sees this in the report.
3. **`X-Server-Time` on cacheable answers** (`/config` is cached 60 s): a sentence in the contract (§4).
4. **G4's "support hours" vs the contract's `support.callsFrom`** ("The number the call desk calls from";
   drop-frontend's F32 shows it as "Calls come from"). There is no hours field in 0.13.0. **Read as `callsFrom`,
   a phone number**, as the contract says; the owner sees it in the report.
5. **`/config` values the gate didn't name** (lead's (a), (b)): `otpLogin` false until B16 builds the phone login
   (true would send the app to routes that answer 404); `telebirrLogin` = `TELEBIRR_MODE=real` (phase 2), so false
   in phase 1 while the dev mock keeps working for today's app; `money.demo` = not production (the database
   allows TEST_CREDIT exactly there). Derived from existing rules, no new switch.
6. **B18a, not here:** the spec's "the admin flags route refuses `FREE_TOKENS_ENABLED`" — no admin flags route
   exists (`feature_flags` is written by the migrator only). B18a's spec must say what "refuses" means.

## 7. Risks

- CORS inside the guards would hide their problem bodies: it sits outside them (AC4 tests a guard's 404).
- A cached `/config` without `Vary: Origin` could hand one origin's `Allow-Origin` to another: `Vary: Origin` always.
- `/config` serves rules the server doesn't enforce yet (OTP, handle, claim name, the bid ceiling, the ping rule):
  each lives in one place (settings or `core.text_rules`) that B16, B21 and B23 enforce, so the two can't drift.
- Timing: one header per answer in the existing middleware (no new layer), CORS only when configured; `make perf
  AB=main` measures it.
- The DB-clock sampler: a short query every 10 s per API process, outside any request's transaction; a failure keeps the
  last estimate and logs; display only (rule 2).

## 8. Files

`contracts/openapi.yaml`, `contracts/ws-events.schema.json`, `contracts/CHANGELOG.md`; `app/core/schedule.py`,
`app/core/text_rules.py` (new), `app/core/README.md`; `app/shared/config.py`; `app/modules/client_config/` (new:
`__init__.py`, `interface.py`, `router.py`, `service.py`, `README.md`); `app/entrypoints/api.py`;
`infra/deploy/nginx/templates/drop-public.conf.template`; `.env.example`; tests as in §2, plus
`tests/contract/test_b17_v2_contract.py` rows and the version checks.
