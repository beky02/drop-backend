"""B09d (S2-1, S2-5, S2-9): a finished replay costs no database work, a copy that reads isn't suppressed by
the malformed ones before it, and only the plain spelling of the path reaches the webhook.

Starts from `docs/tasks/B09/probes/security.py.txt` (N1, N5).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import unquote

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Connection

from app.adapters.telebirr import notify as notify_parser
from tests._api import start_api, stop_api
from tests._payments import PayRig

pytestmark = pytest.mark.slow
XFAIL = pytest.mark.xfail(strict=True, reason="B09d: fixed by the next commits")

EVENTS = "SELECT count(*) FROM payment_events"


@contextmanager
def statements(pay: PayRig) -> Iterator[list[tuple[str, Any]]]:
    """Probe N1: every statement the engine sends, with the isolation level it ran under."""
    seen: list[tuple[str, Any]] = []

    def note(conn: Connection, cursor: Any, statement: str, *_: Any) -> None:
        seen.append((statement, conn.get_execution_options().get("isolation_level")))

    event.listen(pay.engine.sync_engine, "before_cursor_execute", note)
    try:
        yield seen
    finally:
        event.remove(pay.engine.sync_engine, "before_cursor_execute", note)


async def _finished(pay: PayRig, body: bytes, status: int) -> None:
    for _ in range(3):
        assert (await pay.hook(body)).status_code == status


# ---------------------------------------------------------------- criterion 1: no work for a finished replay
@XFAIL
async def test_processed_replay_runs_no_statement(pay: PayRig) -> None:
    session, user = await pay.user()
    body = await pay.pay_notify(await pay.order(session))
    await _finished(pay, body, 200)
    stored = await pay.count(EVENTS)
    with statements(pay) as seen:
        for _ in range(5):
            assert (await pay.hook(body)).status_code == 200
    assert seen == []
    assert await pay.count(EVENTS) == stored
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]


@XFAIL
@pytest.mark.parametrize("kind", ["malformed", "refund"])
async def test_refused_replay_runs_no_statement(pay: PayRig, kind: str) -> None:
    session, _ = await pay.user()
    order = await pay.order(session)
    fields = await pay.payment_fields(order, status="SOMETHING")
    if kind == "refund":
        fields |= {"notifyType": "REFUND", "status": "SUCCEEDED", "refundRequestNo": str(uuid.uuid4())}
    body = pay.signed(fields)
    await _finished(pay, body, 400)
    with statements(pay) as seen:
        for _ in range(5):
            assert (await pay.hook(body)).status_code == 400
    assert seen == []  # no lock of the message, no case insert, and no wallet lock for a refund
    assert await pay.count(EVENTS) == 3


@XFAIL
async def test_after_a_restart_one_autocommit_read(pay: PayRig) -> None:
    """Another process (a new app on the same database) knows nothing yet: one read outside a transaction."""
    session, _ = await pay.user()
    body = await pay.pay_notify(await pay.order(session))
    await _finished(pay, body, 200)
    other, lifespan = await start_api(pay.engine, pay.keys, pay.urls, None)
    try:
        with statements(pay) as seen:
            for _ in range(3):
                answer = await other.client.post(
                    "/v1/webhooks/telebirr/payment",
                    content=body,
                    headers={"content-type": "application/json"},
                )
                assert answer.status_code == 200
    finally:
        await stop_api(other, lifespan)
    assert len(seen) == 1, seen
    statement, isolation = seen[0]
    assert statement.lstrip().upper().startswith("SELECT")
    assert isolation == "AUTOCOMMIT"


# ---------------------------------------------------------------- criterion 3: a copy that reads
@XFAIL
async def test_three_malformed_copies_dont_suppress_a_parsed_one(
    pay: PayRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The parser refused the message three times (say a field it wrongly required); after its fix the same
    signed fields read, and the payment goes through from a row that reported it."""
    session, user = await pay.user()
    order = await pay.order(session)
    body = await pay.pay_notify(order)
    monkeypatch.setattr(notify_parser, "REQUIRED", (*notify_parser.REQUIRED, "parserBug"))
    await _finished(pay, body, 400)
    monkeypatch.setattr(notify_parser, "REQUIRED", notify_parser.REQUIRED[:-1])
    answer = await pay.hook(body)
    assert answer.status_code == 200, answer.text
    assert await pay.ledger(user) == [("TOPUP_CREDIT", 5000)]
    paid = (await pay.stored_order(order)).paid_event_id
    evidence = await pay.one(
        "SELECT reported_state, reported_amount_santim FROM payment_events WHERE id = :e", e=paid
    )
    assert (evidence.reported_state, evidence.reported_amount_santim) == ("PAID", 5000)
    assert await pay.count(EVENTS) == 4
    with statements(pay) as seen:
        assert (await pay.hook(body)).status_code == 200
    assert seen == []
    assert await pay.count(EVENTS) == 4


# ---------------------------------------------------------------- criterion 4: one spelling
SPELLINGS = [
    pytest.param("/v1/%77ebhooks/telebirr/payment", marks=XFAIL),
    pytest.param("/v1/webhooks%2Ftelebirr%2Fpayment", marks=XFAIL),
    pytest.param("/%76%31/%77ebhooks/telebirr/payment", marks=XFAIL),
    pytest.param("/v1/webhooks/telebirr/paymen%74", marks=XFAIL),
    "/v1/WEBHOOKS/telebirr/payment",
    "/V1/webhooks/telebirr/payment",
    "/v1/Webhooks/telebirr/payment",
    "/v1//webhooks/telebirr/payment",
    "/v1/webhooks//telebirr/payment",
    pytest.param("/v1/webhooks/telebirr/payment/", marks=XFAIL),
    "/v1/webhooks/",
]


async def _raw(pay: PayRig, raw_path: str, body: bytes) -> int:
    """Straight to the app, as uvicorn would call it: `path` is the percent-decoded `raw_path`."""
    app = pay.api.client._transport.app  # type: ignore[attr-defined]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": unquote(raw_path),
        "raw_path": raw_path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        "client": ("127.0.0.1", 123),
        "server": ("api", 80),
    }
    sent = False
    status: list[int] = []

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            status.append(message["status"])

    await app(scope, receive, send)
    return status[0]


@pytest.mark.parametrize("raw_path", SPELLINGS)
async def test_other_spellings_are_404(pay: PayRig, raw_path: str) -> None:
    session, user = await pay.user()
    body = await pay.pay_notify(await pay.order(session))
    assert await _raw(pay, raw_path, body) == 404
    assert await pay.count(EVENTS) == 0
    assert await pay.balance(user) == 0


async def test_plain_spelling_still_works(pay: PayRig) -> None:
    session, user = await pay.user()
    body = await pay.pay_notify(await pay.order(session))
    assert await _raw(pay, "/v1/webhooks/telebirr/payment", body) == 200
    assert await pay.balance(user) == 5000
