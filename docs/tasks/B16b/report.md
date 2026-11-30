# B16b report — part 1: the AfroMessage adapter

`task/B16b` from main `3b4d352`, 30 Nov 2026, chain mode (/pm), the owner's standing approval (27 Nov 2026) for the
plan's recommended answers. **No contract change** (main after B22e: 0.13.29), **no migration** (main: head 0021),
**no golden change**, no new dependency. **One perf-path file:** `app/shared/ratelimit.py` gains
`RateLimiter.release` (the review's m2; nothing on a hot path calls it), so `make perf AB=main` joins the owed gate.
**No real SMS was sent**, and no token or `.env` was read.

## 1. What changed
- **`SMS_MODE=afromessage`** (`app/adapters/sms/afromessage.py`, `AfroMessageSms`) replaces the `gateway`
  placeholder (deleted). One `POST /api/send`, `Authorization: Bearer <AFROMESSAGE_TOKEN>`, JSON `{to, message}`
  plus `sender` and `from` when set (`sender` `AfroMessage`, the default sender, is left out: the owner's test
  setting); no `callback`, no `template`, no redirect followed. The whole call has a deadline of 0.8 ×
  `NOTIFY_SEND_TIMEOUT_S` (inside the worker's own), the wait for a connection at most 2 s. Returns
  `afromessage:<message_id>`. No retry inside `send_sms` (plan D2).
- **`maybe_sent`** (BACKLOG §4 B16b row 2): False when never reached (connect error or timeout, pool timeout,
  unsupported protocol, local protocol error), refused (3xx, 4xx, `acknowledge` "error", "fail", "failed",
  "failure") or over the budget; True on no answer (read or write timeout, dropped connection, the deadline), a 5xx
  (plan D3), or a 2xx it can't read (not JSON, not an object, no or a non-string `acknowledge`, any other word,
  "success" without a usable id).
- **Nothing personal leaves:** fixed messages raised outside the `except` (no httpx exception, which holds the
  token and the body, is kept as the context); one warning per failure, `sms.afromessage_failed` with `reason`,
  `http_status`, `purpose`, `maybe_sent`; the adapter's `repr` hides the token; the token is a `SecretStr`; **a
  settings error no longer prints its input** (`hide_input_in_errors`: it printed the token, `AUTH_HASH_SECRET` and
  the database URLs' passwords before, a leak older than B16b, found here).
- **The status lookup** `delivery_status(ref)`: `GET /api/status?id=…` → `SmsDelivery(status, parts)`; at most 25
  a minute per process, none for 2 minutes after a 429; `cost` and `description` not read (plan D5). The callback
  route is B16f's.
- **The global hourly SMS budget** (`app/adapters/sms/budget.py`, BACKLOG §4 B16b row 3): two windows, login codes
  (`purpose == core.otp.SMS_PURPOSE`, moved there from `modules/auth/otp.py`) and notices, on Redis through
  `RateLimiter` (subject `all`, policies `sms_budget_login` / `sms_budget_notices`), taken before each request.
  Spent → `SmsUnavailable(maybe_sent=False, retry_after_s=<the window's rest>)`, and the OTP request's 503 carries
  that as `Retry-After`; one warning and one Sentry message per spell. A send that surely never went out is given
  back (`RateLimiter.release`). The numbers are the owner's: `SMS_HOURLY_BUDGET_LOGIN` and `_NOTICES`, no default,
  required with `afromessage` (plan D4).
- **The worker** (`app/modules/notifications/service.py`): an SMS the provider may have taken is FAILED at once
  (`last_error` `MAYBE_SENT`), never re-sent and billed again (replaces plan D8; the review's m1). It no longer
  logs `sms_gateway_not_configured`.
- **Settings and guards** (`app/shared/config.py`, `_sms_provider_guards`, after B10's): `AFROMESSAGE_TOKEN` (one
  printable ASCII word), `_SENDER`, `_IDENTIFIER` (printable, unpadded, ≤ 64), `_BASE_URL` (an http(s) origin,
  default `https://api.afromessage.com`; https everywhere but to a mock on this host; exactly
  `https://api.afromessage.com` in staging and production), the two budgets (an empty `.env` line is unset). With
  the sink nothing is required. With `afromessage`: the token and both budgets everywhere; in production an
  approved sender name (not empty, not `AfroMessage`). Production requires `afromessage`.
- **`otp_login_served`** (BACKLOG §4 B16b row 4): dev and test, or `afromessage` (was `gateway`). Plan §4's table.
- **`make sms-test [LOCALE=en|am|om] [STATUS_AFTER=s]`** (`tools/sms_test.py`, plan D9): the owner's one real test
  send (§5).
- **`.env.example`:** the five AfroMessage lines with no values, and how to keep dev on the sink.
- **Docs:** ADR-018 "As built · B16b" (and Decision 2's line), `app/adapters/sms/README.md` (rewritten), the
  `SmsPort` / `SmsUnavailable` docstrings, TDD §2.4, the §2 diagram and §11.4 item 6, `docs/telebirr.md` Q10
  (answered), `docs/sms-providers.md` (a "since then" note), `app/modules/auth/README.md`,
  `app/modules/notifications/README.md`, the sink's docstrings, the spec (row 1's rewording, Blocks, Gates), plan
  §10 (after the review).
- **`tests/meta/timed_in_verify.py`:** the new test file's 1 s adapter timeout (a guard, 1000 ms against ≤ 5 ms)
  and the empty-token test (data); `tools/timing_scan.py` lists nothing unlisted (B13a).

## 2. Criteria ↔ evidence (plan §2)

| # | Criterion | Evidence |
|---|---|---|
| 1 | POST, Bearer, JSON body, optional fields, no callback, the id | `test_afromessage.py::test_send_posts_json_with_the_bearer_token`, `::test_sender_and_identifier_only_when_set`, `::test_the_default_sender_is_left_out` (3), `::test_a_numeric_message_id_is_kept`, `::test_from_settings_sends_with_the_settings` |
| 2 | `maybe_sent` table | `::test_failures_map_to_maybe_sent` (29 rows); the worker: `tests/integration/test_notifications.py::test_a_maybe_sent_sms_is_never_sent_again` |
| 3 | nothing personal in exceptions (cause and context), logs, reprs, settings dumps and errors | `::test_failures_carry_nothing_personal` (6), `::test_logs_carry_nothing_personal`, `::test_repr_hides_the_token`, `test_phone_login_settings.py::test_afromessage_token_is_hidden`, `::test_afromessage_token_must_be_one_word` (6), `::test_a_settings_error_never_prints_its_input` |
| 4 | the budget | `::test_budget_refuses_before_any_request` (its wait), `::test_budget_classes_are_separate`, `::test_budget_is_one_window_for_every_sender`, `::test_a_send_that_surely_never_went_out_is_given_back` (6), `::test_budget_warns_once_per_spell` (log + Sentry), `::test_budget_kind_reads_the_purpose`, `::test_build_sms_takes_the_budget_from_the_settings`; `tests/unit/test_ratelimit.py` release (4); on a real Redis `tests/integration/test_sms_budget_redis.py::test_the_budget_is_shared_and_given_back`; the 503's wait `tests/integration/test_otp_api.py::test_a_spent_sms_budget_answers_its_wait` |
| 5 | the status lookup | `::test_status_lookup_reads_the_answer` (5), `::test_status_lookup_stays_under_the_limit`, `::test_status_lookup_backs_off_after_429`, `::test_status_lookup_failures_are_fixed` (7), `::test_status_lookup_refuses_what_is_not_an_id` (5) |
| 6 | settings and guards | `test_phone_login_settings.py`: `::test_the_sink_needs_no_afromessage_setting`, `::test_afromessage_needs_a_token_and_budgets`, `::test_empty_budget_lines_mean_unset`, `::test_sender_and_identifier_are_plain` (8), `::test_afromessage_base_url_is_an_origin` (5), `::test_dev_may_point_afromessage_at_a_local_mock` (3), `::test_the_token_never_goes_in_the_clear` (2), `::test_a_deployment_sends_only_to_afromessage` (6), `::test_production_needs_afromessage_and_a_sender_name`, `::test_staging_may_use_the_beta_sender` (2); `test_shared_basics.py` and `test_client_config.py`'s production environments now AfroMessage |
| 7 | `otp_login_served`, `flags.otpLogin` | `test_phone_login_settings.py::test_phone_login_needs_a_real_sms_provider_when_deployed`, `test_client_config.py::test_otp_login_follows_otp_login_served` |
| 8 | `build_sms` | `test_sms_push_adapters.py::test_builders_follow_the_settings`, `test_afromessage.py::test_build_sms_takes_the_budget_from_the_settings` |
| 9 | the owner's test send | `tests/unit/test_sms_test_tool.py` (10: the send after a y, masked, no number or token printed; the owner's `AfroMessage` sender sent as none; nothing without a y; no token or a bad number; a refusal in fixed words; one status lookup; no terminal → refused) |
| 10 | the code SMS ≤ 70 with the WebOTP line | B16's `test_otp.py::test_sms_ends_with_the_webotp_line`, `::test_sms_refuses_a_text_over_70`, `test_phone_login_settings.py::test_web_host_must_fit_the_code_sms` (passed in the runs below) |
| 11 | docs | §1 |

## 3. Runs (at the owner's word, 27 Nov 2026: no `make gate`, `make perf` or `make verify`)
- On AC power, 20 GiB free; load 3.5 (the first runs) to 10 (the slow files, B22e's gate had just ended).
- **`make check` on `b869d68` (the final code):** ruff, format, mypy on the changed files, `4320 passed, 1 skipped,
  2844 deselected, 2 xfailed in 104.53s`, import-linter 6 kept. Earlier: 4,290 on `bf5f1b0`, 4,292 on `968ba13`,
  4,297 on `ce62541` (one red in between: a docstring line over 110 in `ports.py`, fixed in `968ba13`).
- **The new and changed fast test files** (`tests/unit/adapters`, `test_phone_login_settings.py`,
  `test_sms_test_tool.py`, `test_client_config.py`, `test_shared_basics.py`, `test_ratelimit.py`,
  `core/test_otp.py`; `-o faulthandler_timeout=600`, output to a file): all passed on the final code; every
  `test_afromessage.py` test under 5 ms.
- **The changed slow files** on the final code: `tests/integration/test_sms_budget_redis.py`,
  `test_notifications.py`, `test_otp_api.py`: **84 passed** (Testcontainers Postgres and Redis).
- `python -m tools.timing_scan`: nothing unlisted. `bandit` on the changed files: clean. `tools.contract_drift`: OK.
- **`make gate DRY=1` on `b869d68`** (the owed gate's selection): 38 changed paths; slow tests **145 of 173 files,
  2,313 of 2,813 tests** (through `app/shared/config.py`, `app/core/otp.py`, `app/modules/auth/otp.py`,
  `app/entrypoints/worker.py`: every test that logs in by phone); **perf: `app/shared/ratelimit.py`, 6 perf tests**
  (the HTTP stack: `test_b09d_flood.py` ×2, `test_bid_perf.py`, …).

## 4. Reviews
**security-privacy** on `968ba13` (with `2d0de52`, `58e1ce7`), and an addendum on `ce62541` (no new finding):
**0 BLOCKER, 1 MAJOR, 4 MINOR, 8 NIT.** Fixed in `b869d68` unless said; no reviewer re-read the fixes.
- **M1** — one source (720 requests an hour from one IPv4, more from a /48) sending codes to fresh numbers can spend
  the login window: nobody gets a code until it opens, and nothing alerted. **Fixed in part:** a Sentry message
  (and the log line) once per spell; the residual recorded in ADR-018 "As built · B16b", the adapter README and
  plan §10. AfroMessage's daily plan cap (100 / 1,000 / 20,000 a day) has the same effect without B16b, a day at a
  time. **Left, the owner's call before launch:** a share of the window per source network (it trades against
  carrier NAT) — the §3 row in §7. Not a merge blocker for the demo in my reading (the brief: a MAJOR left open
  blocks the merge, so /pm decides; I recommend merging with the row).
- **m1** — an unknown `acknowledge` was "surely not sent" (a code that arrives voided; caps not counted), and the
  worker would re-send a misread success up to 20 times: only explicit refusal words refuse now, and the worker
  FAILs a maybe-sent SMS (`MAYBE_SENT`).
- **m2** — the budget counted attempts and the 503 said "1 s": a surely-unsent send is given back
  (`RateLimiter.release`), and the 503 carries the window's rest.
- **m3** — a hosted mock as the base URL would collect the codes while the login is served: deployed, the URL must
  be `https://api.afromessage.com`.
- **m4** — plain http to a remote host in dev with the real token: https everywhere but to a mock on this host.
- **NITs fixed:** 1 (the httpx exception no longer kept as `__context__`), 2 (the pool wait ≤ 2 s, under the
  deadline), 3 (2× at a window's edge, documented), 6 (the tool's "no script sends" reworded), 7 (whitespace in the
  base URL refused).
- **NITs left:** 4 (one window for every notice: a reminder burst can delay results; the owner's call, a row),
  5 (the status limit is per process: in B16f's spec), 8 (Sentry's httpx integration likely sends `sentry-trace` and
  `baggage` headers to every host, AfroMessage and telebirr included; nothing personal; app-wide and older: a row).
- What held (the reviewer's words, summarised): the token (`SecretStr`, repr, no redirect, POST only), logs and
  Sentry, the `maybe_sent` cases, the production guards, the budget's keys, the tool's guards; `2d0de52` and
  `58e1ce7` each closed a real leak path the reviewer reproduced.
- Not on the panel (plan §7): ledger-money (no cost or balance read), concurrency-clock (no lock or deadline; the
  worker change is outside its lease logic), contract-keeper (no contract change: the 503's `Retry-After` is
  already "ask again after `Retry-After`").

## 5. The owner's real test send (owed; never run by Claude)
The owner's main-checkout `.env` already holds `AFROMESSAGE_TOKEN`, `AFROMESSAGE_SENDER=AfroMessage` (the default
sender, for testing) and `AFROMESSAGE_IDENTIFIER` (/pm, 30 Nov 2026), with `SMS_MODE=sink`. That is all the test
send needs: leave `SMS_MODE=sink` (so `make dev` keeps the sink and no login sends a paid SMS); no budget is needed
for the tool. After the merge, in a terminal in the main checkout:

1. ```bash
   make sms-test STATUS_AFTER=20
   ```
2. It asks for the number without showing it (`09…`, `07…`, `+2519…`, `+2517…`), shows it masked
   (`+251 9•• ••• •NN`) with the sender ("AfroMessage's default sender"), and asks for a `y`: anything else sends
   nothing. Then it sends one sample code SMS (a random code that logs nobody in), prints the message id, and 20 s
   later one status lookup (`DELIVRD`, `UNDELIV`, … and the number of parts). It never prints the full number or
   the token, and it refuses to run without a terminal.
3. On the phone: the From name ("AfroMessage"), the text, and the last line `@<WEB_HOST> #<code>` (WebOTP; dev's
   `WEB_HOST` is `localhost:3000`).
4. The other languages: `make sms-test LOCALE=am` and `LOCALE=om` (the copy review, BACKLOG §3), and one Safaricom
   (`07…`) number if there is one (`docs/sms-providers.md` asks whether +2517 is delivered). Each send spends
   balance.
5. "Not sent: AfroMessage refused the message" is AfroMessage's refusal in fixed words; the log line
   `sms.afromessage_failed` shows its HTTP status (401: a wrong or inactive token). "it may still arrive" means
   no clear answer: check the phone before sending again.
6. If `.env` has an `AFROMESSAGE_BASE_URL`, it must be `https://…` (the settings now refuse http to a remote host).

**To serve the phone login with real SMS** (staging, or dev on purpose): `SMS_MODE=afromessage` plus
`SMS_HOURLY_BUDGET_LOGIN` and `SMS_HOURLY_BUDGET_NOTICES` (the owner's numbers; size them knowing a window's edge
can let 2× out in an hour, and that a spent login window stops every code until it opens); the token from the
secret store outside dev. Production also needs the approved sender name (empty or `AfroMessage` refused) and the
default base URL. Best after the test send has confirmed AfroMessage's answer: until then the adapter's reading of
it is the docs' word.

## 6. Deviations and decisions
- **Split** (the project-lead's scope): the delivery callback route is **B16f** (a new route: contract, ingress,
  delivery state). The status lookup it needs is built here.
- **D8 replaced after the review:** the worker no longer retries a maybe-sent SMS notice (it FAILs it,
  `MAYBE_SENT`): a rare lost notice instead of a rare (or, with a misread answer, systematic) double bill. Result
  notices are also in the inbox.
- **A perf-path file after all:** `RateLimiter.release` (m2) is in `app/shared/ratelimit.py`; no hot path calls it,
  but the file's rule makes `make perf AB=main` owed (6 perf tests).
- **The notices' copy stays** (plan D7): the Amharic notices are 9–65 characters before the product name, so most
  go out as 2 parts with a real product name; shortening them is the M6 copy review's (the owner, drop-frontend).
  The fixed lengths, Amharic: REMINDER_15M 45, RESULT_WON 45, NO_WINNER 50, POSTPONED_REFUND 33, CANCELLED_REFUND
  33, NEW_DROP 35 (+ date and fee), CLAIM_UNREACHABLE 54, CLAIM_UNREACHABLE_LINE 65 (+ the support number: always 2
  parts). English REMINDER_1M carries an em dash, so it goes as UCS-2 (70 a part), not GSM-7 (160).
- **The owner's sender** (/pm, 30 Nov 2026): `AfroMessage` for testing; sent as no `sender` (the docs' form of the
  default), refused in production. Names kept as built (/pm's correction).
- **Shared files:** `app/shared/config.py`, `app/shared/ratelimit.py`, `app/shared/ports.py`, `.env.example`,
  `Makefile`, `app/modules/notifications`; B22e (merged `ee72fc5`) touched none of them; `git merge-tree` with main
  `041e2df` is clean (`docs/tdd.md` on both sides, other hunks).

## 7. Board changes for the merge (the project-lead's close, as text: /pm applies them)

From `project-lead` mode `close B16b` (read-only, 30 Nov 2026), adjusted for the review fixes that came after it
(the perf row, the worker, the M1 row, the left NITs). `<merge>` is the merge commit. Main after the merge: contract
0.13.29, head 0021 (next 0022).

**Merge message:**
`Merge task/B16b: part 1, the AfroMessage SMS adapter (SMS_MODE=afromessage replaces the gateway placeholder: one POST /api/send with a Bearer token, JSON {to, message} plus sender and from when set, no callback, no retry, no redirect, a total deadline; maybe_sent false when never reached, refused (4xx, an explicit refusal word) or over the budget, true on no answer, a 5xx or an unreadable 2xx; fixed errors, no httpx exception kept, one warning per failure, nothing personal; AfroMessage's default sender sent as none outside production and refused in production; the global hourly SMS budget, two windows (login codes, notices) on Redis, the owner's numbers SMS_HOURLY_BUDGET_LOGIN / _NOTICES with no default, a surely-unsent send given back (RateLimiter.release), a spent window's 503 with its rest as Retry-After, a Sentry alert per spell; the worker FAILs a maybe-sent SMS notice (MAYBE_SENT) instead of re-sending it; the status lookup delivery_status (25 a minute per process, silent 2 minutes after a 429, cost not read); settings and guards (the token a SecretStr, one ASCII word; the base URL https, exactly api.afromessage.com when deployed; production requires afromessage and an approved sender name; a settings error no longer prints its input); otp_login_served = dev/test or afromessage; make sms-test for the owner's real test send; core.otp.SMS_PURPOSE; ADR-018 As built, TDD 2.4 and 11.4, telebirr Q10 answered); no contract change, no migration, no golden; review fixes (security-privacy M1 in part, m1-m4, NITs 1-3, 6, 7); B16f's spec (the delivery callback) (make gate and make perf AB=main owed at the owner's word; the owner's real test send owed)`

If B16f's spec goes onto main after the merge rather than onto the branch, drop "; B16f's spec (the delivery
callback)".

### BACKLOG.md (based on main `041e2df`)

**§1, a new B16b row** (at the end of §1, after B22e's):
```
- [ ] **B16b** — review on `968ba13` (addendum on `ce62541`: none new): security-privacy 0 BLOCKER, 1 MAJOR, 4
  MINOR, 8 NIT; ledger-money, concurrency-clock and contract-keeper not on the panel (plan §7: no cost or balance
  read, no lock or deadline, no contract change).
  - **Fix:** `b869d68` (M1 in part: a Sentry alert per spent spell and the residual recorded; m1: only explicit
    refusal words refuse, and the worker FAILs a maybe-sent SMS notice, `MAYBE_SENT`; m2: a surely-unsent send
    given back, `RateLimiter.release`, and the 503's `Retry-After` from the window; m3: the base URL exactly
    `https://api.afromessage.com` when deployed; m4: https but to a local mock; NITs 1, 2, 3, 6, 7). No reviewer
    re-read the fixes. Before the review's result: `2d0de52` (the token one ASCII word), `58e1ce7` (`Settings`
    hides its input in errors: a settings error printed its input dict, database URL passwords and
    `AUTH_HASH_SECRET` included, a pre-existing leak found here; nothing owed), `ce62541` (the owner's
    `AFROMESSAGE_SENDER=AfroMessage` goes as no sender outside production and is refused in production).
  - **Runs:** see B16b's report §3 (`make check` 4,320 passed on `b869d68`, 1 skipped, 2 xfailed; the new and
    changed fast files passed; the changed slow files `test_sms_budget_redis.py`, `test_notifications.py`,
    `test_otp_api.py` 84 passed; `timing_scan`: nothing unlisted; bandit clean; contract drift OK; `make gate
    DRY=1` on `b869d68`: 145 of 173 slow files, 2,313 of 2,813 slow tests, perf `app/shared/ratelimit.py`, 6
    tests). On AC power.
  - Merged `<merge>`; `make gate` and `make perf AB=main` owed (§3). M1's per-source share left for the owner (§3).
  - **Left:** M1's share per source network (§3, the owner's); NIT 4, one window for every notice (§4 No task
    yet); NIT 5, the status limit per process (B16f's spec); NIT 8, Sentry's trace headers to third parties (§4 No
    task yet)
```

**§2, the AfroMessage row reworded** (it replaces "The owner's AfroMessage account and its registered sender ID …
unblocks B16b and M1's real SMS"):
```
- [ ] The owner's AfroMessage account (created 30 Nov 2026). The token is in hand: in the main checkout's `.env`
  with `AFROMESSAGE_SENDER=AfroMessage` (the beta default sender, for testing) and `AFROMESSAGE_IDENTIFIER`;
  `SMS_MODE` stays `sink`, the budgets unset (/pm, 30 Nov 2026). Left: the approved sender name (AfroMessage's
  approval, time unverified), before production, which refuses an empty sender or `AfroMessage`; the owner's two
  hourly budgets `SMS_HOURLY_BUDGET_LOGIN` / `_NOTICES` (no default, required with `SMS_MODE=afromessage`) and the
  token in the staging secret store; the questions at the end of `docs/sms-providers.md` (+2517 delivery: the test
  send, §3). B16b built the adapter (merged `<merge>`) and waits only on these — plan O11, 25 Nov 2026; B16b plan
  §9, report §5 — the budgets and the staging token unblock a hosted phone demo, the sender name production SMS
```

**§2 pointer.** In the 0.13.4 sync row, change "a staging build on the telebirr mock has no sign-in until B16b (told
by /pm, 27 Nov 2026)" to: "a staging build on the telebirr mock has no sign-in until B16b (built, merged `<merge>`,
no contract change: a staging API with `SMS_MODE=afromessage`, the token and both hourly budgets serves the phone
login, `flags.otpLogin` true; told ⟨date told⟩, FYI) (told by /pm, 27 Nov 2026)".

**§3, the copy row extended.** It replaces "The OTP SMS text in Amharic and Afaan Oromo … or a non-English reminder
SMS":
```
- [ ] The OTP SMS text in Amharic and Afaan Oromo (`app/core/otp.py`), and B22c's 15-minute reminder in Amharic
  (`app/core/notices.py`, plan D3's draft), for the owner and drop-frontend to check; with them the notices'
  Amharic lengths (B16b plan D7, report §6: 9–65 characters before the product name, so most notices go out as 2
  parts with a real product name, each billed; CLAIM_UNREACHABLE_LINE, 65 + the support number, always 2; English
  REMINDER_1M's em dash sends it as UCS-2, 70 a part): shorten them or accept 2 parts, at M6's copy review — B16
  report Follow-ups, B16b report §6 — before a non-English code SMS goes out through B16b (`make sms-test
  LOCALE=am|om`, B16b's test-send row) or a non-English reminder SMS
```

**§3, four new rows** (after B22e's `make perf AB=main` row):
```
- [ ] **B16b** (merged `<merge>`): `make gate` owed at the owner's word (27 Nov 2026: `make check` and the changed
  tests for now).
  - **Selection:** `make gate DRY=1` on `b869d68` (38 changed paths): 145 of 173 slow files, 2,313 of 2,813 slow
    tests. Wide because `app/shared/config.py`, `app/core/otp.py`, `app/modules/auth/otp.py` and
    `app/entrypoints/worker.py` reach every test that logs in by phone. No migration.
  - **Gate command:** `make gate DIFF=<merge>^1..<merge>`, or the combined `make gate DIFF=c6e974d..<merge>`
    (which also covers the rows from B21d's to B22e's and B27c's).
  - **Ran instead:** see B16b's §1 row.
  - **Conditions:** AC power, `make dev` stopped, alone, never beside a perf run — B16b report §3 — before the demo
    (assumed, as B22e's)
- [ ] **B16b** (merged `<merge>`): `make perf AB=main` owed at the owner's word: `app/shared/ratelimit.py` gained
  `RateLimiter.release` (the review's m2), which no hot path calls; the 6 perf tests the HTTP stack reaches
  (`test_b09d_flood.py` ×2, `test_bid_perf.py`, …) — B16b report §3, §6 — with the gate above, AB=<merge>^1
- [ ] **B16b** (merged `<merge>`): the owner's real test send, never run by Claude: `make sms-test STATUS_AFTER=20`
  in the main checkout (the `.env` already holds the token, `AFROMESSAGE_SENDER=AfroMessage` and the identifier;
  `SMS_MODE` stays `sink`; the tool needs no budget). Per locale (`LOCALE=en`, `am`, `om`): the From name, the text
  and the last line `@<WEB_HOST> #<code>` (WebOTP); the `to` format AfroMessage accepts; one Safaricom `07…` number
  if there is one (`docs/sms-providers.md`: is +2517 delivered?); the status lookup's `DELIVRD` and parts. Each
  send spends balance; "refused" with `http_status=401` in the log line is a wrong or inactive token — B16b report
  §5, plan §7 — before a hosted phone demo (staging with `SMS_MODE=afromessage`)
- [ ] **B16b security-privacy M1's residual, the owner's call:** one source sending codes to many fresh numbers
  (720 an hour from one IPv4 at the per-IP limit, more from a /48 or several hosts) can spend the hourly login
  window, and then nobody gets a code until it opens (alerted: Sentry "sms budget spent: login" once per spell).
  AfroMessage's daily plan cap does the same without the budget. The fix: a share of the window per source network
  (an IPv4 address, an IPv6 /64 and /48), counted when a code is about to be sent; it can refuse users behind one
  carrier-NAT address at a busy hour, so its size is the owner's — B16b report §4, ADR-018 "As built · B16b" 3 —
  before launch (with B16's MAJOR 1 residual, "before real money")
```

**§4:**
- **Remove the `### B16b` heading and its four rows** (all done in B16b: row 1, the rewording, applied to the spec;
  row 2, `maybe_sent`; row 3, the budget; row 4, `otp_login_served` = dev/test or `afromessage`).
- **`### B12a`, a new row** (at the end of the section):
  ```
  - [ ] The SMS provider is watched by warnings and one Sentry message: alert on `sms.afromessage_failed
    reason=REFUSED http_status=401` (a wrong, revoked or expired token; AfroMessage's docs say nothing on its
    lifetime; every code is voided and the OTP request answers 503), on "sms budget spent: login|notices" (Sentry,
    once per spell), and on the share of `maybe_sent` failures (notices FAILED `MAYBE_SENT`); delivery rates need
    B16f's delivery state — B16b plan §8, report §1 — B12a's alerts, before a hosted phone demo relies on real SMS
    (assumed; before the pilot at the latest)
  ```
- **`### B12c`, a new row** (at the end of the section, before `### B09f (parked)`):
  ```
  - [ ] The hourly SMS budget (`app/adapters/sms/budget.py`) counts in each process's memory while Redis is down
    (`RateLimiter`, ADR-011), so N processes may send up to N× the owner's numbers for that spell; its fixed
    windows also let a burst at a window's edge reach 2× in an hour (AfroMessage's plan caps the day). If too loose
    for paid SMS: refuse notices (or every send) while Redis is down, or split the number by process — B16b plan
    D4, §8, report §6 — B12c, before the pilot (assumed)
  ```
- **`### No task yet`, two new rows** (at the end of the section):
  ```
  - [ ] One hourly window for every notice (B16b's budget): a T−15 reminder burst can push result and claim
    notices into the next window (the worker's backoff, 20 tries, recovers them within ~75 min). A third window or
    a priority for results, if the owner wants it — B16b security-privacy NIT 4 — the owner's call, when reminder
    volume is known
  - [ ] Sentry's httpx integration likely adds `sentry-trace` and `baggage` headers (public key, environment,
    trace id; nothing personal) to every outgoing request, AfroMessage's and telebirr's included: set
    `trace_propagation_targets` to first-party hosts in `init_sentry` (`app/shared/observability.py`) if unwanted
    (unverified) — B16b security-privacy NIT 8 (older than B16b) — the next task that touches observability
  ```
- **`### No task yet`, the Gates row.** Change "Three specs' Gates still say `make verify` (B16b, B22, B25; B16a's,
  B19's, …" to "Two specs' Gates still say `make verify` (B22, B25; B16a's, B16b's, B19's, …". B16b's own line was
  reworded at its plan.
- **Nothing for `hide_input_in_errors`** (`58e1ce7`): a pre-existing leak, fixed; recorded in the §1 row and the
  merge message.

### README.md "## Next up" (the whole section)
```
## Next up

Kept by the `project-lead` agent. `/task` rewrites it when a task starts and when it finishes. To change the
order, add a line under "Owner's notes" and the agent follows it.

Updated 30 Nov 2026, main `<merge>` (contract 0.13.29, migration head 0021; next 0022). M1 built: the owner's
AfroMessage test send left (B16b). M2: B26c (V14). M3: B22g, B23b, B23c, B25 (V14). Before paid production: B20e
(top-ups), P5, KYC.

- **In flight:** none
- **Next:** [B22g](B22g/spec.md) — `AckTrue` on the four `true` fields and `gross_spend` in `my_state` /
  `member_state` (S, ~45 min + gates, assumed). B22e's remainder, the owner's order; no contract bump, no migration.
- **Then (the owner's order, 30 Nov 2026: features and integration first, perf and hardening later):**
  [B23b](B23b/spec.md) — bid receipts (after B22g: both change `app/modules/registrations`); [B25](B25/spec.md)
  (its admin-create change after B26c's). One contract bump at a time. [B21j](B21j/spec.md) later, with perf.
- **Not to pick yet:** [B26c](B26c/spec.md) — with drop-frontend's V14 (on hold); [B16f](B16f/spec.md) — the
  AfroMessage delivery callback, when something reads delivery state (B12a's metrics, support's "did it arrive?").
- **Alongside, own session:** [B23c](B23c/spec.md) — the delivery photo (awards, claims, 0022, a contract bump):
  shares no file with B22g (assumed from both specs); if B22g's plan bumps the contract, the second merge rebases
  `info.version`; gates one at a time, B22g's perf first.
- **Your asks:** `make sms-test STATUS_AFTER=20` in the main checkout (en, am, om; a Safaricom `07…` if any); the
  two hourly SMS budgets and the staging token, for a hosted phone demo; B16b's M1 residual (a per-source share of
  the login window, before launch); 022 at B23c's plan; one quiet slot, deferred: `make gate
  DIFF=c6e974d..<merge>`, then `make perf AB=788b43c`; B21j's D1 or its top-up held; verify's wrong-try recount;
  rule 2, PRD; `endedAt`; join burst; KYC; `.env` (`ADMIN_JWT_PUBLIC_KEY_PATH`). FYI: `smsReminders`' wider scope
  (§4).
- **Owed before launch:** §3 — demo: gates B21d…B16b and B27c, perf B20b…B20d, B26b, B22e and B16b, full verify,
  rule 2/11, PRD, B27b's `make dev`, B27c's wss room; hosted phone demo: B16b's test send; staging: deploys, 0017,
  0020, 0021, break count; paid production: B20e, KYC; pilot: B18 A/B, B21a knee; launch: B12, B16b's M1 share.
- **Waiting on others:** drop-frontend's syncs 0.13.9–0.13.29 (0.13.18 first; 0.13.19 the bell; 0.13.20 with V5;
  0.13.22–0.13.29 told, the last three 30 Nov 2026); F12e's wss room on the `DEV_TLS=1` stack → drop-frontend;
  V5 → B21's deploy; V14 → B26c, B25's admin create; AfroMessage's sender-name approval → production SMS; 022 → B23c.
```
Optional, the owner's edit: a Parked line "B16f — deferred: until something reads SMS delivery state (B12a's
metrics, support), the owner, ⟨date⟩" (after the merge the board lists B16f as ready).

### For drop-frontend (FYI, nothing to sync; /pm tells them)
"drop-backend B16b merged (`<merge>`), no contract change (0.13.29 stays). A staging API with
`SMS_MODE=afromessage`, the owner's AfroMessage token and the two hourly SMS budgets now serves the phone login with
real SMS: `/auth/otp/*` and sign-up, `flags.otpLogin` true. Until the owner sets those on staging,
`flags.otpLogin` stays false there and `/auth/otp/*` answers 404, as today. A spent hourly budget or a refused send
gets the OTP request's documented 503; with a spent budget its `Retry-After` can be long (up to an hour): show the
wait. Codes come from AfroMessage's default sender ("AfroMessage") until the approved sender name. The last line
stays `@<webHost> #<code>` (WebOTP)."

### New file: docs/tasks/B16f/spec.md (full text, on the branch)
In this branch at `docs/tasks/B16f/spec.md` (the lead's text, with the review's NIT 5 in Scope 3).
