"""Both telebirr adapters satisfy `TelebirrPort`; the real one is honest about what isn't built yet."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from app.adapters.telebirr import MockTelebirr, RealTelebirr, build_telebirr
from app.adapters.telebirr.signing import sign_fields
from app.shared.config import Settings
from app.shared.ports import (
    CreateOrderRequest,
    PushPort,
    SmsPort,
    TelebirrPort,
    TelebirrUnavailable,
)
from tests._keys import KeySet

LATER = datetime(2099, 1, 1, tzinfo=UTC)  # an expiry that hasn't passed


def _settings(keys: KeySet, mode: str) -> Settings:
    return Settings(
        _env_file=None,
        telebirr_mode=mode,
        telebirr_private_key_path=keys.merchant_private_path,
        telebirr_public_key_path=keys.telebirr_public_path,
        telebirr_app_id="drop-test-app",
    )


@pytest.mark.parametrize(("mode", "cls"), [("mock", MockTelebirr), ("real", RealTelebirr)])
async def test_build_by_mode_satisfies_port(telebirr_keys: KeySet, mode: str, cls: type) -> None:
    port: TelebirrPort = build_telebirr(_settings(telebirr_keys, mode), max_connections=4)
    assert isinstance(port, cls)
    assert isinstance(port, TelebirrPort)
    await port.aclose()


def test_build_requires_keys(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="make keys"):
        # B27: in dev and test with the mock an unset path is `make keys`' file; an explicit None stays None
        unset = Settings(_env_file=None, telebirr_private_key_path=None, telebirr_public_key_path=None)
        build_telebirr(unset, max_connections=4)


async def test_real_network_methods_point_at_open_questions(telebirr_keys: KeySet) -> None:
    port = build_telebirr(_settings(telebirr_keys, "real"), max_connections=4)
    calls = [
        (port.exchange_auth_code("x"), "Q1"),
        (port.create_order(CreateOrderRequest(uuid.uuid4(), 100, "t", "https://n", LATER)), "Q2"),
        (port.query_order(uuid.uuid4()), "Q2"),
        (port.fetch_settlement(date(2026, 11, 21)), "Q5"),
    ]
    for call, question in calls:
        with pytest.raises(TelebirrUnavailable, match=f"docs/telebirr.md {question}"):
            await call
    await port.aclose()


async def test_real_verify_notify_works(telebirr_keys: KeySet) -> None:
    port = build_telebirr(_settings(telebirr_keys, "real"), max_connections=4)
    order_id = uuid.uuid4()
    body = sign_fields(
        telebirr_keys.telebirr_private(),
        {
            "notifyType": "PAYMENT",
            "appId": "drop-test-app",
            "merchOrderId": str(order_id),
            "status": "PAID",
            "amount": "25.00",
            "notifyTime": "2026-11-21T10:00:00.000+00:00",
        },
    )
    import json

    event = port.verify_notify(json.dumps(body).encode())
    assert (event.merch_order_id, event.amount_santim, event.trade_no) == (order_id, 2500, None)
    await port.aclose()


def test_sms_and_push_ports_are_protocols() -> None:
    class FakeSms:
        async def send_sms(self, msisdn: str, text: str, *, purpose: str, locale: str) -> str:
            return "m1"

        async def aclose(self) -> None:
            return None

    class FakePush:
        available = True

        async def push(self, open_id: str, title: str, body: str, *, deep_link: str | None = None) -> str:
            return "p1"

        async def aclose(self) -> None:
            return None

    assert isinstance(FakeSms(), SmsPort)
    assert isinstance(FakePush(), PushPort)
    assert not isinstance(object(), TelebirrPort)
