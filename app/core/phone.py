"""Phone privacy (TDD §8.2). Other users never see a full MSISDN; the mask is opt-in (`show_masked_phone`)."""

from __future__ import annotations

import re
from typing import Final

# E.164 Ethiopian mobile: +251, then 9 national digits starting 9 (Ethio Telecom) or 7 (Safaricom).
_MOBILE: Final = re.compile(r"\+251([79])[0-9]{6}([0-9]{2})")


def mask_msisdn(msisdn: str) -> str:
    """`+251912345142` → `+251 9•• ••• •42` (first national digit and last two only).

    Anything that isn't E.164 raises ValueError with a fixed message: it never falls back to showing the
    input, and never puts the input into the exception (which could end up in a log).
    """
    m = _MOBILE.fullmatch(msisdn)
    if m is None:
        raise ValueError("msisdn is not an E.164 Ethiopian mobile number")
    first, last_two = m.groups()
    return f"+251 {first}•• ••• •{last_two}"


def public_phone_mask(msisdn: str, *, show_masked_phone: bool) -> str | None:
    """What other users may see: the mask if the owner opted in, otherwise None ("number hidden")."""
    return mask_msisdn(msisdn) if show_masked_phone else None
