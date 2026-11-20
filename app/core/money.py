"""Money is integer santim (1 ETB = 100 santim). Never float, never Decimal (CLAUDE.md rule 1)."""

from __future__ import annotations

from typing import Final, NewType

Santim = NewType("Santim", int)

SANTIM_PER_ETB: Final = 100


def _require_int(value: object, name: str) -> int:
    # `type(...) is int` also rejects bool (an int subclass) and int-like types from untyped callers.
    if type(value) is not int:
        raise TypeError(f"{name} must be int santim/ETB, got {type(value).__name__}")
    return value


def etb(n: int) -> Santim:
    """Whole ETB → santim: `etb(10) == 1000`."""
    return Santim(_require_int(n, "n") * SANTIM_PER_ETB)


def format_etb(santim: Santim) -> str:
    """`125000 → "ETB 1,250"`, `1250 → "ETB 12.50"`, `-500 → "-ETB 5"`. For backend text (SMS, CSV)."""
    value = _require_int(santim, "santim")
    whole, frac = divmod(abs(value), SANTIM_PER_ETB)
    sign = "-" if value < 0 else ""
    cents = f".{frac:02d}" if frac else ""
    return f"{sign}ETB {whole:,}{cents}"
