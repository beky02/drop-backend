"""B14: `audit.write` takes a canonical UUID for the id it is, never for a phone number, and still refuses
every phone number in any spelling.

The bug: `MSISDN_RE` allows one separator between digits, so a UUID whose groups read `2519-dddd-dddd`
contains an Ethiopian mobile number in the regex's eyes. About 1 random UUIDv7 in 2,000,000 does, and for that
id it is permanent: an engine whose own id matches couldn't start or close any drop (its `engineId` is in
every lifecycle audit row). Random UUIDs almost never hit it, so the property also builds ones that do
(plan reading 1).
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.audit.interface import verify_chain, write
from app.modules.lifecycle.interface import close_due, run_action
from app.shared.db import tx
from app.shared.ids import uuid7
from tests._drops import insert_drop, insert_product

pytestmark = pytest.mark.slow
XFAIL = pytest.mark.xfail(strict=True, reason="B14: fixed by the next commit")

READS_LIKE_A_PHONE = "0193a2b4-2519-7123-8567-0123456789ab"  # "2519-7123-8567": +251 9 1237 1238 567


async def _write(engine: AsyncEngine, data: dict[str, Any]) -> None:
    async with tx(engine) as conn:
        await write(
            conn,
            actor_type="SYSTEM",
            actor_id=None,
            action="b14.test",
            entity="drop",
            entity_id=None,
            data=data,
        )


def _hex(digits_only: bool, n: int) -> st.SearchStrategy[str]:
    alphabet = "0123456789" if digits_only else "0123456789abcdef"
    return st.text(alphabet=alphabet, min_size=n, max_size=n)


@st.composite
def phone_like_uuids(draw: st.DrawFn) -> str:
    """Canonical UUIDs where `MSISDN_RE` matches. `251` must start a group (a letter or digit before it breaks
    the match) and the 8 digits after `251[79]` must end at a dash: so the number starts the first group
    (`251Xdddd-dddd-`) or the second (`251X-dddd-dddd-`). It can't end inside the 12-character last group."""
    groups = [draw(_hex(False, 8)), draw(_hex(False, 4)), draw(_hex(False, 4)), draw(_hex(False, 4))]
    lead = "251" + draw(st.sampled_from("79"))
    if draw(st.booleans()):
        groups[0], groups[1] = lead + draw(_hex(True, 4)), draw(_hex(True, 4))
    else:
        groups[1], groups[2], groups[3] = lead, draw(_hex(True, 4)), draw(_hex(True, 4))
    value = "-".join([*groups, draw(_hex(False, 12))])
    assert value == str(uuid.UUID(value))  # canonical by construction
    return value


def _uuid7_text() -> st.SearchStrategy[str]:
    return st.builds(lambda: str(uuid7()))


UUIDS = st.one_of(phone_like_uuids(), st.uuids(version=4).map(str), _uuid7_text())


# ---------------------------------------------------------------- criterion 1
@XFAIL
async def test_accepts_a_uuid_that_reads_like_a_phone_number(app_engine: AsyncEngine) -> None:
    await _write(
        app_engine,
        {"dropId": READS_LIKE_A_PHONE, "ids": [READS_LIKE_A_PHONE], "by": {"user": READS_LIKE_A_PHONE}},
    )
    async with app_engine.connect() as conn:
        stored = (
            await conn.execute(text("SELECT data FROM audit_log ORDER BY id DESC LIMIT 1"))
        ).scalar_one()
        assert stored["dropId"] == READS_LIKE_A_PHONE  # stored as it came, not as the stand-in
        assert await verify_chain(conn) == []


@XFAIL
@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(value=UUIDS)
async def test_accepts_any_canonical_uuid(app_engine: AsyncEngine, value: str) -> None:
    await _write(app_engine, {"subjectId": value, "approvalId": value})


# ---------------------------------------------------------------- criterion 2
@XFAIL
async def test_engine_with_such_an_id_starts_and_closes_a_drop(app_engine: AsyncEngine) -> None:
    engine_id = uuid.UUID(READS_LIKE_A_PHONE)
    async with tx(app_engine) as conn:
        product = await insert_product(conn)
        drop, _ = await insert_drop(
            conn, product, start_in=timedelta(seconds=-1), entry_fee_santim=0, min_registrations=0
        )
    started = await run_action(app_engine, "start", drop, engine_id=engine_id)
    assert (started.result, started.detail) == ("DONE", "STARTED")
    async with tx(app_engine) as conn:
        await conn.execute(
            text(
                "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) WHERE id = :d"
            ),
            {"d": drop},
        )
    assert (await close_due(app_engine, drop, engine_id=engine_id)).closed
    async with app_engine.connect() as conn:
        rows = (
            await conn.execute(
                text("SELECT action, data->>'engineId' FROM audit_log WHERE entity_id = :d ORDER BY id"),
                {"d": drop},
            )
        ).all()
        assert rows and {engine for _, engine in rows} == {READS_LIKE_A_PHONE}
        assert await verify_chain(conn) == []


# ---------------------------------------------------------------- criterion 3
@pytest.mark.parametrize(
    "data",
    [
        {"subjectId": READS_LIKE_A_PHONE.upper()},  # not canonical: a client's string, checked as text
        {"subjectId": "{" + READS_LIKE_A_PHONE + "}"},
        {"subjectId": "urn:uuid:" + READS_LIKE_A_PHONE},
        {"subjectId": READS_LIKE_A_PHONE[:23]},  # truncated
        {"note": f"call +251 91 234 5678 about {READS_LIKE_A_PHONE}"},
        {"token": READS_LIKE_A_PHONE},  # a sensitive key hides any text, a UUID too
        {"ids": ["0911234567", READS_LIKE_A_PHONE]},
    ],
    ids=["upper", "braces", "urn", "truncated", "sentence", "token", "list"],
)
async def test_still_refuses(app_engine: AsyncEngine, data: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="PII"):
        await _write(app_engine, data)
