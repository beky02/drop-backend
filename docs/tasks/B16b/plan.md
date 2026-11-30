# B16b plan: the AfroMessage SMS adapter (part 1)

**Auto-approved.** The owner's standing approval (27 Nov 2026, "Yeah lets accept there recommendations"): the
recommended answers below are taken without waiting. Started by /pm in chain mode, 30 Nov 2026, on `task/B16b`
from main `3b4d352` (contract 0.13.28, head 0020). The owner said "Start B16b" on 30 Nov 2026.

**Scope (project-lead, 30 Nov 2026):** M, part 1 only. The send path, the settings and their guards,
`otp_login_served`, `maybe_sent`, the global hourly budget, the status lookup (for the owner's check and a later
callback), the owner's test-send tool, docs. **Part 2, the delivery callback route** (a new public route, so a
contract change; an ingress line; somewhere to keep delivery state, probably a migration) splits to a new task,
**B16f**, because nothing reads delivery state today and it would collide with B22e's 0.13.29 and 0021.

**No contract change, no migration, no golden change, no perf path** (`app/entrypoints/api.py` stays untouched:
`build_sms(settings)` keeps its signature and the adapter owns its budget's Redis client). No new dependency:
`httpx` and `redis` are in the lock; tests use `httpx.MockTransport`.

## 1. What AfroMessage's API is (the docs' word, read by /pm on 30 Nov 2026; not verified behaviour)
- `POST https://api.afromessage.com/api/send`, `Authorization: Bearer <token>`, JSON `{to, message, sender?,
  from?, callback?, template?}`. `sender` empty → the default sender "AfroMessage", "only if beta testing".
- Reply `{acknowledge: "success"|…, response: {status, message_id, message, to}}`; failures show a sample only.
- `GET /api/status?id=<message_id>` → `{messageId, cost, parts, status, description}`, 30 a minute, then blocked
  for 2 minutes. The callback is a GET, tried once, unsigned.
- Not used: `/api/challenge`, `/api/verify` (our server makes and checks its codes, B16), `/api/bulk_send`,
  `/api/balance`.

## 2. Criteria → tests

The spec has no Criteria section; these are the lead's draft, made exact.

| # | Criterion | Test(s) |
|---|---|---|
| 1 | `AfroMessageSms.send_sms` sends one `POST /api/send` with `Authorization: Bearer <token>` and a JSON body `{to, message}` plus `sender` and `from` only when set; never `callback` or `template`; nothing personal in the URL; returns `afromessage:<message_id>` | `tests/unit/adapters/test_afromessage.py::test_send_posts_json_with_the_bearer_token`, `::test_sender_and_identifier_only_when_set` |
| 2 | `maybe_sent`: success with an id → the id; `acknowledge` not "success", or a 4xx → refused, `maybe_sent=False`; never reached (connect error, connect timeout, pool timeout) → `False`; a read/write timeout, a dropped answer, the total deadline, a 5xx, a 2xx that isn't JSON, has no `acknowledge` or has "success" without a usable id → `maybe_sent=True` | `::test_failures_map_to_maybe_sent` (parametrized, 14 rows) |
| 3 | No number, code or token in an exception, its cause or context, or a log line, even when the provider's answer echoes them; the token is a `SecretStr` (hidden in `repr`, `str` and `model_dump`) | `::test_failures_carry_nothing_personal`, `::test_logs_carry_nothing_personal`, `tests/unit/auth/test_phone_login_settings.py::test_afromessage_token_is_hidden` |
| 4 | **The budget:** before any HTTP call, a global hourly window per class (login codes; everything else) on Redis (`RateLimiter`, subject `all`); spent → `SmsUnavailable(maybe_sent=False)` with no request made, so a code is voided and uncounted and the OTP request answers its 503; one warning per class per spell, without a number | `::test_budget_refuses_before_any_request`, `::test_budget_classes_are_separate`, `::test_budget_warns_once_per_spell` |
| 5 | **The status lookup** (`delivery_status`): `GET /api/status?id=…` with the token, parsed to `{status, parts}`; at most 25 a minute from this process and none for 2 minutes after a 429, refused without a request; fixed errors | `::test_status_lookup_reads_the_answer`, `::test_status_lookup_stays_under_the_limit`, `::test_status_lookup_backs_off_after_429`, `::test_status_lookup_failures_are_fixed` |
| 6 | **Settings:** `SMS_MODE` is `sink` or `afromessage` (the `gateway` placeholder is gone); with `afromessage`, anywhere: a token, both budgets; staging and production: an https `AFROMESSAGE_BASE_URL`; production: `afromessage` and a sender name. With the sink none is needed | `tests/unit/auth/test_phone_login_settings.py::test_afromessage_needs_a_token_and_budgets`, `::test_afromessage_base_url_is_https_when_deployed`, `::test_production_needs_a_sender_name`, `::test_staging_may_use_the_beta_sender`, `tests/unit/test_shared_basics.py` (production env now `afromessage`) |
| 7 | `otp_login_served` and `flags.otpLogin`: dev and test always (when enabled); staging and production only with `afromessage` | `test_phone_login_settings.py::test_phone_login_needs_a_real_sms_provider_when_deployed`, `tests/unit/test_client_config.py::test_otp_login_follows_otp_login_served` (matrices: `gateway` → `afromessage`) |
| 8 | `build_sms`: the sink, or AfroMessage with its budget | `tests/unit/adapters/test_sms_push_adapters.py::test_builders_follow_the_settings` |
| 9 | **The owner's test send** (`make sms-test`, `tools/sms_test.py`): reads the token from the environment (`.env`), asks for the number without echo, shows it masked, sends only after a typed `y`; prints the message id and, with `--status-after`, one status lookup; never the full number or the token; refuses without a token or a confirmation and sends nothing | `tests/unit/test_sms_test_tool.py` (5 tests, `MockTransport`; nothing is ever sent for real) |
| 10 | Templates: the code SMS is at most 70 characters in every locale (UCS-2) and ends `@<webHost> #<code>` | built by B16: `tests/unit/core/test_otp.py::test_sms_ends_with_the_webotp_line`, `::test_sms_refuses_a_text_over_70`, `test_phone_login_settings.py::test_web_host_must_fit_the_code_sms` (D7: the notices) |
| 11 | Docs: ADR-018 "As built (B16b)", `app/adapters/sms/README.md`, `SmsPort` docstring, TDD §2.4 and §11.4, `docs/telebirr.md` Q10, `docs/sms-providers.md`, `app/modules/auth/README.md`, `.env.example` (lines without values), the spec's reworded lines | review |

## 3. Decisions (recommended answers, taken under the standing approval)

- **D1. `SMS_MODE=afromessage`; the `gateway` placeholder goes.** ADR-018 D2 names AfroMessage; a placeholder
  that always fails made `flags.otpLogin` true in production while no code could be sent. A future provider is a
  new mode beside it (swappable behind `SmsPort`). A `.env` still saying `gateway` fails at start-up, loudly.
- **D2. No retry inside `send_sms`.** A retry after an unclear answer can send a second code and bill twice; a
  retry after a connect failure saves the user one tap. The user's resend retries a code (B16); the worker retries
  notices.
- **D3. The 5xx answer is `maybe_sent=True`.** It isn't a refusal: the provider may have sent before failing.
  The code stays live and counted, so a provider in trouble can't be used to send codes past the caps; the
  resend wait is lifted as before.
- **D4. The budget: two hourly windows in the adapter, login codes and everything else, both numbers the
  owner's.** `SMS_HOURLY_BUDGET_LOGIN` and `SMS_HOURLY_BUDGET_NOTICES` have no default and are required with
  `afromessage`, so no number of paid SMS is chosen by the code (money policy is the owner's). Separate windows
  keep a T−15 reminder burst (B22e's `sms_reminders` default on) from locking logins out. On Redis through
  `RateLimiter` (fixed windows from the first hit; Redis down → this process's memory, so N processes allow up to
  N× for that spell, as every limit does: ADR-011). The class is read from `purpose`: `OTP_LOGIN` (now
  `core.otp.SMS_PURPOSE`) is a login code. *Not chosen:* counting `otp_sends` in the request's transaction
  (exact, but codes only, and the worker's notices would need an index, so a migration).
- **D5. No callback is sent (part 2 is B16f).** Without one there is nothing unsigned to trust. The status
  lookup is built now (the owner's check reads it, B16f's callback will confirm by it), limited to 25 a minute in
  each process (a margin under 30) and silent for 2 minutes after a 429. It returns `status` and `parts` only:
  `cost` (ETB, a decimal) is not read, so no money arithmetic enters (rule 1); `description` is not returned.
- **D6. The token comes from the environment as a `SecretStr`** (the secret store injects it, as it does
  `AUTH_HASH_SECRET`); required with `afromessage` everywhere, since no send works without it. The sender name
  may stay empty or `AfroMessage` outside production (AfroMessage's beta default: the owner's test setting, 30
  Nov 2026, via /pm), never in production; `AfroMessage` is sent as no `sender` (the docs' form of the default). The identifier (`from`)
  may stay empty everywhere (the default identifier). `AFROMESSAGE_BASE_URL` defaults to
  `https://api.afromessage.com`, https in staging and production (the token never in the clear).
- **D7. Notice templates stay as they are.** The spec's "≤ 70 characters in Amharic" holds for the code SMS
  (B16 enforces it). The notices' Amharic copy (B10, B22c) is 9–65 characters before the product name, so most
  go out as 2 parts with a real name (billed per part); shortening them is copy work for the owner and
  drop-frontend (M6, BACKLOG §3's copy row), recorded as a follow-up with the numbers (§7).
- **D8. Duplicates from the worker are accepted.** The worker retries a notice on any failure, a maybe-sent
  timeout included, so a reminder can rarely arrive twice; a missed result notice would be worse. A follow-up
  row, if the owner wants it changed.
- **D9. The owner's test send** is `make sms-test [LOCALE=en|am|om] [STATUS_AFTER=s]`: a sample code SMS
  (`core.otp.sms_text`, a random code that logs nobody in) with the AfroMessage settings from `.env`, whatever
  `SMS_MODE` says, so `make dev` keeps the sink. Interactive only (no `--yes`): it can't send from a script.

## 4. Where `otp_login_served` and the guards stand

| | Before B16b | After B16b |
|---|---|---|
| dev, test | served (sink) | served (sink; `afromessage` possible with a token and budgets) |
| staging, sink | not served (404, `otpLogin` false) | the same |
| staging, real provider | `gateway`: served, every code 503 | `afromessage`: served, codes sent (token, budgets, https; beta sender allowed) |
| production | `gateway` required: `otpLogin` true, no code sendable | `afromessage` required with token, sender, budgets, https |

BACKLOG §4's row 4 is done in code; a staging phone demo still waits for the owner's token and sender (§2).

## 5. Files
- **Add:** `app/adapters/sms/afromessage.py` (adapter + status lookup), `app/adapters/sms/budget.py` (the
  windows), `tools/sms_test.py`, `tests/unit/adapters/test_afromessage.py`, `tests/unit/test_sms_test_tool.py`.
- **Change:** `app/adapters/sms/__init__.py` (`build_sms`), `app/shared/config.py` (settings, guards,
  `otp_login_served`), `app/shared/ports.py` (docstrings), `app/core/otp.py` (`SMS_PURPOSE`),
  `app/modules/auth/otp.py` (imports it), `app/entrypoints/worker.py` (the placeholder's warning goes),
  `Makefile` (`sms-test`), `.env.example`, the three test files of criteria 6–8, docs (criterion 11).
- **Delete:** `app/adapters/sms/gateway.py` (D1).
- **Shared with B22e:** none of its files. `app/shared/config.py` and `.env.example` are shared ground: small
  hunks, told to /pm.

## 6. Doc conflicts (listed, each with the answer taken)
1. The spec's "Retries through the notifications worker" (and the joint plan's §5 row) vs ADR-018 D3 and "As
   built" 2: the code SMS never enters a job. **Answer:** BACKLOG §4 row 1's rewording, applied to the spec.
2. TDD §2.4 ("an approved Ethio Telecom SMS gateway (short code)"), §11.4 item 6, `docs/telebirr.md` Q10, the
   `SmsPort` docstring and the adapter README vs ADR-018 D2 (AfroMessage first). **Answer:** ADR-018 wins (it is
   newer and accepted); those lines are rewritten to it.
3. The spec's Gates say `make verify`; B13b says `make gate`; the owner (27 Nov 2026): no gate, perf or verify
   for now. **Answer:** the owner's word; `make gate` owed (§7).
4. BACKLOG §4 row 4 says the spec names the staging demo under Blocks; it has no such line. **Answer:** the spec
   gets "**Blocks:** a staging or hosted phone demo".

## 7. Gates, review, owed
- **Run:** `make check`; the new and changed test files with `-o faulthandler_timeout=600`, output to a file.
- **Owed (§3 at close):** `make gate` (the owner's word); the owner's real test send (`make sms-test`, one per
  locale, the `+2519…`/`+2517…` `to` format and delivery confirmed) before a hosted phone demo.
- **Review:** security-privacy (the spec). No ledger-money (no cost or balance is read), no concurrency-clock (no
  lock, no deadline), no contract-keeper (no contract change).
- **Timing (B13a):** no real-clock test: timeouts are raised by the mock transport; the status limit and the
  budget take an injected clock.

## 8. Risks
- **The API's details are the docs' word:** the `to` format, the failure body, whether a 2xx can carry
  `acknowledge` "error", Safaricom (+2517) delivery. The adapter fails safe on anything unexpected (criterion 2)
  and the owner's test send checks the rest.
- **The budget's fallback:** with Redis down, each process counts alone (N×) for that spell.
- **The token's lifetime** is unknown (the docs say nothing on expiry or revocation): a revoked token shows as
  refusals (`sms.afromessage_failed reason=REFUSED http_status=401`), so a code is voided and the user gets 503.

## 9. Owner asks (none blocks the build)
- The AfroMessage token (after verification) and the approved sender name, into the secret store and `.env`.
- The two hourly budgets (`SMS_HOURLY_BUDGET_LOGIN`, `_NOTICES`), set with them: the plan's daily cap is the
  ceiling AfroMessage enforces anyway (`docs/sms-providers.md`).
- The Amharic and Afaan Oromo code SMS and the Amharic notices (BACKLOG §3's copy row), before non-English sends.

## 10. After the security-privacy review (30 Nov 2026; the standing approval's recommended answers)
- **M1** (one source spends the login window → nobody gets a code): an alert (Sentry, once per spell) and the
  residual recorded (ADR-018 "As built · B16b", the adapter README). AfroMessage's daily plan cap does the same
  without B16b. **The real fix, a share of the window per source network, is the owner's call** (it trades against
  carrier NAT): a BACKLOG row, before launch.
- **m1:** only `acknowledge` "error", "fail", "failed", "failure" refuse; any other word is unclear (maybe sent).
  **D8 is replaced:** the worker FAILs a maybe-sent SMS notice at once (`MAYBE_SENT`) instead of retrying it, so
  a misread answer can't bill a notice `MAX_TRIES` times (`app/modules/notifications/service.py`). The adapter's
  deadline is 0.8 × `NOTIFY_SEND_TIMEOUT_S`, inside the worker's own `wait_for`, so its answer is the one seen.
- **m2:** a send that surely never went out is given back to its window (`RateLimiter.release`, a new method in
  `app/shared/ratelimit.py`: **a perf-path file**, so `make perf AB=main` joins the owed gate; nothing on a hot
  path calls it), and a spent window's 503 carries its rest as `Retry-After` (`SmsUnavailable.retry_after_s`;
  the contract already says "ask again after `Retry-After`").
- **m3, m4:** `AFROMESSAGE_BASE_URL` is https everywhere but to a mock on this host, and exactly
  `https://api.afromessage.com` in staging and production.
- **NITs:** 1 (no httpx exception kept as the context), 2 (the pool wait ≤ 2 s, under the deadline), 3 (2× at a
  window's edge, documented), 6 (the tool's wording), 7 (whitespace in the base URL) fixed; 4 (one notices window),
  5 (the status limit per process: B16f's spec), 8 (Sentry's trace headers to third parties, app-wide and older)
  left as rows.
- **Tests added:** `tests/unit/test_ratelimit.py` (release, 4), `tests/integration/test_sms_budget_redis.py`
  (the budget shared and given back on a real Redis), `tests/integration/test_notifications.py::
  test_a_maybe_sent_sms_is_never_sent_again`, `tests/integration/test_otp_api.py::
  test_a_spent_sms_budget_answers_its_wait`, and rows in `test_afromessage.py` and `test_phone_login_settings.py`.
