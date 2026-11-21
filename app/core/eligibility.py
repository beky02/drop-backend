"""18+ only (PRD §7.2; plan D1). Checked at login against the telebirr KYC data.

- A date of birth decides when telebirr gives one: under 18 → `UNDERAGE`, whatever the KYC level.
- Without one, the user self-declares on the consent screen (`isAdult: true`) **and** must be KYC Level 2 or
  higher; below that → `NEEDS_LEVEL_2`.

`today` is the Addis Ababa calendar day of the database clock (`core.limits.addis_date(db_now)`). A 29 Feb
birthday turns 18 on 1 Mar in common years (the later, safer reading).
"""

from __future__ import annotations

from datetime import date
from typing import Final, Literal

from app.core.money import require_int

MIN_AGE: Final = 18
MIN_KYC_LEVEL_WITHOUT_DOB: Final = 2

AgeGate = Literal["OK", "UNDERAGE", "NEEDS_LEVEL_2"]


def age_on(dob: date, today: date) -> int:
    """Completed years on `today` (negative for a date of birth in the future)."""
    years = today.year - dob.year
    if (today.month, today.day) < (dob.month, dob.day):
        years -= 1
    return years


def is_adult(dob: date, today: date) -> bool:
    return age_on(dob, today) >= MIN_AGE


def age_gate(dob: date | None, kyc_level: int, today: date) -> AgeGate:
    level = require_int(kyc_level, "kyc_level")
    if level < 0:
        raise ValueError("kyc_level must be >= 0")
    if dob is not None:
        return "OK" if is_adult(dob, today) else "UNDERAGE"
    return "OK" if level >= MIN_KYC_LEVEL_WITHOUT_DOB else "NEEDS_LEVEL_2"
