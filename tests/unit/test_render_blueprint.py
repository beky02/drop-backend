"""B28: `render.yaml`, the Render staging Blueprint (plan criteria 1 and 2).

No Render here: the file is read as YAML, and each process's environment is built the way Render and
`tools/render_launch.py` build it. What Render fills in gets a stand-in: a generated value (`generateValue`),
the owner's entry (`sync: false`), the database's and Key Value's addresses (`fromDatabase`, `fromService`).
Then `Settings` must accept it with `DROP_ENV=staging`, for the API, the gateway and the worker's three
processes.
"""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from app.shared.config import Settings
from tools.render_launch import TRUSTED_PROXIES, compose_env, worker_children
from tools.staging_admin_token import MAX_TTL_S, STAGING_ISSUER
from tools.staging_secrets import UPLOAD_FILES

ROOT = Path(__file__).resolve().parents[2]
BLUEPRINT = ROOT / "render.yaml"
API, GATEWAY, WORKER = "drop-staging-api", "drop-staging-gateway", "drop-staging-worker"
KV, DB = "drop-staging-kv", "drop-staging-db"
OWNER_ENTRIES = {
    "AFROMESSAGE_TOKEN": "owner-afromessage-token",
    "SMS_HOURLY_BUDGET_LOGIN": "60",
    "SMS_HOURLY_BUDGET_NOTICES": "120",
    "OTP_ALLOWED_NUMBERS": "0911000001, 0911000002",
}
DATABASE = {"host": "dpg-staging-a", "port": "5432", "database": "drop", "user": "drop_migrator"}
REDIS = "redis://red-staging:6379"
SECRET_NAME = re.compile(r"SECRET|_TOKEN$|PASSWORD|DSN|PRIVATE")


def _generated(scope: str, key: str) -> str:
    """Render's `generateValue`: 256 random bits in base64, one per group or service (here derived from both,
    with + / = in it)."""
    return base64.b64encode(hashlib.sha256(f"render:{scope}:{key}".encode()).digest()).decode()


@pytest.fixture(scope="module")
def blueprint() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(BLUEPRINT.read_text(encoding="utf-8"))
    return data


def _services(bp: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {svc["name"]: svc for svc in bp["services"]}


def _groups(bp: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    return {group["name"]: group["envVars"] for group in bp["envVarGroups"]}


def _value(item: dict[str, Any], scope: str) -> str:
    key = item["key"]
    if "value" in item:
        return str(item["value"])
    if item.get("generateValue"):
        return _generated(scope, key)
    if item.get("sync") is False:
        return OWNER_ENTRIES[key]
    if "fromDatabase" in item:
        prop = item["fromDatabase"]["property"]
        return _generated(DB, "password") if prop == "password" else DATABASE[prop]
    if "fromService" in item:
        assert item["fromService"]["property"] == "connectionString"
        return REDIS
    raise AssertionError(f"{key}: no value Render could give it")


def render_env(bp: dict[str, Any], service: str) -> dict[str, str]:
    """What Render gives a service: its groups' values, then its own (a service's own value wins)."""
    groups = _groups(bp)
    env = {"PORT": "10000", "RENDER": "true"}
    items = _services(bp)[service]["envVars"]
    for item in items:
        if "fromGroup" in item:
            group = item["fromGroup"]
            env.update({entry["key"]: _value(entry, group) for entry in groups[group]})
    env.update({item["key"]: _value(item, service) for item in items if "fromGroup" not in item})
    return env


def process_envs(bp: dict[str, Any]) -> dict[str, dict[str, str]]:
    envs = {
        "api": compose_env(render_env(bp, API)),
        "gateway": compose_env(render_env(bp, GATEWAY), app_role=False),
    }
    envs.update({child.name: child.env for child in worker_children(compose_env(render_env(bp, WORKER)))})
    return envs


def settings_from(env: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> Settings:
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return Settings(_env_file=None)


def test_services_and_plans(blueprint: dict[str, Any]) -> None:
    services = _services(blueprint)
    kinds = {name: (svc["type"], svc["plan"]) for name, svc in services.items()}
    assert kinds == {
        API: ("web", "free"),
        GATEWAY: ("web", "free"),
        WORKER: ("worker", "0.5c-512mb"),  # the one paid service (workers have no free plan)
        KV: ("keyvalue", "free"),
    }
    (db,) = blueprint["databases"]
    assert (db["name"], db["plan"], db["postgresMajorVersion"], db["databaseName"]) == (
        DB,
        "free",
        "16",
        "drop",
    )
    assert db["user"] == "drop_migrator"
    assert {svc["region"] for svc in services.values()} | {db["region"]} == {"frankfurt"}


def test_every_plan_line_names_its_paid_plan() -> None:
    lines = [
        line
        for line in BLUEPRINT.read_text(encoding="utf-8").splitlines()
        if line.strip().startswith("plan:")
    ]
    assert len(lines) == 5
    for line in lines:
        assert "#" in line and "$" in line, line  # e.g. `plan: free # → 0.5c-512mb ($7/month) before a demo`


def test_every_service_runs_the_launcher(blueprint: dict[str, Any]) -> None:
    for name, kind in ((API, "api"), (GATEWAY, "gateway"), (WORKER, "worker")):
        svc = _services(blueprint)[name]
        assert svc["runtime"] == "docker"
        assert (svc["dockerfilePath"], svc["dockerContext"]) == ("./Dockerfile", ".")
        assert svc["dockerCommand"] == f"python -m tools.render_launch {kind}"
        assert svc["autoDeployTrigger"] == "off"  # deploys are the owner's, between drops (plan D3)
    assert _services(blueprint)[API]["healthCheckPath"] == "/healthz"
    assert _services(blueprint)[GATEWAY]["healthCheckPath"] == "/livez"  # B30: restart only when stuck


def test_the_worker_pins_its_shutdown_delay(blueprint: dict[str, Any]) -> None:
    """B28 NIT 8 (taken by B30): Render kills `maxShutdownDelaySeconds` after SIGTERM; the launcher's
    supervisor stops its children within `STOP_GRACE_S`, which must fit inside it."""
    from tools.render_launch import STOP_GRACE_S

    delay = _services(blueprint)[WORKER]["maxShutdownDelaySeconds"]
    assert delay == 30 and delay > STOP_GRACE_S


def test_pre_deploy_only_on_the_paid_worker(blueprint: dict[str, Any]) -> None:
    with_pre = {name for name, svc in _services(blueprint).items() if "preDeployCommand" in svc}
    assert with_pre == {WORKER}
    assert _services(blueprint)[WORKER]["preDeployCommand"] == "python -m tools.render_launch predeploy"


def test_no_public_admin_surface(blueprint: dict[str, Any]) -> None:
    envs = process_envs(blueprint)
    assert {name: env["API_SURFACE"] for name, env in envs.items()} == {
        "api": "public",
        "gateway": "public",
        "engine": "public",
        "arq": "public",
        "admin": "admin",  # the worker's loopback child only
    }
    children = worker_children(compose_env(render_env(blueprint, WORKER)))
    (admin,) = [child for child in children if child.name == "admin"]
    assert admin.argv[admin.argv.index("--host") + 1] == "127.0.0.1"
    for svc in _services(blueprint).values():  # no service sets a surface of its own
        assert all(item.get("key") != "API_SURFACE" for item in svc.get("envVars", []))


def test_datastores_are_private(blueprint: dict[str, Any]) -> None:
    (db,) = blueprint["databases"]
    kv = _services(blueprint)[KV]
    assert db["ipAllowList"] == [] and kv["ipAllowList"] == []
    assert kv["maxmemoryPolicy"] == "noeviction"


def _all_items(bp: dict[str, Any]) -> list[dict[str, Any]]:
    items = [item for group in _groups(bp).values() for item in group]
    return items + [item for svc in bp["services"] for item in svc.get("envVars", []) if "key" in item]


def test_no_secret_is_written_in_the_blueprint(blueprint: dict[str, Any]) -> None:
    for item in _all_items(blueprint):
        key = item["key"]
        if SECRET_NAME.search(key) and not key.endswith("_KEY_PATH"):
            assert "value" not in item, f"{key} has a value written in render.yaml"
        assert key not in (
            "DATABASE_URL",
            "DATABASE_MIGRATOR_URL",
            "DATABASE_READONLY_URL",
            "GATEWAY_DATABASE_URL",
        )
    generated = {item["key"] for item in _all_items(blueprint) if item.get("generateValue")}
    assert generated == {
        "RATE_LIMIT_KEY_SECRET",
        "AUTH_HASH_SECRET",
        "DROP_APP_DB_PASSWORD",
        "DROP_READONLY_DB_PASSWORD",
    }
    for item in _all_items(blueprint):
        if item["key"] in OWNER_ENTRIES:
            assert item.get("sync") is False
    text = BLUEPRINT.read_text(encoding="utf-8")
    assert "BEGIN" not in text and "tools/keys" not in text


def test_key_paths_name_the_generated_files(blueprint: dict[str, Any]) -> None:
    paths = [item["value"] for item in _all_items(blueprint) if item["key"].endswith("_KEY_PATH")]
    assert all(path.startswith("/etc/secrets/") for path in paths)
    assert {Path(path).name for path in paths} == set(UPLOAD_FILES)


def test_the_gateway_gets_no_keys_or_sms_token(blueprint: dict[str, Any]) -> None:
    """Security-privacy MAJOR 1: the public WebSocket process holds nothing it doesn't use."""
    gateway, api = render_env(blueprint, GATEWAY), render_env(blueprint, API)
    assert not {k for k in gateway if k.endswith("_KEY_PATH")} - {"ADMIN_JWT_PUBLIC_KEY_PATH"}
    assert not {"AFROMESSAGE_TOKEN", "OTP_ALLOWED_NUMBERS", "DROP_APP_DB_PASSWORD"} & set(gateway)
    assert gateway["SMS_MODE"] == "sink"
    for secret in ("AUTH_HASH_SECRET", "RATE_LIMIT_KEY_SECRET"):  # its own, never the API's
        assert gateway[secret] != api[secret]
        assert api[secret] == render_env(blueprint, WORKER)[secret]  # the admin API hashes as the API does
    composed = process_envs(blueprint)["gateway"]
    assert "DATABASE_URL" not in composed and api["DROP_APP_DB_PASSWORD"] not in str(composed)
    for name in (API, GATEWAY):  # the migrator's credentials: the worker only
        assert not {"DROP_MIGRATOR_DB_USER", "DROP_MIGRATOR_DB_PASSWORD"} & set(render_env(blueprint, name))


def test_trusted_proxies_are_render_and_cloudflare(blueprint: dict[str, Any]) -> None:
    values = {item["key"]: str(item.get("value")) for item in _groups(blueprint)["drop-staging"]}
    proxies = values["TRUSTED_PROXY_IPS"].split(",")
    assert tuple(proxies) == TRUSTED_PROXIES
    assert proxies[0] == "10.0.0.0/8" and "*" not in values["TRUSTED_PROXY_IPS"]


def test_values_the_code_also_holds(blueprint: dict[str, Any]) -> None:
    values = {item["key"]: item.get("value") for item in _groups(blueprint)["drop-staging"]}
    assert values["ADMIN_JWT_ISSUER"] == STAGING_ISSUER
    assert values["ADMIN_TOKEN_MAX_TTL_S"] == str(MAX_TTL_S)
    assert values["CONSENT_VERSION"] == Settings.model_fields["consent_version"].default
    assert values["SHARE_URL_TEMPLATE"] == f"https://{values['SHARE_HOST']}/d/{{code}}"
    assert values["LIVE_WS_URL"] == f"wss://{GATEWAY}.onrender.com/v1/live"


@pytest.mark.parametrize("process", ["api", "gateway", "engine", "arq", "admin"])
def test_each_process_starts_with_staging_settings(
    blueprint: dict[str, Any], process: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = process_envs(blueprint)[process]
    settings = settings_from(env, monkeypatch)
    assert settings.drop_env == "staging"
    assert settings.telebirr_mode == "mock" and not settings.mock_login_served  # plan D5
    if process != "gateway":  # the gateway gets no drop_app URL at all
        assert settings.database_url.startswith("postgresql+asyncpg://drop_app:")
    assert settings.gateway_database_url.startswith("postgresql+asyncpg://drop_readonly:")
    assert settings.redis_url == REDIS
    assert not settings.validate_outgoing
    assert settings.demo_money and settings.paid_play_allowed  # demo money only (ADR-018 D7)


def test_staging_serves_no_mock_login_and_real_sms(
    blueprint: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    api = settings_from(process_envs(blueprint)["api"], monkeypatch)
    assert api.sms_mode == "afromessage" and api.otp_login_served and not api.mock_login_served
    assert api.otp_allowed_msisdns == frozenset({"+251911000001", "+251911000002"})  # team numbers only
    assert api.afromessage_token.get_secret_value() == OWNER_ENTRIES["AFROMESSAGE_TOKEN"]
    assert (api.sms_hourly_budget_login, api.sms_hourly_budget_notices) == (60, 120)
    assert api.jwt_private_key_path == Path("/etc/secrets/jwt_es256.pem")
    assert api.admin_jwt_issuer == STAGING_ISSUER


def test_webhook_budgets_are_clamped(blueprint: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    api = settings_from(process_envs(blueprint)["api"], monkeypatch)
    for scope in ("ip", "net", "all"):
        assert getattr(api, f"rate_limit_webhook_invalid_{scope}_count") == 1
        assert getattr(api, f"rate_limit_webhook_invalid_{scope}_window_s") == 3600
