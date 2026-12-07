"""Dev/test seed data: `make seed` (DATABASE_URL, app role). Refuses unless DROP_ENV is dev or test.

Creates 6 users with fake numbers, 2 products and 3 drops:
- SCHEDULED, ETB 10 entry fee, 2 paid registrations;
- LIVE, started 3 min ago, 6 bids by 4 users (deadline in the future);
- AWARDED two days ago, 3 bids, award to the last bidder.

ADR-009: the database refuses ENTRY_FEE_DEBIT / BID_DEBIT while PAID_BIDDING_ENABLED is OFF, so `make seed`
first switches the paid flags ON as the migrator (`tools.dev_flags`, dev/test only). Tests switch them with
the `paid_flags_on` fixture instead.

Money moves only through `modules/wallet` (TEST_CREDIT, ENTRY_FEE_DEBIT, BID_DEBIT) and limits through
`charge_counters`. The bid path arrives in B06, so bids are inserted here directly, but with the same rules:
fee from `core.fees.next_fee`, deadlines from `core.clock`, hash chain from `core.hashchain`, projections
updated in the same transaction. The result passes every check in `modules/invariants`.
Idempotent: if the first seed user exists it does nothing.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.clock import DEFAULT_PHASES, from_ms, new_deadline, start_deadline, to_ms
from app.core.fees import next_fee
from app.core.hashchain import h0, hn, iso_ms
from app.core.money import Santim
from app.core.schedule import PHASE_KINDS
from app.modules.audit.interface import write as audit_write
from app.modules.wallet.interface import LedgerType, RefType, credit, spend
from app.shared.config import get_settings
from app.shared.db import create_engine, db_now_ms, tx
from app.shared.ids import uuid7
from tools.dev_flags import set_flags

ALLOWED_ENVS = frozenset({"dev", "test"})
LADDER: tuple[Santim, ...] = tuple(
    Santim(f) for f in (200, 300, 500, 800, 1000, 1500, 2000, 2500, 3000, 4000)
)
ENTRY_FEE = Santim(1000)
START_BALANCE = Santim(50_000)  # ETB 500 each
N_USERS = 6
MARKER_OPEN_ID = "seed-open-id-01"
FREE = Santim(0)


@dataclass
class SeedSummary:
    created: bool
    users: list[uuid.UUID] = field(default_factory=list)
    drops: dict[str, uuid.UUID] = field(default_factory=dict)
    codes: dict[str, str] = field(default_factory=dict)  # B19a: each drop's DR- code, by the same name
    bids: int = 0


def _ms(dt: datetime) -> datetime:
    return dt.replace(microsecond=dt.microsecond // 1000 * 1000)


def _phases_json() -> str:
    """The five default phases with their kinds (B26b: stored beside `from_s` / `reset_s`, never hashed)."""
    return json.dumps(
        [
            {"from_s": p.from_s, "reset_s": p.reset_s, "kind": kind}
            for p, kind in zip(DEFAULT_PHASES, PHASE_KINDS, strict=True)
        ]
    )


async def _users(conn: AsyncConnection) -> list[uuid.UUID]:
    out = []
    for n in range(1, N_USERS + 1):
        uid = uuid7()
        await conn.execute(
            text(
                "INSERT INTO users (id, telebirr_open_id, msisdn, display_name, handle, kyc_level, locale) "
                "VALUES (:id, :oid, :msisdn, :name, :handle, 1, 'en')"
            ),
            {
                "id": uid,
                "oid": f"seed-open-id-{n:02d}",
                "msisdn": f"+2519000000{n:02d}",  # fake: +251 900 0000NN, a range documented as test-only
                "name": f"Seed User {n:02d}",
                "handle": f"Seed_{n:02d}",
            },
        )
        await conn.execute(text("INSERT INTO user_limits (user_id) VALUES (:u)"), {"u": uid})
        await credit(conn, uid, START_BALANCE, LedgerType.TEST_CREDIT, RefType.TEST, uuid7(), "seed:credit")
        out.append(uid)
    return out


# B36 (0.13.45): each seed prize's content, so dev shows the drop page's blocks (specs in the admin's order)
_CONTENT: dict[str, dict[str, Any]] = {
    "PHONE": {
        "specs": {"Storage": "128 GB", "Screen": "6.7 inch", "Battery": "5000 mAh", "Camera": "50 MP"},
        "description": "A big-screen phone for every day.\nTwo-day battery, sharp camera, sealed box.",
        "key_facts": [
            {"value": "128 GB", "label": "Storage"},
            {"value": '6.7"', "label": "Screen"},
            {"value": "5000", "label": "mAh battery"},
            {"value": "50 MP", "label": "Main camera"},
        ],
        "highlights": [
            {"title": "All-day battery", "line": "Two days of normal use on one charge."},
            {"title": "Big screen", "line": "A 6.7 inch display for video and maps."},
        ],
    },
    "TV": {
        "specs": {"Brand": "Seed", "Screen": "55 inch", "Smart system": "webOS", "Ports": "3 HDMI, 2 USB"},
        "description": "A 55 inch 4K smart TV for the living room.",
        "key_facts": [
            {"value": '55"', "label": "Screen"},
            {"value": "4K", "label": "HDR picture"},
            {"value": "Smart", "label": "webOS, Wi-Fi"},
            {"value": "3 HDMI", "label": "+ 2 USB"},
        ],
        "highlights": [
            {
                "title": "4K picture",
                "line": "Four times the detail of Full HD, with HDR for brighter colours.",
            },
            {"title": "Smart TV", "line": "Apps and streaming built in, over Wi-Fi."},
        ],
    },
}


async def _product(conn: AsyncConnection, name: str, cost: int, category: str) -> uuid.UUID:
    """B19a: a category and request 012's two sizes (160 px, 720 px) beside the full image. B36: the content
    (`_CONTENT`), the small image of every photo, and `spec_order` (jsonb keeps no key order)."""
    pid = uuid7()
    content = _CONTENT[category]
    images = [f"https://cdn.drop.example/seed/{pid}.webp", f"https://cdn.drop.example/seed/{pid}-2.webp"]
    await conn.execute(
        text(
            "INSERT INTO products (id, name, specs, condition, cost_santim, reference_price_santim, "
            "reference_evidence, retailer_reference, stock, images, warranty, delivery_terms, "
            "reference_source, category, image_small, image_medium, spec_order, description, key_facts, "
            "highlights, images_small) "
            "VALUES (:id, :n, CAST(:specs AS jsonb), 'NEW', :c, "
            ":ref, CAST(:ev AS jsonb), 'Seed retailer, Addis', 1, :images, '12 months', "
            "'Free delivery in Addis Ababa; pickup elsewhere', 'Seed: avg of 3 Addis retailers', "
            ":cat, :small, :medium, :order, :description, CAST(:facts AS jsonb), CAST(:highlights AS jsonb), "
            ":images_small)"
        ),
        {
            "id": pid,
            "n": name,
            "images": images,
            "cat": category,
            "small": f"https://cdn.drop.example/seed/{pid}-160.webp",
            "medium": f"https://cdn.drop.example/seed/{pid}-720.webp",
            "specs": json.dumps(content["specs"]),
            "order": list(content["specs"]),
            "description": content["description"],
            "facts": json.dumps(content["key_facts"]),
            "highlights": json.dumps(content["highlights"]),
            "images_small": [
                f"https://cdn.drop.example/seed/{pid}-160.webp",
                f"https://cdn.drop.example/seed/{pid}-2-160.webp",
            ],
            "c": cost,
            "ref": cost + cost // 5,
            "ev": json.dumps({"quotes": ["seed"]}),
        },
    )
    return pid


async def _drop(
    conn: AsyncConnection,
    product_id: uuid.UUID,
    status: str,
    start_at: datetime,
    *,
    entry_fee: Santim = FREE,
    started: bool = False,
) -> tuple[uuid.UUID, datetime]:
    did = uuid7()
    start_at = _ms(start_at)
    genesis = bytes.fromhex(h0(str(did), iso_ms(start_at), LADDER, DEFAULT_PHASES)) if started else None
    deadline = from_ms(start_deadline(to_ms(start_at), DEFAULT_PHASES)) if started else None
    await conn.execute(
        text(
            "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, "
            "phases, min_registrations, entry_fee_santim, started_at, deadline_at, genesis_hash, "
            "time_floor_at) "  # B21f: a started drop's floor at its start, as the engine's start sets it
            "VALUES (:id, :p, :s, :opens, :start, :ladder, CAST(:phases AS jsonb), 2, :fee, :started, "
            ":deadline, :genesis, :started)"
        ),
        {
            "id": did,
            "p": product_id,
            "s": status,
            "opens": start_at - timedelta(days=2),
            "start": start_at,
            "ladder": list(LADDER),
            "phases": _phases_json(),
            "fee": entry_fee,
            "started": start_at if started else None,
            "deadline": deadline,
            "genesis": genesis,
        },
    )
    await audit_write(
        conn,
        actor_type="SYSTEM",
        actor_id=None,
        action="seed.drop_created",
        entity="drop",
        entity_id=did,
        data={"status": status, "entryFeeSantim": int(entry_fee)},
    )
    return did, start_at


async def _register(
    conn: AsyncConnection, drop_id: uuid.UUID, user_id: uuid.UUID, fee: Santim, now: datetime
) -> None:
    ledger_id = None
    if fee > 0:
        paid = await spend(
            conn,
            user_id,
            fee,
            LedgerType.ENTRY_FEE_DEBIT,
            RefType.REGISTRATION,
            drop_id,
            f"entry:{drop_id}",
            now,
        )
        ledger_id = paid.entry.id
    # B12c: registered at `now`, the time its entry fee was charged at, as a join records it
    # (`spend_counter_mismatch` puts the fee on the Addis day of `registered_at`; the default is a later read)
    registered_at = (
        await conn.execute(
            text(
                "INSERT INTO registrations (drop_id, user_id, registered_at, entry_fee_santim, "
                "entry_ledger_entry_id) VALUES (:d, :u, :at, :fee, :l) RETURNING registered_at"
            ),
            {"d": drop_id, "u": user_id, "at": now, "fee": fee, "l": ledger_id},
        )
    ).scalar_one()
    # B20b (plan D5): the server registers an account only once it has ticked "entry fees aren't refunded", so
    # a seeded registration ticks its account at its time, as a join would (the first one's; 0018's guard
    # keeps it)
    await conn.execute(
        text("UPDATE users SET entry_fee_ack_at = :at WHERE id = :u AND entry_fee_ack_at IS NULL"),
        {"at": registered_at, "u": user_id},
    )


async def _bids(
    conn: AsyncConnection,
    drop_id: uuid.UUID,
    started_at: datetime,
    bidders: list[tuple[uuid.UUID, str]],
    gap: timedelta,
) -> tuple[uuid.UUID, uuid.UUID, datetime]:
    """Accept bids in order, `gap` apart. Returns (last bid id, last bidder, final deadline)."""
    started_ms = to_ms(started_at)
    deadline_ms = start_deadline(started_ms, DEFAULT_PHASES)
    prev = (
        await conn.execute(text("SELECT genesis_hash FROM drops WHERE id=:d"), {"d": drop_id})
    ).scalar_one()
    prev_hex = bytes(prev).hex()
    used: dict[uuid.UUID, int] = {}
    last_bid, last_user = uuid7(), bidders[0][0]
    for seq, (user_id, handle) in enumerate(bidders, start=1):
        accepted = _ms(started_at + gap * seq)
        _, deadline_ms = new_deadline(started_ms, 0, deadline_ms, to_ms(accepted), DEFAULT_PHASES)
        bids_used = used.get(user_id, 0)
        fee = next_fee(bids_used, LADDER)
        if fee is None:  # pragma: no cover - seed never exceeds 10 bids per user
            raise RuntimeError("seed bidder out of bids")
        bid_id = uuid7()
        paid = await spend(
            conn, user_id, fee, LedgerType.BID_DEBIT, RefType.BID, bid_id, f"bid:{bid_id}", accepted
        )
        entry = paid.entry
        digest = hn(prev_hex, str(drop_id), seq, handle, bids_used + 1, iso_ms(accepted))
        await conn.execute(
            text(
                "INSERT INTO bids (id, drop_id, seq, user_id, handle, bid_number, fee_santim, paid_with, "
                "ledger_entry_id, accepted_at, deadline_after, prev_hash, hash) "
                "VALUES (:id, :d, :seq, :u, :h, "
                ":n, :fee, 'BALANCE', :l, :at, :dl, :prev, :hash)"
            ),
            {
                "id": bid_id,
                "d": drop_id,
                "seq": seq,
                "u": user_id,
                "h": handle,
                "n": bids_used + 1,
                "fee": fee,
                "l": entry.id,
                "at": accepted,
                "dl": from_ms(deadline_ms),
                "prev": bytes.fromhex(prev_hex),
                "hash": bytes.fromhex(digest),
            },
        )
        await conn.execute(
            text(
                "UPDATE registrations SET bids_used = :n, spent_santim = spent_santim + :fee "
                "WHERE drop_id = :d AND user_id = :u"
            ),
            {"n": bids_used + 1, "fee": fee, "d": drop_id, "u": user_id},
        )
        await conn.execute(
            text(
                "UPDATE drops SET last_seq = :seq, leader_user_id = :u, deadline_at = :dl, "
                "last_bid_hash = :h, time_floor_at = :at, "  # B21f: the floor at the bid, as a bid sets it
                "version = version + 1 WHERE id = :d"
            ),
            {
                "seq": seq,
                "u": user_id,
                "dl": from_ms(deadline_ms),
                "h": bytes.fromhex(digest),
                "at": accepted,
                "d": drop_id,
            },
        )
        used[user_id] = bids_used + 1
        prev_hex, last_bid, last_user = digest, bid_id, user_id
    return last_bid, last_user, from_ms(deadline_ms)


async def seed(engine: AsyncEngine, *, env: str) -> SeedSummary:
    if env not in ALLOWED_ENVS:
        raise RuntimeError(f"seed refuses to run with DROP_ENV={env!r} (allowed: dev, test)")
    async with tx(engine) as conn:
        db_env = (await conn.execute(text("SELECT env FROM deployment"))).scalar_one_or_none()
        if db_env not in ALLOWED_ENVS:
            raise RuntimeError(f"seed refuses to run on a database recorded as env={db_env!r}")
        exists = (
            await conn.execute(text("SELECT 1 FROM users WHERE telebirr_open_id = :o"), {"o": MARKER_OPEN_ID})
        ).first()
        if exists is not None:
            return SeedSummary(created=False)
        now = await db_now_ms(conn)
        summary = SeedSummary(created=True)
        users = await _users(conn)
        summary.users = users
        handles = {u: f"Seed_{i + 1:02d}" for i, u in enumerate(users)}
        phone = await _product(conn, "Seed phone", 1_200_000, "PHONE")
        tv = await _product(conn, "Seed TV", 2_500_000, "TV")

        scheduled, _ = await _drop(conn, phone, "SCHEDULED", now + timedelta(days=1), entry_fee=ENTRY_FEE)
        for u in users[:2]:
            await _register(conn, scheduled, u, ENTRY_FEE, now)

        live, live_start = await _drop(conn, phone, "LIVE", now - timedelta(minutes=3), started=True)
        for u in users[:4]:
            await _register(conn, live, u, FREE, now)
        order = [users[i] for i in (0, 1, 2, 0, 3, 1)]
        await _bids(conn, live, live_start, [(u, handles[u]) for u in order], timedelta(seconds=20))

        awarded, aw_start = await _drop(conn, tv, "AWARDED", now - timedelta(days=2), started=True)
        for u in users[4:]:
            await _register(conn, awarded, u, FREE, aw_start)
        order = [users[i] for i in (4, 5, 4)]
        last_bid, winner, closed_at = await _bids(
            conn, awarded, aw_start, [(u, handles[u]) for u in order], timedelta(seconds=10)
        )
        await conn.execute(
            text("UPDATE drops SET closed_at = :c, version = version + 1 WHERE id = :d"),
            {"c": closed_at, "d": awarded},
        )
        await conn.execute(
            text(
                "INSERT INTO awards (drop_id, winner_user_id, winning_bid_id, closed_at, claim_deadline) "
                "VALUES (:d, :w, :b, :c, :cd)"
            ),
            {"d": awarded, "w": winner, "b": last_bid, "c": closed_at, "cd": closed_at + timedelta(days=14)},
        )
        summary.drops = {"scheduled": scheduled, "live": live, "awarded": awarded}
        ids = list(summary.drops.values())
        rows = await conn.execute(text("SELECT id, code FROM drops WHERE id = ANY(:ids)"), {"ids": ids})
        codes: dict[uuid.UUID, str] = {row.id: row.code for row in rows}
        summary.codes = {name: codes[drop_id] for name, drop_id in summary.drops.items()}
        summary.bids = 9
        return summary


async def _main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.parse_args()
    settings = get_settings()
    migrator = create_engine(settings.database_migrator_url, pool_size=1, max_overflow=0)
    try:
        # only what seeding needs: wallets are funded with TEST_CREDIT, so TOPUP_ENABLED stays as it is
        await set_flags(migrator, {"PAID_BIDDING_ENABLED": True}, env=settings.drop_env)
    finally:
        await migrator.dispose()
    engine = create_engine(settings.database_url, pool_size=1, max_overflow=0)
    try:
        result = await seed(engine, env=settings.drop_env)
    finally:
        await engine.dispose()
    print("PAID_BIDDING_ENABLED is ON for dev (make flags-off to switch it off)")
    if result.created:
        print(f"seeded {len(result.users)} users, {len(result.drops)} drops, {result.bids} bids")
        print("drop codes: " + ", ".join(f"{name} {code}" for name, code in result.codes.items()))
    else:
        print("seed data already present; nothing to do")


if __name__ == "__main__":
    asyncio.run(_main())
