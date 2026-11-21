"""Pydantic building blocks that match the contract conventions (`contracts/openapi.yaml` info.description).

- `ApiModel`: camelCase on the wire (`dailyLimitSantim`), snake_case in Python. Unknown fields are refused
  (422), so a typo never silently does nothing.
- `ApiInput`: request bodies, additionally **strict** (no `"100"` → 100, no `100.0` → 100, no `1` → True):
  money stays exact integers (rule 1) and flags stay real booleans. camelCase names only.
- `UtcMs`: a datetime serialised as RFC 3339 UTC with milliseconds (`2026-12-01T17:00:12.345Z`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, PlainSerializer, WithJsonSchema
from pydantic.alias_generators import to_camel

from app.core.hashchain import iso_ms

UtcMs = Annotated[
    datetime,
    PlainSerializer(iso_ms, return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "format": "date-time"}),
]


class ApiModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid", frozen=True)


class ApiInput(ApiModel):
    # camelCase only on input: `auth_code` / `daily_limit_santim` are unknown fields (422), as in the contract
    model_config = ConfigDict(strict=True, validate_by_name=False, validate_by_alias=True)

    def sent(self) -> dict[str, object]:
        """The fields the client actually sent (snake_case), for PATCH-like updates."""
        return {name: getattr(self, name) for name in self.model_fields_set}
