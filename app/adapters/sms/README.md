# adapters/sms

Implements `SmsPort` (`app/shared/ports.py`). **Tasks:** B10 (the sink), B16b (AfroMessage). `build_sms(settings)`
by `SMS_MODE`:

- `sink` (dev, tests; the default): `SinkSms` posts `{to, text, locale, purpose}` to `tools/sms_sink.py`
  (`SMS_SINK_URL`; docker compose `sms-sink` on :9091), which keeps the last 200 in memory (`GET /messages`).
  Outside dev and test it must be set explicitly, and the phone login isn't served with it (the sink lists every
  code it got: `Settings.otp_login_served`).
- `afromessage` (production requires it; ADR-018 D2): `AfroMessageSms` (`afromessage.py`) with the global hourly
  budget (`budget.py`).

Errors are `SmsUnavailable` with fixed messages: never the number, the text, the token or the provider's answer.

## AfroMessage (B16b)

From AfroMessage's public docs (https://afromessage.com/developers, read 30 Nov 2026): the docs' word, not verified
behaviour, until the owner's first real send (`make sms-test`).

| | |
|---|---|
| Send | `POST /api/send`, `Authorization: Bearer <token>`, JSON `{to, message}` + `sender` and `from` when set (`sender` `AfroMessage`, the default sender, is left out, as the docs describe it). POST only: no number or code in a URL. No `callback` (B16f), no `template` (0, the default). `to` is E.164 (`+2519…`, `+2517…`) |
| Answer | `{acknowledge, response: {status, message_id, message, to}}` → returns `afromessage:<message_id>` (`notifications.provider_ref`) |
| `maybe_sent` | **False** (surely not sent: a login code is voided and uncounted): a connect error or timeout, no free connection, a 3xx (never followed) or 4xx, `acknowledge` other than "success", the budget spent. **True** (it may arrive: the code stays live and counted): a read or write timeout, a dropped connection, the total deadline (`NOTIFY_SEND_TIMEOUT_S`), a 5xx, a 2xx that isn't JSON or has no `acknowledge`, "success" without a usable message id |
| Retry | none here (a retry after an unclear answer could send and bill twice): the user's resend retries a code (B16), the worker retries a notice (`modules/notifications`) |
| Status | `delivery_status(ref)`: `GET /api/status?id=<message id>` → `SmsDelivery(status, parts)`. AfroMessage allows 30 a minute, then blocks 2 minutes: this process makes at most 25 a minute and none for 2 minutes after a 429. `cost` isn't read (no money arithmetic). Used by `make sms-test`; B16f's callback will confirm by it (a callback is unsigned: a hint only) |
| Logs | one warning per failure, `sms.afromessage_failed` with `reason` (`UNREACHABLE`, `REFUSED`, `NO_ANSWER`, `SERVER_ERROR`, `UNCLEAR`), `http_status`, `purpose`, `maybe_sent`. A 401 is a bad or revoked token |
| Not used | `/api/challenge` and `/api/verify` (the server makes and checks its codes, B16), `/api/bulk_send`, `/api/balance` |

**Settings** (`.env.example`): `AFROMESSAGE_TOKEN` (a `SecretStr` from the secret store; required with
`afromessage`), `AFROMESSAGE_SENDER` (the approved sender name, required in production; empty or `AfroMessage`
means AfroMessage's default sender, for beta testing only: the owner's test setting, refused in production), `AFROMESSAGE_IDENTIFIER` (`from`; empty is the account's
default), `AFROMESSAGE_BASE_URL` (default `https://api.afromessage.com`; https in staging and production), and the
budgets below.

**The budget** (`budget.py`; ADR-018 "As built" 3): `SMS_HOURLY_BUDGET_LOGIN` and `SMS_HOURLY_BUDGET_NOTICES`, the
owner's numbers (no default; required with `afromessage`). Taken before each request, on Redis through
`RateLimiter` (one-hour fixed windows from the first send, shared by every process; Redis down → each process's
memory, so N processes may send N× for that spell). Login codes (`purpose == core.otp.SMS_PURPOSE`) and notices
count apart: a reminder burst never locks the login out. Spent → `SmsUnavailable` before any request (a code is
voided and the request answers 503; a notice waits for the worker's retry), and one `sms.budget_spent` warning per
spell.

**The owner's test send:** `make sms-test [LOCALE=en|am|om] [STATUS_AFTER=seconds]` (`tools/sms_test.py`) sends
one sample code SMS (a random code that logs nobody in) with the `AFROMESSAGE_*` values in `.env`, whatever
`SMS_MODE` says. It asks for the number without echo, shows it masked and sends only after a typed `y`; it prints
the message id and, with `STATUS_AFTER`, one status lookup; never the full number or the token. It spends balance.
