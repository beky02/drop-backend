"""B18: `GET /config` on the real database (plan AC1, AC2, AC5): values from settings and the flag rows, the
cache headers, the ETag, an Authorization header ignored; `X-Server-Time` costs no query, and the API's own
sampler reads the database clock.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
import structlog
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

from app.entrypoints.api import AppResources, clock_sample_bound_s, create_app, db_clock_sampler
from app.modules.auth.interface import load_jwt_keys
from app.modules.flags.interface import clear_cache as clear_flag_cache
from app.modules.live.interface import DbClock
from app.shared.config import Settings
from tests._api import ApiRig, api_settings, start_api, stop_api
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet, mock_telebirr

pytestmark = pytest.mark.slow


async def test_config_reads_settings_and_flags(api: ApiRig) -> None:
    resp = await api.client.get("/v1/config")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/json"
    body = resp.json()
    assert body["flags"] == {
        "otpLogin": True,  # B16c: the test build serves the phone login (the sink), sign-up included
        "telebirrLogin": False,
        "topup": False,
        "paidBidding": False,
        "saferPlay": True,  # B20c plan D7: the rig runs with safer play on (phase 1's off: the next test)
    }
    assert body["consent"]["currentVersion"] == api.settings.consent_version
    assert body["money"] == {"demo": True}
    assert body["defaultDrop"]["entryFeeSantim"] == 1000
    # B26a: five phases, Last call's 0:10 from 60 min (B23e fixed this line: it still said four)
    assert body["defaultDrop"]["phases"] == [
        {"fromS": 0, "resetS": 300, "kind": "WARMUP"},
        {"fromS": 1200, "resetS": 180, "kind": "HEATING"},
        {"fromS": 2100, "resetS": 60, "kind": "HOT"},
        {"fromS": 2700, "resetS": 30, "kind": "FINAL"},
        {"fromS": 3600, "resetS": 10, "kind": "LAST"},
    ]


async def test_config_serves_launch_mode(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> None:
    """B33 criterion 3: `display` as served, the defaults (false, 50) and a deployment's own values."""
    assert (await _display(app_engine, clean_db, telebirr_keys, redis_url)) == {
        "launchMode": False,
        "minPlayersToShow": 50,
    }
    launch = await _display(
        app_engine, clean_db, telebirr_keys, redis_url, launch_mode=True, min_players_to_show=80
    )
    assert launch == {"launchMode": True, "minPlayersToShow": 80}


async def _display(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, **settings: Any
) -> Any:
    rig, lifespan = await start_api(app_engine, telebirr_keys, clean_db, redis_url, **settings)
    try:
        resp = await rig.client.get("/v1/config")
        assert resp.status_code == 200, resp.text
        return resp.json()["display"]
    finally:
        await stop_api(rig, lifespan)


async def test_config_says_safer_play_is_off_in_phase_1(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> None:
    """B20c (security-privacy M1): the deployment's default, off (phase 1, O20), is what `/config` serves."""
    default = Settings.model_fields["safer_play_enabled"].default  # the declared default, not this env's
    rig, lifespan = await start_api(
        app_engine, telebirr_keys, clean_db, redis_url, safer_play_enabled=default
    )
    try:
        assert rig.settings.safer_play_enabled is False
        assert (await rig.client.get("/v1/config")).json()["flags"]["saferPlay"] is False
    finally:
        await stop_api(rig, lifespan)


async def test_flags_follow_the_table(api: ApiRig, clean_db: DbUrls) -> None:
    before = await api.client.get("/v1/config")
    await set_test_flags(clean_db, TOPUP_ENABLED=True, PAID_BIDDING_ENABLED=True)
    clear_flag_cache()  # the flags' 5 s cache, as after it runs out
    after = await api.client.get("/v1/config")
    assert after.json()["flags"]["topup"] is True and after.json()["flags"]["paidBidding"] is True
    assert after.headers["etag"] != before.headers["etag"]


async def test_cache_headers_and_etag(api: ApiRig) -> None:
    resp = await api.client.get("/v1/config")
    assert resp.headers["cache-control"] == "public, max-age=60"
    assert resp.headers["vary"] == "Origin"
    etag = resp.headers["etag"]
    assert etag.startswith('"') and etag.endswith('"') and not etag.startswith("W/")
    again = await api.client.get("/v1/config")
    assert again.headers["etag"] == etag and again.content == resp.content


async def test_if_none_match(api: ApiRig) -> None:
    etag = (await api.client.get("/v1/config")).headers["etag"]
    for header in (etag, f"W/{etag}", f'"other", {etag}', "*"):
        resp = await api.client.get("/v1/config", headers={"If-None-Match": header})
        assert resp.status_code == 304, header
        assert resp.content == b""
        assert resp.headers["etag"] == etag
        assert resp.headers["cache-control"] == "public, max-age=60"
        assert int(resp.headers["x-server-time"]) > 0  # AC5: a 304 carries it too
    assert (await api.client.get("/v1/config", headers={"If-None-Match": '"other"'})).status_code == 200


async def test_the_last_flags_on_a_database_blip(
    api: ApiRig, clean_db: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Security review M4: the flags are display only, so a process that read them once keeps answering 200
    with that pair while they can't be read."""
    await set_test_flags(clean_db, TOPUP_ENABLED=True)
    clear_flag_cache()
    good = await api.client.get("/v1/config")
    assert good.json()["flags"]["topup"] is True

    async def unreadable(*_: Any, **__: Any) -> bool:
        raise ConnectionRefusedError("the database is away")

    monkeypatch.setattr("app.modules.client_config.router.is_enabled_cached", unreadable)
    with structlog.testing.capture_logs() as logs:
        for _ in range(3):
            stale = await api.client.get("/v1/config")
            assert stale.status_code == 200 and stale.content == good.content
    assert [line["event"] for line in logs if line["event"] == "config_flags_stale"] == ["config_flags_stale"]


async def test_authorization_is_ignored(api: ApiRig) -> None:
    """Public: no session is read, so a token (valid, expired or garbage) gets the anonymous body, still
    cacheable."""
    session = await api.consented_session()
    anonymous = await api.client.get("/v1/config")
    for headers in (api.bearer(session), {"Authorization": "Bearer not-a-token"}):
        resp = await api.client.get("/v1/config", headers=headers)
        assert resp.status_code == 200
        assert resp.content == anonymous.content
        assert resp.headers["cache-control"] == "public, max-age=60"


async def test_no_query_per_answer(api: ApiRig) -> None:
    """G6: `X-Server-Time` reads the cached estimate; answers that need no data run no statement."""
    statements: list[str] = []

    def count(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    event.listen(api.engine.sync_engine, "before_cursor_execute", count)
    try:
        for _ in range(10):
            for resp in (await api.client.get("/healthz"), await api.client.get("/v1/drops/not-a-uuid")):
                assert int(resp.headers["x-server-time"]) > 0
    finally:
        event.remove(api.engine.sync_engine, "before_cursor_execute", count)
    assert statements == []


async def test_the_api_samples_the_db_clock(app_engine: AsyncEngine) -> None:
    """One sample: the database clock read on its own connection, its round trip kept."""
    clock = DbClock()
    await db_clock_sampler(app_engine, within_s=clock_sample_bound_s(Settings(_env_file=None)))(clock)
    assert clock.rtt_ms is not None


async def test_the_process_samples_at_start(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet
) -> None:
    """`sample_clock` resources (the process's own) start the sampler with the app and stop it with it."""
    clock = DbClock()
    resources = AppResources(
        app_engine,
        mock_telebirr(telebirr_keys).adapter,
        load_jwt_keys(telebirr_keys.jwt_private, telebirr_keys.jwt_public),
        sample_clock=True,
    )
    app = create_app(api_settings(telebirr_keys, clean_db), resources=resources, server_clock=clock)
    lifespan = app.router.lifespan_context(app)
    await lifespan.__aenter__()
    try:
        for _ in range(200):  # a sleep-paced poll (B13a D2): the first sample runs at start
            if clock.rtt_ms is not None:
                break
            await asyncio.sleep(0.05)
        assert clock.rtt_ms is not None
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as client:
            assert int((await client.get("/healthz")).headers["x-server-time"]) > 0
    finally:
        await lifespan.__aexit__(None, None, None)
    assert not [t for t in asyncio.all_tasks() if t.get_name() == "api-clock-sync"]
