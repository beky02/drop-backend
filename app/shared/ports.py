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
NotifyKind = Literal["PAYMENT"]  # DROP makes no refunds, so telebirr has none to report to us (ADR-016)
SettlementKind = Literal["PAYMENT", "REFUND"]  # a REFUND row is telebirr's own doing: always a finance case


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
class SettlementRow:
    kind: SettlementKind
    subject_id: uuid.UUID  # our merch order id, for a REFUND too (docs/telebirr.md Q4): the hold needs it
    amount_santim: int
    trade_no: str | None


@dataclass(frozen=True, slots=True)
class SettlementReport:
    day: date  # an Addis Ababa calendar day
    rows: tuple[SettlementRow, ...]
    evidence: Mapping[str, str] = field(default_factory=dict, repr=False, compare=False)
    bad_rows: tuple[int, ...] = ()  # their places in the report: they don't discard the day
    bad_refunds: tuple[uuid.UUID, ...] = ()  # the orders that bad rows which say REFUND name


@dataclass(frozen=True, slots=True)
class NotifyEvent:
    """A verified telebirr callback. `fields` is the signed body (store it raw in `payment_events`)."""

    kind: NotifyKind
    merch_order_id: uuid.UUID
    state: OrderState
    amount_santim: int
    trade_no: str | None
    fields: Mapping[str, str] = field(repr=False)
    notified_at: datetime | None = None  # None: undated or unreadable, so never fresh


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


class TelebirrReportUnreadable(TelebirrError):  # noqa: N818
    """The settlement report is signed for that day, but its rows can't be read. `evidence`: store it."""

    def __init__(self, message: str, evidence: Mapping[str, str]) -> None:
        super().__init__(message)
        self.evidence = dict(evidence)


class InvalidNotifySignature(TelebirrError):  # noqa: N818
    """A callback that does not verify. Store it with `signature_valid=false`."""


class SignedButMalformed(InvalidNotifySignature):
    """telebirr signed it, but we can't use it. Store it with `signature_valid=true`; don't apply it.
    `refunded_order`: the order it says telebirr refunded from its side (ADR-016)."""

    def __init__(
        self, message: str, fields: Mapping[str, str], refunded_order: uuid.UUID | None = None
    ) -> None:
        super().__init__(message)
        self.fields = dict(fields)
        self.refunded_order = refunded_order


# ---------------------------------------------------------------- ports
@runtime_checkable
class TelebirrPort(Protocol):
    """Money only comes in: there is deliberately no way to pay out through this port (ADR-016)."""

    async def exchange_auth_code(self, auth_code: str) -> TelebirrIdentity: ...

    async def create_order(self, request: CreateOrderRequest) -> OrderPayload: ...

    async def query_order(self, merch_order_id: uuid.UUID) -> OrderStatus: ...

    async def fetch_settlement(self, day: date) -> SettlementReport: ...

    def verify_notify(self, body: bytes) -> NotifyEvent:
        """Verify and parse a callback body. Raises `InvalidNotifySignature`. Pure CPU, no I/O."""
        ...

    async def aclose(self) -> None: ...


class SmsUnavailable(Exception):  # noqa: N818 - reads better at call sites than ...Error
    """The SMS could not be handed to the provider (down, timed out, refused, or over the hourly budget).
    Fixed message, never the number or the text. `maybe_sent` (B16, security review MINOR 2): the provider may
    have taken it anyway (a timeout after the request went out, a 5xx, an answer it can't read); False means
    it surely wasn't sent (never reached, refused, or the budget spent before any request). `retry_after_s`
    (B16b): when sending can work again, if the adapter knows (the hourly budget's window)."""

    def __init__(self, message: str, *, maybe_sent: bool = False, retry_after_s: int | None = None) -> None:
        super().__init__(message)
        self.maybe_sent = maybe_sent
        self.retry_after_s = retry_after_s


class PushUnavailable(Exception):  # noqa: N818
    """The push could not be handed over (no push channel, or it failed). Safe to retry."""


@runtime_checkable
class SmsPort(Protocol):
    """The SMS provider (B10; B16b: AfroMessage, ADR-018 D2, swappable here). `purpose` is a code for the
    outbound log (the notice kind, or `core.otp.SMS_PURPOSE` for a login code, which the hourly budget counts
    apart), never the text; `locale` is the message's language. Returns the provider's message id. Raises
    `SmsUnavailable`. The number and the text never reach a log or an exception."""

    async def send_sms(self, msisdn: str, text: str, *, purpose: str, locale: str) -> str: ...

    async def aclose(self) -> None: ...


@runtime_checkable
class PushPort(Protocol):
    """telebirr mini-app notifications, if offered to merchants (TDD §2.4, docs/telebirr.md Q6; B10). Raises
    `PushUnavailable`. `available` is False when there is no push channel: then no push is queued at all."""

    available: bool

    async def push(self, open_id: str, title: str, body: str, *, deep_link: str | None = None) -> str: ...

    async def aclose(self) -> None: ...


def get_telebirr(conn: HTTPConnection) -> TelebirrPort:
    """FastAPI dependency: the adapter the entrypoint wired (`app.state.telebirr`)."""
    port = getattr(conn.app.state, "telebirr", None)
    if not isinstance(port, TelebirrPort):
        raise RuntimeError("app.state.telebirr is not set (create_app lifespan not run?)")
    return port


def get_sms(conn: HTTPConnection) -> SmsPort:
    """FastAPI dependency (B16): the SMS adapter the API entrypoint wired (`app.state.sms`) for login codes.
    The plain code goes from the request straight to it, never into the outbox or a job (ADR-018 D3)."""
    port = getattr(conn.app.state, "sms", None)
    if not isinstance(port, SmsPort):
        raise RuntimeError("app.state.sms is not set (create_app lifespan not run?)")
    return port
