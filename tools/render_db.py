"""Render staging (B28): what the launcher does in the database. Used by `tools/render_launch.py`.

- `sync_roles`: the worker's pre-deploy creates `drop_app` and `drop_readonly` (or sets their passwords again)
  as the database's own user, with the grants `infra/postgres/init/01-roles.sql` gives in dev. Render gives no
  superuser: its database user owns the database, and creates roles if it has `CREATEROLE` (plan D3). The
  passwords go to the server as SCRAM verifiers (`scram_verifier`), never in the clear, so no server log can
  hold them.
- `upgrade_state` / `drops_in_the_way`: a pending migration while a drop runs (or starts within 30
  minutes) stops the pre-deploy with "deploy between drops" before 0016, 0020, 0021, 0023 or 0024 refuse
  (55006).
- `mark_schema` / `schema_state`: after `alembic upgrade head` the pre-deploy writes the revision into the
  database's comment, which every role can read; the API and the gateway wait while it is behind their code.
- `set_staging_flag`: the staging paid flag (plan D8), as the migrator, refused anywhere but staging.

Never prints or raises a URL, a password or a verifier (rule 11).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal

APP_ROLES: Final = ("drop_app", "drop_readonly")
# what neither app role may have (rolinherit and rolcanlogin are expected)
EXTRA_POWERS: Final = ("rolsuper", "rolcreaterole", "rolcreatedb", "rolreplication", "rolbypassrls")
SCRAM_ITERATIONS: Final = 4096  # Postgres's own default (scram_iterations)
MIN_PASSWORD: Final = 32  # Render's `generateValue` is 256 random bits in base64 (44 characters)
SCHEMA_MARK: Final = "drop-schema "  # the database comment's prefix; the revision follows
STAGING_FLAGS: Final = ("PAID_BIDDING_ENABLED", "PRIZE_FULFILLMENT_ENABLED")
MAX_NOTE: Final = 200

_POWERS_OF: Final = (
    "SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls "
    "FROM pg_roles WHERE rolname = $1"
)

_MEMBERSHIPS: Final = (
    "SELECT m.rolname AS member, r.rolname AS role FROM pg_auth_members a "
    "JOIN pg_roles m ON m.oid = a.member JOIN pg_roles r ON r.oid = a.roleid "
    "WHERE m.rolname = ANY($1::text[])"
)

# A drop that runs, or starts within 30 minutes: 0016, 0020, 0021 (5 minutes), 0023 (20 minutes, B25) and
# 0024 (30 minutes, B25d: the old funding gate's T−30) refuse (55006) while one does; the widest window covers
# them all
_DROPS_IN_THE_WAY: Final = (
    "SELECT count(*) FROM drops WHERE status IN ('LIVE', 'PAUSED') "
    "OR (status = 'SCHEDULED' AND start_at <= clock_timestamp() + interval '30 minutes')"
)


class RenderDbError(RuntimeError):
    """A stop with a message for the owner (printed as is: it names no secret)."""


def check_password(name: str, password: str) -> None:
    """Render's generated passwords: printable ASCII, no blanks, long. Anything else is a broken setting."""
    if len(password) < MIN_PASSWORD or not (password.isascii() and password.isprintable()) or " " in password:
        raise RenderDbError(
            f"{name} must be {MIN_PASSWORD}+ printable ASCII characters (render.yaml generates it)"
        )


def scram_verifier(password: str, *, salt: bytes | None = None, iterations: int = SCRAM_ITERATIONS) -> str:
    """The SCRAM-SHA-256 verifier Postgres stores for `password` (RFC 5802/7677, Postgres's format). Given as
    `PASSWORD '<verifier>'`, the server stores it as is and never sees the password. ASCII only: SASLprep
    leaves printable ASCII unchanged, so the verifier matches what a client derives."""
    if not password.isascii():
        raise ValueError("scram_verifier takes ASCII passwords only")
    salt = secrets.token_bytes(16) if salt is None else salt
    salted = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", "sha256").digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", "sha256").digest()

    def b64(raw: bytes) -> str:
        return base64.b64encode(raw).decode("ascii")

    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


def literal(value: str) -> str:
    """A SQL string literal (standard_conforming_strings is on in every supported Postgres)."""
    if "\x00" in value:
        raise ValueError("a NUL can't be in a SQL literal")
    return "'" + value.replace("'", "''") + "'"


def ident(value: str) -> str:
    """A quoted SQL identifier."""
    if "\x00" in value:
        raise ValueError("a NUL can't be in a SQL identifier")
    return '"' + value.replace('"', '""') + '"'


async def sync_roles(conn: Any, *, passwords: Mapping[str, str], database: str) -> list[str]:
    """As the database's owner: `drop_app` and `drop_readonly` exist, log in with `passwords` (set again
    each deploy, so a rotated secret takes effect), have no power beyond logging in, and get CONNECT on the
    database and USAGE on `public` (the migrations grant the tables). `conn` is an asyncpg connection. Returns
    what it did, for the log."""
    me = await conn.fetchrow(
        "SELECT r.rolname, r.rolsuper, r.rolcreaterole, pg_get_userbyid(d.datdba) AS owner "
        "FROM pg_roles r, pg_database d WHERE r.rolname = current_user AND d.datname = current_database()"
    )
    if me is None or me["owner"] != me["rolname"]:
        raise RenderDbError(
            "the pre-deploy must run as the database's owner (render.yaml's `user: drop_migrator`); "
            "it runs as another role"
        )
    # A role's attributes aren't all its powers: a member of the owner's role would own the tables too, and
    # could rewrite the append-only ones (security-privacy MINOR 2). The owner holding the app roles (PG16's
    # grant to whoever creates a role) is the other way round, and fine.
    member_of = await conn.fetch(_MEMBERSHIPS, list(APP_ROLES))
    if member_of:
        held = ", ".join(sorted(f"{row['member']} in {row['role']}" for row in member_of))
        raise RenderDbError(f"an app role is a member of another role ({held}): revoke it by hand first")
    # Every check before the first change: a refused deploy leaves the roles as they were
    rows = {}
    for role in APP_ROLES:
        check_password(f"the {role} password", passwords[role])
        row = rows[role] = await conn.fetchrow(_POWERS_OF, role)
        if row is None and not (me["rolcreaterole"] or me["rolsuper"]):
            raise RenderDbError(
                f"{me['rolname']} can't create roles (no CREATEROLE): {role} is missing. Stop here and "
                "see docs/runbooks/render-staging.md, 'The database user can't create roles'"
            )
        extra = [power for power in EXTRA_POWERS if row is not None and row[power]]
        if extra:
            raise RenderDbError(
                f"{role} has powers it must not have ({', '.join(extra)}): fix it by hand first"
            )
    done: list[str] = []
    for role in APP_ROLES:
        verifier = literal(scram_verifier(passwords[role]))
        if rows[role] is None:
            await conn.execute(
                f"CREATE ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS "
                f"PASSWORD {verifier}"
            )
            done.append(f"created {role}")
        else:
            await conn.execute(f"ALTER ROLE {role} WITH LOGIN PASSWORD {verifier}")
            done.append(f"set {role}'s password")
    roles = ", ".join(APP_ROLES)
    await conn.execute(f"GRANT CONNECT ON DATABASE {ident(database)} TO {roles}")
    await conn.execute(f"GRANT USAGE ON SCHEMA public TO {roles}")
    return done


async def current_revisions(conn: Any) -> set[str]:
    """`alembic_version`'s rows; empty before the first migration."""
    if await conn.fetchval("SELECT to_regclass('public.alembic_version')") is None:
        return set()
    return {row["version_num"] for row in await conn.fetch("SELECT version_num FROM alembic_version")}


UpgradeState = Literal["pending", "at_head", "ahead"]


def upgrade_state(current: Iterable[str], known: Iterable[str], heads: Iterable[str]) -> UpgradeState:
    """What `upgrade head` would do (pure). `ahead`: the database is at a revision this code doesn't know, a
    newer one: this is a code rollback, so nothing migrates (never a downgrade) and the newer mark stays
    (concurrency-clock MINOR 2)."""
    current, known = set(current), set(known)
    if current - known:
        return "ahead"
    return "at_head" if current == set(heads) else "pending"


async def drops_in_the_way(conn: Any) -> int:
    """Drops LIVE or PAUSED, or SCHEDULED to start within 30 minutes (0 before the drops table exists)."""
    if await conn.fetchval("SELECT to_regclass('public.drops')") is None:
        return 0
    return int(await conn.fetchval(_DROPS_IN_THE_WAY))


async def mark_schema(conn: Any, *, database: str, revision: str) -> None:
    """Record the migrated revision where every role can read it (the database's comment)."""
    await conn.execute(f"COMMENT ON DATABASE {ident(database)} IS {literal(SCHEMA_MARK + revision)}")


async def read_schema_mark(conn: Any) -> str | None:
    """The revision `mark_schema` recorded, or None."""
    comment = await conn.fetchval(
        "SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = current_database()"
    )
    if not isinstance(comment, str) or not comment.startswith(SCHEMA_MARK):
        return None
    return comment.removeprefix(SCHEMA_MARK)


SchemaState = Literal["ready", "behind", "unmarked"]


def schema_state(mark: str | None, *, known: Iterable[str], head: str) -> SchemaState:
    """Whether a process of this code may start (pure). `ready`: at its head, or at a revision it doesn't
    know (a newer one: rolling back code first is allowed, BACKLOG §3). `behind`: a revision older than its
    head (the worker's pre-deploy hasn't run). `unmarked`: no pre-deploy has finished yet."""
    if mark is None:
        return "unmarked"
    if mark == head or mark not in set(known):
        return "ready"
    return "behind"


@dataclass(frozen=True)
class FlagChange:
    key: str
    enabled: bool


async def set_staging_flag(conn: Any, change: FlagChange, *, note: str) -> None:
    """Switch one flag as the migrator, the way `make flags-on` does in dev, on a staging database only. A
    paid flag needs a note (the clearance reference column); TOPUP_ENABLED waits for telebirr (a later phase)
    and FREE_TOKENS_ENABLED is locked OFF (O36)."""
    if change.key not in STAGING_FLAGS:
        raise RenderDbError(f"{change.key} isn't switched on staging (only {', '.join(STAGING_FLAGS)})")
    if change.enabled and not (0 < len(note) <= MAX_NOTE and note.isprintable() and note == note.strip()):
        raise RenderDbError(
            f"switching a flag on needs --note: why, in at most {MAX_NOTE} printable characters"
        )
    env = await conn.fetchval("SELECT env FROM deployment")
    if env != "staging":
        raise RenderDbError(f"this database is recorded as {env!r}, not staging: refused")
    await conn.execute(
        "INSERT INTO feature_flags (key, enabled, clearance_ref, changed_at) "
        "VALUES ($1, $2, $3, clock_timestamp()) "
        "ON CONFLICT (key) DO UPDATE SET enabled = EXCLUDED.enabled, "
        "clearance_ref = EXCLUDED.clearance_ref, changed_at = EXCLUDED.changed_at",
        change.key,
        change.enabled,
        f"staging: {note}" if change.enabled else None,
    )
