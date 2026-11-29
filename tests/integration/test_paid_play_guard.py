"""B20d: production takes no paid join and no bid while safer play is off (ADR-021 §4; plan §2 C1–C7, C9).

The guard is the process's (plan D1 = b): the routers pass `Settings.paid_play_allowed` on each request, so it
holds whichever changed first, the setting or the paid flag. A refusal is 409 `FLAG_OFF` and moves nothing: no
registration, ledger row, counter, bid, stored join key or outbox event (a bid's refusal is recorded under its
key, as a flag-off bid's is). A stored answer replays (plan D4). Staging and dev take paid play either way
(the demo).

The processes here are the test rig's with deployed settings copied in (`drop_env`, `api_surface` public, the
setting under test): a validated production `Settings` needs a real telebirr, an SMS gateway and production
keys. The rig injects its resources, so start-up's `assert_deployment_env` runs only in C4's own test. The
database row stays `test` elsewhere: the guard reads the process's setting (start-up binds the two, plan §5
conflict 3).
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.money import Santim
from app.entrypoints.api import build_resources
from app.modules.drops.interface import peek_registration
from app.modules.flags.interface import clear_cache
from app.modules.registrations import service as registrations
from app.shared.db import DeploymentEnvMismatchError, create_engine
from tests import _api
from tests._api import ApiRig, api_settings, start_api, stop_api
from tests._bidders import Bidder, live_drop, make_bidders, post_bid, snapshot_counts
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet

pytestmark = pytest.mark.slow

FEE = 1_000  # ETB 10, the entry fee
# as `claims_rig`: no bid rate limit in the way
RIG: dict[str, Any] = {"rate_limit_bid_interval_ms": 1, "rate_limit_bid_user_count": 1000}


@asynccontextmanager
async def process(
    urls: DbUrls, keys: KeySet, redis_url: str, *, env: str, safer_play: bool
) -> AsyncIterator[ApiRig]:
    """An API process of deployment `env` with `SAFER_PLAY_ENABLED` = `safer_play`, on its own engine (a
    second process on the same database is a restart)."""
    validated = _api.api_settings

    def deployed(*args: Any, **kwargs: Any) -> Any:
        settings = validated(*args, **kwargs)
        return settings.model_copy(
            update={"drop_env": env, "api_surface": "public", "safer_play_enabled": safer_play}
        )

    engine = create_engine(urls.app, pool_size=5, max_overflow=0)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(_api, "api_settings", deployed)  # what `start_api` builds its app with
        rig, lifespan = await start_api(engine, keys, urls, redis_url, **RIG)
    try:
        assert (rig.settings.drop_env, rig.settings.safer_play_enabled) == (env, safer_play)
        yield rig
    finally:
        await stop_api(rig, lifespan)
        await engine.dispose()


async def _flags(urls: DbUrls, *, paid: bool) -> None:
    """The migrator switches paid bidding (`make flags-on`'s helper); the 5 s cache forgets it at once."""
    await set_test_flags(urls, PAID_BIDDING_ENABLED=paid)
    clear_cache()


async def _player(rig: ApiRig, drop: uuid.UUID | None = None) -> Bidder:
    """A funded, ticked player, registered (free entry) on `drop` if given: made in the database."""
    [who] = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1)
    return who


async def _join(rig: ApiRig, who: Bidder, drop: uuid.UUID, key: uuid.UUID | None = None) -> httpx.Response:
    return await rig.client.post(f"/v1/drops/{drop}/registrations", headers=who.headers(key))


def _code(resp: httpx.Response) -> tuple[int, str]:
    return resp.status_code, resp.json().get("code", "")


async def _attempt(engine: AsyncEngine, key: uuid.UUID) -> tuple[str, str | None]:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT outcome, reason FROM bid_attempts WHERE idempotency_key = :k"), {"k": str(key)}
            )
        ).one()
    return str(row.outcome), row.reason


async def _refused_moves_nothing(rig: ApiRig, who: Bidder, paid_drop: uuid.UUID, live: uuid.UUID) -> None:
    """A paid join and a bid answer 409 FLAG_OFF; only the bid's REJECTED attempt is written."""
    before = await snapshot_counts(rig.engine)
    joined = await _join(rig, who, paid_drop)
    assert _code(joined) == (409, "FLAG_OFF") and joined.headers["content-type"] == "application/problem+json"
    assert await snapshot_counts(rig.engine) == before  # no registration, ledger row, counter, key or event
    key = uuid.uuid4()
    bid = await post_bid(rig.client, who, live, 1, key=key)
    assert _code(bid) == (409, "FLAG_OFF")
    after = await snapshot_counts(rig.engine)
    assert after["attempts"] == before["attempts"] + 1
    assert {**after, "attempts": None} == {**before, "attempts": None}  # no bid, ledger row, counter or event
    assert await _attempt(rig.engine, key) == ("REJECTED", "FLAG_OFF")  # as a flag-off bid is recorded


# ---------------------------------------------------------------- C1: both orders
async def test_off_from_the_start_then_the_flag_switched_on(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> None:
    """The setting off from the start, paid bidding OFF: the flag refuses. The migrator then switches the flag
    ON under the running process: the guard refuses, with no restart."""
    async with process(clean_db, telebirr_keys, redis_url, env="production", safer_play=False) as rig:
        paid, live = await live_drop(rig.engine, entry_fee_santim=FEE), await live_drop(rig.engine)
        who = await _player(rig, live)
        await _refused_moves_nothing(rig, who, paid, live)  # the flag's refusal
        await _flags(clean_db, paid=True)
        await _refused_moves_nothing(rig, who, paid, live)  # the guard's


async def test_flags_on_then_a_restart_with_safer_play_off(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> None:
    """Paid bidding ON, a production process with safer play on takes paid play (C2); a restart with it off
    refuses new paid play (C1), while every stored answer replays and ALREADY_JOINED answers (C6)."""
    await _flags(clean_db, paid=True)
    join_key, bid_key = uuid.uuid4(), uuid.uuid4()
    async with process(clean_db, telebirr_keys, redis_url, env="production", safer_play=True) as rig:
        paid, other, live = (
            await live_drop(rig.engine, entry_fee_santim=FEE),
            await live_drop(rig.engine, entry_fee_santim=FEE),
            await live_drop(rig.engine),
        )
        who, rival = await _player(rig, live), await _player(rig, live)
        joined = await _join(rig, who, paid, join_key)
        assert joined.status_code == 201, joined.text
        bid = await post_bid(rig.client, who, live, 1, key=bid_key)
        assert bid.status_code == 201, bid.text
    async with process(clean_db, telebirr_keys, redis_url, env="production", safer_play=False) as rig:
        before = await snapshot_counts(rig.engine)
        again = await _join(rig, who, paid, join_key)
        assert (again.status_code, again.json()) == (201, joined.json())  # the stored 201 moves nothing
        replayed = await post_bid(rig.client, who, live, 1, key=bid_key)
        assert (replayed.status_code, replayed.json()) == (201, bid.json())  # a key's decision is final
        assert await snapshot_counts(rig.engine) == before
        already = await _join(rig, who, paid)  # ALREADY_JOINED: a 200 stored under its key, nothing charged
        assert already.status_code == 200 and already.json()["entryFeeSantim"] == FEE, already.text
        assert {**await snapshot_counts(rig.engine), "idempotency": None} == {**before, "idempotency": None}
        # the rival's bid 1 would be accepted but for the guard (`who` leads: ALREADY_LEADING; ledger NIT 2)
        await _refused_moves_nothing(rig, rival, other, live)


# ---------------------------------------------------------------- C2, C3: where paid play goes on
@pytest.mark.parametrize(
    ("env", "safer_play"),
    [("dev", False), ("staging", False), ("production", True)],
    ids=["dev-off", "staging-off", "production-on"],
)
async def test_paid_play_goes_through(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, env: str, safer_play: bool
) -> None:
    """The demo (staging and dev, safer play off, paid bidding on) and production with safer play on."""
    await _flags(clean_db, paid=True)
    async with process(clean_db, telebirr_keys, redis_url, env=env, safer_play=safer_play) as rig:
        paid, live = await live_drop(rig.engine, entry_fee_santim=FEE), await live_drop(rig.engine)
        who = await _player(rig, live)
        joined = await _join(rig, who, paid)
        assert joined.status_code == 201 and joined.json()["entryFeeSantim"] == FEE, joined.text
        bid = await post_bid(rig.client, who, live, 1)
        assert bid.status_code == 201 and bid.json()["feeSantim"] == DEFAULT_LADDER_SANTIM[0], bid.text


# ---------------------------------------------------------------- C4: unknown or disagreeing deployments
@pytest.mark.parametrize("row", [None, "production"], ids=["missing", "production"])
async def test_startup_refuses_a_missing_or_disagreeing_deployment(
    clean_db: DbUrls, telebirr_keys: KeySet, migrator_engine: AsyncEngine, row: str | None
) -> None:
    """A process whose DROP_ENV (test) isn't its database's row, or whose database has none, never starts, so
    a running process's deployment is its database's (the guard reads the process's, plan §5 conflict 3). A
    row saying staging: `test_api_startup.py::test_refuses_db_of_another_env`."""
    async with migrator_engine.begin() as conn:
        await conn.execute(text("DELETE FROM deployment"))
        if row is not None:
            await conn.execute(text("INSERT INTO deployment (env) VALUES (:e)"), {"e": row})
    with pytest.raises(DeploymentEnvMismatchError):
        await build_resources(api_settings(telebirr_keys, clean_db))


# ---------------------------------------------------------------- C5: free entry
async def test_free_entry_join_goes_through(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> None:
    """A free entry moves no money (and can't be bid on: every bid is paid, O36)."""
    await _flags(clean_db, paid=True)
    async with process(clean_db, telebirr_keys, redis_url, env="production", safer_play=False) as rig:
        free = await live_drop(rig.engine)
        who = await _player(rig)
        joined = await _join(rig, who, free)
        assert joined.status_code == 201 and joined.json()["entryFeeSantim"] == 0, joined.text
        bid = await post_bid(rig.client, who, free, 1)
        assert _code(bid) == (409, "FLAG_OFF")


# ---------------------------------------------------------------- C6: a refused bid's key keeps its answer
async def test_a_refused_bid_key_keeps_its_answer(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> None:
    """A FLAG_OFF stored while the guard held stays the key's answer once safer play is on; a new key bids."""
    await _flags(clean_db, paid=True)
    key = uuid.uuid4()
    async with process(clean_db, telebirr_keys, redis_url, env="production", safer_play=False) as rig:
        live = await live_drop(rig.engine)
        who = await _player(rig, live)
        refused = await post_bid(rig.client, who, live, 1, key=key)
        assert _code(refused) == (409, "FLAG_OFF")
    async with process(clean_db, telebirr_keys, redis_url, env="production", safer_play=True) as rig:
        again = await post_bid(rig.client, who, live, 1, key=key)
        assert (again.status_code, again.json()) == (409, refused.json())
        fresh = await post_bid(rig.client, who, live, 1)
        assert fresh.status_code == 201, fresh.text


# ---------------------------------------------------------------- C7: the locked fee decides
async def test_the_locked_fee_decides(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A peek that says the entry is free (a fee no code edits after publish, so made here) can't let a paid
    entry through: the fee on the locked row answers FLAG_OFF, nothing written."""
    await _flags(clean_db, paid=True)

    async def free_looking(conn: Any, drop_id: uuid.UUID) -> Any:
        return dataclasses.replace(await peek_registration(conn, drop_id), entry_fee_santim=Santim(0))

    monkeypatch.setattr(registrations, "peek_registration", free_looking)
    async with process(clean_db, telebirr_keys, redis_url, env="production", safer_play=False) as rig:
        paid = await live_drop(rig.engine, entry_fee_santim=FEE)
        who = await _player(rig)
        before = await snapshot_counts(rig.engine)
        joined = await _join(rig, who, paid)
        assert _code(joined) == (409, "FLAG_OFF")
        assert await snapshot_counts(rig.engine) == before


# ---------------------------------------------------------------- C9: the line ops sees
@pytest.mark.parametrize("paid_flag", [True, False], ids=["flag_on", "flag_off"])
async def test_refusal_logs_route_and_drop_only(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, paid_flag: bool
) -> None:
    """With paid bidding on (the misconfiguration), each refusal by the guard logs `paid_play.guard_refused`
    with the route and the drop id only; with it off the flag refuses and nothing is logged."""
    await _flags(clean_db, paid=paid_flag)
    async with process(clean_db, telebirr_keys, redis_url, env="production", safer_play=False) as rig:
        paid, live = await live_drop(rig.engine, entry_fee_santim=FEE), await live_drop(rig.engine)
        who = await _player(rig, live)
        with structlog.testing.capture_logs() as logs:
            assert _code(await _join(rig, who, paid)) == (409, "FLAG_OFF")
            assert _code(await post_bid(rig.client, who, live, 1)) == (409, "FLAG_OFF")
    lines = [line for line in logs if line["event"] == "paid_play.guard_refused"]
    if not paid_flag:
        assert lines == []
        return
    assert [(line["route"], line["drop_id"]) for line in lines] == [("join", str(paid)), ("bid", str(live))]
    for line in lines:
        assert set(line) == {"event", "log_level", "route", "drop_id"} and line["log_level"] == "warning"
