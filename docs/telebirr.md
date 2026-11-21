# telebirr integration notes

Source docs: Ethio Telecom developer portal (developer.ethiotelecom.et) — mini-app and InApp/H5 C2B products. Community SDKs exist (PyPI `telebirr`, npm `telebirr-sdk`) but we implement signing ourselves behind `TelebirrPort`.

## Flows we need
1. **Mini-app login:** JS bridge returns an auth code → server exchange → open id, MSISDN, name, KYC level, DOB.
2. **Top-up:** create order (merchant app id, short code, amount, merch_order_id, notify_url; RSA-PSS SHA-256 signature) → payload for JS bridge payment sheet → async **notify** (verify signature) → query order for reconciliation.
3. **Refund:** refund (full/partial) of an original order → refund notify.
4. **Notifications:** merchant push to mini-app users (if offered); otherwise SMS via an approved gateway.

## Open questions for Ethio Telecom (track answers here)
| # | Question | Answer |
|---|---|---|
| 1 | Exact mini-app auth bridge method + server exchange endpoint and fields | |
| 2 | Payment bridge method, order payload fields, signing algorithm and key format | |
| 3 | Notify payload fields, signature header, retry policy | |
| 4 | Refund API: window, partial refunds, notify | |
| 5 | Settlement report format and timing | |
| 6 | Merchant push to mini-app users? | |
| 7 | Hosting requirement (Ethio Telecom cloud?), domain whitelisting | |
| 8 | Deep link format into a mini-app page (for Share) | |
| 9 | What HowLow's onboarding required (letter, limits, reporting) | |

Until answered, `TELEBIRR_MODE=mock` and `tools/telebirr_mock_server.py` define the behaviour we code against.

## Mock wire format (B04)
`tools/telebirr_mock_server.py` ↔ `app/adapters/telebirr/mock.py`. Ours, not telebirr's: replace field names in `real.py` once Q1–Q4 are answered; the port (`app/shared/ports.py`) stays.

- **Signing (both directions):** a flat JSON object of strings. The canonical string is every field except `sign` and `sign_type`, sorted by key, joined as `k=v&k=v` (UTF-8; `&` is not allowed in values, `=`/`&` not in keys). The signature is RSA-PSS with MGF1-SHA256, salt 32 and SHA-256, base64 in `sign`, with `sign_type = "SHA256WithRSA-PSS"`. We sign requests with the merchant key; telebirr (the mock) signs notifies with its key. Amounts are ETB strings with two decimals (`"10.50"`), converted integer-only.
- **Every request** carries `appId`, `nonce` (random hex) and `timestamp` (epoch seconds) next to its own fields.

| Call | Request fields | Answer |
|---|---|---|
| `POST /mock/v1/auth/token` | `authCode` | 200 `{openId, msisdn, name, kycLevel, dob}`; 401 `INVALID_AUTH_CODE` |
| `POST /mock/v1/orders` | `merchOrderId, shortCode, amount, title, notifyUrl` | 200 `{prepayId, bridgePayload}`; 409 if the id exists with another amount |
| `POST /mock/v1/orders/query` | `merchOrderId` | 200 `{merchOrderId, status, amount, tradeNo, paidAt}`; 404 |
| `POST /mock/v1/refunds` | `merchOrderId, refundRequestNo, amount, reason` | 200 `{refundNo, status: SUCCEEDED}` (a replayed `refundRequestNo` returns the first result); 409 `NOT_PAID` / `EXCEEDS_REFUNDABLE`; 404 |
| notify → our `notifyUrl` | `notifyType=PAYMENT, appId, merchOrderId, status, amount, notifyTime, tradeNo?` (signed) | we answer 200 only after commit (B09) |

**Dev helpers:**
- Auth codes are `test-<2519XXXXXXXX|2517XXXXXXXX>`:
  - add `-minor` for a DOB under 18
  - add `-nodob-l1` for no DOB and KYC level 1
- `POST /simulate/pay/{merchOrderId}?outcome=success|fail&deliver=true|false`:
  - marks the order PAID or FAILED and sends the notify
  - `deliver=false` simulates a lost notify, for reconciliation
- Keys come from `make keys` (`tools/keys/`, gitignored). The mock refuses to run unless `DROP_ENV` is dev or test.
