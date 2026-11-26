"""Dev/test only: switch feature flags as the migrator (ADR-009). `make flags-on` / `make flags-off`.

The app role can only read `feature_flags`, and the DB triggers refuse paid inserts while a flag is OFF, so
dev, seed and tests turn flags ON here, explicitly. Refuses unless both `DROP_ENV` and the database's
`deployment.env` are dev or test: production flags change only through the admin flow (two approvals plus a
clearance reference, TDD §11.2).
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Mapping
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.shared.config import get_settings
from app.shared.db import create_engine

ALLOWED_ENVS: Final = frozenset({"dev", "test"})
# B18a: `FREE_TOKENS_ENABLED` is locked OFF in the database (migration 0013, O36): not switchable
FLAG_KEYS: Final = (
    "TOPUP_ENABLED",
    "PAID_BIDDING_ENABLED",
    "PRIZE_FULFILLMENT_ENABLED",
)
PAID_FLAGS: Final = ("TOPUP_ENABLED", "PAID_BIDDING_ENABLED")
LOCKED_OFF: Final = "FREE_TOKENS_ENABLED"
DEV_CLEARANCE: Final = "dev-only"


async def set_flags(migrator: AsyncEngine, flags: Mapping[str, bool], *, env: str) -> None:
    """Set each flag in `flags` (upsert) as the migrator. Refuses unless both envs are dev/test."""
    if env not in ALLOWED_ENVS:
        raise RuntimeError(f"dev_flags refuses to run with DROP_ENV={env!r} (allowed: dev, test)")
    if LOCKED_OFF in flags:
        raise ValueError(f"{LOCKED_OFF} is locked OFF for good (B18a, O36: paid bids only)")
    unknown = set(flags) - set(FLAG_KEYS)
    if unknown:
        raise ValueError(f"unknown flags: {sorted(unknown)}")
    async with migrator.begin() as conn:
        db_env = (await conn.execute(text("SELECT env FROM deployment"))).scalar_one_or_none()
        if db_env not in ALLOWED_ENVS:
            raise RuntimeError(f"dev_flags refuses to run on a database recorded as env={db_env!r}")
        for key, enabled in flags.items():
            await conn.execute(
                text(
                    "INSERT INTO feature_flags (key, enabled, clearance_ref, changed_at) "
                    "VALUES (:k, :e, :c, clock_timestamp()) "
                    "ON CONFLICT (key) DO UPDATE SET enabled = EXCLUDED.enabled, "
                    "clearance_ref = EXCLUDED.clearance_ref, changed_at = EXCLUDED.changed_at"
                ),
                {"k": key, "e": bool(enabled), "c": DEV_CLEARANCE if enabled else None},
            )


async def _main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("state", choices=["on", "off"])
    parser.add_argument("flags", nargs="*", help=f"any of {', '.join(FLAG_KEYS)} (default: all three)")
    args = parser.parse_args()
    settings = get_settings()
    keys = args.flags or list(FLAG_KEYS)
    engine = create_engine(settings.database_migrator_url, pool_size=1, max_overflow=0)
    try:
        await set_flags(engine, dict.fromkeys(keys, args.state == "on"), env=settings.drop_env)
    finally:
        await engine.dispose()
    print(f"flags {args.state}: {', '.join(keys)}")


if __name__ == "__main__":
    asyncio.run(_main())
