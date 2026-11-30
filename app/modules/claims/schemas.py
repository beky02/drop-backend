"""Request bodies of the claim routes (openapi 0.11.0; `recipientName` 0.13.16, B23d): exact
(`ApiInput`: unknown fields, nulls and wrong types are 422). Responses are built by `service.claim_json` /
`queue_json` (the contract's `Claim`, `AdminClaimRow`).

The recipient name a phone account types at the claim (O16) follows `core.text_rules.CLAIM_NAME_RULE` (the
rule `GET /config` serves as `claimName`): outside it → 422 VALIDATION (plan D12). Whether one is needed or
allowed is the service's (`core.claims.claim_name`: NAME_REQUIRED / NAME_LOCKED). The name is personal data:
the validation message never repeats it (nor does the 422 body: `errors.py` never echoes an input).

Free text that is stored for good (an attempt's `note` in the insert-only attempts, a forfeit `reason` in the
hash-chained audit log) may hold no phone number or other personal data. The agreed `place` is an address: it
is stored on the claim only and deleted with the contact phone after 90 days.

B23c (contract 0.13.30): `PhotoConsentIn` is the winner's `{show}`; `ClaimPatchIn.public_photo_url` is the
call desk's publishable delivery photo, only with DELIVERED and never the proof's URL (here), and only a path
on DROP's media host (`public_photo_problem`, which needs the settings: the router calls it before any
transaction, as part of the body's rules).
"""

from __future__ import annotations

import posixpath
import re
import unicodedata
from collections.abc import Iterable
from typing import Any, Final, Literal, Self
from urllib.parse import unquote, urlsplit

from pydantic import Field, field_validator, model_validator

from app.core.text_rules import CLAIM_NAME_RULE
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
    recipient_name: str | None = Field(
        default=None, min_length=CLAIM_NAME_RULE.min_length, max_length=CLAIM_NAME_RULE.max_length
    )

    @field_validator("recipient_name")
    @classmethod
    def _name_rule(cls, name: str | None) -> str | None:
        if name is not None and not CLAIM_NAME_RULE.matches(name):
            low, high = CLAIM_NAME_RULE.min_length, CLAIM_NAME_RULE.max_length
            raise ValueError(
                f"the recipient name must be {low}–{high} Latin or Ethiopic letters, spaces and . ' -, "
                "starting with a letter"
            )
        return name

    @model_validator(mode="after")
    def _no_null_name(self) -> Self:
        if "recipient_name" in self.model_fields_set and self.recipient_name is None:
            raise ValueError("recipientName can't be null: leave it out")
        return self

    def hashed(self) -> dict[str, object]:
        """What the Idempotency-Key's request hash covers: the fields sent (a body without the name hashes as
        before B23d)."""
        return self.model_dump(mode="json", by_alias=True, exclude_unset=True)

    def __repr_args__(self) -> Iterable[tuple[str | None, Any]]:  # repr and str: never the phone or the name
        yield "name_sent", self.recipient_name is not None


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


class PhotoConsentIn(ApiInput):
    """B23c: `PUT /awards/{dropId}/photo-consent`. Exact: `show` a JSON boolean (strict), nothing else."""

    show: bool


PHOTO_URL_MAX: Final = 500


def _object_key(url: str) -> tuple[str, str]:
    """The object an https URL names, as loosely as a server might read it: the host without user info, in
    lower case, without `:443`; the path percent-decoded, its `//`, `.` and `..` resolved, in lower case. The
    query and the fragment are left out (a signed URL's query names the same object)."""
    parts = urlsplit(url)
    host = parts.netloc.rsplit("@", 1)[-1].lower().removesuffix(":443")
    path = posixpath.normpath(re.sub("/+", "/", "/" + unquote(parts.path)))
    return host, path.lower()


def same_photo(first: str, second: str) -> bool:
    """B23c: the public photo is never the proof's. True when two URLs may name the same object however they
    are spelled (`_object_key`): a false "same" only refuses a photo; a false "different" would publish the ID
    check's."""
    return _object_key(first) == _object_key(second)


def public_photo_problem(url: str, media_host: str) -> str | None:
    """B23c: why `publicPhotoUrl` can't be taken, or None. A plain path on DROP's media host (`MEDIA_HOST`:
    the host and port exactly, as the setting spells them, lower case), printable ASCII only, without user
    info, a query, a fragment, a backslash or an empty, `.` or `..` segment (decoded too). The schema already
    checked https, the length and no whitespace."""
    if any(not 0x21 <= ord(c) <= 0x7E for c in url):
        return "publicPhotoUrl must be printable ASCII (percent-encode anything else)"
    if "?" in url or "#" in url:
        return "publicPhotoUrl must have no query or fragment"
    parts = urlsplit(url)
    if "@" in parts.netloc:
        return "publicPhotoUrl must have no user info"
    if parts.netloc != media_host:
        return "publicPhotoUrl must be on DROP's media host"
    if parts.path in ("", "/"):
        return "publicPhotoUrl must name a photo (a path) on DROP's media host"
    segments = unquote(parts.path).split("/")[1:]
    if "\\" in url or any(segment in ("", ".", "..") for segment in segments):
        return "publicPhotoUrl must be a plain path (no empty, . or .. segment, no backslash)"
    return None


class ClaimPatchIn(ApiInput):
    status: Literal["DELIVERY_AGREED", "OUT_FOR_DELIVERY", "DELIVERED", "FORFEITED"]
    agreed_slot: SlotIn | None = None
    proof: ProofIn | None = None
    # B23c: only with DELIVERED (beside `proof`), never the proof's URL; the host is `public_photo_problem`'s
    public_photo_url: str | None = Field(default=None, max_length=PHOTO_URL_MAX, pattern=r"^https://[^\s]+$")
    reason: str | None = Field(default=None, min_length=5, max_length=500)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, reason: str | None) -> str | None:
        return None if reason is None else _no_personal_data(reason, "reason")

    @model_validator(mode="after")
    def _fields_for_the_status(self) -> Self:
        sent = self.model_fields_set
        for name in ("agreed_slot", "proof", "reason", "public_photo_url"):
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
        if self.public_photo_url is not None:
            if self.status != "DELIVERED":
                raise ValueError("publicPhotoUrl is only allowed with DELIVERED")
            if self.proof is not None and same_photo(self.public_photo_url, self.proof.photo_url):
                raise ValueError(
                    "publicPhotoUrl must not be the proof's photo (the ID check is never published)"
                )
        return self

    def hashed(self) -> dict[str, object]:
        """What the Idempotency-Key's request hash covers: every field as before B23c (nulls included), and
        `publicPhotoUrl` only when sent, so a key stored before 0.13.30 hashes its request as it did."""
        body = self.model_dump(mode="json", by_alias=True)
        if self.public_photo_url is None:
            body.pop("publicPhotoUrl")
        return body

    def command(self) -> AdminUpdate:
        slot, proof = self.agreed_slot, self.proof
        return AdminUpdate(
            self.status,
            slot_at=None if slot is None else slot.at,
            place=None if slot is None else slot.place,
            photo_url=None if proof is None else proof.photo_url,
            public_photo_url=self.public_photo_url,
            reason=self.reason,
        )
