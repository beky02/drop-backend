"""B09d (S2-15): what an unverified body costs on disk, and the alert when too many arrive in an hour.

`test_unverified_row_size` measures one row (8 KiB random body, its first KiB kept, size and hash, every
index) and writes `build/b09d_storage.json`; ADR-015 and B12 quote it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.modules.topups import evidence, webhooks
from app.modules.topups.growth import GROWTH_ALERT, uuid7_floor, watch_unverified
from app.shared.ids import uuid7
from tests._payments import PayRig

pytestmark = pytest.mark.slow

ROWS = 2_000
PER_DAY_AT_THE_LIMIT = 120 * 60 * 24  # RATE_LIMIT_WEBHOOK_INVALID_ALL_COUNT per 60 s, all day
OUT = Path(__file__).resolve().parents[2] / "build" / "b09d_storage.json"


async def _size(pay: PayRig) -> int:
    engine = create_async_engine(pay.urls.admin)
    try:
        async with engine.connect() as conn:
            return int(
                (await conn.execute(text("SELECT pg_total_relation_size('payment_events')"))).scalar_one()
            )
    finally:
        await engine.dispose()


async def test_unverified_row_size(pay: PayRig) -> None:
    before = await _size(pay)
    for _ in range(ROWS):
        await evidence.store(
            pay.engine,
            evidence.NOTIFY_PAYMENT,
            raw=os.urandom(8192),  # random: nothing compresses
            keep=webhooks.UNVERIFIED_KEPT_BYTES,
            fields=None,
            valid=False,
            merch_order_id=None,
        )
    per_row = (await _size(pay) - before) / ROWS
    figures = {
        "rows": ROWS,
        "bytes_per_row": round(per_row),
        "rows_per_day_at_the_global_limit": PER_DAY_AT_THE_LIMIT,
        "mb_per_day_at_the_global_limit": round(per_row * PER_DAY_AT_THE_LIMIT / 1e6),
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(figures, indent=2) + "\n")
    assert per_row < 1_500, figures


def test_uuid7_floor_orders_before_that_millisecond() -> None:
    now = uuid7()
    ms = now.int >> 80
    assert uuid7_floor(ms) <= now < uuid7_floor(ms + 1)


async def _unverified(pay: PayRig, n: int) -> None:
    for _ in range(n):
        await evidence.store(
            pay.engine,
            evidence.NOTIFY_PAYMENT,
            raw=b"junk",
            keep=1024,
            fields=None,
            valid=False,
            merch_order_id=None,
        )


async def test_growth_alert_fires_over_the_threshold(pay: PayRig, monkeypatch: pytest.MonkeyPatch) -> None:
    alerts: list[str] = []
    monkeypatch.setattr("sentry_sdk.capture_message", lambda message, **_: alerts.append(message))
    await _unverified(pay, 3)
    session, _ = await pay.user()
    await pay.pay(await pay.order(session))  # a verified one doesn't count
    growth = await watch_unverified(pay.engine, alert_over=2)
    assert (growth.rows, growth.kept_bytes) == (3, 12)
    assert alerts == [GROWTH_ALERT]


async def test_growth_alert_quiet_below_it(pay: PayRig, monkeypatch: pytest.MonkeyPatch) -> None:
    alerts: list[str] = []
    monkeypatch.setattr("sentry_sdk.capture_message", lambda message, **_: alerts.append(message))
    await _unverified(pay, 2)
    await pay.as_superuser(  # an old one is outside the hour
        "INSERT INTO payment_events (id, source, raw_body, raw_bytes, signature_valid, received_at) "
        "VALUES (:id, 'notify.payment', '{}', 'x', false, clock_timestamp() - interval '2 hours')",
        id=uuid7_floor((uuid7().int >> 80) - 7_200_000),
    )
    assert (await watch_unverified(pay.engine, alert_over=2)).rows == 2
    assert alerts == []
