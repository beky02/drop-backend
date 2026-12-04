"""Render staging (B28): how each Render service starts. `python -m tools.render_launch <what>` (render.yaml).

- `api`, `admin`, `gateway`: build the database URLs (plan D6), wait while the database is behind this code
  (D3), then become uvicorn on Render's `PORT`, with the flags `infra/README.md` gives (no proxy headers: the
  app reads `X-Forwarded-For` itself through `TRUSTED_PROXY_IPS`; no access log: it would print `?ticket=`).
  `api` serves `API_SURFACE=public` and `admin` serves `API_SURFACE=admin` with no CORS origins, whatever
  Render's environment says (B28a: the admin surface is a public web service of its own on staging, by the
  owner's decision of 4 Dec 2026; the admin token is its only guard).
- `worker`: re-execs itself as `supervise` with the composed environment only (so the migrator's credentials
  aren't in PID 1's environment), one small supervisor (D1) for the engine and the arq worker (B28a: the admin
  surface left it for its own web service). SIGTERM and SIGINT go to every child; when the engine exits, the
  rest are stopped and the supervisor exits 1, so Render restarts the instance (an engine gone while arq runs
  would leave drops unclosed).
- `predeploy`: the worker's pre-deploy (D3): `drop_app` and `drop_readonly` as the database's owner, the
  between-drops stop, `alembic upgrade head`, then the schema mark the web services wait for.
- `flag on|off <KEY> --note <why>`: the staging paid flag (D8), as the migrator, from the worker's Shell.

Refuses unless `DROP_ENV=staging`. Never prints a URL, a password or a key (rule 11). The migrator's
credentials (`DROP_MIGRATOR_DB_USER` / `_PASSWORD`, the worker's only) reach `predeploy` and `flag`, never a
process.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import signal
import subprocess  # nosec B404 - fixed commands, no shell
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import FrameType
from typing import Final
from urllib.parse import quote, urlsplit

# B28a: the surface each web command serves, pinned here so no environment can move it (ADR-017: never `all`)
SURFACES: Final = {"api": "public", "admin": "admin"}
DEFAULT_PORT: Final = "10000"  # Render's default `PORT` for web services
SCHEMA_WAIT_S: Final = 300.0  # the web services wait this long for the worker's pre-deploy, then fail
SCHEMA_POLL_S: Final = 5.0
STOP_GRACE_S: Final = 25.0  # Render kills 30 s after SIGTERM
RESTART_BACKOFF_S: Final = (1.0, 30.0)  # a non-essential child's wait before it starts again, doubling
RESTART_HEALTHY_S: Final = 60.0  # ran this long: its next wait is the first again
RESTART_GIVE_UP: Final = 5  # short runs in a row (about 31 s of waits): the instance stops, so a deploy fails
# the names of the settings that hold them, not passwords
APP_PASSWORD: Final = "DROP_APP_DB_PASSWORD"  # noqa: S105
READONLY_PASSWORD: Final = "DROP_READONLY_DB_PASSWORD"  # noqa: S105
MIGRATOR_USER: Final = "DROP_MIGRATOR_DB_USER"
MIGRATOR_PASSWORD: Final = "DROP_MIGRATOR_DB_PASSWORD"  # noqa: S105
# the raw parts no process gets: the URLs carry the app roles' passwords; the migrator's never leave here
_PARTS: Final = (APP_PASSWORD, READONLY_PASSWORD, MIGRATOR_USER, MIGRATOR_PASSWORD, "DATABASE_MIGRATOR_URL")

# Plan D4: Render's private network (the proxy's peer address) and Cloudflare's published ranges (fetched
# 1 Dec 2026 from cloudflare.com/ips-v4 and /ips-v6; its 2a06:98c0::/29 as eight /32s, since the staging guard
# refuses IPv6 networks wider than /32). `render.yaml`'s TRUSTED_PROXY_IPS is this list (a test holds them
# equal); `tools/render_probe.py` shows what it makes of each caller.
TRUSTED_PROXIES: Final = (
    "10.0.0.0/8",
    "173.245.48.0/20",
    "103.21.244.0/22",
    "103.22.200.0/22",
    "103.31.4.0/22",
    "141.101.64.0/18",
    "108.162.192.0/18",
    "190.93.240.0/20",
    "188.114.96.0/20",
    "197.234.240.0/22",
    "198.41.128.0/17",
    "162.158.0.0/15",
    "104.16.0.0/13",
    "104.24.0.0/14",
    "172.64.0.0/13",
    "131.0.72.0/22",
    "2400:cb00::/32",
    "2606:4700::/32",
    "2803:f800::/32",
    "2405:b500::/32",
    "2405:8100::/32",
    *(f"2a06:{0x98C0 + i:x}::/32" for i in range(8)),
    "2c0f:f248::/32",
)

_HOST: Final = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,252}[A-Za-z0-9])?")
_NAME: Final = re.compile(r"[A-Za-z0-9_]{1,63}")


class LaunchError(RuntimeError):
    """A stop with a message for the owner (it names no secret)."""


Log = Callable[[str], None]


def log(message: str) -> None:
    print(f"render_launch: {message}", file=sys.stderr, flush=True)


@dataclass(frozen=True)
class DbParts:
    host: str
    port: int
    name: str

    def dsn(self, user: str, password: str) -> str:
        """A libpq/asyncpg URL; user and password percent-encoded (Render's generated values hold + / =)."""
        credentials = f"{quote(user, safe='')}:{quote(password, safe='')}"
        return f"postgresql://{credentials}@{self.host}:{self.port}/{self.name}"


def sqlalchemy_url(dsn: str) -> str:
    return "postgresql+asyncpg://" + dsn.removeprefix("postgresql://")


def require_staging(environ: Mapping[str, str]) -> None:
    if environ.get("DROP_ENV") != "staging":
        raise LaunchError(
            f"render_launch is for the Render staging only (DROP_ENV={environ.get('DROP_ENV')!r})"
        )


def _required(environ: Mapping[str, str], name: str) -> str:
    value = environ.get(name, "")
    if not value:
        raise LaunchError(f"{name} is not set (render.yaml sets it)")
    return value


def db_parts(environ: Mapping[str, str]) -> DbParts:
    """The database's address from `fromDatabase` (host, port, database)."""
    host = _required(environ, "DROP_DB_HOST")
    port = environ.get("DROP_DB_PORT") or "5432"
    name = _required(environ, "DROP_DB_NAME")
    if not _HOST.fullmatch(host):
        raise LaunchError("DROP_DB_HOST must be a host name")
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise LaunchError("DROP_DB_PORT must be a port number")
    if not _NAME.fullmatch(name):
        raise LaunchError("DROP_DB_NAME must be a plain database name")
    return DbParts(host, int(port), name)


def _password(environ: Mapping[str, str], name: str) -> str:
    from tools.render_db import RenderDbError, check_password

    value = _required(environ, name)
    try:
        check_password(name, value)
    except RenderDbError as exc:
        raise LaunchError(str(exc)) from None
    return value


def app_dsn(environ: Mapping[str, str]) -> str:
    return db_parts(environ).dsn("drop_app", _password(environ, APP_PASSWORD))


def readonly_dsn(environ: Mapping[str, str]) -> str:
    return db_parts(environ).dsn("drop_readonly", _password(environ, READONLY_PASSWORD))


def migrator_dsn(environ: Mapping[str, str]) -> str:
    return db_parts(environ).dsn(_required(environ, MIGRATOR_USER), _required(environ, MIGRATOR_PASSWORD))


def compose_env(environ: Mapping[str, str], *, app_role: bool = True) -> dict[str, str]:
    """A process's environment: Render's, with the database URLs the settings read built from the parts, and
    without the parts (the migrator's credentials least of all). `app_role=False` (the gateway): the read-only
    URLs only; its environment has no `drop_app` password to build one from (security-privacy MAJOR 1)."""
    env = {key: value for key, value in environ.items() if key not in _PARTS}
    if app_role:
        env["DATABASE_URL"] = sqlalchemy_url(app_dsn(environ))
    readonly = sqlalchemy_url(readonly_dsn(environ))
    env["DATABASE_READONLY_URL"] = readonly
    env["GATEWAY_DATABASE_URL"] = readonly  # the gateway reads as drop_readonly, on the primary (ADR-014)
    return env


# The key files the API, the admin service and the worker's processes open at start (Render secret files,
# `drop-staging-private`)
KEY_PATHS: Final = (
    "JWT_PRIVATE_KEY_PATH",
    "JWT_PUBLIC_KEY_PATH",
    "ADMIN_JWT_PUBLIC_KEY_PATH",
    "TELEBIRR_PRIVATE_KEY_PATH",
    "TELEBIRR_PUBLIC_KEY_PATH",
)


def check_key_files(environ: Mapping[str, str]) -> None:
    """Each key file is there and readable, or one clear message (the first deploy runs before the owner has
    uploaded them). Names only, never contents."""
    missing, unreadable = [], []
    for name in KEY_PATHS:
        path = environ.get(name, "")
        if not path or not os.path.isfile(path):
            missing.append(os.path.basename(path) or name)
        elif not os.access(path, os.R_OK):
            unreadable.append(os.path.basename(path))
    if missing:
        raise LaunchError(
            f"secret files missing: {', '.join(missing)}. Upload them to the drop-staging-private group, "
            "then deploy again (docs/runbooks/render-staging.md, first deploy)"
        )
    if unreadable:
        raise LaunchError(
            f"secret files this user can't read: {', '.join(unreadable)} (the image's group 1000, plan D7)"
        )


def check_live_ws_url(environ: Mapping[str, str], *, say: Log = log) -> None:
    """The gateway's own check that LIVE_WS_URL names it: Render adds a suffix to a taken `onrender.com` name,
    and a wrong host would hand players' tickets to someone else's service (security-privacy NIT 1). A custom
    domain (not `onrender.com`) isn't checked."""
    own = urlsplit(environ.get("RENDER_EXTERNAL_URL", "")).hostname
    named = urlsplit(environ.get("LIVE_WS_URL", "")).hostname
    if not own:
        say("LIVE_WS_URL not checked: no RENDER_EXTERNAL_URL (not on Render?)")
        return
    if named and named.endswith(".onrender.com") and named != own:
        raise LaunchError(
            f"LIVE_WS_URL names {named}, but this gateway is {own}: set LIVE_WS_URL=wss://{own}/v1/live in "
            "render.yaml (docs/runbooks/render-staging.md, first deploy step 4)"
        )


def render_port(environ: Mapping[str, str]) -> str:
    port = environ.get("PORT") or DEFAULT_PORT
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise LaunchError("PORT must be a port number")
    return port


def _uvicorn(target: str, host: str, port: str) -> list[str]:
    return [sys.executable, "-m", "uvicorn", target, "--host", host, "--port", port, "--no-proxy-headers"]


def api_command(port: str) -> list[str]:
    everywhere = "0.0.0.0"  # noqa: S104  # nosec B104 - Render's rule for web services
    return [*_uvicorn("app.entrypoints.api:app", everywhere, port), "--no-access-log"]


def admin_command(port: str) -> list[str]:
    """B28a: the admin surface's web service, with the API's flags (the same app; `surface_env` pins the
    surface)."""
    return api_command(port)


def surface_env(env: Mapping[str, str], what: str, *, say: Log = log) -> dict[str, str]:
    """B28a: `env` with the surface the web command `what` serves (`SURFACES`), whatever Render gave it. The
    admin surface also gets no CORS origins: the mini-app's origin must not reach admin routes, and the admin
    UI has no host yet (V14 adds its origin here, from a setting of the admin service's own). A Render value
    that differs is named in the log, so a Blueprint mistake shows."""
    surface = SURFACES[what]
    given = env.get("API_SURFACE")
    if given is not None and given != surface:
        say(f"API_SURFACE={given!r} from Render ignored: `{what}` serves {surface!r}")
    pinned_keys = {"API_SURFACE"} | ({"CORS_ORIGINS"} if surface == "admin" else set())
    # Settings reads names in any case (`api_surface=` too): every spelling of a pinned name goes first
    pinned = {key: value for key, value in env.items() if key.upper() not in pinned_keys}
    pinned["API_SURFACE"] = surface
    if surface == "admin":
        pinned["CORS_ORIGINS"] = ""
    return pinned


def gateway_command(port: str) -> list[str]:
    # infra/README.md "Live gateway": no deflate (CPU per socket), the protocol's 4096-byte limit
    return [
        *_uvicorn("app.entrypoints.gateway:app", "0.0.0.0", port),  # noqa: S104  # nosec B104 - Render's rule
        "--no-access-log",
        "--ws-per-message-deflate",
        "false",
        "--ws-max-size",
        "4096",
    ]


@dataclass(frozen=True)
class Child:
    name: str
    argv: list[str]
    env: dict[str, str] = field(repr=False)
    essential: bool = False  # its exit stops the instance; any other child is started again (`supervise`)


def worker_children(env: Mapping[str, str]) -> list[Child]:
    """The worker's two processes (plan D1), from an environment `compose_env` built. The engine is the
    essential one: drops close only while it runs. B28a: the admin surface is no longer a child here (its own
    web service, `admin`)."""
    env = dict(env)
    return [
        Child("engine", [sys.executable, "-m", "app.entrypoints.engine"], env, essential=True),
        Child("arq", [sys.executable, "-m", "arq", "app.entrypoints.worker.WorkerSettings"], env),
    ]


def _stop(procs: Mapping[str, subprocess.Popen[bytes]], *, grace_s: float, poll_s: float, say: Log) -> None:
    """SIGTERM every live child, wait up to `grace_s`, SIGKILL what is left."""
    for proc in procs.values():
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
    deadline = time.monotonic() + grace_s
    while any(proc.poll() is None for proc in procs.values()) and time.monotonic() < deadline:
        time.sleep(poll_s)
    for name, proc in procs.items():
        if proc.poll() is None:
            say(f"{name} still running after {grace_s:g} s: killed")
            proc.kill()
            proc.wait()


def supervise(
    children: Sequence[Child],
    *,
    grace_s: float = STOP_GRACE_S,
    poll_s: float = 0.2,
    backoff_s: tuple[float, float] = RESTART_BACKOFF_S,
    healthy_s: float = RESTART_HEALTHY_S,
    give_up: int = RESTART_GIVE_UP,
    say: Log = log,
) -> int:
    """Run `children` until a signal (SIGTERM, SIGINT) or until an essential child exits; then stop the rest
    (`_stop`). Exit 0 after a signal, 1 when an essential child stopped or didn't start.

    Any other child that exits (or doesn't start) is started again after a wait that doubles from
    `backoff_s[0]` to `backoff_s[1]`, and is back at the first once it ran `healthy_s`: a Key Value restart
    ends arq, and must not end the engine (a Redis outage delays events, never a close; concurrency-clock
    MAJOR 1). After `give_up` short runs in a row it stops everything (exit 1): new code whose arq can't start
    fails its deploy, and Render keeps the old instance (the re-review's MINOR). An unexpected error stops the
    children before it is raised."""
    reason: list[str] = []

    def on_signal(signum: int, _frame: FrameType | None) -> None:
        if not reason:
            reason.append(signal.Signals(signum).name)

    previous = {sig: signal.signal(sig, on_signal) for sig in (signal.SIGTERM, signal.SIGINT)}
    by_name = {child.name: child for child in children}
    procs: dict[str, subprocess.Popen[bytes]] = {}
    started: dict[str, float] = {}
    wait = dict.fromkeys(by_name, backoff_s[0])
    short_runs = dict.fromkeys(by_name, 0)
    restart_at: dict[str, float] = {}

    def again(name: str, why: str) -> None:
        short_runs[name] += 1
        if short_runs[name] >= give_up:
            reason.append(f"{why}, {short_runs[name]} times in a row")
            return
        restart_at[name] = time.monotonic() + wait[name]
        say(f"{why}: starting it again in {wait[name]:g} s")
        wait[name] = min(wait[name] * 2, backoff_s[1])

    def start(child: Child) -> None:
        try:
            procs[child.name] = subprocess.Popen(child.argv, env=child.env)  # noqa: S603  # nosec B603
        except OSError as exc:
            why = f"{child.name} didn't start ({type(exc).__name__})"
            if child.essential:
                reason.append(why)
            else:
                again(child.name, why)
            return
        started[child.name] = time.monotonic()
        say(f"started {child.name} (pid {procs[child.name].pid})")

    try:
        for child in children:
            if reason:
                break
            start(child)
        while not reason:
            for name, proc in list(procs.items()):
                code = proc.poll()
                if code is None:
                    continue
                del procs[name]
                if by_name[name].essential:
                    reason.append(f"{name} exited with {code}")
                    break
                if time.monotonic() - started[name] >= healthy_s:
                    wait[name], short_runs[name] = backoff_s[0], 0
                again(name, f"{name} exited with {code}")
                if reason:
                    break
            for name, when in list(restart_at.items()):
                if not reason and time.monotonic() >= when:
                    del restart_at[name]
                    start(by_name[name])
            if not reason:
                time.sleep(poll_s)
        say(f"stopping: {reason[0]}")
        _stop(procs, grace_s=grace_s, poll_s=poll_s, say=say)
        return 0 if reason[0] in ("SIGTERM", "SIGINT") else 1
    except BaseException:
        _stop(procs, grace_s=grace_s, poll_s=poll_s, say=say)
        raise
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _image_revisions() -> tuple[set[str], str]:
    from tools.dev_migrate import alembic_config, known_revisions

    known, heads = known_revisions(alembic_config())
    if len(heads) != 1:
        raise LaunchError(f"this code has {len(heads)} migration heads; expected one")
    return known, heads.pop()


async def _schema_state(dsn: str, known: set[str], head: str) -> str:
    import asyncpg

    from tools.render_db import read_schema_mark, schema_state

    # the role doesn't exist yet, the database is waking, or a connection dropped mid-read (concurrency m5)
    unreachable = (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError)
    try:
        conn = await asyncpg.connect(dsn, timeout=10, command_timeout=10)
        try:
            return schema_state(await read_schema_mark(conn), known=known, head=head)
        finally:
            await conn.close()
    except unreachable as exc:
        return f"unreachable ({type(exc).__name__})"


def wait_for_schema(
    dsn: str, *, limit_s: float = SCHEMA_WAIT_S, poll_s: float = SCHEMA_POLL_S, say: Log = log
) -> None:
    """Until the database is at this code's head (or newer), as the process's own role: the first deploy
    starts every service at once, and the worker's pre-deploy creates the roles and the schema (plan D3)."""
    known, head = _image_revisions()
    deadline = time.monotonic() + limit_s
    last = ""
    while True:
        state = asyncio.run(_schema_state(dsn, known, head))
        if state == "ready":
            say(f"database ready for {head}")
            return
        if state != last:
            say(f"waiting for the worker's pre-deploy: database {state}")
            last = state
        if time.monotonic() >= deadline:
            raise LaunchError(
                f"the database wasn't ready for {head} within {limit_s:g} s ({state}): deploy the worker "
                "first (docs/runbooks/render-staging.md)"
            )
        time.sleep(poll_s)


def _sqlstate(exc: BaseException) -> str | None:
    """The Postgres SQLSTATE behind an error (SQLAlchemy wraps asyncpg's), or None."""
    seen: BaseException | None = exc
    for _ in range(6):
        if seen is None:
            return None
        code = getattr(seen, "sqlstate", None) or getattr(seen, "pgcode", None)
        if isinstance(code, str):
            return code
        seen = getattr(seen, "orig", None) or seen.__cause__ or seen.__context__
    return None


def predeploy(environ: Mapping[str, str], *, say: Log = log) -> None:
    """The worker's pre-deploy (plan D3). `environ` must also be the process's environment: 0001 reads
    DROP_ENV from it. Order (concurrency-clock MINOR 3): the database's env, then the between-drops stop, and
    only then the roles, so a refused deploy changes nothing; a database newer than this code is a code
    rollback (MINOR 2): nothing migrates and the mark stays."""
    import asyncpg
    from alembic import command

    from tools.dev_migrate import alembic_config, known_revisions
    from tools.render_db import (
        RenderDbError,
        current_revisions,
        drops_in_the_way,
        mark_schema,
        sync_roles,
        upgrade_state,
    )

    require_staging(environ)
    parts = db_parts(environ)
    dsn = migrator_dsn(environ)
    passwords = {
        "drop_app": _password(environ, APP_PASSWORD),
        "drop_readonly": _password(environ, READONLY_PASSWORD),
    }
    cfg = alembic_config(sqlalchemy_url(dsn))
    known, heads = known_revisions(cfg)
    if len(heads) != 1:
        raise LaunchError(f"this code has {len(heads)} migration heads; expected one")
    head = next(iter(heads))

    async def recorded_env(conn: asyncpg.Connection) -> None:
        if await conn.fetchval("SELECT to_regclass('public.deployment')") is None:
            return  # a fresh database: 0001 records DROP_ENV, checked after the upgrade
        env = await conn.fetchval("SELECT env FROM deployment")
        if env != "staging":
            raise RenderDbError(f"the database is recorded as {env!r}, not staging")

    async def before() -> tuple[list[str], str, set[str]]:
        conn = await asyncpg.connect(dsn, timeout=10)
        try:
            await recorded_env(conn)
            current = await current_revisions(conn)
            state = upgrade_state(current, known, heads)
            if state == "pending" and (busy := await drops_in_the_way(conn)):
                raise RenderDbError(
                    f"{busy} drop(s) LIVE, PAUSED or starting within 30 minutes and a migration is pending: "
                    "deploy between drops (docs/runbooks/render-staging.md)"
                )
            done = await sync_roles(conn, passwords=passwords, database=parts.name)
            return done, state, current
        finally:
            await conn.close()

    async def after() -> None:
        conn = await asyncpg.connect(dsn, timeout=10)
        try:
            await recorded_env(conn)
            if await current_revisions(conn) != heads:
                raise RenderDbError("the database isn't at this code's head after the upgrade")
            await mark_schema(conn, database=parts.name, revision=head)
        finally:
            await conn.close()

    done, state, current = asyncio.run(before())
    for line in done:
        say(line)
    if state == "ahead":
        say(
            f"the database is at {', '.join(sorted(current))}, newer than this code: a code rollback, "
            "nothing to do"
        )
        return
    if state == "pending":
        say(f"migrating to {head}")
        try:
            command.upgrade(cfg, "head")
        except Exception as exc:
            code = _sqlstate(exc)
            if code not in ("55006", "55P03"):
                raise
            raise RenderDbError(  # concurrency-clock MINOR 4: a drop came into a migration's window
                f"a migration refused ({code}: a drop running or starting, or a busy lock); the database "
                "stays at the last migration that finished: deploy between drops "
                "(docs/runbooks/render-staging.md)"
            ) from None
    asyncio.run(after())
    say(f"database at {head}")


def set_flag(environ: Mapping[str, str], *, key: str, enabled: bool, note: str, say: Log = log) -> None:
    import asyncpg

    from tools.render_db import FlagChange, set_staging_flag

    require_staging(environ)
    dsn = migrator_dsn(environ)

    async def run() -> None:
        conn = await asyncpg.connect(dsn, timeout=10)
        try:
            await set_staging_flag(conn, FlagChange(key, enabled), note=note)
        finally:
            await conn.close()

    asyncio.run(run())
    say(f"{key} {'on' if enabled else 'off'} (each process reads flags within 5 s)")


def _exec(argv: list[str], env: dict[str, str]) -> None:
    os.execve(argv[0], argv, env)  # noqa: S606  # nosec B606 - our own interpreter, a fixed argv


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    sub = parser.add_subparsers(dest="what", required=True)
    for name in ("api", "admin", "gateway", "worker", "predeploy"):
        sub.add_parser(name)
    sub.add_parser("supervise", help="internal: what `worker` becomes")
    flag = sub.add_parser("flag", help="switch a staging flag as the migrator (plan D8)")
    flag.add_argument("state", choices=("on", "off"))
    flag.add_argument("key")
    flag.add_argument("--note", default="", help="why (required to switch on)")
    args = parser.parse_args(argv)
    environ = dict(os.environ)
    from tools.render_db import RenderDbError

    try:
        require_staging(environ)
        if args.what in SURFACES:  # `api` (public) and `admin` (B28a): one image, one surface each
            port = render_port(environ)
            check_key_files(environ)
            env = surface_env(compose_env(environ), args.what)
            wait_for_schema(app_dsn(environ))
            _exec(api_command(port) if args.what == "api" else admin_command(port), env)
        elif args.what == "gateway":
            port = render_port(environ)
            check_live_ws_url(environ)
            env = compose_env(environ, app_role=False)
            wait_for_schema(readonly_dsn(environ))
            _exec(gateway_command(port), env)
        elif args.what == "worker":
            # The supervisor becomes PID 1 with the composed environment only: a child runs as the same user
            # and could read the migrator's credentials from /proc/1/environ if they stayed there.
            check_key_files(environ)
            _exec([sys.executable, "-m", "tools.render_launch", "supervise"], compose_env(environ))
        elif args.what == "supervise":
            if set(_PARTS) & set(environ) or "DATABASE_URL" not in environ:
                raise LaunchError("`supervise` runs from `worker` only (with the composed environment)")
            return supervise(worker_children(environ))
        elif args.what == "predeploy":
            predeploy(environ)
        else:
            set_flag(environ, key=args.key, enabled=args.state == "on", note=args.note)
    except (LaunchError, RenderDbError) as exc:
        log(str(exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
