"""B04 criterion 4: a break sets `breakUntil`; `limits.assert_can_play` (the B05/B06 join/bid hook) answers
`ON_BREAK`. The endpoint-level ON_BREAK assertions live in B05/B06."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.breaks import break_end
from app.modules.limits.interface import assert_can_play
from app.shared.db import db_now_ms, tx
from app.shared.errors import ProblemError
from tests._api import ApiRig

pytestmark = pytest.mark.slow


async def _break(api: ApiRig, session: dict[str, Any], duration: str) -> str:
    resp = await api.client.post(
        "/v1/me/break", json={"duration": duration}, headers=api.write_headers(session)
    )
    assert resp.status_code == 200, resp.text
    until: str = resp.json()["breakUntil"]
    return until


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


async def test_break_24h_sets_break_until(api: ApiRig) -> None:
    session = await api.consented_session()
    async with api.engine.connect() as conn:
        db_before = await db_now_ms(conn)
    until = _ts(await _break(api, session, "24h"))
    assert db_before + timedelta(hours=24) <= until < db_before + timedelta(hours=24, seconds=30)
    assert (await api.me(session))["breakUntil"] == until.astimezone(UTC).isoformat(
        timespec="milliseconds"
    ).replace("+00:00", "Z")


async def test_assert_can_play_on_break_raises_on_break(api: ApiRig) -> None:
    session = await api.consented_session()
    user_id = uuid.UUID((await api.me(session))["userId"])
    async with tx(api.engine) as conn:
        await assert_can_play(conn, user_id, await db_now_ms(conn))  # not on a break yet
    until = await _break(api, session, "24h")
    async with tx(api.engine) as conn:
        with pytest.raises(ProblemError) as err:
            await assert_can_play(conn, user_id, await db_now_ms(conn))
    assert (err.value.code, err.value.status, err.value.extra) == ("ON_BREAK", 409, {"breakUntil": until})
    async with tx(api.engine) as conn:  # after it ends, play is allowed again
        await assert_can_play(conn, user_id, _ts(until))


async def test_assert_can_play_excluded(api: ApiRig) -> None:
    session = await api.consented_session()
    user_id = uuid.UUID((await api.me(session))["userId"])
    await _break(api, session, "24h")
    async with api.engine.begin() as conn:  # ops-imposed exclusion (no B04 endpoint sets it)
        await conn.execute(
            text("UPDATE user_limits SET excluded_until = clock_timestamp() + interval '1 year'")
        )
    async with tx(api.engine) as conn:
        with pytest.raises(ProblemError) as err:
            await assert_can_play(conn, user_id, await db_now_ms(conn))
    assert err.value.code == "EXCLUDED"  # checked before ON_BREAK
    assert (await api.me(session))["excludedUntil"] is not None


async def test_break_never_shortens(api: ApiRig) -> None:
    session = await api.consented_session()
    long_end = await _break(api, session, "30d")
    assert await _break(api, session, "24h") == long_end
    assert await _break(api, session, "7d") == long_end


async def test_break_6m_calendar_months(api: ApiRig) -> None:
    session = await api.consented_session()
    async with api.engine.connect() as conn:
        db_before = await db_now_ms(conn)
    until = _ts(await _break(api, session, "6m"))
    assert break_end(db_before, "6m") <= until < break_end(db_before, "6m") + timedelta(seconds=30)


async def test_break_is_audited_and_requires_known_duration(api: ApiRig) -> None:
    session = await api.consented_session()
    await _break(api, session, "7d")
    bad = await api.client.post("/v1/me/break", json={"duration": "1y"}, headers=api.write_headers(session))
    assert (bad.status_code, bad.json()["code"]) == (422, "VALIDATION")
    async with api.engine.connect() as conn:
        rows = (
            (await conn.execute(text("SELECT data FROM audit_log WHERE action = 'limits.break_started'")))
            .scalars()
            .all()
        )
    assert [r["duration"] for r in rows] == ["7d"]


async def test_on_break_user_can_still_lower_limits_and_read(api: ApiRig) -> None:
    session = await api.consented_session()
    await _break(api, session, "24h")
    resp = await api.client.put(
        "/v1/me/limits", json={"dailyLimitSantim": 1_000}, headers=api.write_headers(session)
    )
    assert resp.status_code == 200
    assert (await api.me(session))["breakUntil"] is not None
