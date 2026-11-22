"""Ports: the only way modules reach adapters (telebirr, SMS, push).

Modules depend on these Protocols and DTOs; `app.entrypoints` builds the real or mock adapter (by
`TELEBIRR_MODE`) and puts it on `app.state.telebirr`; routes get it with `Depends(get_telebirr)`. Nothing
outside `app.entrypoints` imports `app.adapters` (import-linter).

Rules for every implementation:
- **No network call inside a DB transaction** (CLAUDE.md rule 3): call the port first, then open `tx()`.
- **No PII in exceptions or logs** (rule 11): error messages are fixed strings; DTO fields that hold personal
  data are excluded from `repr`.
- Money crosses the port as integer santim; adapters convert to telebirr's `"10.00"` strings.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal, Protocol, runtime_checkable

from starlette.requests import HTTPConnection

OrderState = Literal["PENDING", "PAID", "FAILED", "EXPIRED"]
RefundState = Literal["SUCCEEDED", "FAILED", "PENDING"]  # PENDING: telebirr took it and hasn't finished
NotifyKind = Literal["PAYMENT", "REFUND"]
SettlementKind = Literal["PAYMENT", "REFUND"]


# ---------------------------------------------------------------- DTOs
@dataclass(frozen=True, slots=True)
class TelebirrIdentity:
    """Who telebirr says the mini-app user is. `msisdn` is as telebirr sent it (users normalise it)."""

    open_id: str
    msisdn: str = field(repr=False)
    name: str = field(repr=False)
    kyc_level: int
    dob: date | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class CreateOrderRequest:
    merch_order_id: uuid.UUID  # = our topup_orders.id
    amount_santim: int
    title: str
    notify_url: str
    expires_at: datetime  # telebirr must not take a payment after it (docs/telebirr.md Q2)


@dataclass(frozen=True, slots=True)
class OrderPayload:
    merch_order_id: uuid.UUID
    prepay_id: str
    bridge_payload: Mapping[str, str]  # opaque; `TopupOrder.telebirrPayload` for the JS bridge


@dataclass(frozen=True, slots=True)
class OrderStatus:
    merch_order_id: uuid.UUID
    state: OrderState
    amount_santim: int
    trade_no: str | None
    paid_at: datetime | None
    # The signed answer as received: stored in `payment_events` as the order's evidence, never logged.
    evidence: Mapping[str, str] = field(default_factory=dict, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class RefundRequest:
    merch_order_id: uuid.UUID
    refund_request_id: uuid.UUID  # idempotency key at telebirr
    amount_santim: int
    reason: str
    notify_url: str = ""  # where telebirr reports a refund it finishes later


@dataclass(frozen=True, slots=True)
class RefundResult:
    refund_request_id: uuid.UUID
    state: RefundState
    refund_no: str | None
    failure_code: str | None = None  # e.g. NOT_PAID, EXCEEDS_REFUNDABLE (no personal data)
    evidence: Mapping[str, str] = field(default_factory=dict, repr=False, compare=False)  # as OrderStatus's


@dataclass(frozen=True, slots=True)
class SettlementRow:
    kind: SettlementKind
    subject_id: uuid.UUID  # the merch order id (PAYMENT) or the refund request id (REFUND)
    amount_santim: int
    trade_no: str | None


@dataclass(frozen=True, slots=True)
class SettlementReport:
    day: date  # an Addis Ababa calendar day
    rows: tuple[SettlementRow, ...]
    evidence: Mapping[str, str] = field(default_factory=dict, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class NotifyEvent:
    """A verified telebirr callback. `fields` is the signed body (store it raw in `payment_events`)."""

    kind: NotifyKind
    merch_order_id: uuid.UUID  # for a REFUND: the order being refunded
    state: OrderState | None  # PAYMENT only
    amount_santim: int
    trade_no: str | None
    fields: Mapping[str, str] = field(repr=False)
    notified_at: datetime | None = None  # None: undated or unreadable, so never fresh
    # REFUND only: which refund (two partial refunds of one order differ only here) and how it ended
    refund_request_id: uuid.UUID | None = None
    refund_state: RefundState | None = None
    refund_no: str | None = None
    failure_code: str | None = None


# ---------------------------------------------------------------- errors (fixed messages: never PII)
class TelebirrError(Exception):
    """telebirr answered something we can't use."""


class TelebirrAuthError(TelebirrError):
    """The auth code is invalid, expired or already used."""


class TelebirrUnavailable(TelebirrError):  # noqa: N818 - reads better at call sites than ...Error
    """telebirr could not be reached or answered 5xx. Safe to retry."""


class TelebirrOrderNotFound(TelebirrError):  # noqa: N818
    """telebirr has no order with this merch order id. `evidence`: its signed answer saying so (never log)."""

    def __init__(
        self, message: str = "no such order at telebirr", evidence: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.evidence = dict(evidence or {})


class InvalidNotifySignature(TelebirrError):  # noqa: N818
    """A callback that does not verify. Store it with `signature_valid=false`."""


class SignedButMalformed(InvalidNotifySignature):
    """telebirr signed it, but we can't use it. Store it with `signature_valid=true`; don't apply it."""

    def __init__(self, message: str, fields: Mapping[str, str]) -> None:
        super().__init__(message)
        self.fields = dict(fields)


# ---------------------------------------------------------------- ports
@runtime_checkable
class TelebirrPort(Protocol):
    async def exchange_auth_code(self, auth_code: str) -> TelebirrIdentity: ...

    async def create_order(self, request: CreateOrderRequest) -> OrderPayload: ...

    async def query_order(self, merch_order_id: uuid.UUID) -> OrderStatus: ...

    async def refund(self, request: RefundRequest) -> RefundResult:
        """Idempotent on `refund_request_id`. An exception means "outcome unknown", never "failed"."""
        ...

    async def fetch_settlement(self, day: date) -> SettlementReport: ...

    def verify_notify(self, body: bytes) -> NotifyEvent:
        """Verify and parse a callback body. Raises `InvalidNotifySignature`. Pure CPU, no I/O."""
        ...

    async def aclose(self) -> None: ...


@runtime_checkable
class SmsPort(Protocol):
    """Approved Ethio Telecom SMS gateway (B10). `purpose` is a code for the outbound log, never the text."""

    async def send_sms(self, msisdn: str, text: str, *, purpose: str) -> str: ...


@runtime_checkable
class PushPort(Protocol):
    """telebirr mini-app notifications, if offered to merchants (TDD §2.4; B10)."""

    async def push(self, open_id: str, title: str, body: str, *, deep_link: str | None = None) -> str: ...


def get_telebirr(conn: HTTPConnection) -> TelebirrPort:
    """FastAPI dependency: the adapter the entrypoint wired (`app.state.telebirr`)."""
    port = getattr(conn.app.state, "telebirr", None)
    if not isinstance(port, TelebirrPort):
        raise RuntimeError("app.state.telebirr is not set (create_app lifespan not run?)")
    return port
