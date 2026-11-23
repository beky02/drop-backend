# adapters/sms

Implements `SmsPort` (`app/shared/ports.py`). **Task:** B10. `build_sms(settings)` by `SMS_MODE`:

- `sink` (dev, tests): `SinkSms` posts `{to, text, locale, purpose}` to `tools/sms_sink.py` (`SMS_SINK_URL`;
  docker compose `sms-sink` on :9091), which keeps the last 200 in memory (`GET /messages`).
- `gateway` (production): `GatewaySms` is a **placeholder** that always raises `SmsUnavailable` (plan D10): the
  Ethio Telecom SMS gateway's API is not known yet (`docs/telebirr.md` Q10). Rows retry, then expire; nothing is
  sent. A launch blocker.

Errors are `SmsUnavailable` with fixed messages: never the number, the text or the gateway's answer.
