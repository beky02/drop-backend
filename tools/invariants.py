"""`make invariants`: run every ledger/projection/hash-chain invariant once (DATABASE_READONLY_URL).

Exit code 0 when there are no error-level violations, 1 otherwise. Prints kinds, counts and internal ids only.
"""

from __future__ import annotations

import asyncio
import sys

from app.modules.invariants.interface import check_all, report
from app.shared.config import get_settings
from app.shared.db import create_engine, snapshot
from app.shared.logging import configure_logging


async def run(url: str) -> int:
    engine = create_engine(url, pool_size=1, max_overflow=0)
    try:
        async with snapshot(engine) as conn:
            violations = await check_all(conn)
    finally:
        await engine.dispose()
    for v in violations:
        print(f"{v.severity.upper():7} {v.kind}: {v.count} (e.g. {', '.join(v.sample_ids)})")
    errors = report(violations, alert=lambda _msg: None)  # the CLI prints; the nightly job alerts
    print("invariants: OK" if errors == 0 else f"invariants: {errors} kind(s) violated")
    return 0 if errors == 0 else 1


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=False)
    sys.exit(asyncio.run(run(settings.database_readonly_url)))


if __name__ == "__main__":
    main()
