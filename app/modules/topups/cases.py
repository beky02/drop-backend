"""Finance cases (TDD §2.2, §2.3, §10.2; B09 plan D19): what the code won't decide alone, for a person.

A case is an append-only row, one per (kind, subject). The caller opens it inside its transaction and calls
`alert` **after** the commit: one log line and one Sentry message with the kind and a count. Never an id, an
amount or anything personal in either (rule 11).
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterable
from enum import StrEnum

import sentry_sdk
from sqlalchemy.ext.asyncio import AsyncConnection

from app.modules.topups import repo
from app.shared.ids import uuid7
from app.shared.logging import get_logger

log = get_logger(__name__)


class CaseKind(StrEnum):
    # payments (the subject is the order, or the id telebirr named)
    PAYMENT_UNKNOWN_ORDER = "PAYMENT_UNKNOWN_ORDER"
    PAYMENT_AMOUNT_MISMATCH = "PAYMENT_AMOUNT_MISMATCH"
    PAYMENT_TRADE_NO_REUSED = "PAYMENT_TRADE_NO_REUSED"
    PAYMENT_CONFLICT = "PAYMENT_CONFLICT"  # a second trade number for a PAID order: maybe paid twice
    PAYMENT_OVER_CAP = "PAYMENT_OVER_CAP"  # paid, waiting for room: credited by itself when it fits (ADR-016)
    PAYMENT_LATE = "PAYMENT_LATE"  # made after payableUntil, taken anyway; the code says whose time (B09e)
    QUERY_UNANSWERED = "QUERY_UNANSWERED"  # past 24 h and telebirr can't answer: it can't expire (B09b)
    # webhooks
    WEBHOOK_MALFORMED = "WEBHOOK_MALFORMED"  # signed by telebirr; the subject is derived from the body's hash
    REFUND_NOTIFIED = "REFUND_NOTIFIED"  # telebirr's signed word of a refund of its own (ADR-016)
    # settlement (plan D20)
    SETTLEMENT_UNKNOWN = "SETTLEMENT_UNKNOWN"
    SETTLEMENT_AMOUNT_MISMATCH = "SETTLEMENT_AMOUNT_MISMATCH"
    SETTLEMENT_NOT_CREDITED = "SETTLEMENT_NOT_CREDITED"
    SETTLEMENT_REFUND_UNEXPECTED = "SETTLEMENT_REFUND_UNEXPECTED"  # DROP makes no refunds (ADR-016)
    SETTLEMENT_MALFORMED = "SETTLEMENT_MALFORMED"  # a row or report we can't read; the subject is derived
    SETTLEMENT_MISSING = "SETTLEMENT_MISSING"
    SETTLEMENT_DOUBLE_MOVEMENT = "SETTLEMENT_DOUBLE_MOVEMENT"  # one payment or refund, moved more than once
    SETTLEMENT_TRADE_NO_MISMATCH = "SETTLEMENT_TRADE_NO_MISMATCH"


class Cases:
    """The cases one transaction opened, to alert on once it has committed."""

    def __init__(self) -> None:
        self._opened: list[CaseKind] = []

    async def open(
        self,
        conn: AsyncConnection,
        kind: CaseKind,
        subject_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
        amount_santim: int | None = None,
        code: str | None = None,
    ) -> None:
        created = await repo.insert_case(
            conn,
            case_id=uuid7(),
            kind=kind.value,
            subject_id=subject_id,
            user_id=user_id,
            amount=amount_santim,
            code=code,
        )
        if created:
            self._opened.append(kind)

    def alert(self) -> None:
        """Call after the commit."""
        alert(self._opened)
        self._opened = []


def alert(kinds: Iterable[CaseKind]) -> None:
    for kind, count in sorted(Counter(kinds).items()):
        log.error("finance_case", kind=kind.value, count=count)
        sentry_sdk.capture_message(f"finance case: {kind.value}={count}", level="error")
