# adapters/telebirr

Implements `TelebirrPort` (`app/shared/ports.py`). It is built only by `app.entrypoints` via
`build_telebirr(settings)`, chosen by `TELEBIRR_MODE`. See `docs/telebirr.md` (open questions and the mock
wire format).

| File | What |
|---|---|
| `signing.py` | Canonical string, RSA-PSS SHA-256 sign/verify, PEM loading (RSA ≥ 2048), santim ↔ `"10.50"` (integer-only) |
| `notify.py` | `verify_notify_body`: signature, then whether it is a notify for us (`appId`, `notifyType`), then shape. Unverifiable or not for us → `InvalidNotifySignature`; ours but unusable, or a refund notify (with the order it names) → its subclass `SignedButMalformed` (fixed messages) |
| `fields.py` | One reading of a message (strict UTF-8, no key twice); bounded readers for ids, references and times |
| `mock.py` | `MockTelebirr`: httpx client for `tools/telebirr_mock_server.py` (dev/test) |
| `real.py` | `RealTelebirr`: same shape and real signing; network methods raise `NotImplementedError` until docs/telebirr.md Q1–Q4 are answered |

Rules:
- **No payout:** the port has no refund or transfer call, on purpose (ADR-016).
- One bad settlement row, also one with a key twice, doesn't discard the day (`SettlementReport.bad_rows`). If it
  says REFUND, the order it names is returned too (`bad_refunds`). Rows that can't be read at all
  raise `TelebirrReportUnreadable`, with the report to store.
- Query and settlement answers count only if signed by telebirr **as the answer to that request**
  (`responseType`, our `nonce`, what was asked). A 404 counts only as a signed `ORDER_NOT_FOUND`
  with no status. Otherwise raise: the caller treats it as an unknown outcome (ADR-015).
- Every request signs its `operation`. `build_telebirr` refuses our own key as telebirr's.
- Never call a port inside a DB transaction.
- Errors and `repr`s carry no PII, and no request/response bodies are logged.
- Keys come from settings. In dev they come from `make keys`; production refuses `tools/keys/`.
