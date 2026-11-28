"""B10 notification test helpers: the real SMS sink app in-process, the mock push, a config, and snapshots.

- `sink_sms()`: `adapters/sms/sink.SinkSms` posting to `tools/sms_sink.py` through `httpx.ASGITransport` (the
  adapter's real HTTP path, no port). `tools.sms_sink.clear()` empties it.
- Snapshots are JSON files under `tests/snapshots/`. `DROP_UPDATE_SNAPSHOTS=1` rewrites them; otherwise a
  mismatch fails with both sides. No snapshot library (no new dependency).
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

import tools.sms_sink as sink
from app.adapters.push.mock import MockPush
from app.adapters.sms.sink import SinkSms
from app.modules.notifications.interface import NotifyConfig
from tests._claims import superuser_sql

SNAPSHOTS = Path(__file__).resolve().parent / "snapshots"
CONSENT_VERSION = "2026-11-19"


def sink_sms() -> SinkSms:
    sink.clear()
    return SinkSms("http://sink", timeout_s=5.0, transport=httpx.ASGITransport(app=sink.app))


def sink_messages() -> list[dict[str, Any]]:
    return list(sink._messages)


def config(*, push: bool = True, lag_s: int = 300, consent: str = CONSENT_VERSION) -> NotifyConfig:
    return NotifyConfig(
        push_available=push,
        consent_version=consent,
        support_phone="+251 11 000 0000",
        concurrency=4,
        batch=200,
        lease_s=60,
        cursor_lag_s=lag_s,
    )


def mock_push() -> MockPush:
    return MockPush()


_RESTRICT = {  # fixed statements (no column from a caller reaches the SQL)
    "break_until": (
        "INSERT INTO user_limits (user_id, break_until) "
        "VALUES (:u, clock_timestamp() + interval '7 days') "
        "ON CONFLICT (user_id) DO UPDATE SET break_until = EXCLUDED.break_until"
    ),
    "excluded_until": (
        "INSERT INTO user_limits (user_id, excluded_until) "
        "VALUES (:u, clock_timestamp() + interval '7 days') "
        "ON CONFLICT (user_id) DO UPDATE SET excluded_until = EXCLUDED.excluded_until"
    ),
}


async def restrict(admin_url: str, user_id: uuid.UUID, column: str) -> None:
    """B22c: a break (`break_until`) or an exclusion (`excluded_until`: set by staff only) for 7 days, written
    by the superuser (as B10's alert tests do; no API call, so no join or bid rule is involved)."""
    await superuser_sql(admin_url, _RESTRICT[column], {"u": user_id})


async def unrestrict(admin_url: str, user_id: uuid.UUID) -> None:
    """The break or exclusion is over (it ended a second ago)."""
    await superuser_sql(
        admin_url,
        "UPDATE user_limits SET break_until = clock_timestamp() - interval '1 second', "
        "excluded_until = clock_timestamp() - interval '1 second' WHERE user_id = :u",
        {"u": user_id},
    )


def assert_snapshot(name: str, value: Any) -> None:
    path = SNAPSHOTS / name
    rendered = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if os.environ.get("DROP_UPDATE_SNAPSHOTS") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8")
        return
    assert path.exists(), f"{path} is missing: run with DROP_UPDATE_SNAPSHOTS=1 and review the file"
    expected = path.read_text(encoding="utf-8")
    assert rendered == expected, f"snapshot {name} differs:\n--- expected\n{expected}\n--- got\n{rendered}"


async def notification_rows(engine: AsyncEngine, **where: Any) -> list[Any]:
    clauses = " AND ".join(f"{k} = :{k}" for k in where) or "true"
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(f"SELECT * FROM notifications WHERE {clauses} ORDER BY created_at, id"),
            where,
        )
        return list(rows)


async def set_user(engine: AsyncEngine, user_id: uuid.UUID, **columns: Any) -> None:
    sets = ", ".join(f"{k} = :{k}" for k in columns)
    async with engine.begin() as conn:
        await conn.execute(text(f"UPDATE users SET {sets} WHERE id = :id"), {**columns, "id": user_id})


def params_of(row: Any) -> dict[str, Any]:
    value = row.params
    return value if isinstance(value, dict) else json.loads(value)


def at(value: datetime) -> str:
    return value.isoformat()


async def invariants_clean(urls: Any) -> None:
    """`check_all` as `drop_readonly` (its column grants are part of what is checked) finds nothing."""
    from app.modules.invariants.interface import check_all
    from app.shared.db import create_engine, snapshot

    engine = create_engine(urls.readonly, pool_size=1, max_overflow=0)
    try:
        async with snapshot(engine) as conn:
            assert await check_all(conn) == []
    finally:
        await engine.dispose()
