"""B22d: `Me.pendingClaim`'s status is `Claim.status` not ended, the same values as `core.claims`
(contract-keeper NIT 4: a `Literal`, so the generated schema carries the enum)."""

from __future__ import annotations

from typing import get_args

from app.core.claims import CLAIM_STATUSES, FINAL_STATUSES
from app.modules.users.schemas import OpenClaimStatus


def test_open_claim_statuses_are_the_non_final_ones() -> None:
    assert list(get_args(OpenClaimStatus)) == [s for s in CLAIM_STATUSES if s not in FINAL_STATUSES]
