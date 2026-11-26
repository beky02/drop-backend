"""B16: migration 0014 (plan §3.1): the account is the phone number, handles unique ignoring case, `en` by
default, `REPLAYED` sessions, and the three phone-login tables. Constraints are checked on the test database
(at head); the upgrade over duplicates and the downgrade on the migration database."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.shared.ids import uuid7
from tests._db import DbUrls, alembic_config

pytestmark = pytest.mark.slow

BEFORE = "0013_paid_bids_only"
PHONE = "0014_phone_login"


async def _insert(engine: AsyncEngine, msisdn: str, handle: str, open_id: str | None = None) -> Any:
    user_id = uuid7()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO users (id, telebirr_open_id, msisdn, handle, kyc_level) "
                "VALUES (:id, :o, :m, :h, 0)"
            ),
            {"id": user_id, "o": open_id, "m": msisdn, "h": handle},
        )
    return user_id


async def test_phone_account_needs_no_open_id_or_name(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    user_id = await _insert(app_engine, "+251912000001", "Abebe")
    async with app_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT telebirr_open_id, display_name, locale, handle_changed_at FROM users "
                    "WHERE id = :id"
                ),
                {"id": user_id},
            )
        ).one()
    assert tuple(row) == (None, None, "en", None)


async def test_locale_defaults_to_en(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    await _insert(app_engine, "+251912000002", "Kebede", open_id="oid-1")
    async with app_engine.connect() as conn:
        assert (await conn.execute(text("SELECT locale FROM users"))).scalar_one() == "en"


async def test_msisdn_is_unique(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    await _insert(app_engine, "+251912000003", "First")
    with pytest.raises(IntegrityError, match="users_msisdn_uq"):
        await _insert(app_engine, "+251912000003", "Second", open_id="oid-2")


async def test_handle_is_unique_ignoring_case(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    await _insert(app_engine, "+251912000004", "Selam_42")
    with pytest.raises(IntegrityError, match="users_handle_lower_uq"):
        await _insert(app_engine, "+251912000005", "selam_42")


async def test_revoke_reason_takes_replayed(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    user_id = await _insert(app_engine, "+251912000006", "Replay")
    async with app_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO auth_sessions (id, user_id, revoked_at, revoke_reason) "
                "VALUES (:id, :u, clock_timestamp(), 'REPLAYED')"
            ),
            {"id": uuid7(), "u": user_id},
        )
    with pytest.raises(DBAPIError, match="auth_sessions_revoke_reason_check"):
        async with app_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO auth_sessions (id, user_id, revoked_at, revoke_reason) "
                    "VALUES (:id, :u, clock_timestamp(), 'SOMETHING')"
                ),
                {"id": uuid7(), "u": user_id},
            )


async def test_stored_hashes_are_32_bytes(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    with pytest.raises(DBAPIError, match="check"):
        async with app_engine.begin() as conn:
            await conn.execute(text("INSERT INTO otp_numbers (phone_hash) VALUES ('\\x01'::bytea)"))
    with pytest.raises(DBAPIError, match="check"):
        async with app_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO signup_tokens (id, token_hash, phone_hash, msisdn, expires_at) VALUES "
                    "(:id, decode(repeat('ab', 32), 'hex'), decode(repeat('cd', 32), 'hex'), '0912345678', "
                    "clock_timestamp() + interval '15 minutes')"
                ),
                {"id": uuid7()},
            )


# ---------------------------------------------------------------- on the migration database
async def _as_admin(url: str, sql: str) -> list[Any]:
    """As the superuser, without triggers (the append-only ones refuse a TRUNCATE's cascade)."""
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql))
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def _admin(urls: DbUrls, sql: str) -> list[Any]:
    return asyncio.run(_as_admin(urls.mig_db_admin, sql))


_USER = (
    "INSERT INTO users (id, telebirr_open_id, msisdn, display_name, handle, kyc_level) "
    "VALUES (gen_random_uuid(), '{o}', '{m}', 'Name', '{h}', 2)"
)


@pytest.mark.parametrize(
    ("a", "b", "index"),
    [
        (("o1", "+251912000001", "Abebe_1"), ("o2", "+251912000001", "Abebe_2"), "users_msisdn_uq"),
        (("o1", "+251912000001", "Abebe_1"), ("o2", "+251912000002", "abebe_1"), "users_handle_lower_uq"),
    ],
)
def test_upgrade_fails_loudly_on_duplicates(
    db_urls: DbUrls, a: tuple[str, str, str], b: tuple[str, str, str], index: str
) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        for o, m, h in (a, b):
            _admin(db_urls, _USER.format(o=o, m=m, h=h))
        with pytest.raises(Exception, match=index):
            command.upgrade(cfg, PHONE)
    finally:
        _admin(db_urls, "TRUNCATE users CASCADE")
        command.downgrade(cfg, "base")


def test_downgrade_turns_replayed_into_logout(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, PHONE)
    try:
        _admin(db_urls, _USER.format(o="o1", m="+251912000001", h="Abebe_1"))
        _admin(
            db_urls,
            "INSERT INTO auth_sessions (id, user_id, revoked_at, revoke_reason) "
            "SELECT gen_random_uuid(), id, clock_timestamp(), 'REPLAYED' FROM users",
        )
        command.downgrade(cfg, BEFORE)
        assert _admin(db_urls, "SELECT revoke_reason FROM auth_sessions") == [("LOGOUT",)]
        assert _admin(db_urls, "SELECT to_regclass('otp_numbers'), to_regclass('signup_tokens')") == [
            (None, None)
        ]
        assert _admin(
            db_urls,
            "SELECT column_default FROM information_schema.columns "
            "WHERE table_name = 'users' AND column_name = 'locale'",
        ) == [("'am'::text",)]
    finally:
        _admin(db_urls, "TRUNCATE users CASCADE")
        command.downgrade(cfg, "base")
