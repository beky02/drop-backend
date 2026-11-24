"""Bid transaction timings (TDD §10.2: "lock wait time on the drops row"; B06 criterion 5).

`emit` is called **after** the transaction ends (never inside it: no I/O under the drop lock). Observers are
plain callables; none by default. Tests add one to collect numbers; B12 wires one to OpenTelemetry metrics.
An observer that raises is dropped from that call (it must never fail a bid).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from app.shared.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class BidTimings:
    """One per try of a bid (B09c: a busy wallet makes up to three tries of one request). `tx_ms`,
    `lock_wait_ms` and `hold_ms` are this try's. `request_ms` is the request's so far (B09l finding 7): a
    latency panel built on it includes a busy bidder's earlier tries and pauses (about 70 ms), one built on
    `tx_ms` doesn't."""

    outcome: str  # ACCEPTED | REJECTED | REPLAY | BUSY (B09c: the wallet was busy; that attempt rolled back)
    # the 409 code of a rejection; for BUSY, RETRY_LIMITED when the per-user bid limit refused the retry
    reason: str | None
    tx_ms: float  # BEGIN → COMMIT (or rollback) returned, lock wait included
    lock_wait_ms: float | None  # waiting for the drop row (None if the tx never got that far)
    hold_ms: float | None  # drop row held: lock acquired → COMMIT/rollback returned
    # B15: how far the DB clock was behind the drop's last bid (or its start), in ms; the bid took that time
    # instead (ADR-002). 0 when it wasn't, or when the tx never read the clock.
    clock_behind_ms: int = 0
    request_ms: float = 0.0  # B09l: the request's first try began → this try ended (pauses included)
    try_number: int = 1  # B09l: 1, 2 or 3 (BID_WALLET_RETRY_PAUSES_MS)


Observer = Callable[[BidTimings], None]
_observers: list[Observer] = []


def add_observer(observer: Observer) -> None:
    _observers.append(observer)


def remove_observer(observer: Observer) -> None:
    if observer in _observers:
        _observers.remove(observer)


def emit(timings: BidTimings) -> None:
    for observer in tuple(_observers):
        try:
            observer(timings)
        except Exception as exc:  # an observer must never fail a bid
            log.warning("bids.metrics_observer_failed", error=type(exc).__name__)
