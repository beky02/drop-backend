"""Ports: the only way modules reach adapters (telebirr, SMS, push).

Defined in B04 (`TelebirrPort`, `SmsPort`, `PushPort`). Modules depend on these Protocols;
`app.entrypoints` wires the real or mock adapter in. Nothing else imports `app.adapters`.
"""

from __future__ import annotations
