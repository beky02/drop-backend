"""B25e: the start lead setting (`MIN_START_LEAD_S`) reaches admin create, publish and the postpone, both its
request and its approval (criteria 1 and 3). The default's 15 minutes stay pinned by `test_admin_drops_api.py`
and `test_admin_postpone_api.py`, unchanged.

No clock read against a deadline (B13a): every start is minutes away, as in the 15-minute tests; the
sub-minute boundary (59 s refused at a 1-minute lead) is pinned on fixed clocks in
`tests/unit/test_b25e_start_lead.py` and `tests/unit/core/test_schedule.py`.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import to_ms
from app.shared.db import create_engine, tx
from tests._api import ApiRig, start_api, stop_api
from tests._db import ADMIN_A, ADMIN_B, DbUrls
from tests._keys import KeySet

pytestmark = pytest.mark.slow

DAY = timedelta(days=1)


@asynccontextmanager
async def _rig(urls: DbUrls, keys: KeySet, redis_url: str, lead_s: int) -> AsyncIterator[ApiRig]:
    engine = create_engine(urls.app, pool_size=10, max_overflow=0)
    api, lifespan = await start_api(engine, keys, urls, redis_url, min_start_lead_s=lead_s)
    try:
        assert api.settings.min_start_lead_s == lead_s
        yield api
    finally:
        await stop_api(api, lifespan)
        await engine.dispose()


async def _row(engine: AsyncEngine, drop: uuid.UUID | str) -> Any:
    async with engine.connect() as conn:
        return (await conn.execute(text("SELECT * FROM drops WHERE id = :d"), {"d": drop})).one()


async def _set(engine: AsyncEngine, sql: str, **params: Any) -> None:
    async with tx(engine) as conn:
        await conn.execute(text(sql), params)


async def _approval_status(engine: AsyncEngine, approval_id: str) -> str:
    async with engine.connect() as conn:
        status = (
            await conn.execute(text("SELECT status FROM admin_approvals WHERE id = :id"), {"id": approval_id})
        ).scalar_one()
    return str(status)


def _too_soon(resp: Any) -> dict[str, Any]:
    assert resp.status_code == 422, resp.text
    body: dict[str, Any] = resp.json()
    (error,) = body["errors"]
    assert (body["code"], error["loc"], error["type"]) == (
        "VALIDATION",
        ["body", "startAt"],
        "guardrail.start_too_soon",
    )
    return body


async def _create(api: ApiRig, start_in: timedelta) -> Any:
    body = await api.drop_body(start_in=start_in)
    return await api.client.post("/v1/admin/drops", json=body, headers=api.admin_headers("OPS"))


# ------------------------------------------------------------------ criterion 1
async def test_a_one_minute_lead_creates_and_publishes_a_drop_five_minutes_out(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> None:
    """Staging's setting (60 s): the owner's test drop, made and published to start 5 minutes later, which the
    default 15 minutes refuse (`test_admin_drops_api.py::test_create_start_lead_is_15_minutes`)."""
    async with _rig(clean_db, telebirr_keys, redis_url, 60) as api:
        created = await _create(api, timedelta(minutes=5))
        assert created.status_code == 201, created.text
        published = await api.publish(created.json()["id"])
        assert published["status"] == "SCHEDULED"
        upcoming = (await api.client.get("/v1/drops", params={"status": "upcoming"})).json()["items"]
        assert [d["id"] for d in upcoming] == [created.json()["id"]]


async def test_a_short_lead_still_refuses_a_start_too_soon(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> None:
    """A 5-minute lead (minutes on both sides, B13a): create refuses a start 4 minutes away (422) and publish
    a DRAFT whose start came within 4 minutes (409); both texts name the lead the server uses."""
    async with _rig(clean_db, telebirr_keys, redis_url, 300) as api:
        soon = _too_soon(await _create(api, timedelta(minutes=4)))
        assert soon["detail"] == "the start must be at least 5 minutes away (players get notice of it)"
        draft = await _create(api, timedelta(minutes=10))
        assert draft.status_code == 201, draft.text
        await _set(
            api.engine,
            "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
            "+ interval '4 minutes' WHERE id = :d",
            d=draft.json()["id"],
        )
        late = await api.client.post(
            f"/v1/admin/drops/{draft.json()['id']}/publish",
            json={"reason": "ready for users"},
            headers=api.admin_headers("OPS"),
        )
        assert (late.status_code, late.json()["code"]) == (409, "INVALID_STATE"), late.text
        assert (
            late.json()["detail"] == "publish at least 5 minutes before the start: players get notice of it"
        )
        assert (await _row(api.engine, draft.json()["id"])).status == "DRAFT"


# ------------------------------------------------------------------ criterion 3
async def test_the_postpone_uses_the_setting(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> None:
    """A 5-minute lead: the request takes a new start 10 minutes out (15 minutes refuse it:
    `test_admin_postpone_api.py::test_refusals`) and the approval applies it, re-checked with the same lead; a
    requested start that came within 4 minutes is refused at the approval, and the request stays PENDING."""
    async with _rig(clean_db, telebirr_keys, redis_url, 300) as api:
        drop = await api.scheduled_drop()
        await _set(
            api.engine,
            "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
            "+ interval '2 minutes' WHERE id = :d",
            d=drop,
        )
        near = (await _row(api.engine, drop)).start_at
        new_start = near + timedelta(minutes=8)  # 10 minutes from now
        asked = await api.postpone(drop, new_start, sub=ADMIN_A)
        assert asked.status_code == 202, asked.text
        approved = await api.postpone(drop, new_start, approval_id=asked.json()["approvalId"], sub=ADMIN_B)
        assert approved.status_code == 200, approved.text
        row = await _row(api.engine, drop)
        assert (row.status, to_ms(row.start_at), to_ms(row.postponed_from_start_at)) == (
            "SCHEDULED",
            to_ms(new_start),
            to_ms(near),
        )
        assert await _approval_status(api.engine, asked.json()["approvalId"]) == "APPROVED"

        other = await api.scheduled_drop()  # starts in 2 h
        start = (await _row(api.engine, other)).start_at
        request = await api.postpone(other, start + DAY, sub=ADMIN_A)
        assert request.status_code == 202, request.text
        approval_id = request.json()["approvalId"]
        migrator = create_engine(clean_db.migrator, pool_size=1, max_overflow=0)
        try:  # as in test_admin_postpone_api: 0023's guard off for the one statement that moves the request
            async with migrator.begin() as conn:
                await conn.execute(
                    text("ALTER TABLE admin_approvals DISABLE TRIGGER admin_approvals_write_guard")
                )
                await conn.execute(
                    text(
                        "UPDATE admin_approvals SET start_at = date_trunc('milliseconds', clock_timestamp()) "
                        "+ interval '4 minutes' WHERE id = :id"
                    ),
                    {"id": approval_id},
                )
                await conn.execute(
                    text("ALTER TABLE admin_approvals ENABLE TRIGGER admin_approvals_write_guard")
                )
                await conn.execute(
                    text(
                        "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
                        "+ interval '2 minutes' WHERE id = :d"
                    ),
                    {"d": other},
                )
        finally:
            await migrator.dispose()
        async with api.engine.connect() as conn:
            requested = (
                await conn.execute(
                    text("SELECT start_at FROM admin_approvals WHERE id = :id"), {"id": approval_id}
                )
            ).scalar_one()
        late = _too_soon(await api.postpone(other, requested, approval_id=approval_id, sub=ADMIN_B))
        assert late["detail"] == "the new start must be at least 5 minutes away"
        assert await _approval_status(api.engine, approval_id) == "PENDING"
