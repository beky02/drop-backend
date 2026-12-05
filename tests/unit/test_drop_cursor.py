"""B33 criterion 2e, pure: `GET /drops`' cursor is tied to its status and, when one is given, its `kind`
(`modules/drops/service.py` `encode_cursor` / `decode_cursor`). A cursor written without `kind` (every cursor
before B33) has no `k` and keeps paging a page without `kind`."""

from __future__ import annotations

import base64
import json
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.modules.drops.service import DropView, KindFilter, decode_cursor, encode_cursor
from app.shared.errors import ErrorCode, ProblemError

START = datetime(2026, 12, 6, 17, 0, tzinfo=UTC)
DROP = uuid.UUID("01938a5e-0000-7000-8000-000000000001")
VIEW = cast(DropView, SimpleNamespace(start_at=START, id=DROP))


def _fields(cursor: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    return data


@pytest.mark.parametrize("kind", [None, "product", "kit"])
def test_a_cursor_reads_back_with_its_own_kind(kind: KindFilter | None) -> None:
    cursor = encode_cursor("upcoming", VIEW, kind)
    assert decode_cursor("upcoming", cursor, kind) == (START, DROP)


def test_without_kind_the_cursor_is_as_before_b33() -> None:
    """No `k` at all, so a cursor handed out before the deploy decodes the same way after it."""
    assert set(_fields(encode_cursor("live", VIEW))) == {"b", "s", "i"}
    assert _fields(encode_cursor("live", VIEW, "kit"))["k"] == "kit"
    old = base64.urlsafe_b64encode(
        json.dumps({"b": "live", "s": int(START.timestamp() * 1000), "i": str(DROP)}).encode()
    )
    assert decode_cursor("live", old.decode().rstrip("=")) == (START, DROP)


@pytest.mark.parametrize(
    ("written", "read"),
    [("kit", "product"), ("product", "kit"), ("kit", None), (None, "kit"), (None, "product")],
)
def test_a_cursor_from_another_kind_is_422(written: KindFilter | None, read: KindFilter | None) -> None:
    cursor = encode_cursor("results", VIEW, written)
    with pytest.raises(ProblemError) as err:
        decode_cursor("results", cursor, read)
    assert (err.value.code, err.value.status) == (ErrorCode.VALIDATION, 422)


def test_a_cursor_from_another_status_is_still_422() -> None:
    with pytest.raises(ProblemError):
        decode_cursor("live", encode_cursor("upcoming", VIEW, "kit"), "kit")


def test_a_forged_kind_is_422() -> None:
    raw = {"b": "live", "s": 1, "i": str(DROP), "k": "KIT"}  # only the query's spelling is ever written
    cursor = base64.urlsafe_b64encode(json.dumps(raw).encode()).decode().rstrip("=")
    with pytest.raises(ProblemError):
        decode_cursor("live", cursor, "kit")
