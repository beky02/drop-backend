"""Public API of modules/flags. Other modules import only this file (and `events.py`)."""

from __future__ import annotations

from app.modules.flags.service import (
    CACHE_TTL_S,
    FlagKey,
    clear_cache,
    is_enabled,
    is_enabled_cached,
    require,
)

__all__ = ["CACHE_TTL_S", "FlagKey", "clear_cache", "is_enabled", "is_enabled_cached", "require"]
