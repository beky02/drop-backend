"""Money is integer santim (1 ETB = 100 santim). Never float, never Decimal (CLAUDE.md rule 1)."""

from __future__ import annotations

from typing import Final, NewType

Santim = NewType("Santim", int)

SANTIM_PER_ETB: Final = 100


def require_int(value: object, name: str) -> int:
    """Return `value` if it is exactly an `int`; raise TypeError otherwise.

    `Santim` is a NewType, so nothing checks it at runtime. Core functions call this on every money,
    time and index argument, because untyped callers (asyncpg `Record`s, `SUM(bigint)` → `Decimal`,
    JSON, a `/ 100` somewhere) can hand over a float, a Decimal or a bool and mypy would not notice.
    `type(...) is int` also rejects `bool`, which is an `int` subclass.
    """
    if type(value) is not int:
        raise TypeError(f"{name} must be int, got {type(value).__name__}")
    return value


def etb(n: int) -> Santim:
    """Whole ETB → santim: `etb(10) == 1000`."""
    return Santim(require_int(n, "n") * SANTIM_PER_ETB)


def format_etb(santim: Santim) -> str:
    """`125000 → "ETB 1,250"`, `1250 → "ETB 12.50"`, `-500 → "-ETB 5"`. For backend text (SMS, CSV)."""
    value = require_int(santim, "santim")
    whole, frac = divmod(abs(value), SANTIM_PER_ETB)
    sign = "-" if value < 0 else ""
    cents = f".{frac:02d}" if frac else ""
    return f"{sign}ETB {whole:,}{cents}"


# PRD §6: "Maximum DROP balance: ETB 1,000". New money (top-ups, test credits, admin credits) may not push a
# balance above it. Refunds and reversals may, up to the hard ceiling (B03 plan K1); the DB CHECK on
# `wallets.balance_santim` enforces the ceiling as a backstop.
BALANCE_CAP_SANTIM: Final = Santim(100_000)
BALANCE_HARD_CEILING_SANTIM: Final = Santim(200_000)
