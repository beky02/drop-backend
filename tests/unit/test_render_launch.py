"""B28: `tools/render_launch.py` and `tools/render_db.py`'s pure parts (plan criteria 4 and 6). B28a: the
`admin` web command and the worker without its admin child (plan criterion 2).

The supervisor runs real child processes (small Python scripts) and waits by short sleep-paced polls; no
database here (`tests/integration/test_render_predeploy.py` has one).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import signal
import subprocess  # nosec B404 - our own interpreter and scripts
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.engine import make_url

from tools import render_launch
from tools.render_db import (
    RenderDbError,
    schema_state,
    scram_verifier,
    sync_roles,
    upgrade_state,
)
from tools.render_launch import (
    KEY_PATHS,
    SURFACES,
    Child,
    LaunchError,
    admin_command,
    api_command,
    check_key_files,
    compose_env,
    db_parts,
    gateway_command,
    render_port,
    supervise,
    surface_env,
    worker_children,
)

ROOT = Path(__file__).resolve().parents[2]
# Render's generated values are base64: these hold + / = so the URL encoding is exercised
APP_PW = base64.b64encode(bytes(range(224, 256))).decode()
READONLY_PW = base64.b64encode(bytes(range(192, 224))).decode()
MIGRATOR_PW = "migrator+/=" + "m" * 40


def _environ(**extra: str) -> dict[str, str]:
    return {
        "DROP_ENV": "staging",
        "DROP_DB_HOST": "dpg-staging-a",
        "DROP_DB_PORT": "5432",
        "DROP_DB_NAME": "drop",
        "DROP_APP_DB_PASSWORD": APP_PW,
        "DROP_READONLY_DB_PASSWORD": READONLY_PW,
        "DROP_MIGRATOR_DB_USER": "drop_migrator",
        "DROP_MIGRATOR_DB_PASSWORD": MIGRATOR_PW,
        "OTHER": "kept",
        **extra,
    }


def test_database_urls_are_encoded() -> None:
    env = compose_env(_environ())
    app = make_url(env["DATABASE_URL"])
    assert (app.drivername, app.username, app.password) == ("postgresql+asyncpg", "drop_app", APP_PW)
    assert (app.host, app.port, app.database) == ("dpg-staging-a", 5432, "drop")
    readonly = make_url(env["DATABASE_READONLY_URL"])
    assert (readonly.username, readonly.password) == ("drop_readonly", READONLY_PW)
    assert env["GATEWAY_DATABASE_URL"] == env["DATABASE_READONLY_URL"]
    assert env["OTHER"] == "kept"


def test_children_never_get_the_migrator() -> None:
    environ = _environ(DATABASE_MIGRATOR_URL="postgresql+asyncpg://x:y@h/d")
    envs = [compose_env(environ), *(child.env for child in worker_children(compose_env(environ)))]
    for env in envs:
        assert not {"DROP_MIGRATOR_DB_USER", "DROP_MIGRATOR_DB_PASSWORD", "DATABASE_MIGRATOR_URL"} & set(env)
        assert not {"DROP_APP_DB_PASSWORD", "DROP_READONLY_DB_PASSWORD"} & set(env)  # only inside the URLs
        assert all(MIGRATOR_PW not in value for value in env.values())


def test_the_worker_runs_engine_and_arq() -> None:
    """B28a (plan D2): the admin surface left the worker for its own web service: one admin path."""
    children = {child.name: child for child in worker_children(compose_env(_environ(API_SURFACE="public")))}
    assert set(children) == {"engine", "arq"}
    assert children["engine"].essential and not children["arq"].essential
    assert children["engine"].argv[1:] == ["-m", "app.entrypoints.engine"]
    assert children["arq"].argv[1:] == ["-m", "arq", "app.entrypoints.worker.WorkerSettings"]
    assert all("uvicorn" not in child.argv for child in children.values())
    assert children["engine"].env["API_SURFACE"] == "public"
    assert not hasattr(render_launch, "ADMIN_PORT")  # nothing listens on the worker's loopback any more


def test_web_commands_bind_render_port() -> None:
    assert render_port({}) == "10000"
    assert render_port({"PORT": "8080"}) == "8080"
    with pytest.raises(LaunchError):
        render_port({"PORT": "80; rm"})
    api = api_command("10000")
    assert api[1:4] == ["-m", "uvicorn", "app.entrypoints.api:app"]
    assert api[api.index("--host") + 1] == "0.0.0.0"  # noqa: S104 - Render's rule
    assert api[api.index("--port") + 1] == "10000"
    assert {"--no-proxy-headers", "--no-access-log"} <= set(api)
    assert admin_command("10000") == api  # B28a: the admin service runs the same app with the API's flags
    assert admin_command("8080")[admin_command("8080").index("--port") + 1] == "8080"
    gateway = gateway_command("10000")
    assert gateway[3] == "app.entrypoints.gateway:app"
    assert gateway[gateway.index("--ws-per-message-deflate") + 1] == "false"
    assert gateway[gateway.index("--ws-max-size") + 1] == "4096"
    assert {"--no-proxy-headers", "--no-access-log"} <= set(gateway)


@pytest.mark.parametrize(
    ("what", "given", "logged"),
    [
        ("api", "public", False),
        ("api", None, False),
        ("api", "admin", True),
        ("api", "all", True),
        ("admin", "admin", False),
        ("admin", "public", True),  # Render's group value winning over the service's: still the admin surface
        ("admin", "all", True),
    ],
)
def test_each_web_command_pins_its_surface(what: str, given: str | None, logged: bool) -> None:
    """B28a (plan D3): `api` serves `public`, `admin` serves `admin` with no CORS origins, whatever Render's
    environment says; a differing value is named in the log (a Blueprint mistake shows), never obeyed."""
    env = {"CORS_ORIGINS": "https://drop-frontend-gamma.vercel.app", "OTHER": "kept"}
    if given is not None:
        env["API_SURFACE"] = given
    lines: list[str] = []
    pinned = surface_env(env, what, say=lines.append)
    assert pinned["API_SURFACE"] == SURFACES[what] == {"api": "public", "admin": "admin"}[what]
    assert pinned["CORS_ORIGINS"] == ("" if what == "admin" else env["CORS_ORIGINS"])
    assert pinned["OTHER"] == "kept" and env.get("API_SURFACE") == given  # the input is left as it was
    assert lines == (
        [f"API_SURFACE={given!r} from Render ignored: `{what}` serves {SURFACES[what]!r}"] if logged else []
    )


def test_the_pin_covers_every_spelling_of_the_names() -> None:
    """Security-privacy n1: Settings reads names in any case, so `api_surface=public` beside
    `API_SURFACE=admin` would win; the pinned names go in every spelling before the pinned values are set."""
    env = {"API_SURFACE": "admin", "api_surface": "public", "Cors_Origins": "https://x.example"}
    env["OTHER"] = "kept"
    admin = surface_env(env, "admin", say=lambda _: None)
    assert {k: v for k, v in admin.items() if k.upper() in ("API_SURFACE", "CORS_ORIGINS")} == {
        "API_SURFACE": "admin",
        "CORS_ORIGINS": "",
    }
    api = surface_env(env, "api", say=lambda _: None)
    assert [k for k in api if k.upper() == "API_SURFACE"] == ["API_SURFACE"]
    assert api["API_SURFACE"] == "public"
    assert api["Cors_Origins"] == "https://x.example" and api["OTHER"] == admin["OTHER"] == "kept"


def test_the_admin_command_execs_uvicorn_on_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """B28a criterion 2: `render_launch admin` checks the key files, waits for the schema as the API does,
    then becomes the API's uvicorn on Render's `PORT` with the admin surface, no CORS and no migrator."""
    keys = {name: tmp_path / f"{name.lower()}.pem" for name in KEY_PATHS}
    for path in keys.values():
        path.write_text("key")
    environ = {
        **_environ(API_SURFACE="public", CORS_ORIGINS="https://drop-frontend-gamma.vercel.app", PORT="10123"),
        **{name: str(path) for name, path in keys.items()},
    }
    for name in list(os.environ):
        monkeypatch.delenv(name)
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    waited: list[str] = []
    execs: list[tuple[list[str], dict[str, str]]] = []
    monkeypatch.setattr(render_launch, "wait_for_schema", waited.append)
    monkeypatch.setattr(render_launch, "_exec", lambda argv, env: execs.append((argv, env)))
    assert render_launch.main(["admin"]) == 0
    ((argv, env),) = execs
    assert argv == admin_command("10123")
    assert (env["API_SURFACE"], env["CORS_ORIGINS"]) == ("admin", "")
    assert make_url(env["DATABASE_URL"]).username == "drop_app"
    assert make_url(waited[0]).username == "drop_app"  # the API's own role
    assert not {"DROP_MIGRATOR_DB_USER", "DROP_MIGRATOR_DB_PASSWORD", "DROP_APP_DB_PASSWORD"} & set(env)
    assert all(MIGRATOR_PW not in value for value in env.values())
    monkeypatch.delenv("JWT_PRIVATE_KEY_PATH")
    assert render_launch.main(["admin"]) == 1  # a secret file missing: refused before uvicorn


@pytest.mark.parametrize(
    "override",
    [
        {"DROP_DB_HOST": "evil@host"},
        {"DROP_DB_HOST": "host/x"},
        {"DROP_DB_HOST": ""},
        {"DROP_DB_PORT": "0"},
        {"DROP_DB_PORT": "5432x"},
        {"DROP_DB_NAME": "drop/other"},
        {"DROP_APP_DB_PASSWORD": "short"},
        {"DROP_READONLY_DB_PASSWORD": ""},
        {"DROP_APP_DB_PASSWORD": "has a blank" + "x" * 40},
    ],
)
def test_odd_settings_are_refused_without_echoing_them(override: dict[str, str]) -> None:
    with pytest.raises(LaunchError) as caught:
        compose_env(_environ(**override))
    for value in override.values():
        if value:
            assert value not in str(caught.value)


def test_refuses_outside_staging(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("DROP_ENV", "dev")
    assert render_launch.main(["worker"]) == 1
    assert "staging only" in capsys.readouterr().err
    with pytest.raises(LaunchError):
        render_launch.require_staging({"DROP_ENV": "production"})


def test_key_files_are_checked_by_name(tmp_path: Path) -> None:
    files = {name: tmp_path / f"{name.lower()}.pem" for name in KEY_PATHS}
    environ = {name: str(path) for name, path in files.items()}
    with pytest.raises(LaunchError, match="secret files missing") as caught:
        check_key_files(environ)
    assert all(path.name in str(caught.value) for path in files.values())
    assert "drop-staging-private" in str(caught.value)
    for path in files.values():
        path.write_text("-----BEGIN PUBLIC KEY-----")
    check_key_files(environ)
    with pytest.raises(LaunchError, match="TELEBIRR_PUBLIC_KEY_PATH"):
        check_key_files({k: v for k, v in environ.items() if k != "TELEBIRR_PUBLIC_KEY_PATH"})


def test_the_worker_becomes_a_supervisor_without_the_migrator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    keys = {name: tmp_path / f"{name.lower()}.pem" for name in KEY_PATHS}
    for path in keys.values():
        path.write_text("key")
    environ = {**_environ(), **{name: str(path) for name, path in keys.items()}}
    for name in list(os.environ):
        monkeypatch.delenv(name)
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    execs: list[tuple[list[str], dict[str, str]]] = []
    monkeypatch.setattr(render_launch, "_exec", lambda argv, env: execs.append((argv, env)))
    assert render_launch.main(["worker"]) == 0
    ((argv, env),) = execs
    assert argv[1:] == ["-m", "tools.render_launch", "supervise"]
    assert not {"DROP_MIGRATOR_DB_USER", "DROP_MIGRATOR_DB_PASSWORD", "DROP_APP_DB_PASSWORD"} & set(env)
    assert all(MIGRATOR_PW not in value for value in env.values())
    assert render_launch.main(["supervise"]) == 1  # with the raw parts still there: refused
    assert "runs from `worker` only" in capsys.readouterr().err


def test_db_parts_default_port() -> None:
    environ = _environ()
    del environ["DROP_DB_PORT"]
    assert db_parts(environ).port == 5432


def test_scram_verifier_matches_rfc7677() -> None:
    """RFC 7677's exchange (user "user", password "pencil"): the stored and server keys of our verifier make
    its ClientProof and ServerSignature, so a client deriving from the password authenticates against it."""
    salt = base64.b64decode("W22ZaJ0SNY7soEsUEjb6gQ==")
    verifier = scram_verifier("pencil", salt=salt, iterations=4096)
    method, rest = verifier.split("$", 1)
    params, keys = rest.split("$")
    assert method == "SCRAM-SHA-256"
    assert params == "4096:W22ZaJ0SNY7soEsUEjb6gQ=="
    stored_key, server_key = (base64.b64decode(part) for part in keys.split(":"))
    nonce = "rOprNGfwEbeRWgbNEkqO%hvYDpWUa2RaTCAfuxFIlj)hNlF$k0"
    auth_message = (
        f"n=user,r=rOprNGfwEbeRWgbNEkqO,r={nonce},s=W22ZaJ0SNY7soEsUEjb6gQ==,i=4096,c=biws,r={nonce}"
    ).encode()
    server_signature = hmac.new(server_key, auth_message, "sha256").digest()
    assert base64.b64encode(server_signature).decode() == "6rriTRBi23WpRR/wtup+mMhUZUn/dB5nLTJRsjl95G4="
    proof = base64.b64decode("dHzbZapWIk4jUhN+Ute9ytag9zjfMHgsqmmiz7AndVQ=")
    client_signature = hmac.new(stored_key, auth_message, "sha256").digest()
    client_key = bytes(a ^ b for a, b in zip(proof, client_signature, strict=True))
    assert hashlib.sha256(client_key).digest() == stored_key


def test_scram_verifiers_are_salted() -> None:
    assert scram_verifier(APP_PW) != scram_verifier(APP_PW)
    assert APP_PW not in scram_verifier(APP_PW)


@pytest.mark.parametrize(
    ("mark", "state"),
    [(None, "unmarked"), ("0022", "ready"), ("0023_new", "ready"), ("0021", "behind"), ("0001", "behind")],
)
def test_schema_state(mark: str | None, state: str) -> None:
    assert schema_state(mark, known={"0001", "0021", "0022"}, head="0022") == state


def test_upgrade_state() -> None:
    known, heads = {"a", "b"}, {"b"}
    assert upgrade_state(set(), known, heads) == "pending"  # a fresh database
    assert upgrade_state({"a"}, known, heads) == "pending"
    assert upgrade_state({"b"}, known, heads) == "at_head"
    assert upgrade_state({"z"}, known, heads) == "ahead"  # newer than this code: a code rollback


class _WrappedError(Exception):
    """As SQLAlchemy wraps a driver error: the driver's error is `orig`."""

    def __init__(self, orig: BaseException) -> None:
        super().__init__("wrapped")
        self.orig = orig


class _DriverError(Exception):
    sqlstate = "55006"


def test_sqlstate_is_found_under_the_wrappers() -> None:
    assert render_launch._sqlstate(_WrappedError(_DriverError())) == "55006"
    try:
        try:
            raise _DriverError
        except _DriverError as inner:
            raise RuntimeError("alembic") from inner
    except RuntimeError as outer:
        assert render_launch._sqlstate(outer) == "55006"
    assert render_launch._sqlstate(ValueError("plain")) is None


def test_the_gateway_gets_read_only_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    environ = _environ()
    del environ["DROP_APP_DB_PASSWORD"]  # render.yaml gives the gateway no drop_app password
    env = compose_env(environ, app_role=False)
    assert "DATABASE_URL" not in env
    assert make_url(env["GATEWAY_DATABASE_URL"]).username == "drop_readonly"
    with pytest.raises(LaunchError, match="DROP_APP_DB_PASSWORD"):
        compose_env(environ)


@pytest.mark.parametrize(
    ("live", "own", "refused"),
    [
        (
            "wss://drop-staging-gateway.onrender.com/v1/live",
            "https://drop-staging-gateway.onrender.com",
            False,
        ),
        (
            "wss://drop-staging-gateway.onrender.com/v1/live",
            "https://drop-staging-gateway-x1y2.onrender.com",
            True,
        ),
        ("wss://live.drop.example/v1/live", "https://drop-staging-gateway.onrender.com", False),  # own domain
        ("wss://drop-staging-gateway.onrender.com/v1/live", "", False),  # not on Render
    ],
)
def test_the_gateway_checks_live_ws_url_names_it(live: str, own: str, refused: bool) -> None:
    environ = {"LIVE_WS_URL": live, "RENDER_EXTERNAL_URL": own}
    lines: list[str] = []
    if refused:
        with pytest.raises(LaunchError, match=r"drop-staging-gateway-x1y2\.onrender\.com/v1/live"):
            render_launch.check_live_ws_url(environ, say=lines.append)
    else:
        render_launch.check_live_ws_url(environ, say=lines.append)
    assert lines == ([] if own else ["LIVE_WS_URL not checked: no RENDER_EXTERNAL_URL (not on Render?)"])


class _FakeConn:
    """Enough of an asyncpg connection for `sync_roles`' refusals."""

    def __init__(
        self,
        me: dict[str, Any],
        roles: dict[str, dict[str, bool]],
        memberships: list[dict[str, str]] | None = None,
    ) -> None:
        self.me, self.roles, self.executed = me, roles, list[str]()
        self.memberships = memberships or []

    async def fetchrow(self, query: str, *args: Any) -> dict[str, Any] | None:
        return self.me if "current_user" in query else self.roles.get(args[0])

    async def fetch(self, query: str, *args: Any) -> list[dict[str, str]]:
        assert "pg_auth_members" in query
        return self.memberships

    async def execute(self, query: str, *args: Any) -> None:
        self.executed.append(query)


_NO_POWERS = dict.fromkeys(
    ("rolsuper", "rolcreaterole", "rolcreatedb", "rolreplication", "rolbypassrls"), False
)
_PASSWORDS = {"drop_app": APP_PW, "drop_readonly": READONLY_PW}


async def test_sync_roles_refuses_without_createrole() -> None:
    conn = _FakeConn(
        {"rolname": "drop_migrator", "rolsuper": False, "rolcreaterole": False, "owner": "drop_migrator"}, {}
    )
    with pytest.raises(RenderDbError, match="CREATEROLE") as caught:
        await sync_roles(conn, passwords=_PASSWORDS, database="drop")
    assert conn.executed == []
    assert APP_PW not in str(caught.value)


async def test_sync_roles_refuses_a_non_owner() -> None:
    conn = _FakeConn(
        {"rolname": "someone", "rolsuper": False, "rolcreaterole": True, "owner": "drop_migrator"}, {}
    )
    with pytest.raises(RenderDbError, match="owner"):
        await sync_roles(conn, passwords=_PASSWORDS, database="drop")


async def test_sync_roles_refuses_a_role_with_powers() -> None:
    me = {"rolname": "drop_migrator", "rolsuper": False, "rolcreaterole": True, "owner": "drop_migrator"}
    conn = _FakeConn(me, {"drop_app": {**_NO_POWERS, "rolcreatedb": True}})
    with pytest.raises(RenderDbError, match="rolcreatedb"):
        await sync_roles(conn, passwords=_PASSWORDS, database="drop")


async def test_sync_roles_checks_every_role_before_changing_one() -> None:
    """A refused deploy leaves the roles as they were (security-privacy re-review NIT 2)."""
    me = {"rolname": "drop_migrator", "rolsuper": False, "rolcreaterole": True, "owner": "drop_migrator"}
    conn = _FakeConn(me, {"drop_app": _NO_POWERS, "drop_readonly": {**_NO_POWERS, "rolbypassrls": True}})
    with pytest.raises(RenderDbError, match="drop_readonly has powers"):
        await sync_roles(conn, passwords=_PASSWORDS, database="drop")
    assert conn.executed == []


async def test_sync_roles_refuses_an_app_role_inside_another_role() -> None:
    """Security-privacy MINOR 2: `GRANT drop_migrator TO drop_app` would make the app the tables' owner."""
    me = {"rolname": "drop_migrator", "rolsuper": False, "rolcreaterole": True, "owner": "drop_migrator"}
    held = [{"member": "drop_app", "role": "drop_migrator"}]
    conn = _FakeConn(me, {"drop_app": _NO_POWERS, "drop_readonly": _NO_POWERS}, held)
    with pytest.raises(RenderDbError, match="drop_app in drop_migrator"):
        await sync_roles(conn, passwords=_PASSWORDS, database="drop")
    assert not any("GRANT" in query for query in conn.executed)


async def test_sync_roles_sends_verifiers_never_passwords() -> None:
    me = {"rolname": "drop_migrator", "rolsuper": False, "rolcreaterole": True, "owner": "drop_migrator"}
    conn = _FakeConn(me, {"drop_readonly": _NO_POWERS})
    done = await sync_roles(conn, passwords=_PASSWORDS, database="drop")
    assert done == ["created drop_app", "set drop_readonly's password"]
    sql = "\n".join(conn.executed)
    assert APP_PW not in sql and READONLY_PW not in sql
    assert sql.count("PASSWORD 'SCRAM-SHA-256$4096:") == 2
    assert 'GRANT CONNECT ON DATABASE "drop" TO drop_app, drop_readonly' in sql
    assert "GRANT USAGE ON SCHEMA public TO drop_app, drop_readonly" in sql


# The supervisor, with real processes. Each child writes `<name>.up` once its SIGTERM handler is in place, and
# `<name>.term` when SIGTERM arrives; `exit3:<other>` exits 3 once <other> is up; `ignore` ignores SIGTERM.
CHILD = r"""
import pathlib, signal, sys, time
folder, name, mode = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3]
def on_term(*_):
    (folder / f"{name}.term").write_text("x")
    sys.exit(0)
signal.signal(signal.SIGTERM, signal.SIG_IGN if mode == "ignore" else on_term)
(folder / f"{name}.up").write_text("x")
with open(folder / f"{name}.starts", "a") as starts:
    starts.write("x\n")
if mode.startswith("exit3:"):
    while not (folder / f"{mode[6:]}.up").exists():
        time.sleep(0.02)
    sys.exit(3)
while True:
    time.sleep(0.02)
"""


def _child(folder: Path, name: str, mode: str = "sleep", *, essential: bool = False) -> Child:
    argv = [sys.executable, "-c", CHILD, str(folder), name, mode]
    return Child(name, argv, env={"PATH": "/usr/bin:/bin"}, essential=essential)


def _starts(folder: Path, name: str) -> int:
    path = folder / f"{name}.starts"
    return len(path.read_text().splitlines()) if path.exists() else 0


def _until(done: Any, tries: int = 500) -> bool:
    for _ in range(tries):
        if done():
            return True
        time.sleep(0.02)
    return False


def test_sigterm_reaches_every_child(tmp_path: Path) -> None:
    script = (
        "import sys; from tools.render_launch import supervise, Child\n"
        f"children = [Child(n, [sys.executable, '-c', {CHILD!r}, {str(tmp_path)!r}, n, 'sleep'], {{}}, "
        "n == 'engine') for n in ('engine', 'arq', 'admin')]\n"
        "sys.exit(supervise(children, grace_s=10, poll_s=0.02))\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", script], cwd=ROOT)  # nosec B603
    try:
        assert _until(lambda: all((tmp_path / f"{n}.up").exists() for n in ("engine", "arq", "admin")))
        proc.send_signal(signal.SIGTERM)
        assert _until(lambda: proc.poll() is not None)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0
    assert all((tmp_path / f"{n}.term").exists() for n in ("engine", "arq", "admin"))


def test_the_engine_exiting_stops_the_rest(tmp_path: Path) -> None:
    lines: list[str] = []
    children = [_child(tmp_path, "engine", "exit3:arq", essential=True), _child(tmp_path, "arq")]
    assert supervise(children, grace_s=10, poll_s=0.02, say=lines.append) == 1
    assert (tmp_path / "arq.term").exists()
    assert "stopping: engine exited with 3" in lines


def test_arq_exiting_is_started_again_and_the_engine_runs_on(tmp_path: Path) -> None:
    """Concurrency-clock MAJOR 1: a Key Value restart ends arq; it mustn't end the engine (closes on time)."""
    script = (
        "import sys; from tools.render_launch import supervise, Child\n"
        f"run = [sys.executable, '-c', {CHILD!r}, {str(tmp_path)!r}]\n"
        "children = [Child('engine', [*run, 'engine', 'sleep'], {}, True), "
        "Child('arq', [*run, 'arq', 'exit3:engine'], {})]\n"
        "sys.exit(supervise(children, grace_s=10, poll_s=0.02, backoff_s=(0.05, 0.2), give_up=1000))\n"
    )
    proc = subprocess.Popen(  # nosec B603
        [sys.executable, "-c", script], cwd=ROOT, stderr=subprocess.PIPE, text=True
    )
    try:
        assert _until(lambda: _starts(tmp_path, "arq") >= 4)
        assert _starts(tmp_path, "engine") == 1 and not (tmp_path / "engine.term").exists()
        proc.send_signal(signal.SIGTERM)
        _, err = proc.communicate()
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0
    assert (tmp_path / "engine.term").exists()
    assert "arq exited with 3: starting it again in 0.05 s" in err
    assert "arq exited with 3: starting it again in 0.2 s" in err  # the wait doubles, capped


def test_a_child_that_keeps_failing_stops_the_instance(tmp_path: Path) -> None:
    """The re-review's MINOR: new code whose arq can't start fails its deploy (Render keeps the old one)."""
    lines: list[str] = []
    children = [_child(tmp_path, "engine", essential=True), _child(tmp_path, "arq", "exit3:engine")]
    result = supervise(children, grace_s=10, poll_s=0.02, backoff_s=(0.01, 0.02), give_up=3, say=lines.append)
    assert result == 1
    assert "stopping: arq exited with 3, 3 times in a row" in lines
    assert _starts(tmp_path, "arq") == 3 and (tmp_path / "engine.term").exists()


def test_a_child_that_ran_long_enough_starts_over(tmp_path: Path) -> None:
    """A run of `healthy_s` resets the wait and the count: an arq that fails now and then never stops it."""
    script = (
        "import sys; from tools.render_launch import supervise, Child\n"
        f"run = [sys.executable, '-c', {CHILD!r}, {str(tmp_path)!r}]\n"
        "children = [Child('engine', [*run, 'engine', 'sleep'], {}, True), "
        "Child('arq', [*run, 'arq', 'exit3:engine'], {})]\n"
        "sys.exit(supervise(children, grace_s=10, poll_s=0.02, backoff_s=(0.05, 0.2), healthy_s=0, "
        "give_up=2))\n"
    )
    proc = subprocess.Popen(  # nosec B603
        [sys.executable, "-c", script], cwd=ROOT, stderr=subprocess.PIPE, text=True
    )
    try:
        assert _until(lambda: _starts(tmp_path, "arq") >= 4)
        proc.send_signal(signal.SIGTERM)
        _, err = proc.communicate()
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0
    assert "times in a row" not in err and "starting it again in 0.1 s" not in err


def test_a_child_that_ignores_sigterm_is_killed(tmp_path: Path) -> None:
    lines: list[str] = []
    children = [_child(tmp_path, "engine", "exit3:arq", essential=True), _child(tmp_path, "arq", "ignore")]
    assert supervise(children, grace_s=0.3, poll_s=0.02, say=lines.append) == 1
    assert any("arq still running" in line and "killed" in line for line in lines)


def test_an_engine_that_cannot_start_stops_the_others(tmp_path: Path) -> None:
    lines: list[str] = []
    children = [_child(tmp_path, "arq"), Child("engine", [str(tmp_path / "missing")], env={}, essential=True)]
    assert supervise(children, grace_s=10, poll_s=0.02, say=lines.append) == 1
    assert any(line.startswith("stopping: engine didn't start") for line in lines)
    assert any(line.startswith("started arq") for line in lines)


def test_an_unexpected_error_stops_the_children(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Concurrency-clock NIT 6: an error in the supervisor itself stops its children before it is raised."""
    real_sleep, raised = time.sleep, list[bool]()

    def sleep_once_broken(seconds: float) -> None:
        if not raised and (tmp_path / "engine.up").exists():
            raised.append(True)
            raise RuntimeError("supervisor bug")
        real_sleep(seconds)

    monkeypatch.setattr(time, "sleep", sleep_once_broken)
    with pytest.raises(RuntimeError, match="supervisor bug"):
        supervise([_child(tmp_path, "engine", essential=True)], grace_s=10, poll_s=0.02, say=lambda _: None)
    assert (tmp_path / "engine.term").exists()


def test_supervise_restores_the_signal_handlers(tmp_path: Path) -> None:
    before = signal.getsignal(signal.SIGTERM)
    child = _child(tmp_path, "engine", "exit3:engine", essential=True)
    supervise([child], grace_s=1, poll_s=0.02, say=lambda _: None)
    assert signal.getsignal(signal.SIGTERM) is before
