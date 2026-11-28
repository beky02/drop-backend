"""B23d: migration 0017 (plan §2 criteria 10–11, D3–D7). At head on the test database, as the app role: the
redefined `guard_prize_claim()` and the two CHECKs. On the migration database: the backfill (an ended claim
too, with the guard disabled only around it), the downgrade back to 0011's exact function and its refusal.

Times are compared with values the test wrote or read from the database (B13a), never the wall clock.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.shared.ids import uuid7
from tests._api import ApiRig
from tests._claims import (
    SLOT,
    Awarded,
    as_phone_account,
    attempt,
    awarded_drop,
    claim,
    claims_rig,
    finished_back,
    patch,
)
from tests._db import DbUrls, alembic_config
from tests._keys import KeySet

pytestmark = pytest.mark.slow

BEFORE = "0016_no_hard_stop"
TYPED = "0017_claim_typed_name"
NAME = "Selam Gebre"
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)

_GUARD_DEF = "SELECT pg_get_functiondef('public.guard_prize_claim()'::regprocedure)"
_GUARD_ENABLED = (
    "SELECT tgenabled::text FROM pg_trigger WHERE tgrelid = 'public.prize_claims'::regclass "
    "AND tgname = 'prize_claims_guard'"
)
_COLUMNS = (
    "SELECT column_name, is_nullable FROM information_schema.columns WHERE table_schema = 'public' "
    "AND table_name = 'prize_claims'"
)


# ---------------------------------------------------------------- at head, as the app role
@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


@pytest.fixture
async def typed(rig: ApiRig) -> Awarded:
    """A claim whose name was typed (an account made by phone)."""
    won = await awarded_drop(rig, losers=0, prefix="Typed")
    await as_phone_account(rig, won)
    assert (await claim(rig, won, name=NAME)).status_code == 200
    return won


async def _app_sql(rig: ApiRig, statement: str, params: dict[str, Any]) -> None:
    async with rig.engine.begin() as conn:
        await conn.execute(text(statement), params)


async def _refused(rig: ApiRig, statement: str, params: dict[str, Any], match: str) -> None:
    with pytest.raises(DBAPIError) as caught:
        await _app_sql(rig, statement, params)
    assert getattr(caught.value.orig, "sqlstate", None) == "23514", caught.value
    assert match in str(caught.value.orig)


async def test_the_guard_is_enabled_at_head(rig: ApiRig) -> None:
    """The backfill disabled `prize_claims_guard` for one UPDATE: it is enabled again ('O': on origin)."""
    async with rig.engine.connect() as conn:
        assert (await conn.execute(text(_GUARD_ENABLED))).scalar_one() == "O"


async def test_a_kyc_name_never_changes(rig: ApiRig) -> None:
    kyc = await awarded_drop(rig, losers=0, prefix="Kyc")
    assert (await claim(rig, kyc)).status_code == 200
    await _refused(
        rig,
        "UPDATE prize_claims SET recipient_name = 'Someone Else' WHERE drop_id = :d",
        {"d": kyc.drop_id},
        "a KYC recipient name never changes",
    )


@pytest.mark.parametrize(
    "assignment",
    ["name_typed = NOT name_typed", "confirmed_at = confirmed_at - interval '1 hour'", "confirmed_at = NULL"],
)
async def test_name_typed_and_confirmed_at_never_change(rig: ApiRig, typed: Awarded, assignment: str) -> None:
    await _refused(
        rig,
        f"UPDATE prize_claims SET {assignment} WHERE drop_id = :d",
        {"d": typed.drop_id},
        "this prize claim column never changes",
    )


async def test_a_typed_name_changes_only_before_delivery_agreed(rig: ApiRig, typed: Awarded) -> None:
    rename = "UPDATE prize_claims SET recipient_name = :n WHERE drop_id = :d"
    await _app_sql(rig, rename, {"n": "Selam Tesfaye", "d": typed.drop_id})  # DETAILS_CONFIRMED: allowed
    await attempt(rig, typed, "REACHED")
    await patch(rig, typed, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    await _refused(
        rig,
        rename,
        {"n": "Another Name", "d": typed.drop_id},
        "the recipient name changes only before a delivery is agreed",
    )


async def test_a_typed_name_is_deleted_only_with_the_purge(rig: ApiRig, typed: Awarded) -> None:
    await _refused(
        rig,
        "UPDATE prize_claims SET recipient_name = NULL WHERE drop_id = :d",
        {"d": typed.drop_id},
        "a typed recipient name is deleted only with the contact phone",
    )


async def test_a_purge_that_keeps_a_typed_name_is_refused(
    rig: ApiRig, typed: Awarded, clean_db: DbUrls
) -> None:
    """`prize_claims_name_until_purge`: a typed name and the phone go together."""
    await patch(rig, typed, {"status": "FORFEITED", "reason": "winner declined the prize"})
    await finished_back(clean_db.admin, typed.drop_id, timedelta(days=91))
    await _refused(
        rig,
        "UPDATE prize_claims SET contact_phone = NULL, contact_purged_at = clock_timestamp() "
        "WHERE drop_id = :d",
        {"d": typed.drop_id},
        "prize_claims_name_until_purge",
    )


@pytest.mark.parametrize("name", ["Ab", "a" * 61])
async def test_a_typed_name_is_3_to_60_characters(rig: ApiRig, typed: Awarded, name: str) -> None:
    await _refused(
        rig,
        "UPDATE prize_claims SET recipient_name = :n WHERE drop_id = :d",
        {"n": name, "d": typed.drop_id},
        "prize_claims_typed_name_length",
    )


@pytest.mark.parametrize(
    ("confirmed", "match"),
    [
        ("NULL", "a claim is confirmed at the database clock"),
        ("clock_timestamp() - interval '1 hour'", "a claim is confirmed at the database clock"),
        ("clock_timestamp() + interval '1 hour'", "a claim is confirmed at the database clock"),
    ],
)
async def test_a_claim_starts_confirmed_at_the_database_clock(
    rig: ApiRig, confirmed: str, match: str
) -> None:
    raw = await awarded_drop(rig, losers=0, prefix="Raw")
    insert = (
        "INSERT INTO prize_claims (drop_id, recipient_name, contact_phone, status, round_started_at, "
        "confirmed_at) VALUES (:d, 'Abebe Kebede', '+251911000000', 'DETAILS_CONFIRMED', clock_timestamp(), "
        f"{confirmed})"
    )
    await _refused(rig, insert, {"d": raw.drop_id}, match)
    async with rig.engine.connect() as conn:  # the DB clock itself is accepted (rolled back)
        await conn.execute(text(insert.replace(confirmed, "clock_timestamp()")), {"d": raw.drop_id})
        await conn.rollback()


_OLD_INSERT = (  # the old server's (0011's columns only)
    "INSERT INTO prize_claims (drop_id, recipient_name, contact_phone, status, round_started_at, updated_at) "
    "VALUES (:d, 'Abebe Kebede', '+251911000000', 'DETAILS_CONFIRMED', clock_timestamp(), clock_timestamp()) "
    "RETURNING confirmed_at, name_typed, date_trunc('milliseconds', transaction_timestamp()) AS began, "
    "clock_timestamp() AS after"
)


async def test_an_insert_without_confirmed_at_takes_the_db_clock(rig: ApiRig) -> None:
    """Contract-keeper MINOR 3: between 0017 and the new server, the old server's INSERT (no `confirmed_at`,
    no `name_typed`) still passes the guard: the column's default is the DB clock (ms), the name a KYC one."""
    raw = await awarded_drop(rig, losers=0, prefix="Old")
    async with rig.engine.connect() as conn:
        row = (await conn.execute(text(_OLD_INSERT), {"d": raw.drop_id})).one()
        await conn.rollback()
    assert row.name_typed is False
    assert row.began <= row.confirmed_at <= row.after  # the insert's own DB clock
    assert row.confirmed_at.microsecond % 1000 == 0


async def test_a_claim_starts_with_a_name(rig: ApiRig) -> None:
    raw = await awarded_drop(rig, losers=0, prefix="Raw")
    await _refused(
        rig,
        "INSERT INTO prize_claims (drop_id, recipient_name, name_typed, contact_phone, status, "
        "round_started_at, confirmed_at) VALUES (:d, NULL, true, '+251911000000', 'DETAILS_CONFIRMED', "
        "clock_timestamp(), clock_timestamp())",
        {"d": raw.drop_id},
        "a prize claim starts DETAILS_CONFIRMED with a name and a contact phone",
    )


# ---------------------------------------------------------------- on the migration database
async def _as_admin(url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            # the claim rows stand alone: no award, drop or user (FKs and triggers are off under `replica`;
            # CHECKs still apply)
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql), params or {})
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def _admin(urls: DbUrls, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    return asyncio.run(_as_admin(urls.mig_db_admin, sql, params))


def _version(urls: DbUrls) -> list[Any]:
    return _admin(urls, "SELECT version_num FROM alembic_version")


_CLAIM_0016 = (
    "INSERT INTO prize_claims (drop_id, recipient_name, contact_phone, status, round_started_at, updated_at, "
    "finished_at) VALUES (:d, 'Abebe Kebede', '+251911223344', :s, :round, :round, :finished)"
)
_ATTEMPT = (
    "INSERT INTO claim_contact_attempts (id, drop_id, agent_id, attempted_at, outcome) "
    "VALUES (:id, :d, :agent, :at, 'NO_ANSWER')"
)


def _clean(urls: DbUrls) -> None:
    _admin(urls, "DELETE FROM claim_contact_attempts")
    _admin(urls, "DELETE FROM prize_claims")


def test_upgrade_backfills_and_downgrade_restores_0011(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        guard_0011 = _admin(db_urls, _GUARD_DEF)
        called_back, ended = uuid7(), uuid7()
        # a callback (a new round at T0 + 2 h) after the first call (T0 + 1 h): confirmed at most T0 + 1 h
        later, first_call = T0 + timedelta(hours=2), T0 + timedelta(hours=1)
        open_claim = {"d": called_back, "s": "CALLBACK_REQUESTED", "round": later, "finished": None}
        _admin(db_urls, _CLAIM_0016, open_claim)
        _admin(db_urls, _ATTEMPT, {"id": uuid7(), "d": called_back, "agent": uuid.uuid4(), "at": first_call})
        # an ended claim: 0011's guard refuses its update, so the backfill runs with the guard off
        end_at = T0 + timedelta(hours=3)
        _admin(db_urls, _CLAIM_0016, {"d": ended, "s": "FORFEITED", "round": T0, "finished": end_at})
        command.upgrade(cfg, TYPED)
        rows = dict(_admin(db_urls, "SELECT drop_id, confirmed_at FROM prize_claims"))
        assert rows == {called_back: first_call, ended: T0}
        assert _admin(db_urls, "SELECT DISTINCT name_typed FROM prize_claims") == [(False,)]
        assert _admin(db_urls, _GUARD_ENABLED) == [("O",)]
        columns = dict(_admin(db_urls, _COLUMNS))
        nullable = (columns["recipient_name"], columns["name_typed"], columns["confirmed_at"])
        assert nullable == ("YES", "NO", "NO")
        assert _admin(db_urls, _GUARD_DEF) != guard_0011

        command.downgrade(cfg, BEFORE)
        assert _admin(db_urls, _GUARD_DEF) == guard_0011  # 0011's body, exactly
        columns = dict(_admin(db_urls, _COLUMNS))
        assert "name_typed" not in columns and "confirmed_at" not in columns
        assert columns["recipient_name"] == "NO"
        assert _admin(db_urls, _GUARD_ENABLED) == [("O",)]
        command.upgrade(cfg, "head")  # and up again over the kept rows
        assert len(_admin(db_urls, "SELECT drop_id FROM prize_claims WHERE confirmed_at IS NOT NULL")) == 2
    finally:
        _clean(db_urls)
        command.downgrade(cfg, "base")


def test_downgrade_refuses_a_purged_typed_name(db_urls: DbUrls) -> None:
    """0011 requires a name: a typed name deleted by the purge (NULL) can't go back. A typed name still there
    goes back as a name that never changes."""
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, TYPED)
    try:
        purged, kept = uuid7(), uuid7()
        _admin(
            db_urls,
            "INSERT INTO prize_claims (drop_id, recipient_name, name_typed, contact_phone, status, "
            "round_started_at, confirmed_at, updated_at, finished_at, contact_purged_at) VALUES "
            "(:d, NULL, true, NULL, 'FORFEITED', :t, :t, :t, :t, :t)",
            {"d": purged, "t": T0},
        )
        _admin(
            db_urls,
            "INSERT INTO prize_claims (drop_id, recipient_name, name_typed, contact_phone, status, "
            "round_started_at, confirmed_at, updated_at) VALUES "
            "(:d, :n, true, '+251911223344', 'DETAILS_CONFIRMED', :t, :t, :t)",
            {"d": kept, "n": NAME, "t": T0},
        )
        with pytest.raises(Exception, match="a purged typed name is NULL"):
            command.downgrade(cfg, BEFORE)
        assert _version(db_urls) == [(TYPED,)]  # nothing changed
        _admin(db_urls, "DELETE FROM prize_claims WHERE drop_id = :d", {"d": purged})
        command.downgrade(cfg, BEFORE)
        assert _admin(db_urls, "SELECT recipient_name FROM prize_claims") == [(NAME,)]
    finally:
        _clean(db_urls)
        command.downgrade(cfg, "base")
