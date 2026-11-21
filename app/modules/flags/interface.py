"""Public API of modules/flags. Other modules import only this file (and `events.py`)."""

from __future__ import annotations

from app.modules.flags.service import FlagKey, is_enabled, require

__all__ = ["FlagKey", "is_enabled", "require"]
