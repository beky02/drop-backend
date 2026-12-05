"""Public API of modules/polls. Other modules import only this file (and `events.py`)."""

from __future__ import annotations

from app.modules.polls.router import router
from app.modules.polls.service import (
    ADMIN_PAGE,
    MAX_SPAN,
    Closed,
    Opened,
    OptionTotal,
    Poll,
    PollSpec,
    close_poll,
    create,
    current_poll,
    newest,
    open_poll,
    public_poll,
)

__all__ = [
    "ADMIN_PAGE",
    "MAX_SPAN",
    "Closed",
    "Opened",
    "OptionTotal",
    "Poll",
    "PollSpec",
    "close_poll",
    "create",
    "current_poll",
    "newest",
    "open_poll",
    "public_poll",
    "router",
]
