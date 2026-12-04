"""B28: the worker's pre-deploy on a database like Render's (plan criterion 4, D3, D8).

Its own Postgres 16 container (the roles it creates are cluster-wide, so not the shared one). As on Render,
the database belongs to a non-superuser login role with CREATEROLE (`drop_migrator`), and nothing else
exists: no `drop_app`, no `drop_readonly`, no schema.
"""

from __future__ import annotations

import asyncio
import base64
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from tests._db import POSTGRES_IMAGE
from tests._drops import insert_drop, insert_product
from tools.dev_migrate import alembic_config, known_revisions
from tools.render_db import RenderDbError, read_schema_mark
from tools.render_launch import (
    LaunchError,
    app_dsn,
    migrator_dsn,
    predeploy,
    readonly_dsn,
    set_flag,
    sqlalchemy_url,
    wait_for_schema,
)

pytestmark = pytest.mark.slow

APP_PW = base64.b64encode(bytes(range(224, 256))).decode()  # + / = in it, as Render's generated values
READONLY_PW = base64.b64encode(bytes(range(192, 224))).decode()
MIGRATOR_PW = base64.b64encode(bytes(range(160, 192))).decode()
_KNOWN, _HEADS = known_revisions(alembic_config())
HEAD = next(iter(_HEADS))
SUPERUSER: list[str] = []  # the container's superuser URL, for what only a superuser does by hand


def _environ(host: str, port: int, **override: str) -> dict[str, str]:
    return {
        "DROP_ENV": "staging",
        "DROP_DB_HOST": host,
        "DROP_DB_PORT": str(port),
        "DROP_DB_NAME": "drop",
        "DROP_APP_DB_PASSWORD": APP_PW,
        "DROP_READONLY_DB_PASSWORD": READONLY_PW,
        "DROP_MIGRATOR_DB_USER": "drop_migrator",
        "DROP_MIGRATOR_DB_PASSWORD": MIGRATOR_PW,
        **override,
    }


async def _fetchval(dsn: str, query: str, *args: Any) -> Any:
    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetchval(query, *args)
    finally:
        await conn.close()


def _val(dsn: str, query: str, *args: Any) -> Any:
    return asyncio.run(_fetchval(dsn, query, *args))


async def _can_log_in(dsn: str) -> bool:
    try:
        await _fetchval(dsn, "SELECT 1")
    except asyncpg.InvalidPasswordError:
        return False
    return True


@pytest.fixture(scope="module")
def render_like() -> Iterator[dict[str, str]]:
    """A cluster whose database is owned by a CREATEROLE non-superuser; the Render environment for it."""
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer(POSTGRES_IMAGE, username="postgres", password="super", dbname="postgres") as pg:
        host, port = pg.get_container_host_ip(), int(pg.get_exposed_port(5432))
        superuser = f"postgresql://postgres:super@{host}:{port}/postgres"

        async def setup() -> None:
            conn = await asyncpg.connect(superuser)
            try:
                await conn.execute(f"CREATE ROLE drop_migrator LOGIN CREATEROLE PASSWORD '{MIGRATOR_PW}'")
                await conn.execute("CREATE DATABASE drop OWNER drop_migrator")
            finally:
                await conn.close()

        asyncio.run(setup())
        SUPERUSER.append(superuser)
        try:
            yield _environ(host, port)
        finally:
            SUPERUSER.clear()


@pytest.fixture(scope="module")
def migrated(render_like: dict[str, str]) -> dict[str, Any]:
    """The first deploy: what the web services saw before it, the pre-deploy's log, the database after it."""
    before = {"app": _state(app_dsn(render_like)), "readonly": _state(readonly_dsn(render_like))}
    lines: list[str] = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("DROP_ENV", "staging")  # 0001 reads it from the process environment
        predeploy(render_like, say=lines.append)
    return {"before": before, "lines": lines}


def _state(dsn: str) -> str:
    from tools.render_launch import _schema_state

    return asyncio.run(_schema_state(dsn, _KNOWN, HEAD))


def test_predeploy_creates_the_roles_and_migrates(
    render_like: dict[str, str], migrated: dict[str, Any]
) -> None:
    assert migrated["before"] == {
        "app": "unreachable (InvalidPasswordError)",  # no such role yet: the web services wait
        "readonly": "unreachable (InvalidPasswordError)",
    }
    assert migrated["lines"] == [
        "created drop_app",
        "created drop_readonly",
        f"migrating to {HEAD}",
        f"database at {HEAD}",
    ]
    migrator = migrator_dsn(render_like)
    assert _val(migrator, "SELECT env FROM deployment") == "staging"
    assert _val(migrator, "SELECT version_num FROM alembic_version") == HEAD
    assert _val(app_dsn(render_like), "SELECT current_user") == "drop_app"
    assert _val(readonly_dsn(render_like), "SELECT current_user") == "drop_readonly"
    assert _state(app_dsn(render_like)) == "ready"
    assert _state(readonly_dsn(render_like)) == "ready"


def test_the_roles_have_no_extra_powers(render_like: dict[str, str], migrated: dict[str, Any]) -> None:
    migrator = migrator_dsn(render_like)
    powers = "rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls"
    assert (
        _val(
            migrator, f"SELECT bool_or({powers}) FROM pg_roles WHERE rolname IN ('drop_app', 'drop_readonly')"
        )
        is False
    )
    # the gateway's own start-up check (app/entrypoints/gateway.py): no write privilege on any app table
    writes = (
        "SELECT bool_or(has_table_privilege(current_user, c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE')) "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind = 'r'"
    )
    assert _val(readonly_dsn(render_like), writes) is False
    assert _val(app_dsn(render_like), "SELECT has_table_privilege('bids', 'UPDATE')") is False  # append-only
    assert _val(app_dsn(render_like), "SELECT has_schema_privilege('public', 'CREATE')") is False
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        _val(app_dsn(render_like), "CREATE TABLE sneaky (id int)")


def test_predeploy_twice_is_a_no_op_but_syncs_passwords(
    render_like: dict[str, str], migrated: dict[str, Any]
) -> None:
    rotated = base64.b64encode(bytes(range(128, 160))).decode()
    lines: list[str] = []
    try:
        predeploy({**render_like, "DROP_APP_DB_PASSWORD": rotated}, say=lines.append)
        assert lines == ["set drop_app's password", "set drop_readonly's password", f"database at {HEAD}"]
        assert asyncio.run(_can_log_in(app_dsn({**render_like, "DROP_APP_DB_PASSWORD": rotated})))
        assert not asyncio.run(_can_log_in(app_dsn(render_like)))
    finally:
        predeploy(render_like, say=lambda _: None)
    assert asyncio.run(_can_log_in(app_dsn(render_like)))


def test_predeploy_stops_while_a_drop_starts_soon(
    render_like: dict[str, str], migrated: dict[str, Any]
) -> None:
    migrator = migrator_dsn(render_like)

    async def scheduled_drop() -> None:
        engine = create_async_engine(sqlalchemy_url(migrator))
        try:
            async with engine.begin() as conn:
                product = await insert_product(conn)
                # SCHEDULED, within 30 min (B25d: 0024's window), outside 0023's 20
                await insert_drop(conn, product, start_in=timedelta(minutes=25))
        finally:
            await engine.dispose()

    asyncio.run(scheduled_drop())
    _val(migrator, "UPDATE alembic_version SET version_num = $1", "0022_delivery_photo")  # 0023 pending
    rotated = base64.b64encode(bytes(range(96, 128))).decode()
    try:
        with pytest.raises(RenderDbError, match="deploy between drops"):
            predeploy({**render_like, "DROP_APP_DB_PASSWORD": rotated}, say=lambda _: None)
        # refused before the roles: the running API's password still works (concurrency-clock MINOR 3)
        assert asyncio.run(_can_log_in(app_dsn(render_like)))
    finally:
        _val(migrator, "UPDATE alembic_version SET version_num = $1", HEAD)
    predeploy(
        render_like, say=lambda _: None
    )  # nothing pending: a running drop doesn't stop a code-only deploy


def test_the_wait_returns_once_the_schema_is_there(
    render_like: dict[str, str], migrated: dict[str, Any]
) -> None:
    lines: list[str] = []
    wait_for_schema(readonly_dsn(render_like), limit_s=0, poll_s=0, say=lines.append)
    assert lines == [f"database ready for {HEAD}"]
    migrator = migrator_dsn(render_like)
    assert asyncio.run(_mark(migrator)) == HEAD
    _val(migrator, "COMMENT ON DATABASE drop IS 'drop-schema 0021_me_stats'")
    try:
        with pytest.raises(LaunchError, match="deploy the worker first"):
            wait_for_schema(app_dsn(render_like), limit_s=0, poll_s=0, say=lines.append)
        assert "waiting for the worker's pre-deploy: database behind" in lines
    finally:
        _val(migrator, f"COMMENT ON DATABASE drop IS 'drop-schema {HEAD}'")


async def _mark(dsn: str) -> str | None:
    conn = await asyncpg.connect(dsn)
    try:
        return await read_schema_mark(conn)
    finally:
        await conn.close()


def test_the_staging_flag_switch(render_like: dict[str, str], migrated: dict[str, Any]) -> None:
    migrator = migrator_dsn(render_like)
    flag = "SELECT enabled, clearance_ref FROM feature_flags WHERE key = 'PAID_BIDDING_ENABLED'"
    set_flag(render_like, key="PAID_BIDDING_ENABLED", enabled=True, note="the 3 Dec demo", say=lambda _: None)
    assert tuple(asyncio.run(_row(migrator, flag))) == (True, "staging: the 3 Dec demo")
    set_flag(render_like, key="PAID_BIDDING_ENABLED", enabled=False, note="", say=lambda _: None)
    assert tuple(asyncio.run(_row(migrator, flag))) == (False, None)
    for key in ("TOPUP_ENABLED", "FREE_TOKENS_ENABLED"):
        with pytest.raises(RenderDbError, match="isn't switched on staging"):
            set_flag(render_like, key=key, enabled=True, note="no", say=lambda _: None)
    with pytest.raises(RenderDbError, match="--note"):
        set_flag(render_like, key="PAID_BIDDING_ENABLED", enabled=True, note="", say=lambda _: None)


async def _row(dsn: str, query: str) -> Any:
    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetchrow(query)
    finally:
        await conn.close()


def test_a_database_newer_than_the_code_is_a_code_rollback(
    render_like: dict[str, str], migrated: dict[str, Any]
) -> None:
    """Concurrency-clock MINOR 2: an older worker's pre-deploy migrates nothing and leaves the newer mark."""
    migrator = migrator_dsn(render_like)
    _val(migrator, "UPDATE alembic_version SET version_num = '9999_from_the_future'")
    _val(migrator, "COMMENT ON DATABASE drop IS 'drop-schema 9999_from_the_future'")
    lines: list[str] = []
    try:
        predeploy(render_like, say=lines.append)
        assert lines[-1] == (
            "the database is at 9999_from_the_future, newer than this code: a code rollback, nothing to do"
        )
        assert asyncio.run(_mark(migrator)) == "9999_from_the_future"
        assert _state(app_dsn(render_like)) == "ready"  # older code starts on a newer schema
    finally:
        _val(migrator, "UPDATE alembic_version SET version_num = $1", HEAD)
        _val(migrator, f"COMMENT ON DATABASE drop IS 'drop-schema {HEAD}'")


def test_an_app_role_inside_another_role_is_refused(
    render_like: dict[str, str], migrated: dict[str, Any]
) -> None:
    """Security-privacy MINOR 2: a role's attributes aren't all its powers. `pg_write_all_data`, granted by
    hand (a superuser: here the container's), would let the gateway's read-only role write every table. (The
    owner's own role can't be granted to an app role on PG16: the owner is already a member of it.)"""
    (superuser,) = SUPERUSER
    _val(superuser, "GRANT pg_write_all_data TO drop_readonly")
    try:
        with pytest.raises(RenderDbError, match="drop_readonly in pg_write_all_data"):
            predeploy(render_like, say=lambda _: None)
    finally:
        _val(superuser, "REVOKE pg_write_all_data FROM drop_readonly")
    predeploy(render_like, say=lambda _: None)


def test_a_migrations_own_refusal_says_deploy_between_drops(
    render_like: dict[str, str], migrated: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Concurrency-clock MINOR 4 end to end: a drop comes into 0023's 20-minute window after the pre-deploy's
    own check (here: the check sees nothing), 0023 refuses with 55006 through SQLAlchemy, and the owner reads
    "deploy between drops", the database still at 0022."""
    migrator = migrator_dsn(render_like)

    async def scheduled_drop() -> None:
        engine = create_async_engine(sqlalchemy_url(migrator))
        try:
            async with engine.begin() as conn:
                await insert_drop(conn, await insert_product(conn), start_in=timedelta(minutes=15))
        finally:
            await engine.dispose()

    asyncio.run(scheduled_drop())

    async def nothing_in_the_way(conn: Any) -> int:
        return 0

    monkeypatch.setattr("tools.render_db.drops_in_the_way", nothing_in_the_way)
    _val(migrator, "UPDATE alembic_version SET version_num = '0022_delivery_photo'")
    try:
        with pytest.raises(RenderDbError, match=r"refused \(55006.*deploy between drops"):
            predeploy(render_like, say=lambda _: None)
        assert _val(migrator, "SELECT version_num FROM alembic_version") == "0022_delivery_photo"
    finally:
        _val(migrator, "UPDATE alembic_version SET version_num = $1", HEAD)


def test_a_staging_product_makes_a_valid_drop(render_like: dict[str, str], migrated: dict[str, Any]) -> None:
    """`tools/staging_drops.py`: its product passes the database's CHECKs, and a drop made from it with its
    body passes the drops service's own draft checks (the product exists and has an image). B25e: its shortest
    start, with staging's 1-minute lead (render.yaml's `drop-staging-admin` `MIN_START_LEAD_S`, held by
    `tests/unit/test_render_blueprint.py`); the body and the check read the same database clock."""
    from app.modules.admin.schemas import AdminDropCreateIn
    from app.modules.drops import service as drops
    from app.shared.db import db_now_ms
    from tools.staging_drops import MIN_START_IN, add_product, drop_body, product_row

    row = product_row(
        name="Galaxy A17", cost_etb=33_000, image="https://cdn.example/a17.webp", category="PHONE",
        condition="NEW", product_id=uuid.uuid4(),
    )  # fmt: skip
    migrator = migrator_dsn(render_like)

    async def run() -> Any:
        conn = await asyncpg.connect(migrator)
        try:
            await add_product(conn, row)
        finally:
            await conn.close()
        engine = create_async_engine(sqlalchemy_url(migrator))
        try:
            async with engine.begin() as sa:
                now = await db_now_ms(sa)  # the database's clock, as the API's create uses
                body = drop_body(row["id"], start_in_min=MIN_START_IN, now=now)
                spec = AdminDropCreateIn.model_validate(body).spec()
                return await drops.create_draft(sa, spec, now, lead_ms=60_000)
        finally:
            await engine.dispose()

    view = asyncio.run(run())
    assert view.status == "DRAFT" and tuple(view.product.images) == ("https://cdn.example/a17.webp",)
    assert _val(migrator, "SELECT cost_santim FROM products WHERE id = $1", row["id"]) == 3_300_000
