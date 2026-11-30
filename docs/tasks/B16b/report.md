# B16b report — part 1: the AfroMessage adapter

`task/B16b` from main `3b4d352`, 30 Nov 2026, chain mode (/pm), the owner's standing approval (27 Nov 2026) for the
plan's recommended answers. **No contract change** (0.13.28 stays), **no migration** (head 0020), **no golden
change**, **no perf path** (`app/entrypoints/api.py` untouched). No new dependency. **No real SMS was sent**, and no
token or `.env` was read.

## 1. What changed
- **`SMS_MODE=afromessage`** (`app/adapters/sms/afromessage.py`, `AfroMessageSms`) replaces the `gateway`
  placeholder (deleted). One `POST /api/send`, `Authorization: Bearer <AFROMESSAGE_TOKEN>`, JSON `{to, message}`
  plus `sender` and `from` when set; no `callback`, no `template`; no redirect followed; a total deadline
  (`NOTIFY_SEND_TIMEOUT_S`). Returns `afromessage:<message_id>`. No retry inside `send_sms` (plan D2).
- **`maybe_sent`** (BACKLOG §4 B16b row 2): False when never reached (connect error or timeout, pool timeout,
  unsupported protocol, local protocol error), refused (3xx, 4xx, `acknowledge` not "success") or over the
  budget; True on no answer (read or write timeout, dropped connection, the deadline), a 5xx (plan D3), or a 2xx
  it can't read (not JSON, not an object, no or a non-string `acknowledge`, "success" without a usable id).
- **Nothing personal leaves:** fixed messages raised `from None`; one warning per failure,
  `sms.afromessage_failed` with `reason`, `http_status`, `purpose`, `maybe_sent`; the adapter's `repr` hides the
  token; the token is a `SecretStr` setting.
- **The status lookup** `delivery_status(ref)`: `GET /api/status?id=…` → `SmsDelivery(status, parts)`; at most 25
  a minute per process, none for 2 minutes after a 429; `cost` and `description` not read (plan D5). The callback
  route is B16f's.
- **The global hourly SMS budget** (`app/adapters/sms/budget.py`, BACKLOG §4 B16b row 3): two windows, login codes
  (`purpose == core.otp.SMS_PURPOSE`, moved there from `modules/auth/otp.py`) and notices, on Redis through
  `RateLimiter` (subject `all`, policies `sms_budget_login` / `sms_budget_notices`), taken before each request;
  spent → `SmsUnavailable(maybe_sent=False)`, one `sms.budget_spent` warning per spell. The numbers are the
  owner's: `SMS_HOURLY_BUDGET_LOGIN` and `_NOTICES`, no default, required with `afromessage` (plan D4).
- **Settings and guards** (`app/shared/config.py`, `_sms_provider_guards`, after B10's): `AFROMESSAGE_TOKEN`,
  `_SENDER`, `_IDENTIFIER`, `_BASE_URL` (default `https://api.afromessage.com`), the two budgets (an empty `.env`
  line is unset). With the sink nothing is required. With `afromessage`: the token and both budgets everywhere;
  https in staging and production; a sender name in production (the beta default elsewhere). Production requires
  `afromessage`. The token must be one printable word, the sender and identifier printable, unpadded, ≤ 64; the base
  URL an http(s) origin.
- **`otp_login_served`** (BACKLOG §4 B16b row 4): dev and test, or `afromessage` (was `gateway`). Plan §4's table.
- **The worker** no longer logs `sms_gateway_not_configured`.
- **`make sms-test [LOCALE=en|am|om] [STATUS_AFTER=s]`** (`tools/sms_test.py`, plan D9): the owner's one real test
  send (§5).
- **`.env.example`:** the five AfroMessage lines with no values, and how to keep dev on the sink.
- **Docs:** ADR-018 "As built · B16b" (and Decision 2's line), `app/adapters/sms/README.md` (rewritten), the
  `SmsPort` / `SmsUnavailable` docstrings, TDD §2.4, the §2 diagram and §11.4 item 6, `docs/telebirr.md` Q10
  (answered), `docs/sms-providers.md` (a "since then" note), `app/modules/auth/README.md`,
  `app/modules/notifications/README.md`, the sink's docstrings, the spec (row 1's rewording, Blocks, Gates).
- **`tests/meta/timed_in_verify.py`:** the new test file's 1 s adapter timeout (a guard, 1000 ms against ≤ 5 ms)
  and the empty-token test (data), so `tools/timing_scan.py` lists nothing unlisted (B13a).

## 2. Criteria ↔ evidence (plan §2)

| # | Criterion | Evidence |
|---|---|---|
| 1 | POST, Bearer, JSON body, optional fields, no callback, the id | `test_afromessage.py::test_send_posts_json_with_the_bearer_token`, `::test_sender_and_identifier_only_when_set`, `::test_a_numeric_message_id_is_kept`, `::test_from_settings_sends_with_the_settings` |
| 2 | `maybe_sent` table | `::test_failures_map_to_maybe_sent` (25 rows) |
| 3 | nothing personal in exceptions, logs, reprs, settings dumps | `::test_failures_carry_nothing_personal` (6), `::test_logs_carry_nothing_personal`, `::test_repr_hides_the_token`, `test_phone_login_settings.py::test_afromessage_token_is_hidden`, `::test_afromessage_token_must_be_one_word` (5) |
| 4 | the budget | `::test_budget_refuses_before_any_request`, `::test_budget_classes_are_separate`, `::test_budget_is_one_window_for_every_sender`, `::test_budget_warns_once_per_spell`, `::test_budget_kind_reads_the_purpose`, `::test_build_sms_takes_the_budget_from_the_settings` |
| 5 | the status lookup | `::test_status_lookup_reads_the_answer` (5), `::test_status_lookup_stays_under_the_limit`, `::test_status_lookup_backs_off_after_429`, `::test_status_lookup_failures_are_fixed` (7), `::test_status_lookup_refuses_what_is_not_an_id` (5) |
| 6 | settings and guards | `test_phone_login_settings.py`: `::test_the_sink_needs_no_afromessage_setting`, `::test_afromessage_needs_a_token_and_budgets`, `::test_empty_budget_lines_mean_unset`, `::test_sender_and_identifier_are_plain` (8), `::test_afromessage_base_url_is_an_origin` (4), `::test_dev_may_point_afromessage_at_a_local_mock`, `::test_afromessage_base_url_is_https_when_deployed` (2), `::test_production_needs_afromessage_and_a_sender_name`, `::test_staging_may_use_the_beta_sender`; `test_shared_basics.py` and `test_client_config.py`'s production environments now AfroMessage |
| 7 | `otp_login_served`, `flags.otpLogin` | `test_phone_login_settings.py::test_phone_login_needs_a_real_sms_provider_when_deployed`, `test_client_config.py::test_otp_login_follows_otp_login_served` |
| 8 | `build_sms` | `test_sms_push_adapters.py::test_builders_follow_the_settings`, `test_afromessage.py::test_build_sms_takes_the_budget_from_the_settings` |
| 9 | the owner's test send | `tests/unit/test_sms_test_tool.py` (9 tests: the send after a y, masked, no number or token printed; nothing without a y; no token or a bad number; a refusal in fixed words; one status lookup; no terminal → refused) |
| 10 | the code SMS ≤ 70 with the WebOTP line | B16's `test_otp.py::test_sms_ends_with_the_webotp_line`, `::test_sms_refuses_a_text_over_70`, `test_phone_login_settings.py::test_web_host_must_fit_the_code_sms` (passed in the runs below) |
| 11 | docs | §1 |

## 3. Runs (at the owner's word, 27 Nov 2026: no `make gate`, `make perf` or `make verify`)
- On AC power, load ~3.5, 20 GiB free.
- **`make check` on `bf5f1b0`** (the code; the docs commit after it changes no code): ruff, format, mypy on the
  changed files, `4290 passed, 1 skipped, 2841 deselected, 2 xfailed in 88.45s`, import-linter 6 kept.
- **The new and changed test files** (`tests/unit/adapters`, `test_phone_login_settings.py`,
  `test_sms_test_tool.py`, `test_client_config.py`, `test_shared_basics.py`, `core/test_otp.py`,
  `-o faulthandler_timeout=600`, output to a file): all passed; every `test_afromessage.py` test under 5 ms.
- `python -m tools.timing_scan`: nothing unlisted.
- **`make gate DRY=1`** (the owed gate's selection, on `df73d5d`): 30 changed paths; slow tests **144 of 172
  files, 2,310 of 2,810 tests** (reached through `app/shared/config.py`, `app/core/otp.py`,
  `app/modules/auth/otp.py` and `app/entrypoints/worker.py`: every test that logs in by phone); **perf: no perf
  path changed**.
- No slow test ran. None builds a production `Settings` from `SMS_MODE` (searched): the only ones that do are the
  unit tests above.

## 4. Reviews
(security-privacy: pending)

## 5. The owner's real test send (owed; never run by Claude)
Once AfroMessage has verified the account and the dashboard shows a token:
1. Put the token in the main checkout's `.env` (never committed; `.env` is gitignored): `AFROMESSAGE_TOKEN=…`, and,
   once approved, `AFROMESSAGE_SENDER=<the sender name>` (empty uses AfroMessage's default sender, allowed for
   beta tests). Leave `SMS_MODE=sink`: `make dev` keeps the sink, the tool reads the AfroMessage lines itself.
2. Run, in a terminal:
   ```bash
   make sms-test STATUS_AFTER=20
   ```
   It asks for the number without showing it (`09…`, `07…`, `+2519…`), shows it masked (`+251 9•• ••• •NN`),
   asks for a `y`, sends one sample code SMS (the code logs nobody in), prints the message id, and 20 s later one
   status lookup (`DELIVRD`, `UNDELIV`, … and the parts). It never prints the full number or the token.
3. Check on the phone: the sender name, the text, and the last line `@<WEB_HOST> #<code>` (WebOTP). Then
   `LOCALE=am` and `LOCALE=om` for the Amharic and Afaan Oromo copy (BACKLOG §3's copy row), and one Safaricom
   (`07…`) number if there is one (`docs/sms-providers.md` asks whether +2517 is delivered).
4. A refusal prints AfroMessage's fixed reason only: "refused" with a 401 in the log line is a wrong or not yet
   active token.

For staging: the token from the secret store, `SMS_MODE=afromessage`, `SMS_HOURLY_BUDGET_LOGIN` and
`SMS_HOURLY_BUDGET_NOTICES` (the owner's numbers; AfroMessage's plan caps the day anyway), then the phone login is
served there (`flags.otpLogin` true).

## 6. Deviations and decisions
- **Split** (the project-lead's scope): the delivery callback route is **B16f** (a new route: contract, ingress,
  delivery state). The status lookup it needs is built here.
- **The notices' copy stays** (plan D7): the Amharic notices are 9–65 characters before the product name, so most
  go out as 2 parts with a real product name; shortening them is the M6 copy review's (the owner, drop-frontend).
  The fixed lengths, Amharic: REMINDER_15M 45, RESULT_WON 45, NO_WINNER 50, POSTPONED_REFUND 33, CANCELLED_REFUND
  33, NEW_DROP 35 (+ date and fee), CLAIM_UNREACHABLE 54, CLAIM_UNREACHABLE_LINE 65 (+ the support number: always 2
  parts). English REMINDER_1M carries an em dash, so it goes as UCS-2 (70 a part), not GSM-7 (160).
- **Duplicates from the worker accepted** (plan D8): a maybe-sent notice is retried, so it can rarely arrive twice.
- **The budget's windows are fixed hours** from the first send (the limiter's), so a burst at a window's edge can
  reach 2× in an hour, as every limit here.

## 7. Board changes for the merge
(pending the project-lead's close)
