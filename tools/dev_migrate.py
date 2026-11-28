"""`make dev`'s migrate step (B27b D1): the dev database to the migration head before the processes start.

The dev database is disposable and the frontend's smoke needs one command, so `tools/dev.sh` runs this after
`docker compose up --wait`. It does what `make migrate` does (`alembic upgrade head` as the migrator, settings
read as the processes read them: the environment over `.env`), with three stops first:
- `DROP_ENV` must be dev or test, and so must the `deployment` row once it exists (an empty database has none:
  0001 creates it);
- a revision in `alembic_version` that this checkout doesn't know (another worktree's migration applied to
  the shared dev database) stops `make dev` with a message naming it: `upgrade head` can't run from there,
  and this never downgrades;
- it prints revisions only, never a URL or password (rule 11).
Exit 0 at head, 1 if not.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.shared.config import get_settings  # the processes' settings: the environment over `.env`

ROOT: Final = Path(__file__).resolve().parents[1]
ALLOWED_ENVS: Final = frozenset({"dev", "test"})


class MigrateRefusedError(RuntimeError):
    """A stop before `upgrade head`; its message is printed as is."""


def alembic_config(url: str | None = None) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    if url is not None:
        # ConfigParser interpolates `%`: escaped, so an encoded password is kept and never quoted in an error
        cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def known_revisions(cfg: Config) -> tuple[set[str], set[str]]:
    """(every revision in this checkout, its heads)."""
    script = ScriptDirectory.from_config(cfg)
    return {rev.revision for rev in script.walk_revisions()}, set(script.get_heads())


def unknown_revisions(current: Iterable[str], known: Iterable[str]) -> list[str]:
    """The database's revisions this checkout has no file for (pure)."""
    return sorted(set(current) - set(known))


def unknown_message(unknown: list[str]) -> str:
    return (
        f"the dev database is at {', '.join(unknown)}, a revision this checkout doesn't have "
        "(another branch's migration?). make dev stops here: switch to the branch that has it, or reset "
        "the dev database (docker compose down -v) and run make dev again."
    )


async def _state(url: str) -> tuple[list[str], str | None]:
    """(the database's revisions, its deployment env); empty / None on an empty database."""
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            revs: list[str] = []
            if (await conn.execute(text("SELECT to_regclass('public.alembic_version')"))).scalar_one():
                revs = list((await conn.execute(text("SELECT version_num FROM alembic_version"))).scalars())
            env = None
            if (await conn.execute(text("SELECT to_regclass('public.deployment')"))).scalar_one():
                env = (await conn.execute(text("SELECT env FROM deployment"))).scalar_one_or_none()
            return revs, env
    finally:
        await engine.dispose()


def migrate(url: str, *, env: str) -> str:
    """Upgrade the database at `url` to head; returns the line to print, or raises MigrateRefusedError."""
    if env not in ALLOWED_ENVS:
        raise MigrateRefusedError(f"make dev migrates only with DROP_ENV dev or test, not {env!r}")
    revs, db_env = asyncio.run(_state(url))
    if db_env is not None and db_env not in ALLOWED_ENVS:
        raise MigrateRefusedError(f"make dev refuses to migrate a database recorded as env={db_env!r}")
    cfg = alembic_config(url)
    known, heads = known_revisions(cfg)
    unknown = unknown_revisions(revs, known)
    if unknown:
        raise MigrateRefusedError(unknown_message(unknown))
    head = ", ".join(sorted(heads))
    if set(revs) == heads:
        return f"database already at head {head}"
    command.upgrade(cfg, "head")
    return f"database at {', '.join(revs) or 'empty'} → head {head}"


def main() -> int:
    settings = get_settings()
    try:
        line = migrate(settings.database_migrator_url, env=settings.drop_env)
    except MigrateRefusedError as exc:
        print(f"make dev: {exc}", file=sys.stderr)
        return 1
    print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
