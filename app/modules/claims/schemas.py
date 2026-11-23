"""Request bodies of the claim routes (openapi 0.11.0): exact (`ApiInput`: unknown fields, nulls and wrong
types are 422). Responses are built by `service.claim_json` / `queue_json` (the contract's `Claim`,
`AdminClaimRow`).

Free text that is stored for good (an attempt's `note` in the insert-only attempts, a forfeit `reason` in the
hash-chained audit log) may hold no phone number or other personal data. The agreed `place` is an address: it
is stored on the claim only and deleted with the contact phone after 90 days.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator

from app.modules.claims.service import AdminUpdate
from app.shared.redaction import public_text_problem
from app.shared.schemas import ApiDateTime, ApiInput

# ASCII digits only: Python's `\d` would also take Arabic-Indic or full-width digits, which the DB CHECK
# refuses (a 500 instead of the contract's 422: B10 security review M2)
PHONE_PATTERN = r"^\+251[79][0-9]{8}$"
_ETHIOPIC_NUMERALS = re.compile("[\u1369-\u137c]")  # ፩–፼: not `\d`, still a phone number
_LOOKALIKES = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1"})  # "0911O234567"
_DIGIT_RUN = "a phone number or another long run of digits"


def _no_personal_data(value: str, name: str) -> str:
    """`public_text_problem`, plus what staff typing a note might use to get past it by accident (security
    review L3): Ethiopic numerals, and the letters O, o, I and l among the digits of a number."""
    problem = public_text_problem(value)
    if problem is None and _ETHIOPIC_NUMERALS.search(value):
        problem = "Ethiopic numerals"
    if problem is None and public_text_problem(value.translate(_LOOKALIKES)) == _DIGIT_RUN:
        problem = _DIGIT_RUN
    if problem is not None:
        raise ValueError(
            f"the {name} must not contain {problem}: no phone numbers, long digit runs, emails, links or "
            "other personal data"
        )
    return value


class ClaimIn(ApiInput):
    contact_phone: str = Field(pattern=PHONE_PATTERN)


class AttemptIn(ApiInput):
    outcome: Literal["REACHED", "NO_ANSWER", "BUSY", "WRONG_NUMBER"]
    note: str | None = Field(default=None, min_length=1, max_length=500)

    @field_validator("note")
    @classmethod
    def _clean_note(cls, note: str | None) -> str | None:
        return None if note is None else _no_personal_data(note, "note")

    @model_validator(mode="after")
    def _no_nulls(self) -> Self:
        if "note" in self.model_fields_set and self.note is None:
            raise ValueError("note can't be null")
        return self


class SlotIn(ApiInput):
    at: ApiDateTime
    place: str = Field(min_length=1, max_length=200)

    @field_validator("place")
    @classmethod
    def _printable(cls, place: str) -> str:
        if any(unicodedata.category(c) in ("Cc", "Cf") for c in place):
            raise ValueError("the place must not contain control or formatting characters")
        return place


class ProofIn(ApiInput):
    photo_url: str = Field(max_length=500, pattern=r"^https://[^\s]+$")
    id_checked: bool


class ClaimPatchIn(ApiInput):
    status: Literal["DELIVERY_AGREED", "OUT_FOR_DELIVERY", "DELIVERED", "FORFEITED"]
    agreed_slot: SlotIn | None = None
    proof: ProofIn | None = None
    reason: str | None = Field(default=None, min_length=5, max_length=500)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, reason: str | None) -> str | None:
        return None if reason is None else _no_personal_data(reason, "reason")

    @model_validator(mode="after")
    def _fields_for_the_status(self) -> Self:
        sent = self.model_fields_set
        for name in ("agreed_slot", "proof", "reason"):
            if name in sent and getattr(self, name) is None:
                raise ValueError(f"{name} can't be null")
        needed = {"DELIVERY_AGREED": "agreed_slot", "DELIVERED": "proof", "FORFEITED": "reason"}.get(
            self.status
        )
        for name in ("agreed_slot", "proof", "reason"):
            if name == needed and name not in sent:
                raise ValueError(f"{name} is required with {self.status}")
            if name != needed and name in sent:
                raise ValueError(f"{name} is only allowed with its own status")
        if self.proof is not None and self.proof.id_checked is not True:
            raise ValueError(
                "a prize is delivered only after the recipient's ID was checked (idChecked: true)"
            )
        return self

    def command(self) -> AdminUpdate:
        slot, proof = self.agreed_slot, self.proof
        return AdminUpdate(
            self.status,
            slot_at=None if slot is None else slot.at,
            place=None if slot is None else slot.place,
            photo_url=None if proof is None else proof.photo_url,
            reason=self.reason,
        )
