"""Phone privacy (TDD §8.2). Other users never see a full MSISDN; the mask is opt-in (`show_masked_phone`)."""

from __future__ import annotations

import re
from typing import Final

# E.164 Ethiopian mobile: +251, then 9 national digits starting 9 (Ethio Telecom) or 7 (Safaricom).
_MOBILE: Final = re.compile(r"\+251([79])[0-9]{6}([0-9]{2})")
# What telebirr may hand us: 251…, +251…, 00251…, 0… or the bare 9 national digits. ASCII digits only.
_RAW_MOBILE: Final = re.compile(r"(?:\+251|00251|251|0)?([79][0-9]{8})")


def normalize_msisdn(raw: str) -> str:
    """telebirr's MSISDN → E.164 `+2519XXXXXXXX` / `+2517XXXXXXXX` (B04 login stores only this form).

    Surrounding whitespace is ignored; anything else that isn't an Ethiopian mobile number raises ValueError
    with a fixed message (the input is never echoed: it is PII).
    """
    m = _RAW_MOBILE.fullmatch(raw.strip()) if type(raw) is str else None
    if m is None:
        raise ValueError("msisdn is not an Ethiopian mobile number")
    return "+251" + m.group(1)


def mask_msisdn(msisdn: str) -> str:
    """`+251912345142` → `+251 9•• ••• •42` (first national digit and last two only).

    For the owner's own number (`/me` `phoneMasked`). Anything shown to *other* users goes through
    `public_phone_mask`, which applies the opt-in. Input that isn't E.164 raises ValueError with a fixed
    message: it never falls back to showing the input and never puts it in the exception.
    """
    m = _MOBILE.fullmatch(msisdn) if type(msisdn) is str else None
    if m is None:
        raise ValueError("msisdn is not an E.164 Ethiopian mobile number")
    first, last_two = m.groups()
    return f"+251 {first}•• ••• •{last_two}"


def own_phone_mask(msisdn: str) -> str:
    """`+251912345642` → `+251 9•• ••• 642` (first national digit and last three: O15, "your own screens show
    the last 3"; B22d).

    For the owner's own screens only (`/me` `phoneMaskedOwn`): never for anything another user sees, which is
    `public_phone_mask` (two digits, opt-in). Input that isn't E.164 raises ValueError with `mask_msisdn`'s
    fixed message: it never shows the input and never puts it in the exception.
    """
    m = _MOBILE.fullmatch(msisdn) if type(msisdn) is str else None
    if m is None:
        raise ValueError("msisdn is not an E.164 Ethiopian mobile number")
    return f"+251 {m.group(1)}•• ••• {msisdn[-3:]}"


def public_phone_mask(msisdn: str, *, show_masked_phone: bool) -> str | None:
    """What other users may see: the mask if the owner opted in, otherwise None ("number hidden").

    Fails closed: only the bool `True` opts in (a cached `"false"` string or `1` does not), and a stored
    number that isn't E.164 is shown as hidden rather than breaking the feed for every viewer (B04
    normalises numbers at login).
    """
    if show_masked_phone is not True:
        return None
    try:
        return mask_msisdn(msisdn)
    except ValueError:
        return None
