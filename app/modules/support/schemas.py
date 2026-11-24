"""`POST /support/cases` body (openapi 0.12.0): exact (`ApiInput`: unknown fields, nulls, wrong types → 422).

The message is the user's own words to the support team and may hold personal data (their number, an address):
it is stored on the case only, never logged, audited or published, and the read-only role can't read it.
"""

from __future__ import annotations

import unicodedata
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator

from app.shared.schemas import ApiInput, ApiUuid

Category = Literal["BID", "PAYMENT", "PRIZE", "ACCOUNT", "OTHER"]
MAX_BIDS = 10
ALLOWED_CONTROLS = frozenset("\n\r\t")


class SupportCaseIn(ApiInput):
    category: Category
    drop_id: ApiUuid | None = None
    bid_ids: list[ApiUuid] | None = Field(default=None, max_length=MAX_BIDS)
    message: str = Field(min_length=1, max_length=2000)

    @field_validator("message")
    @classmethod
    def _readable(cls, message: str) -> str:
        if not message.strip():
            raise ValueError("the message must not be only spaces")
        for c in message:
            kind = unicodedata.category(c)
            if (kind == "Cc" and c not in ALLOWED_CONTROLS) or kind == "Cs":
                raise ValueError(
                    "the message must not contain control characters other than line breaks and tabs"
                )
        return message

    @model_validator(mode="after")
    def _no_nulls_or_repeats(self) -> Self:
        for name in ("drop_id", "bid_ids"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be null")
        if self.bid_ids is not None and len(set(self.bid_ids)) != len(self.bid_ids):
            raise ValueError("bid ids must not repeat")
        return self
