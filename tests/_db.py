"""Testcontainers fixtures: one Postgres 16 + Redis 7 per test session (needs Docker).

Imported by tests/conftest.py so integration and concurrency tests share one container.

Databases in the container:
- `drop`: roles from infra/postgres/init/01-roles.sql, migrated to head once per session. Tests that use
  it get per-role engines and a clean slate (`TRUNCATE` as the owner after each test).
- `drop_mig`: an empty DB owned by `drop_migrator`, for upgrade/downgrade tests that must start empty.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.shared.db import create_engine
from app.shared.ids import uuid7

POSTGRES_IMAGE = "postgres:16-alpine"
REDIS_IMAGE = "redis:7-alpine"
ROOT = Path(__file__).resolve().parent.parent
ROLE_PASSWORD = "drop"  # dev/test-only password from infra/postgres/init/01-roles.sql
MIG_DB = "drop_mig"

# Every table except the ones the migration seeds (feature_flags, deployment).
DATA_TABLES = (
    "admin_approvals",
    "admin_idempotency_keys",
    "refresh_tokens",
    "auth_sessions",
    "claim_contact_attempts",
    "prize_claims",
    "awards",
    "bid_attempts",
    "bids",
    "free_tokens",
    "registrations",
    "ledger_entries",
    "wallets",
    "idempotency_keys",
    "webhook_messages",  # B09 (0007)
    "idempotency_claims",
    "settlement_items",  # B09
    "finance_cases",
    "return_refunds",
    "wallet_returns",
    "payment_events",
    "topup_orders",
    "spend_counters",
    "user_limits",
    "drops",
    "products",
    "audit_log",
    "outbox",
    "users",
)


@pytest.fixture(scope="session")
def pg_url() -> Iterator[str]:
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer(
        POSTGRES_IMAGE, username="drop", password="drop", dbname="drop", driver="asyncpg"
    ) as pg:
        yield pg.get_connection_url()


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    from testcontainers.redis import RedisContainer

    with RedisContainer(REDIS_IMAGE) as r:
        yield f"redis://{r.get_container_host_ip()}:{r.get_exposed_port(6379)}/0"


def role_url(admin_url: str, role: str, database: str = "drop") -> str:
    return (
        make_url(admin_url)
        .set(username=role, password=ROLE_PASSWORD, database=database)
        .render_as_string(hide_password=False)
    )


def alembic_config(url: str) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def _run_admin_sql(admin_url: str, statements: list[str], database: str = "drop") -> None:
    """Run statements as the container superuser (sync wrapper; session fixtures run outside the loop)."""
    import asyncio

    async def go() -> None:
        engine = create_async_engine(make_url(admin_url).set(database=database), isolation_level="AUTOCOMMIT")
        async with engine.connect() as conn:
            for stmt in statements:
                await conn.execute(text(stmt))
        await engine.dispose()

    asyncio.run(go())


def _roles_sql() -> list[str]:
    sql = (ROOT / "infra" / "postgres" / "init" / "01-roles.sql").read_text(encoding="utf-8")
    body = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
    return [s.strip() for s in body.split(";") if s.strip()]


@dataclass(frozen=True)
class DbUrls:
    admin: str
    migrator: str
    app: str
    readonly: str
    mig_db_migrator: str
    mig_db_admin: str


@pytest.fixture(scope="session")
def db_urls(pg_url: str) -> DbUrls:
    """Roles created (exactly as in dev), `drop` migrated to head, `drop_mig` created empty."""
    _run_admin_sql(
        pg_url,
        [
            *_roles_sql(),
            f"CREATE DATABASE {MIG_DB} OWNER drop_migrator",
            f"GRANT CONNECT ON DATABASE {MIG_DB} TO drop_app, drop_readonly",
        ],
    )
    urls = DbUrls(
        admin=pg_url,
        migrator=role_url(pg_url, "drop_migrator"),
        app=role_url(pg_url, "drop_app"),
        readonly=role_url(pg_url, "drop_readonly"),
        mig_db_migrator=role_url(pg_url, "drop_migrator", MIG_DB),
        mig_db_admin=make_url(pg_url).set(database=MIG_DB).render_as_string(hide_password=False),
    )
    command.upgrade(alembic_config(urls.migrator), "head")
    return urls


async def admin_truncate(admin_url: str) -> None:
    """Wipe test data as the container superuser. `session_replication_role = replica` skips the
    append-only TRUNCATE triggers, which stop even the owner (on purpose)."""
    engine = create_async_engine(admin_url)
    async with engine.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(text(f"TRUNCATE {', '.join(DATA_TABLES)} RESTART IDENTITY CASCADE"))
        await conn.execute(text("DELETE FROM deployment"))
        await conn.execute(text("INSERT INTO deployment (env) VALUES ('test')"))
        # ADR-009: every test starts with all four flags OFF (the production default), rows present.
        await conn.execute(text("DELETE FROM feature_flags"))
        await conn.execute(
            text(
                "INSERT INTO feature_flags (key, enabled) VALUES ('TOPUP_ENABLED', false), "
                "('PAID_BIDDING_ENABLED', false), ('FREE_TOKENS_ENABLED', false), "
                "('PRIZE_FULFILLMENT_ENABLED', false)"
            )
        )
    await engine.dispose()


@pytest.fixture
async def clean_db(db_urls: DbUrls) -> AsyncIterator[DbUrls]:
    await admin_truncate(db_urls.admin)
    yield db_urls
    await admin_truncate(db_urls.admin)


@pytest.fixture
async def app_engine(clean_db: DbUrls) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(clean_db.app, pool_size=10, max_overflow=0)
    yield engine
    await engine.dispose()


@pytest.fixture
async def readonly_engine(clean_db: DbUrls) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(clean_db.readonly, pool_size=2, max_overflow=0)
    yield engine
    await engine.dispose()


@pytest.fixture
async def migrator_engine(clean_db: DbUrls) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(clean_db.migrator, pool_size=2, max_overflow=0)
    yield engine
    await engine.dispose()


async def set_test_flags(urls: DbUrls, **flags: bool) -> None:
    """Switch flags as the migrator through the same dev-only helper dev and seed use (ADR-009)."""
    from tools.dev_flags import set_flags

    engine = create_engine(urls.migrator, pool_size=1, max_overflow=0)
    try:
        await set_flags(engine, flags, env="test")
    finally:
        await engine.dispose()


@pytest.fixture
async def paid_flags_on(clean_db: DbUrls) -> DbUrls:
    """PAID_BIDDING_ENABLED and TOPUP_ENABLED ON for tests that debit or create top-up orders."""
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True, TOPUP_ENABLED=True)
    return clean_db


async def insert_payment_event(
    conn: AsyncConnection,
    order_id: object,
    *,
    source: str = "notify.payment",
    valid: bool = True,
    state: str | None = "PAID",
    amount: int | None = None,
) -> uuid.UUID:
    """A stored telebirr message about an order: what `→ PAID` must point at (0006), saying PAID for the
    order's amount (0007). `amount` defaults to the order's."""
    event_id = uuid7()
    await conn.execute(
        text(
            "INSERT INTO payment_events (id, source, raw_body, signature_valid, merch_order_id, "
            "reported_state, reported_amount_santim) VALUES (:id, :s, CAST('{}' AS jsonb), :v, :o, :state, "
            "coalesce(CAST(:a AS bigint), (SELECT amount_santim FROM topup_orders WHERE id = :o)))"
        ),
        {"id": event_id, "s": source, "v": valid, "o": order_id, "state": state, "a": amount},
    )
    return event_id


async def mark_order_paid(
    conn: AsyncConnection, order_id: object, *, outcome: str = "CREDITED", trade_no: str | None = None
) -> None:
    """→ PAID the way B09 does it: with the event that proves it and what became of the money."""
    event_id = await insert_payment_event(conn, order_id)
    await conn.execute(
        text(
            "UPDATE topup_orders SET status = 'PAID', paid_at = clock_timestamp(), paid_event_id = :e, "
            "credit_outcome = :o, telebirr_trade_no = :t WHERE id = :id"
        ),
        {"id": order_id, "e": event_id, "o": outcome, "t": trade_no},
    )


async def insert_paid_topup_order(
    conn: AsyncConnection, user_id: object, amount_santim: int, *, outcome: str = "CREDITED"
) -> uuid.UUID:
    """A PAID top-up order (creating one needs TOPUP_ENABLED): what a TOPUP_CREDIT points at (0002, 0006).
    The caller books its outcome in the same transaction (0007), or use `seed_paid_order`."""
    order_id = uuid7()
    await conn.execute(
        text("INSERT INTO topup_orders (id, user_id, amount_santim, status) VALUES (:id, :u, :a, 'PENDING')"),
        {"id": order_id, "u": user_id, "a": amount_santim},
    )
    await mark_order_paid(conn, order_id, outcome=outcome)
    return order_id


async def seed_paid_order(
    urls: DbUrls, user_id: object, amount_santim: int, *, outcome: str = "CREDITED"
) -> uuid.UUID:
    """A committed PAID order with nothing booked for it yet. Only the superuser can make one (0007 ties the
    credit or refund to the same commit), so tests of the statements after it seed it here."""
    engine = create_async_engine(urls.admin)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            return await insert_paid_topup_order(conn, user_id, amount_santim, outcome=outcome)
    finally:
        await engine.dispose()


async def seed_return_refund(
    urls: DbUrls, user_id: object, amount_santim: int, *, kind: str = "RETURN"
) -> uuid.UUID:
    """A committed QUEUED refund on a top-up of its own, with no debit yet: what a return debit's `ref_id`
    must name (0006). The superuser seeds it, for tests of the debit, the reversal and the guards."""
    engine = create_async_engine(urls.admin)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            outcome = "CREDITED" if kind == "RETURN" else "OVER_CAP"
            order_id = await insert_paid_topup_order(conn, user_id, amount_santim, outcome=outcome)
            return_id = uuid7() if kind == "RETURN" else None
            if return_id is not None:
                await conn.execute(
                    text("INSERT INTO wallet_returns (id, user_id, amount_santim) VALUES (:id, :u, :a)"),
                    {"id": return_id, "u": user_id, "a": amount_santim},
                )
            refund_id = uuid7()
            await conn.execute(
                text(
                    "INSERT INTO return_refunds (id, kind, return_id, order_id, user_id, amount_santim) "
                    "VALUES (:id, :k, :r, :o, :u, :a)"
                ),
                {"id": refund_id, "k": kind, "r": return_id, "o": order_id, "u": user_id, "a": amount_santim},
            )
            return refund_id
    finally:
        await engine.dispose()


async def fail_return_refund(conn: AsyncConnection, refund_id: object) -> None:
    """QUEUED → SENT → FAILED: what a RETURN_REVERSAL needs (0006)."""
    await conn.execute(
        text("UPDATE return_refunds SET status = 'SENT', attempts = 1 WHERE id = :id"), {"id": refund_id}
    )
    await conn.execute(
        text("UPDATE return_refunds SET status = 'FAILED', finished_at = clock_timestamp() WHERE id = :id"),
        {"id": refund_id},
    )


_user_counter = 0


async def insert_user(conn: AsyncConnection, *, handle: str | None = None) -> str:
    """A minimal ACTIVE user with a fake number. Returns the id as a string."""
    global _user_counter
    _user_counter += 1
    n = _user_counter
    user_id = str(uuid7())
    await conn.execute(
        text(
            "INSERT INTO users (id, telebirr_open_id, msisdn, display_name, handle, kyc_level) "
            "VALUES (:id, :oid, :msisdn, :name, :handle, 1)"
        ),
        {
            "id": user_id,
            "oid": f"test-open-id-{user_id}",
            "msisdn": f"+2519{n % 100_000_000:08d}",
            "name": f"Test User {n}",
            "handle": handle or f"T_{user_id[-12:]}",
        },
    )
    return user_id


ADMIN_A = uuid.UUID("0190c5a0-0000-7000-8000-00000000000a")
ADMIN_B = uuid.UUID("0190c5a0-0000-7000-8000-00000000000b")


async def approved_adjustment(conn: AsyncConnection, user_id: object, amount_santim: int) -> uuid.UUID:
    """An APPROVED `ADMIN_ADJUSTMENT` approval (admin A requests, admin B approves) for `amount_santim`
    (signed). B07's ledger trigger refuses an adjustment without one: book it with this `ref_id`."""
    approval_id = uuid.uuid4()
    await conn.execute(
        text(
            "INSERT INTO admin_approvals (id, kind, user_id, amount_santim, reason, requested_by, "
            "requested_at, expires_at) VALUES (:id, 'ADMIN_ADJUSTMENT', :u, :a, 'test adjustment', :ra, "
            "date_trunc('milliseconds', clock_timestamp()), "
            "date_trunc('milliseconds', clock_timestamp()) + interval '15 minutes')"
        ),
        {"id": approval_id, "u": user_id, "a": amount_santim, "ra": ADMIN_A},
    )
    await conn.execute(
        text(
            "UPDATE admin_approvals SET status = 'APPROVED', approved_by = :rb, "
            "approved_at = date_trunc('milliseconds', clock_timestamp()), approval_note = 'approved by test' "
            "WHERE id = :id"
        ),
        {"id": approval_id, "rb": ADMIN_B},
    )
    return approval_id
