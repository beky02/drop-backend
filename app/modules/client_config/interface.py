"""Public API of modules/client_config (B18). The API process includes `router` (`GET /config`)."""

from __future__ import annotations

from app.modules.client_config.router import router
from app.modules.client_config.service import config_body

__all__ = ["config_body", "router"]
