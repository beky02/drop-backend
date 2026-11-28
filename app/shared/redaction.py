"""One set of PII redaction rules for logs and error reports (CLAUDE.md rule 11).

Used by the structlog processor (`app.shared.logging`) and the Sentry hooks (`app.shared.observability`).
It is a safety net, not a licence: don't put these values in logs or exceptions in the first place.

- **Phone numbers** in any string, in the usual Ethiopian spellings (`+251 91 234 5678`, `00251…`,
  `0911-23-45-67`, `+251(0)9…`), plus ints that are phone numbers. A bare 9-digit `912345678` is left
  alone: it's indistinguishable from ids and amounts.
- **Secrets in URLs:** the value of a sensitive query parameter (`?ticket=…`, `&access_token=…`).
- **Sensitive keys** (`msisdn`, `contactPhone`, `recipientName`, `X-Auth-Token`, `customer_msisdn`, …): the
  value is replaced when it is text or a container. Flags and counts (`show_masked_phone=True`,
  `token_count=3`) stay visible, as do a few domain fields that only look sensitive (`free_token`,
  `phone_mask`).
- Anything else (objects, bytes, sets) is redacted in its text form, since the log renderer would
  `repr()` it after this runs.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Any, Final

REDACTED: Final = "[REDACTED]"

# A key is sensitive if, after camelCase / `-` / `.` / space normalisation to snake_case, it is one of
# these, or one of its `_`-separated parts is in _SENSITIVE_PARTS.
_SENSITIVE_KEYS: Final = frozenset(
    {
        "auth_code",
        "authcode",
        "api_key",
        "apikey",
        "access_key",
        "secret_key",
        "private_key",
        "privatekey",
        # KYC data (B04): never logged on purpose; this is the safety net
        "display_name",
        "kyc_name",
        "full_name",
        "dob",
        "date_of_birth",
        "open_id",
        # a claim's recipient name, typed at the claim by a phone account (B23d, O16): never logged or audited
        "recipient_name",
        "recipientname",
    }
)
_SENSITIVE_PARTS: Final = frozenset(
    {
        "msisdn",
        "phone",
        "phonenumber",
        "contactphone",
        "password",
        "passwd",
        "secret",
        "token",
        "tokens",
        "accesstoken",
        "refreshtoken",
        "ticket",
        "tickets",
        "secrets",
        "passwords",
        "cookies",
        "pin",
        "otp",
        "jwt",
        "authorization",
        "cookie",
        "session",
    }
)
# Domain fields whose names contain a sensitive word but whose values are not secrets.
_NOT_SENSITIVE: Final = frozenset(
    {
        "show_masked_phone",
        "masked_phone",
        "phone_mask",
        "phone_masked",
        "leader_phone_mask",
        "free_token",
        "free_tokens",
        "free_token_id",
        "use_free_token",
        "next_page_token",
        "session_id",  # an auth_sessions id (opaque, server-side): needed to correlate reuse alerts
    }
)
# Never rewrite the SDK's own random ids: a scrubbed `event_id` breaks the envelope.
_PASSTHROUGH_KEYS: Final = frozenset(
    {"event_id", "trace_id", "span_id", "parent_span_id", "release", "dist", "check_in_id"}
)

_CAMEL: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SEPARATORS: Final = re.compile(r"[-.\s]+")

# +251 / 00251 / 251 (optionally "(0)") or a leading 0, then 7|9 and 8 more digits, allowing one space,
# dot or dash between digits. Not glued to letters or digits on either side (hex ids, trade numbers).
MSISDN_RE: Final = re.compile(
    r"(?<![0-9A-Za-z])(?:(?:\+|00)?251[ .-]?(?:\(0\)[ .-]?)?|0)[79](?:[ .-]?[0-9]){8}(?![0-9A-Za-z])"
)
# `name=value` at the start of a query string or after ?, & or ;, where the name mentions a secret
# (or is exactly `code`, the usual OAuth auth-code parameter, or exactly `q`: a search box's free text,
# where people type phone numbers in any spelling the phone pattern may miss: B23a security review MINOR 3).
_QUERY_SECRET: Final = re.compile(
    r"(?i)((?:^|[?&;])(?:[a-z0-9_.-]*(?:token|ticket|secret|password|jwt|msisdn|phone"
    r"|auth_?code|api_?key|private_?key|access_?key)[a-z0-9_.-]*|code|q)=)[^&#\s\"'<>]*"
)


def normalise_key(key: str) -> str:
    return _SEPARATORS.sub("_", _CAMEL.sub("_", key)).lower()


def is_sensitive_key(key: object) -> bool:
    if not isinstance(key, str):
        return False
    k = normalise_key(key)
    if k in _NOT_SENSITIVE:
        return False
    if any(k == c or k.endswith("_" + c) for c in _SENSITIVE_KEYS):  # x_api_key, merchant_private_key
        return True
    return not _SENSITIVE_PARTS.isdisjoint(k.split("_"))


def scrub_text(text: str) -> str:
    return _QUERY_SECRET.sub(rf"\1{REDACTED}", MSISDN_RE.sub(REDACTED, text))


def scrub(value: Any) -> Any:
    """A copy of `value` with phone numbers, URL secrets and sensitive-key values redacted (deep)."""
    if value is None or isinstance(value, bool | float):
        return value
    if isinstance(value, int):
        return REDACTED if MSISDN_RE.fullmatch(str(value)) else value
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, Mapping):
        return {k: scrub_field(k, v) for k, v in value.items()}
    if isinstance(value, tuple) and hasattr(value, "_fields"):  # namedtuple, e.g. urlparse(...)
        make: Any = type(value)._make  # type: ignore[attr-defined]  # NamedTuple classmethod
        return make(scrub(v) for v in value)
    if isinstance(value, list | tuple):
        return type(value)(scrub(v) for v in value)
    if isinstance(value, set | frozenset):
        return [scrub(v) for v in value]  # rendered as a list; sets aren't JSON anyway
    if isinstance(value, bytes | bytearray):
        return scrub_text(bytes(value).decode("utf-8", errors="replace"))
    return scrub_text(repr(value))  # dataclasses, exceptions, …: what the renderer would print


# B07 security review: text that is public (a pause / cancel reason) or kept for good (the hash-chained
# audit log). After NFKC (full-width digits and "＠" count), 7+ digits with up to 3 non-letters between each
# one are a phone number in any spelling (commas, stars, runs of spaces); "(at)" and links count as contacts.
_DIGITS_WITH_GAPS: Final = re.compile(r"\d(?:[\W_]{0,3}\d){6,}")
_SPELLED_AT: Final = re.compile(r"[(\[{]\s*at\s*[)\]}]", re.IGNORECASE)
_LINK: Final = re.compile(r"://|\bwww\.", re.IGNORECASE)


def public_text_problem(value: str) -> str | None:
    """What makes `value` unfit for a public or permanent record, or None: control or format characters
    (NUL, bidi overrides; a newline is fine), a phone number or another long run of digits, an email (also
    spelled "(at)"), a link, or anything `scrub` would redact."""
    text = unicodedata.normalize("NFKC", value)
    if any(unicodedata.category(c) in ("Cc", "Cf") and c != "\n" for c in text):
        return "control or formatting characters"
    if _DIGITS_WITH_GAPS.search(re.sub(r"\s+", " ", text)):
        return "a phone number or another long run of digits"
    if "@" in text or _SPELLED_AT.search(text):
        return "an email address"
    if _LINK.search(text):
        return "a link"
    if scrub({"v": text}) != {"v": text}:
        return "personal data"
    return None


def scrub_field(key: object, value: Any) -> Any:
    """One `key: value` pair: a sensitive key hides text and containers; numbers and flags stay."""
    if key in _PASSTHROUGH_KEYS and isinstance(value, str):
        return value
    if is_sensitive_key(key) and not (value is None or isinstance(value, bool | int | float)):
        return REDACTED
    return scrub(value)
