"""B16 (ADR-018 Decision 1, the owner, 26 Nov 2026): where TELEBIRR_MODE is mock, `POST /auth/telebirr` is
served only by dev and test builds; staging answers 404 before anything else runs (no telebirr call)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.modules.auth.router import _mock_login_served
from app.shared.config import Settings
from app.shared.errors import ProblemError


def _request(env: str, mode: str) -> object:
    settings = Settings.model_construct(drop_env=cast(Any, env), telebirr_mode=cast(Any, mode))
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=settings)))


@pytest.mark.parametrize(("env", "mode"), [("dev", "mock"), ("test", "mock"), ("staging", "real")])
def test_served(env: str, mode: str) -> None:
    _mock_login_served(_request(env, mode))  # type: ignore[arg-type]


@pytest.mark.parametrize("env", ["staging", "production"])
def test_not_served_with_the_mock_outside_dev_and_test(env: str) -> None:
    with pytest.raises(ProblemError) as caught:
        _mock_login_served(_request(env, "mock"))  # type: ignore[arg-type]
    assert caught.value.status == 404 and caught.value.code.value == "NOT_FOUND"
