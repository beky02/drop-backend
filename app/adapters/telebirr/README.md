# adapters/telebirr

Implements `TelebirrPort` (`app/shared/ports.py`). It is built only by `app.entrypoints` via
`build_telebirr(settings)`, chosen by `TELEBIRR_MODE`. See `docs/telebirr.md` (open questions and the mock
wire format).

| File | What |
|---|---|
| `signing.py` | Canonical string, RSA-PSS SHA-256 sign/verify, PEM loading (RSA ≥ 2048), santim ↔ `"10.50"` (integer-only) |
| `notify.py` | `verify_notify_body`: signature, then shape, then `appId`. Unverifiable → `InvalidNotifySignature`; signed but unusable → its subclass `SignedButMalformed` (fixed messages) |
| `fields.py` | Bounded readers for ids, references, times and failure codes (a code never holds digits or free text) |
| `mock.py` | `MockTelebirr`: httpx client for `tools/telebirr_mock_server.py` (dev/test) |
| `real.py` | `RealTelebirr`: same shape and real signing; network methods raise `NotImplementedError` until docs/telebirr.md Q1–Q4 are answered |

Rules:
- Query, refund and settlement answers count only if signed by telebirr **and** naming what was asked (404 and
  409 included). Otherwise raise: the caller treats it as an unknown outcome (ADR-015).
- Never call a port inside a DB transaction.
- Errors and `repr`s carry no PII, and no request/response bodies are logged.
- Keys come from settings. In dev they come from `make keys`; production refuses `tools/keys/`.
