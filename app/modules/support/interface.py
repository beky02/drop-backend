"""Public API of modules/support. Other modules import only this file (and `events.py`)."""

from __future__ import annotations

from app.modules.support.service import ADMIN_PAGE, CURSOR_MAX_LEN, admin_page

__all__ = ["ADMIN_PAGE", "CURSOR_MAX_LEN", "admin_page"]
