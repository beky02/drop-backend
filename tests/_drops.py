"""Test helpers for B05: products and drops inserted straight into the DB (as the app role), on the DB clock.

Products have no API yet (A1), so every B05 test creates them here. Drops are usually created through the
admin API (`tests/_api.py` helpers); these raw inserts are for states the API can't reach yet (LIVE, CLOSED)
or for guard tests.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.lifecycle import ALLOWED_TRANSITIONS
from app.shared.db import db_now_ms
from app.shared.ids import uuid7

DEFAULT_PHASES: tuple[tuple[int, int], ...] = ((0, 300), (1200, 180), (2100, 60), (2700, 30))
IMAGE = "https://cdn.drop.example/p/galaxy-a17.webp"


def phases_json(
    phases: tuple[tuple[int, int], ...] = DEFAULT_PHASES, kinds: tuple[str, ...] | None = None
) -> str:
    """B26b: `kinds` stores a kind with each phase (as `make seed`); without, it is stored as before B26b."""
    if kinds is None:
        return json.dumps([{"from_s": f, "reset_s": r} for f, r in phases])
    return json.dumps(
        [{"from_s": f, "reset_s": r, "kind": k} for (f, r), k in zip(phases, kinds, strict=True)]
    )


async def insert_product(
    conn: AsyncConnection,
    *,
    name: str = "Galaxy A17",
    cost_santim: int = 3_300_000,
    images: list[str] | None = None,
    condition: str = "NEW",
    specs: dict[str, Any] | None = None,
    category: str = "PHONE",
    image_small: str | None = None,
    image_medium: str | None = None,
) -> uuid.UUID:
    """B19a: `category`, `image_small` and `image_medium` (0015); the sizes are left out unless given."""
    pid = uuid7()
    await conn.execute(
        text(
            "INSERT INTO products (id, name, specs, condition, cost_santim, reference_price_santim, "
            "reference_evidence, retailer_reference, stock, images, warranty, delivery_terms, "
            "reference_source, category, image_small, image_medium) VALUES (:id, :n, CAST(:specs AS jsonb), "
            ":cond, :c, :ref, CAST('{}' AS jsonb), 'Addis retailer', 1, :images, '12 months', "
            "'Free delivery in Addis Ababa', 'Avg of 3 Addis retailers, 12 Nov', :cat, :small, :medium)"
        ),
        {
            "id": pid,
            "n": name,
            "specs": json.dumps({"storage": "128 GB"} if specs is None else specs),
            "cond": condition,
            "c": cost_santim,
            "ref": cost_santim + cost_santim // 5,
            "images": [IMAGE] if images is None else images,
            "cat": category,
            "small": image_small,
            "medium": image_medium,
        },
    )
    return pid


async def insert_drop(
    conn: AsyncConnection,
    product_id: uuid.UUID,
    *,
    status: str = "SCHEDULED",
    start_in: timedelta = timedelta(hours=2),
    opens_before_start: timedelta = timedelta(days=1),
    entry_fee_santim: int = 1000,
    ladder: tuple[int, ...] = DEFAULT_LADDER_SANTIM,
    phases: tuple[tuple[int, int], ...] = DEFAULT_PHASES,
    kinds: tuple[str, ...] | None = None,
    start_at: datetime | None = None,
    min_registrations: int = 2,
    max_duration_s: int = 10800,
    code: str | None = None,
) -> tuple[uuid.UUID, datetime]:
    """A drop on the DB clock: `start_at = now + start_in` (or `start_at`). Returns (id, start_at). B19a:
    `code` sets the drop's code (else the database draws one, 0015's default)."""
    did = uuid7()
    if start_at is None:
        start_at = await db_now_ms(conn) + start_in
    await conn.execute(
        text(
            "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, "
            "phases, max_duration_s, min_registrations, entry_fee_santim, code) "
            "VALUES (:id, :p, :s, :opens, :start, :ladder, CAST(:phases AS jsonb), :max_s, :min_reg, :fee, "
            "coalesce(CAST(:code AS text), drop_code()))"
        ),
        {
            "id": did,
            "p": product_id,
            "s": status,
            "opens": start_at - opens_before_start,
            "start": start_at,
            "ladder": list(ladder),
            "phases": phases_json(phases, kinds),
            "fee": entry_fee_santim,
            "max_s": max_duration_s,
            "min_reg": min_registrations,
            "code": code,
        },
    )
    return did, start_at


def status_path(start: str, target: str) -> list[str]:
    """The shortest walk of lifecycle transitions from `start` to `target` (B07: migration 0005 refuses any
    other status change), excluding `start`. Raises if `target` can't be reached."""
    paths: dict[str, list[str]] = {start: []}
    queue = [start]
    while queue:
        current = queue.pop(0)
        if current == target:
            return paths[current]
        for nxt in sorted(ALLOWED_TRANSITIONS[current]):
            if nxt not in paths:
                paths[nxt] = [*paths[current], nxt]
                queue.append(nxt)
    raise ValueError(f"{target} can't be reached from {start}")


async def move_status(conn: AsyncConnection, drop_id: uuid.UUID, target: str) -> None:
    """Walk a drop to `target` through real transitions (test setup for states the API can't reach yet). A
    drop entering LIVE without a start gets `started_at = start_at` and a 5-minute deadline."""
    current = (
        await conn.execute(text("SELECT status FROM drops WHERE id = :d FOR UPDATE"), {"d": drop_id})
    ).scalar_one()
    for status in status_path(str(current), target):
        await conn.execute(
            text(
                "UPDATE drops SET status = :s, "
                "started_at = CASE WHEN :s = 'LIVE' THEN coalesce(started_at, start_at) ELSE started_at END, "
                "deadline_at = CASE WHEN :s = 'LIVE' "
                "THEN coalesce(deadline_at, start_at + interval '300 seconds') ELSE deadline_at END "
                "WHERE id = :d"
            ),
            {"s": status, "d": drop_id},
        )
