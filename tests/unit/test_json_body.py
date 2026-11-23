"""B09j: how a JSON request body is read (`app/shared/json_body.py`)."""

from __future__ import annotations

import pytest
from fastapi import APIRouter

from app.entrypoints import api


def test_v1_router_refuses_a_router_without_the_read(monkeypatch: pytest.MonkeyPatch) -> None:
    plain = APIRouter()

    @plain.post("/forgot")
    async def forgot() -> None:  # pragma: no cover - never served
        return None

    monkeypatch.setattr(api, "MODULE_ROUTERS", (*api.MODULE_ROUTERS, plain))
    with pytest.raises(RuntimeError, match=r"route_class=JsonRoute: \['/forgot'\]"):
        api.build_v1_router()
