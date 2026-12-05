"""B06 test helpers: LIVE drops on the DB clock, bidders made straight in the DB, bids through the API, and a
"nothing written" snapshot.

- `start_drop` does what B07's start will: under the drop's lock, LIVE + `started_at` + first `deadline_at`
  + `genesis_hash` (TDD §5.3, §8.1). `deadline_in` lets a test put the deadline anywhere.
- `make_bidders` inserts users that already accepted the rules, with a live session, an access token
  minted with the test key (no telebirr round trip), an optional `TEST_CREDIT` balance and a registration
  paid the way the join pays it (`wallet.spend` + link). 500 logins through the telebirr mock take minutes.
- `snapshot_counts` counts everything a request can write: "not charged / writes nothing" is one comparison.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.clock import Phase
from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.hashchain import h0, iso_ms
from app.core.money import Santim
from app.modules.auth.tokens import JwtKeys, issue_access_token
from app.modules.wallet.interface import LedgerType, RefType, credit, spend
from app.shared.config import Settings
from app.shared.db import db_now_ms, tx
from app.shared.ids import uuid7
from tests._drops import DEFAULT_PHASES as DROP_PHASES
from tests._drops import insert_drop, insert_product

CONSENT_VERSION = "2026-11-19"


async def start_drop(
    conn: AsyncConnection,
    drop_id: uuid.UUID,
    *,
    deadline_in: timedelta = timedelta(minutes=5),
    started_ago: timedelta = timedelta(0),
    genesis: bool = True,
) -> datetime:
    """B07 start stand-in: LIVE, `started_at`, `deadline_at`, `genesis_hash`. Returns the deadline."""
    row = (
        await conn.execute(
            text("SELECT start_at, fee_ladder_santim, phases FROM drops WHERE id = :d FOR UPDATE"),
            {"d": drop_id},
        )
    ).one()
    now = await db_now_ms(conn)
    phases = tuple(Phase(int(p["from_s"]), int(p["reset_s"])) for p in row.phases)
    digest = bytes.fromhex(h0(str(drop_id), iso_ms(row.start_at), tuple(row.fee_ladder_santim), phases))
    deadline = now + deadline_in
    await conn.execute(
        text(
            "UPDATE drops SET status = 'LIVE', started_at = :started, deadline_at = :deadline, "
            "genesis_hash = :g WHERE id = :d"
        ),
        {"d": drop_id, "started": now - started_ago, "deadline": deadline, "g": digest if genesis else None},
    )
    return deadline


async def live_drop(
    engine: AsyncEngine,
    *,
    entry_fee_santim: int = 0,
    ladder: tuple[int, ...] = DEFAULT_LADDER_SANTIM,
    phases: tuple[tuple[int, int], ...] = DROP_PHASES,
    deadline_in: timedelta = timedelta(minutes=5),
    started_ago: timedelta = timedelta(minutes=1),
    genesis: bool = True,
    product_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """B33: `product_id` names the drop's product (a kit made through the admin route); else a new phone."""
    async with tx(engine) as conn:
        product = product_id or await insert_product(conn)
        now = await db_now_ms(conn)
        drop, _ = await insert_drop(
            conn,
            product,
            status="SCHEDULED",
            entry_fee_santim=entry_fee_santim,
            ladder=ladder,
            phases=phases,
            start_at=now - started_ago,
        )
        await start_drop(conn, drop, deadline_in=deadline_in, started_ago=started_ago, genesis=genesis)
    return drop


@dataclass
class Bidder:
    user_id: uuid.UUID
    handle: str
    token: str

    def headers(self, key: uuid.UUID | str | None = None) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "Idempotency-Key": str(key or uuid.uuid4())}


async def make_bidders(
    engine: AsyncEngine,
    keys: JwtKeys,
    settings: Settings,
    drop_id: uuid.UUID | None,
    n: int,
    *,
    balance_santim: int = 50_000,
    entry_fee_santim: int = 0,
    prefix: str = "Bidder",
    show_masked_phone: bool = False,
    acknowledged: bool = True,
) -> list[Bidder]:
    """`n` consented users with a session and a token; funded and registered (and paid) if asked; with the
    entry-fee tick (B20b) unless `acknowledged=False`."""
    out: list[Bidder] = []
    async with tx(engine) as conn:
        now = await db_now_ms(conn)
        for i in range(n):
            user_id, session_id = uuid7(), uuid7()
            handle = f"{prefix}_{i}_{str(user_id)[-6:]}"
            await conn.execute(
                text(
                    "INSERT INTO users (id, telebirr_open_id, msisdn, display_name, handle, kyc_level, dob, "
                    "consent_version, consent_at, show_masked_phone, entry_fee_ack_at) VALUES (:id, :oid, "
                    ":m, :name, :h, 2, DATE '1990-01-01', :cv, :now, :mask, :ack)"
                ),
                {
                    "id": user_id,
                    "oid": f"bidder-{user_id}",
                    "m": f"+2519{(int(user_id.int) % 100_000_000):08d}",
                    "name": f"Bidder {i}",
                    "h": handle,
                    "cv": settings.consent_version,
                    "now": now,
                    "mask": show_masked_phone,
                    "ack": now if acknowledged else None,
                },
            )
            await conn.execute(
                text("INSERT INTO auth_sessions (id, user_id, created_at) VALUES (:id, :u, :now)"),
                {"id": session_id, "u": user_id, "now": now},
            )
            if balance_santim > 0:
                ref = uuid.uuid4()
                await credit(
                    conn,
                    user_id,
                    Santim(balance_santim),
                    LedgerType.TEST_CREDIT,
                    RefType.TEST,
                    ref,
                    f"f:{ref}",
                )
            if drop_id is not None:
                await register(conn, drop_id, user_id, entry_fee_santim, now)
            token = issue_access_token(
                keys,
                user_id=user_id,
                session_id=session_id,
                issuer=settings.jwt_issuer,
                audience=settings.jwt_audience,
                ttl_s=settings.access_token_ttl_s,
            )
            out.append(Bidder(user_id, handle, token))
    return out


async def register(
    conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID, fee: int, now: datetime
) -> None:
    """As the join does it: insert, then (fee > 0) spend the entry fee and link it."""
    await conn.execute(
        text("INSERT INTO registrations (drop_id, user_id, registered_at) VALUES (:d, :u, :at)"),
        {"d": drop_id, "u": user_id, "at": now},
    )
    if fee > 0:
        paid = await spend(
            conn,
            user_id,
            Santim(fee),
            LedgerType.ENTRY_FEE_DEBIT,
            RefType.REGISTRATION,
            drop_id,
            f"entry:{drop_id}",
            now,
        )
        await conn.execute(
            text(
                "UPDATE registrations SET entry_fee_santim = :f, entry_ledger_entry_id = :l "
                "WHERE drop_id = :d AND user_id = :u"
            ),
            {"f": fee, "l": paid.entry.id, "d": drop_id, "u": user_id},
        )


async def grant_tokens(
    engine: AsyncEngine, user_id: uuid.UUID, count: int = 1, *, expires_in: timedelta = timedelta(days=30)
) -> list[uuid.UUID]:
    """Unused token rows, as data from before B18a holds them (nothing grants a token any more, O36)."""
    ids = [uuid7() for _ in range(count)]
    async with tx(engine) as conn:
        now = await db_now_ms(conn)
        for i, token in enumerate(ids):
            await conn.execute(
                text(
                    "INSERT INTO free_tokens (id, user_id, granted_at, expires_at) VALUES (:id, :u, :g, :e)"
                ),
                {
                    "id": token,
                    "u": user_id,
                    "g": min(now, now + expires_in) - timedelta(days=1),
                    "e": now
                    + expires_in
                    + timedelta(milliseconds=i),  # distinct expiries: the order is known
                },
            )
    return ids


async def post_bid(
    client: httpx.AsyncClient,
    bidder: Bidder,
    drop_id: uuid.UUID,
    bid_number: int,
    *,
    use_free_token: bool | None = False,
    key: uuid.UUID | str | None = None,
) -> httpx.Response:
    """`use_free_token=None` leaves the field out (optional and ignored since B18a, contract 0.13.2)."""
    body: dict[str, object] = {"expectedBidNumber": bid_number}
    if use_free_token is not None:
        body["useFreeToken"] = use_free_token
    return await client.post(f"/v1/drops/{drop_id}/bids", json=body, headers=bidder.headers(key))


_SNAPSHOT_SQL: dict[str, str] = {
    "bids": "SELECT count(*) FROM bids",
    "ledger": "SELECT count(*) FROM ledger_entries",
    "counters": "SELECT coalesce(sum(spent_santim), 0) FROM spend_counters",
    "outbox": "SELECT count(*) FROM outbox",
    "attempts": "SELECT count(*) FROM bid_attempts",
    "idempotency": "SELECT count(*) FROM idempotency_keys",
    "tokens_used": "SELECT count(*) FROM free_tokens WHERE used_at IS NOT NULL",
    "wallets": "SELECT coalesce(sum(balance_santim), 0) || ':' || coalesce(sum(version), 0) FROM wallets",
    "registrations": "SELECT coalesce(sum(bids_used), 0) || ':' || coalesce(sum(spent_santim), 0) || ':' "
    "|| count(*) FROM registrations",
    "drops": "SELECT coalesce(sum(last_seq), 0) || ':' || coalesce(sum(version), 0) FROM drops",
    "sessions": "SELECT count(*) FROM auth_sessions",
    "refresh_used": "SELECT count(*) FROM refresh_tokens WHERE used_at IS NOT NULL",
    "users": "SELECT count(*) || ':' || count(entry_fee_ack_at) FROM users",  # B20b: a stray tick shows
    "audit": "SELECT count(*) FROM audit_log",
    "poll_votes": "SELECT count(*) FROM poll_votes",  # B34b: the vote
}


async def snapshot_counts(engine: AsyncEngine, *, without: tuple[str, ...] = ()) -> dict[str, Any]:
    """Everything a request could write. `without` drops entries a test expects to change."""
    async with engine.connect() as conn:
        return {
            name: (await conn.execute(text(sql))).scalar_one()
            for name, sql in _SNAPSHOT_SQL.items()
            if name not in without
        }
