"""modules/users: telebirr upsert, handles `Name_NN`, collisions, the 18+ gate."""

from __future__ import annotations

import itertools
import re
import uuid
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.users.interface import upsert_from_telebirr
from app.shared.db import db_now_ms, tx
from app.shared.errors import ProblemError
from app.shared.ports import TelebirrIdentity

pytestmark = pytest.mark.slow


def _identity(n: int = 1, name: str = "Selam Tesfaye", **kw: object) -> TelebirrIdentity:
    values: dict[str, object] = {
        "open_id": f"oid-{n}",
        "msisdn": f"2519{n:08d}",
        "name": name,
        "kyc_level": 2,
        "dob": date(1990, 1, 1),
    }
    values.update(kw)
    return TelebirrIdentity(**values)  # type: ignore[arg-type]


async def _upsert(
    engine: AsyncEngine, identity: TelebirrIdentity, randbelow: object = None
) -> tuple[str, bool]:
    async with tx(engine) as conn:
        now = await db_now_ms(conn)
        if randbelow is None:
            user = await upsert_from_telebirr(conn, identity, now)
        else:
            user = await upsert_from_telebirr(conn, identity, now, randbelow=randbelow)  # type: ignore[arg-type]
    return user.handle, user.created


async def test_first_login_creates_active_user_with_handle(app_engine: AsyncEngine) -> None:
    handle, created = await _upsert(app_engine, _identity())
    assert created and re.fullmatch(r"Selam_\d{2}", handle)
    async with app_engine.connect() as conn:
        row = (await conn.execute(text("SELECT status, msisdn, display_name FROM users"))).one()
    assert (row.status, row.msisdn, row.display_name) == ("ACTIVE", "+251900000001", "Selam Tesfaye")


async def test_handle_collisions_retry_and_widen(app_engine: AsyncEngine) -> None:
    always_zero = itertools.repeat(0)
    for n in range(1, 6):  # the 5 attempts at 2 digits all land on Selam_10 → users 2..5 widen
        await _upsert(app_engine, _identity(n), randbelow=lambda _m: next(always_zero))
    async with app_engine.connect() as conn:
        handles = sorted(r[0] for r in await conn.execute(text("SELECT handle FROM users")))
    assert handles == ["Selam_10", "Selam_100", "Selam_1000", "Selam_10000", "Selam_100000"]


async def test_second_login_keeps_handle_refreshes_kyc(app_engine: AsyncEngine) -> None:
    handle, _ = await _upsert(app_engine, _identity())
    again, created = await _upsert(
        app_engine, _identity(name="Selam T. Tesfaye", kyc_level=3, msisdn="0900000002")
    )
    assert (again, created) == (handle, False)
    async with app_engine.connect() as conn:
        row = (await conn.execute(text("SELECT kyc_level, display_name, msisdn FROM users"))).one()
    assert (row.kyc_level, row.display_name, row.msisdn) == (3, "Selam T. Tesfaye", "+251900000002")


@pytest.mark.parametrize(
    ("kw", "code"),
    [
        ({"dob": date(2015, 1, 1)}, "AGE_RESTRICTED"),
        ({"dob": None, "kyc_level": 1}, "AGE_RESTRICTED"),
        ({"msisdn": "not-a-number"}, "UNAUTHENTICATED"),
    ],
)
async def test_refusals_write_nothing(app_engine: AsyncEngine, kw: dict[str, object], code: str) -> None:
    with pytest.raises(ProblemError) as err:
        await _upsert(app_engine, _identity(**kw))  # type: ignore[arg-type]
    assert err.value.code == code
    async with app_engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM users"))).scalar_one() == 0


async def test_no_dob_with_level_2_is_allowed(app_engine: AsyncEngine) -> None:
    _, created = await _upsert(app_engine, _identity(dob=None, kyc_level=2))
    assert created


async def test_ethiopic_name_handle(app_engine: AsyncEngine) -> None:
    handle, _ = await _upsert(app_engine, _identity(name="ሰላም ተስፋዬ"))
    assert handle.startswith("ሰላም_")


async def test_user_id_is_uuid7(app_engine: AsyncEngine) -> None:
    await _upsert(app_engine, _identity())
    async with app_engine.connect() as conn:
        user_id = (await conn.execute(text("SELECT id FROM users"))).scalar_one()
    assert uuid.UUID(str(user_id)).version == 7
