"""B31a (plan D7, AC4): the API wires its shared-read cache to a `drops` subscription. The lifespan asks the
feed for `drops` before its start (so the first connection subscribes it and `on_up` follows Redis's
confirmation), starts it with the app's `DropChanges` (the one the cache reads), never waits for it, and stops
it at shutdown. No feed with the cache off, or on the admin surface.

Nothing here reaches the database or Redis: the engine points at a closed port and the feed is a fake.
"""

from __future__ import annotations

from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.entrypoints.api import AppResources, build_drop_feed, create_app, want_drops
from app.modules.auth.interface import load_jwt_keys
from app.modules.live.interface import FeedDownError, FeedHandler, RedisFeed
from app.shared.config import Settings
from app.shared.db import create_engine
from app.shared.outbox import DROPS_TOPIC
from app.shared.shared_reads import DropChanges, SharedReadCache
from tests._keys import APP_ID, KeySet, mock_telebirr


class FakeFeed:
    """Down until the test says otherwise, as a `RedisFeed` is before its start."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.handler: FeedHandler | None = None

    @property
    def up(self) -> bool:
        return False

    def start(self, handler: FeedHandler) -> None:
        self.calls.append("start")
        self.handler = handler

    async def stop(self) -> None:
        self.calls.append("stop")

    async def subscribe(self, channel: str) -> None:
        self.calls.append(f"subscribe {channel}")
        raise FeedDownError("the feed is down")

    async def unsubscribe(self, channel: str) -> None:  # pragma: no cover - never called
        self.calls.append(f"unsubscribe {channel}")


def _settings(keys: KeySet, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "drop_env": "test",
        "jwt_private_key_path": keys.jwt_private,
        "jwt_public_key_path": keys.jwt_public,
        "admin_jwt_public_key_path": keys.admin_public,
        "telebirr_mode": "mock",
        "telebirr_app_id": APP_ID,
    }
    return Settings(_env_file=None, **{**values, **overrides})


def _resources(keys: KeySet, feed: FakeFeed | None) -> AppResources:
    engine = create_engine("postgresql+asyncpg://nobody:x@127.0.0.1:1/none")  # never reached
    return AppResources(
        engine,
        mock_telebirr(keys).adapter,
        load_jwt_keys(keys.jwt_private, keys.jwt_public),
        admin_keys=load_jwt_keys(None, keys.admin_public),
        drop_feed=feed,
    )


def _cache_changes(app: FastAPI) -> DropChanges:
    (cache,) = [m for m in app.user_middleware if cast(object, m.cls) is SharedReadCache]
    changes = cache.kwargs["changes"]
    assert isinstance(changes, DropChanges)
    return changes


def test_the_cache_hears_drop_changes_through_its_feed(telebirr_keys: KeySet) -> None:
    feed = FakeFeed()
    settings = _settings(telebirr_keys, api_surface="public")
    app = create_app(settings, resources=_resources(telebirr_keys, feed))
    changes = app.state.drop_changes
    assert _cache_changes(app) is changes
    with TestClient(app):
        assert feed.calls == [f"subscribe {DROPS_TOPIC}", "start"]  # asked first, then started
        assert feed.handler is changes
        feed.handler.on_up()
        feed.handler.on_message(DROPS_TOPIC, b"{}")
        assert (changes.seen, changes.hearing) == (2, True)
    assert feed.calls[-1] == "stop"


def test_no_feed_with_the_cache_off(telebirr_keys: KeySet) -> None:
    feed = FakeFeed()
    settings = _settings(telebirr_keys, public_read_cache_bytes=0)
    with TestClient(create_app(settings, resources=_resources(telebirr_keys, feed))):
        pass
    assert feed.calls == []
    assert build_drop_feed(settings) is None


@pytest.mark.parametrize(
    ("surface", "cache_bytes", "built"),
    [("public", 1 << 20, True), ("all", 1 << 20, True), ("admin", 1 << 20, False), ("public", 0, False)],
)
def test_build_drop_feed(telebirr_keys: KeySet, surface: str, cache_bytes: int, built: bool) -> None:
    """The admin surface's cache never sees a public read: the surface guard stands outside it."""
    settings = _settings(telebirr_keys, api_surface=surface, public_read_cache_bytes=cache_bytes)
    assert isinstance(build_drop_feed(settings), RedisFeed) is built


async def test_want_drops_before_the_start_only_records_the_channel() -> None:
    """A `RedisFeed` that never started (its port closed): the ask returns, nothing connects."""
    feed = RedisFeed("redis://127.0.0.1:1/0")
    await want_drops(feed)
    assert not feed.up
    # what `_open` subscribes on every connection, before `on_up` (concurrency review MINOR 2): without it
    # every API process would report `hearing` while deaf
    assert feed._wanted == {DROPS_TOPIC}


def test_the_relay_poll_keeps_the_contracts_second(telebirr_keys: KeySet) -> None:
    """Contract 0.13.38's "within about a second" leans on the relay's idle poll (contract-keeper NIT 3):
    50 ms by default, never above 500 ms."""
    assert _settings(telebirr_keys).relay_idle_ms == 50
    assert _settings(telebirr_keys, relay_idle_ms=500).relay_idle_ms == 500
    with pytest.raises(ValidationError):
        _settings(telebirr_keys, relay_idle_ms=501)
