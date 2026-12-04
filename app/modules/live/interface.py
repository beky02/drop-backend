"""Public API of modules/live (B08). The API includes `router` (`POST /live/ticket`); the gateway process
wires the rest (`app/entrypoints/gateway.py`)."""

from __future__ import annotations

from app.modules.live.clock_sync import DbClock, run_clock_sync
from app.modules.live.connection import serve
from app.modules.live.feed import Feed, FeedDownError, FeedHandler, RedisFeed
from app.modules.live.health import SocketPathProbe, run_loop_watch
from app.modules.live.hub import Hub
from app.modules.live.messages import MAX_MESSAGE_BYTES
from app.modules.live.router import router
from app.modules.live.source import SESSION_READS, DbLiveSource, LiveSource, ReadTimeoutError
from app.modules.live.tickets import RedisTickets, TicketClaims, TicketStore
from app.modules.live.validate import OutgoingValidator

__all__ = [
    "MAX_MESSAGE_BYTES",
    "SESSION_READS",
    "DbClock",
    "DbLiveSource",
    "Feed",
    "FeedDownError",  # B31a: the API's pre-start `subscribe` (`api.want_drops`)
    "FeedHandler",
    "Hub",
    "LiveSource",
    "OutgoingValidator",
    "ReadTimeoutError",
    "RedisFeed",
    "RedisTickets",
    "SocketPathProbe",
    "TicketClaims",
    "TicketStore",
    "router",
    "run_clock_sync",
    "run_loop_watch",
    "serve",
]
