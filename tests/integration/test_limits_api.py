"""B04 criterion 3: raising a limit sets `pending*` and applies only after 24 h; lowering is immediate."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.money import Santim
from app.modules.limits.interface import change_limits, charge_counters, effective_limits
from app.shared.db import db_now_ms, tx
from app.shared.errors import ProblemError
from tests._api import ApiRig

pytestmark = pytest.mark.slow
H24 = timedelta(hours=24)
MS = timedelta(milliseconds=1)


async def _put(api: ApiRig, session: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    resp = await api.client.put("/v1/me/limits", json=body, headers=api.write_headers(session))
    assert resp.status_code == 200, resp.text
    out: dict[str, Any] = resp.json()
    return out


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


async def test_lower_is_immediate(api: ApiRig) -> None:
    session = await api.consented_session()
    out = await _put(api, session, {"dailyLimitSantim": 10_000, "monthlyLimitSantim": 50_000})
    assert (out["dailyLimitSantim"], out["monthlyLimitSantim"]) == (10_000, 50_000)
    assert out["pendingEffectiveAt"] is None
    assert (await api.me(session))["limits"] == out


async def test_raise_is_pending_then_applies_after_24h(api: ApiRig) -> None:
    session = await api.consented_session()
    await _put(api, session, {"dailyLimitSantim": 10_000})
    before = datetime.now().astimezone()
    raised = await _put(api, session, {"dailyLimitSantim": 25_000})
    assert raised["dailyLimitSantim"] == 10_000  # still the old one
    assert raised["pendingDailyLimitSantim"] == 25_000
    effective_at = _ts(raised["pendingEffectiveAt"])
    assert before + H24 - timedelta(minutes=1) < effective_at < before + H24 + timedelta(minutes=1)
    assert raised["pendingEffectiveAt"].endswith("Z") and len(raised["pendingEffectiveAt"]) == 24  # ms, UTC

    me = await api.me(session)
    assert me["limits"]["dailyLimitSantim"] == 10_000 and me["limits"]["pendingDailyLimitSantim"] == 25_000
    user_id = uuid.UUID(me["userId"])
    async with tx(api.engine) as conn:  # the spend path uses the old limit too
        with pytest.raises(ProblemError) as err:
            await charge_counters(conn, user_id, Santim(10_001), await db_now_ms(conn))
    assert err.value.code == "LIMIT_REACHED_DAILY"

    # time travel: 24 h have passed (only the stored effective time moves; the DB clock still decides)
    async with api.engine.begin() as conn:
        await conn.execute(
            text("UPDATE user_limits SET pending_effective_at = clock_timestamp() - interval '1 millisecond'")
        )
    me = await api.me(session)
    assert me["limits"]["dailyLimitSantim"] == 25_000
    assert (me["limits"]["pendingDailyLimitSantim"], me["limits"]["pendingEffectiveAt"]) == (None, None)
    async with tx(api.engine) as conn:
        snap = await charge_counters(conn, user_id, Santim(20_000), await db_now_ms(conn))
    assert snap.daily_limit_santim == 25_000


async def test_raise_boundary_with_db_clock(api: ApiRig) -> None:
    session = await api.consented_session()
    user_id = uuid.UUID((await api.me(session))["userId"])
    async with tx(api.engine) as conn:
        now = await db_now_ms(conn)
        await change_limits(conn, user_id, now, daily=Santim(10_000))
        state, _ = await change_limits(conn, user_id, now, daily=Santim(20_000))
    assert state.pending_effective_at == now + H24
    async with tx(api.engine) as conn:
        assert (await effective_limits(conn, user_id, now + H24 - MS)).daily_limit_santim == 10_000
        assert (await effective_limits(conn, user_id, now + H24)).daily_limit_santim == 20_000


async def test_lower_cancels_pending_raise(api: ApiRig) -> None:
    session = await api.consented_session()
    await _put(api, session, {"dailyLimitSantim": 10_000})
    await _put(api, session, {"dailyLimitSantim": 20_000})
    out = await _put(api, session, {"dailyLimitSantim": 5_000})
    assert (out["dailyLimitSantim"], out["pendingDailyLimitSantim"], out["pendingEffectiveAt"]) == (
        5_000,
        None,
        None,
    )


@pytest.mark.parametrize(
    "body",
    [
        {"dailyLimitSantim": 30_001},  # above the maximum (plan D2)
        {"monthlyLimitSantim": 200_001},
        {"dailyLimitSantim": -1},
        {"dailyLimitSantim": 100.0},  # strict: no floats in money
        {"dailyLimitSantim": "100"},
        {"dailyLimitSantim": None},
        {},
        {"weeklyLimitSantim": 1},
    ],
)
async def test_invalid_limits_422(api: ApiRig, body: dict[str, Any]) -> None:
    session = await api.consented_session()
    resp = await api.client.put("/v1/me/limits", json=body, headers=api.write_headers(session))
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")
    assert "100" not in str(resp.json().get("errors"))  # inputs are never echoed


async def test_limits_change_is_audited(api: ApiRig) -> None:
    session = await api.consented_session()
    await _put(api, session, {"dailyLimitSantim": 10_000})
    async with api.engine.connect() as conn:
        rows = (
            (await conn.execute(text("SELECT data FROM audit_log WHERE action = 'limits.changed'")))
            .scalars()
            .all()
        )
    assert len(rows) == 1
    data = rows[0]
    assert data["requestedDailyLimitSantim"] == 10_000 and data["dailyLimitSantim"] == 10_000


async def test_spent_shows_in_view(api: ApiRig) -> None:
    session = await api.consented_session()
    user_id = uuid.UUID((await api.me(session))["userId"])
    async with tx(api.engine) as conn:
        await charge_counters(conn, user_id, Santim(1_500), await db_now_ms(conn))
    limits = (await api.me(session))["limits"]
    assert (limits["todaySpentSantim"], limits["monthSpentSantim"]) == (1_500, 1_500)
