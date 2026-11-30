"""Pydantic building blocks that match the contract conventions (`contracts/openapi.yaml` info.description).

- `ApiModel`: camelCase on the wire (`dailyLimitSantim`), snake_case in Python. Unknown fields are refused
  (422), so a typo never silently does nothing.
- `ApiInput`: request bodies, additionally **strict** (no `"100"` → 100, no `100.0` → 100, no `1` → True):
  money stays exact integers (rule 1) and flags stay real booleans. camelCase names only.
- `UtcMs`: a datetime serialised as RFC 3339 UTC with milliseconds (`2026-12-01T17:00:12.345Z`).
- `ApiUuid` / `ApiDateTime` (B05): inputs that arrive as JSON strings. Strict mode refuses a string for a
  UUID or datetime field, and lax mode would accept more than the contract (unhyphenated UUIDs, epoch numbers,
  naive times). These accept exactly the contract's `format: uuid` (hyphenated) and RFC 3339 `date-time` with
  a zone (`Z` or `±hh:mm`). Datetimes must fall in 2000–2099 UTC (a far-future offset time would otherwise
  overflow later, a 500: security review L2).
- `AckTrue` (B20b, shared since B22g): a strict boolean that must be `true`, the contract's
  `{type: boolean, const: true}` (the join's `acknowledgeNonRefundable`, the 18+ `isAdult` on `/me/consent`
  and `/auth/signup`, the read body's `all`). `Literal[True]` would take `1` and `1.0`: they equal True in
  Python, so pydantic's literal check matches them even in strict mode.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, Final

from fastapi import Path
from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    PlainSerializer,
    Strict,
    StrictBool,
    WithJsonSchema,
)
from pydantic.alias_generators import to_camel

from app.core.hashchain import iso_ms

UtcMs = Annotated[
    datetime,
    PlainSerializer(iso_ms, return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "format": "date-time"}),
]


_UUID: Final = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_RFC3339: Final = re.compile(r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d{1,9})?([Zz]|[+-]\d{2}:\d{2})$")


def _uuid_text(value: object) -> object:
    if type(value) is not str or not _UUID.match(value):
        raise ValueError("must be a UUID string (8-4-4-4-12 hex)")
    return value


def _rfc3339_text(value: object) -> object:
    if type(value) is not str or not _RFC3339.match(value):
        raise ValueError("must be an RFC 3339 date-time string with a time zone")
    return value


ApiUuid = Annotated[
    uuid.UUID,
    BeforeValidator(_uuid_text),
    Strict(False),
    WithJsonSchema({"type": "string", "format": "uuid"}),
]


def _bounded_utc(value: datetime) -> datetime:
    try:
        utc = value.astimezone(UTC)
    except OverflowError:
        raise ValueError("date-time out of range") from None
    if not 2000 <= utc.year <= 2099:
        raise ValueError("date-time must be between 2000 and 2099")
    return utc


ApiDateTime = Annotated[
    AwareDatetime,
    BeforeValidator(_rfc3339_text),
    Strict(False),
    AfterValidator(_bounded_utc),
    WithJsonSchema({"type": "string", "format": "date-time"}),
]


def _true(value: bool) -> bool:
    if value is not True:
        raise ValueError("must be true")
    return value


AckTrue = Annotated[StrictBool, AfterValidator(_true), WithJsonSchema({"type": "boolean", "const": True})]


# The contract's `{dropId}` path parameter (snake_case in Python). FastAPI answers 422 for a non-UUID.
DropIdPath = Annotated[uuid.UUID, Path(alias="dropId")]


class ApiModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid", frozen=True)


class ApiInput(ApiModel):
    # camelCase only on input: `auth_code` / `daily_limit_santim` are unknown fields (422), as in the contract
    model_config = ConfigDict(strict=True, validate_by_name=False, validate_by_alias=True)

    def sent(self) -> dict[str, object]:
        """The fields the client actually sent (snake_case), for PATCH-like updates."""
        return {name: getattr(self, name) for name in self.model_fields_set}
