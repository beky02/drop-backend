"""Regression tests for the B04 review findings (security M1/M3, concurrency #1-#4, contract #2)."""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

import pytest
import structlog
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.users import service as users_service
from app.shared.db import create_engine, tx
from app.shared.logging import configure_logging
from tests._api import MSISDN, ApiRig
from tests._db import DbUrls

pytestmark = pytest.mark.slow


# ---------------------------------------------------------------- security M1: the 500 path leaks nothing
async def test_unhandled_error_logs_no_message_and_is_not_reraised(
    api: ApiRig,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    session = await api.login()
    name, dob = "Abebe Kebede", "1994-05-17"

    async def boom(*_: object, **__: object) -> None:
        raise RuntimeError(f"Failing row contains ({name}, {dob}, +{MSISDN})")

    monkeypatch.setattr(users_service, "get_profile", boom)
    configure_logging("DEBUG", json=True)
    capsys.readouterr()
    caplog.set_level(logging.DEBUG)
    resp = await api.client.get("/v1/me", headers=api.bearer(session))  # would raise here if re-raised
    assert resp.status_code == 500
    assert resp.headers["content-type"] == "application/problem+json"
    assert resp.json()["code"] == "INTERNAL"
    captured = capsys.readouterr()
    everything = captured.out + captured.err + caplog.text + resp.text
    assert '"event": "unhandled_exception"' in captured.out and "RuntimeError" in captured.out
    assert '"frames"' in captured.out  # where it happened is kept
    for secret in (name, dob, MSISDN, "Failing row"):
        assert secret not in everything
    structlog.reset_defaults()


# ---------------------------------------------------------------- concurrency #4: lock_timeout → 503
async def test_lock_timeout_is_a_retryable_503(api: ApiRig, app_engine: AsyncEngine) -> None:
    session = await api.consented_session()
    user_id = (await api.me(session))["userId"]
    async with app_engine.connect() as holder:
        await holder.execute(text("INSERT INTO user_limits (user_id) VALUES (:u)"), {"u": user_id})
        await holder.execute(text("SELECT 1 FROM user_limits WHERE user_id = :u FOR UPDATE"), {"u": user_id})
        key = uuid.uuid4()
        resp = await api.client.put(
            "/v1/me/limits", json={"dailyLimitSantim": 100}, headers=api.write_headers(session, key)
        )
        await holder.rollback()
    assert resp.status_code == 503
    assert resp.headers["retry-after"] == "1"
    assert resp.json()["code"] == "INTERNAL"
    retry = await api.client.put(  # same key: the busy attempt stored nothing, so this one applies
        "/v1/me/limits", json={"dailyLimitSantim": 100}, headers=api.write_headers(session, key)
    )
    assert retry.status_code == 200 and retry.json()["dailyLimitSantim"] == 100


# ---------------------------------------------------------------- concurrency #1: user locks don't block FKs
async def test_user_lock_does_not_block_child_inserts(api: ApiRig, clean_db: DbUrls) -> None:
    session = await api.consented_session()
    user_id = uuid.UUID((await api.me(session))["userId"])
    engine = create_engine(clean_db.app, pool_size=2, max_overflow=0)
    try:
        async with engine.connect() as holder:
            await users_service.lock_user(holder, user_id)  # what consent / preferences hold
            # B13: no time bound. FOR UPDATE would wait for lock_timeout (2 s) and the insert would fail: the
            # outcome proves it.
            async with tx(engine) as conn:  # what a B05 join does under the drop lock
                await conn.execute(text("INSERT INTO wallets (user_id) VALUES (:u)"), {"u": user_id})
            await holder.rollback()
    finally:
        await engine.dispose()


# ------------------------------------------ contract #2 / concurrency #3: a raced key is 422 or 503 (B21e)
async def test_same_key_raced_across_routes_is_422_or_503_not_500(api: ApiRig) -> None:
    """Never a 500. Since B21e both routes take the key first without waiting: the second is 503 while the
    first holds it, or 422 after it committed (the key answers for another request)."""
    session = await api.consented_session()
    for _ in range(5):
        key = uuid.uuid4()
        results = await asyncio.gather(
            api.client.patch(
                "/v1/me/preferences", json={"locale": "en"}, headers=api.write_headers(session, key)
            ),
            api.client.post(
                "/v1/me/break", json={"duration": "24h"}, headers=api.write_headers(session, key)
            ),
        )
        statuses = sorted(r.status_code for r in results)
        assert 500 not in statuses, statuses
        assert statuses[0] == 200 and statuses[1] in (422, 503), statuses


# ---------------------------------------------------------------- security M3: no audit for no-ops
async def test_repeated_settings_writes_dont_audit(api: ApiRig) -> None:
    session = await api.consented_session()
    for _ in range(3):  # three fresh keys, same values
        resp = await api.client.put(
            "/v1/me/limits", json={"dailyLimitSantim": 10_000}, headers=api.write_headers(session)
        )
        assert resp.status_code == 200
    await api.client.post("/v1/me/break", json={"duration": "30d"}, headers=api.write_headers(session))
    shorter = await api.client.post(
        "/v1/me/break", json={"duration": "24h"}, headers=api.write_headers(session)
    )
    assert shorter.status_code == 200
    async with api.engine.connect() as conn:
        rows: dict[str, Any] = {
            str(a): int(n)
            for a, n in await conn.execute(text("SELECT action, count(*) FROM audit_log GROUP BY action"))
        }
        data = (
            await conn.execute(text("SELECT data FROM audit_log WHERE action = 'limits.changed'"))
        ).scalar_one()
    assert rows["limits.changed"] == 1 and rows["limits.break_started"] == 1
    assert data["previous"]["dailyLimitSantim"] == 30_000 and data["maturedRaiseApplied"] is False


# ---------------------------------------------------------------- security L11: bound values never in errors
async def test_db_errors_hide_bound_parameters(app_engine: AsyncEngine) -> None:
    """`hide_parameters=True` keeps SQLAlchemy's `[parameters: …]` listing out of error text. Driver messages
    can still quote a value (asyncpg's client-side encoding errors, a DETAIL line), which is why the 500 path
    never logs exception messages (test above)."""
    secret = "+251912345642-Abebe"
    with pytest.raises(DBAPIError) as err:
        async with tx(app_engine) as conn:
            await conn.execute(text("SELECT 1 / 0 WHERE CAST(:v AS text) IS NOT NULL"), {"v": secret})
    assert "parameters hidden" in str(err.value)
    assert secret not in str(err.value)
