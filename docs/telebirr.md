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
