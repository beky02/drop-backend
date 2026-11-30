"""B16b: the AfroMessage adapter (`app/adapters/sms/afromessage.py`) and the global hourly budget
(`app/adapters/sms/budget.py`), against `httpx.MockTransport` only: nothing here reaches AfroMessage.

What AfroMessage answers is the docs' word (plan §1); the adapter's reading of every other answer is the table
in criterion 2. Timeouts are raised by the transport, and the clocks are injected: no real-clock wait (B13a).
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from structlog.testing import capture_logs

from app.adapters.sms import build_sms
from app.adapters.sms.afromessage import (
    STATUS_BLOCK_S,
    STATUS_PER_MINUTE,
    AfroMessageSms,
    SmsDelivery,
    SmsStatusUnavailable,
    afromessage_from_settings,
)
from app.adapters.sms.budget import SmsBudget, budget_kind
from app.core.otp import SMS_PURPOSE
from app.shared.config import Settings
from app.shared.ports import SmsPort, SmsUnavailable
from app.shared.ratelimit import RateLimiter

NUMBER = "+251911223344"
CODE = "482913"
TEXT = f"Your DROP code is {CODE}\n\n@drop.et #{CODE}"
TOKEN = "tok-Secret-9f8e7d"
BASE = "https://api.afromessage.test"
SENT = {"acknowledge": "success", "response": {"status": "Send", "message_id": "abc-123", "message": TEXT}}

Handler = Callable[[httpx.Request], httpx.Response]


class Recorder:
    """A mock AfroMessage: answers with `handler` and keeps every request it got."""

    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=SENT)


def _adapter(
    handler: Handler | Recorder = _ok,
    *,
    budget: SmsBudget | None = None,
    clock: Clock | None = None,
    sender: str = "",
    identifier: str = "",
) -> tuple[AfroMessageSms, Recorder]:
    recorder = handler if isinstance(handler, Recorder) else Recorder(handler)
    sms = AfroMessageSms(
        base_url=BASE,
        token=TOKEN,
        sender=sender,
        identifier=identifier,
        timeout_s=1.0,
        budget=budget,
        transport=recorder.transport,
        clock=clock or Clock(),
    )
    return sms, recorder


async def _send(sms: AfroMessageSms, purpose: str = SMS_PURPOSE) -> str:
    return await sms.send_sms(NUMBER, TEXT, purpose=purpose, locale="en")


# ---------------------------------------------------------------- criterion 1: the send
async def test_send_posts_json_with_the_bearer_token() -> None:
    sms, mock = _adapter()
    assert isinstance(sms, SmsPort)
    assert await _send(sms) == "afromessage:abc-123"
    (request,) = mock.requests
    assert request.method == "POST"
    assert str(request.url) == f"{BASE}/api/send"  # no query: nothing personal in a URL
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    assert request.headers["content-type"] == "application/json"
    assert json.loads(request.content) == {"to": NUMBER, "message": TEXT}
    await sms.aclose()


async def test_sender_and_identifier_only_when_set() -> None:
    sms, mock = _adapter(sender="DROP", identifier="e80ad9d8-adf3-463f-80f4-7c4b39f7f164")
    await _send(sms, purpose="REMINDER_15M")
    body = json.loads(mock.requests[0].content)
    assert body == {
        "to": NUMBER,
        "message": TEXT,
        "sender": "DROP",
        "from": "e80ad9d8-adf3-463f-80f4-7c4b39f7f164",
    }
    assert "callback" not in body and "template" not in body  # B16f: no callback
    await sms.aclose()


@pytest.mark.parametrize("sender", ["AfroMessage", "afromessage", "AFROMESSAGE"])
async def test_the_default_sender_is_left_out(sender: str) -> None:
    """The owner's test setting (30 Nov 2026): `AfroMessage` is AfroMessage's default sender, which its docs
    describe as no `sender` at all."""
    sms, mock = _adapter(sender=sender)
    await _send(sms)
    assert json.loads(mock.requests[0].content) == {"to": NUMBER, "message": TEXT}
    await sms.aclose()


async def test_a_numeric_message_id_is_kept() -> None:
    def numeric(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"acknowledge": "success", "response": {"message_id": 42}})

    sms, _ = _adapter(numeric)
    assert await _send(sms) == "afromessage:42"
    await sms.aclose()


# ---------------------------------------------------------------- criterion 2: maybe_sent
def _status(code: int, body: Any = None) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        if body is None:
            return httpx.Response(code, text=f"{code} for {NUMBER}: {TEXT}")
        return httpx.Response(code, json=body)

    return handler


def _raises(exc: Exception) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc

    return handler


ECHO = {"acknowledge": "error", "response": {"errors": [f"bad {NUMBER}"], "message": TEXT, "to": NUMBER}}


@pytest.mark.parametrize(
    ("handler", "maybe_sent"),
    [
        pytest.param(_status(200, ECHO), False, id="acknowledge-error"),
        pytest.param(_status(200, {**SENT, "acknowledge": "failed"}), False, id="acknowledge-failed"),
        pytest.param(_status(200, {**SENT, "acknowledge": " Failure "}), False, id="acknowledge-failure"),
        pytest.param(_status(200, {**SENT, "acknowledge": "fail"}), False, id="acknowledge-fail"),
        pytest.param(_status(200, {**SENT, "acknowledge": "queued"}), True, id="acknowledge-unknown-word"),
        pytest.param(_status(200, {**SENT, "acknowledge": "Success!"}), True, id="acknowledge-near-success"),
        pytest.param(_status(400, ECHO), False, id="400"),
        pytest.param(_status(401), False, id="401-bad-token"),
        pytest.param(_status(403), False, id="403"),
        pytest.param(_status(422, ECHO), False, id="422"),
        pytest.param(_status(429), False, id="429"),
        pytest.param(_status(302), False, id="redirect-not-followed"),
        pytest.param(_raises(httpx.ConnectError(f"no route to {NUMBER}")), False, id="connect-error"),
        pytest.param(_raises(httpx.ConnectTimeout("connect")), False, id="connect-timeout"),
        pytest.param(_raises(httpx.PoolTimeout("pool")), False, id="pool-timeout"),
        pytest.param(_raises(httpx.ReadTimeout(f"no answer for {NUMBER}")), True, id="read-timeout"),
        pytest.param(_raises(httpx.WriteTimeout("write")), True, id="write-timeout"),
        pytest.param(_raises(httpx.RemoteProtocolError("dropped")), True, id="dropped"),
        pytest.param(_raises(TimeoutError()), True, id="total-deadline"),
        pytest.param(_status(500, ECHO), True, id="500"),
        pytest.param(_status(503), True, id="503"),
        pytest.param(_status(200), True, id="2xx-not-json"),
        pytest.param(_status(200, [SENT]), True, id="2xx-not-an-object"),
        pytest.param(_status(200, {"response": SENT["response"]}), True, id="2xx-no-acknowledge"),
        pytest.param(_status(200, {"acknowledge": None}), True, id="2xx-acknowledge-null"),
        pytest.param(_status(200, {"acknowledge": "success"}), True, id="success-no-response"),
        pytest.param(
            _status(200, {"acknowledge": "success", "response": {"message_id": ""}}),
            True,
            id="success-empty-id",
        ),
        pytest.param(
            _status(200, {"acknowledge": "success", "response": {"message_id": f"id {NUMBER}"}}),
            True,
            id="success-odd-id",
        ),
        pytest.param(
            _status(200, {"acknowledge": "success", "response": {"message_id": True}}),
            True,
            id="success-bool-id",
        ),
    ],
)
async def test_failures_map_to_maybe_sent(handler: Handler, maybe_sent: bool) -> None:
    """B16 security review MINOR 2: refused or never reached → False (the code is voided); anything that may
    have gone out → True (it stays live and counted)."""
    sms, _ = _adapter(handler)
    with pytest.raises(SmsUnavailable) as caught:
        await _send(sms)
    assert caught.value.maybe_sent is maybe_sent
    await sms.aclose()


# ---------------------------------------------------------------- criterion 3: nothing personal leaves
SECRETS = (NUMBER, NUMBER.removeprefix("+"), CODE, TOKEN)


def _clean(value: object) -> bool:
    text = repr(value)
    return not any(secret in text for secret in SECRETS)


@pytest.mark.parametrize(
    "handler",
    [
        _status(400, ECHO),
        _status(200, ECHO),
        _status(500, ECHO),
        _status(200),
        _raises(httpx.ConnectError(f"no route to {NUMBER} {TOKEN}")),
        _raises(httpx.ReadTimeout(f"no answer for {NUMBER}")),
    ],
)
async def test_failures_carry_nothing_personal(handler: Handler) -> None:
    sms, _ = _adapter(handler)
    with pytest.raises(SmsUnavailable) as caught:
        await _send(sms)
    exc = caught.value
    assert _clean(str(exc)) and _clean(exc.args)
    # no httpx exception (it holds the request) is chained or shown as the context
    assert exc.__cause__ is None and exc.__context__ is None  # not even kept (review NIT 1)
    await sms.aclose()


async def test_logs_carry_nothing_personal() -> None:
    with capture_logs() as logs:
        for handler in (_ok, _status(401, ECHO), _status(500, ECHO), _raises(httpx.ReadTimeout(NUMBER))):
            sms, _ = _adapter(handler)
            with contextlib.suppress(SmsUnavailable):
                await _send(sms)
            await sms.aclose()
    assert logs, "the failures log a warning each"
    assert all(_clean(entry) for entry in logs)
    failed = [e for e in logs if e["event"] == "sms.afromessage_failed"]
    assert [(e["reason"], e["http_status"], e["maybe_sent"]) for e in failed] == [
        ("REFUSED", 401, False),
        ("SERVER_ERROR", 500, True),
        ("NO_ANSWER", None, True),
    ]
    assert {e["purpose"] for e in failed} == {SMS_PURPOSE}


async def test_repr_hides_the_token() -> None:
    sms, _ = _adapter()
    assert TOKEN not in repr(sms) and TOKEN not in str(sms)
    await sms.aclose()


def test_an_empty_token_is_refused() -> None:
    with pytest.raises(ValueError, match="token"):
        AfroMessageSms(base_url=BASE, token="", timeout_s=1.0, budget=None)


# ---------------------------------------------------------------- criterion 4: the budget
def _budget(
    clock: Clock, *, login: int = 1, notices: int = 1, limiter: RateLimiter | None = None
) -> SmsBudget:
    return SmsBudget(
        limiter or RateLimiter(None, clock=clock), login_per_hour=login, notices_per_hour=notices
    )


def test_budget_kind_reads_the_purpose() -> None:
    assert budget_kind(SMS_PURPOSE) == "login"
    assert {budget_kind(p) for p in ("REMINDER_15M", "RESULT_WON", "SMS_TEST", "")} == {"notices"}


async def test_budget_refuses_before_any_request() -> None:
    clock = Clock()
    sms, mock = _adapter(budget=_budget(clock, login=2))
    await _send(sms)
    await _send(sms)
    with pytest.raises(SmsUnavailable, match="budget") as caught:
        await _send(sms)
    assert caught.value.maybe_sent is False  # surely not sent: a login code is voided and uncounted
    assert caught.value.retry_after_s == 3600  # the 503's Retry-After: the window's rest (review m2)
    assert len(mock.requests) == 2  # the third never left
    clock.now += 3600  # a new hour, a new window
    assert await _send(sms) == "afromessage:abc-123"
    await sms.aclose()


async def test_budget_classes_are_separate() -> None:
    """A reminder burst never locks the login out, and code requests never eat the reminders."""
    clock = Clock()
    sms, mock = _adapter(budget=_budget(clock, login=1, notices=2))
    await _send(sms, purpose="REMINDER_15M")
    await _send(sms, purpose="RESULT_WON")
    with pytest.raises(SmsUnavailable):
        await _send(sms, purpose="REMINDER_15M")
    await _send(sms)  # the login window is untouched
    with pytest.raises(SmsUnavailable):
        await _send(sms)
    assert len(mock.requests) == 3
    await sms.aclose()


async def test_budget_is_one_window_for_every_sender() -> None:
    """Two adapters on one limiter (two processes on one Redis) share the window: the subject is global."""
    clock = Clock()
    limiter = RateLimiter(None, clock=clock)
    first, _ = _adapter(budget=_budget(clock, login=1, limiter=limiter))
    second, mock = _adapter(budget=_budget(clock, login=1, limiter=limiter))
    await _send(first)
    with pytest.raises(SmsUnavailable):
        await _send(second)
    assert mock.requests == []
    await first.aclose()
    await second.aclose()


@pytest.mark.parametrize(
    ("handler", "given_back"),
    [
        pytest.param(_raises(httpx.ConnectError("down")), True, id="unreachable"),
        pytest.param(_status(401), True, id="refused-401"),
        pytest.param(_status(200, ECHO), True, id="refused-acknowledge"),
        pytest.param(_raises(httpx.ReadTimeout("slow")), False, id="no-answer"),
        pytest.param(_status(500), False, id="server-error"),
        pytest.param(_status(200), False, id="unclear"),
    ],
)
async def test_a_send_that_surely_never_went_out_is_given_back(handler: Handler, given_back: bool) -> None:
    """Review m2: AfroMessage down (or refusing) spends nothing; a send that may have gone out does."""
    clock = Clock()
    sms, _ = _adapter(handler, budget=_budget(clock, login=1))
    with pytest.raises(SmsUnavailable, match="AfroMessage"):
        await _send(sms)
    if given_back:
        with pytest.raises(SmsUnavailable, match="AfroMessage"):  # the slot came back: AfroMessage again
            await _send(sms)
    else:
        with pytest.raises(SmsUnavailable, match="budget"):
            await _send(sms)
    await sms.aclose()


async def test_budget_warns_once_per_spell(monkeypatch: pytest.MonkeyPatch) -> None:
    """One log line and one Sentry message per spell (review M1: a spent login window means nobody gets a
    code), with no number."""
    alerts: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "app.adapters.sms.budget.sentry_sdk.capture_message",
        lambda message, level: alerts.append((message, level)),
    )
    clock = Clock()
    sms, _ = _adapter(budget=_budget(clock, login=1))
    with capture_logs() as logs:
        await _send(sms)
        for _ in range(3):
            with pytest.raises(SmsUnavailable):
                await _send(sms)
        clock.now += 3600
        await _send(sms)
        with pytest.raises(SmsUnavailable):
            await _send(sms)
    spent = [e for e in logs if e["event"] == "sms.budget_spent"]
    assert [e["budget"] for e in spent] == ["login", "login"]  # once per spell, not per refusal
    assert alerts == [("sms budget spent: login", "warning")] * 2
    assert all(_clean(e) for e in logs)
    await sms.aclose()


# ---------------------------------------------------------------- criterion 5: the status lookup
STATUS = {
    "messageId": "abc-123",
    "cost": "0.1725",
    "parts": 1,
    "status": "DELIVRD",
    "description": "Delivered",
}


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (STATUS, SmsDelivery("DELIVRD", 1)),
        ({"acknowledge": "success", "response": {**STATUS, "status": "UNDELIV"}}, SmsDelivery("UNDELIV", 1)),
        ({**STATUS, "parts": "2"}, SmsDelivery("DELIVRD", 2)),
        ({"status": "PENDING"}, SmsDelivery("PENDING", None)),
        ({**STATUS, "parts": -1}, SmsDelivery("DELIVRD", None)),
    ],
)
async def test_status_lookup_reads_the_answer(body: dict[str, Any], expected: SmsDelivery) -> None:
    sms, mock = _adapter(_status(200, body))
    assert await sms.delivery_status("afromessage:abc-123") == expected
    (request,) = mock.requests
    assert request.method == "GET" and request.url.path == "/api/status"
    assert dict(request.url.params) == {"id": "abc-123"}
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    assert await sms.delivery_status("abc-123") == expected  # the bare id works too
    await sms.aclose()


async def test_status_lookup_stays_under_the_limit() -> None:
    clock = Clock()
    sms, mock = _adapter(_status(200, STATUS), clock=clock)
    for _ in range(STATUS_PER_MINUTE):
        await sms.delivery_status("abc-123")
    with pytest.raises(SmsStatusUnavailable, match="too many"):
        await sms.delivery_status("abc-123")
    assert len(mock.requests) == STATUS_PER_MINUTE  # refused here, never sent to be blocked
    clock.now += 60
    await sms.delivery_status("abc-123")
    assert len(mock.requests) == STATUS_PER_MINUTE + 1
    await sms.aclose()


async def test_status_lookup_backs_off_after_429() -> None:
    clock = Clock()
    answers = iter([httpx.Response(429), httpx.Response(200, json=STATUS)])
    sms, mock = _adapter(lambda request: next(answers), clock=clock)
    with pytest.raises(SmsStatusUnavailable, match="2 minutes"):
        await sms.delivery_status("abc-123")
    clock.now += STATUS_BLOCK_S - 1
    with pytest.raises(SmsStatusUnavailable, match="paused"):
        await sms.delivery_status("abc-123")
    assert len(mock.requests) == 1
    clock.now += 1
    assert await sms.delivery_status("abc-123") == SmsDelivery("DELIVRD", 1)
    await sms.aclose()


@pytest.mark.parametrize(
    "handler",
    [
        _status(500),
        _status(401),
        _status(200),
        _status(200, {"status": f"to {NUMBER}"}),
        _status(200, {"acknowledge": "error", "response": {"status": "DELIVRD", "to": NUMBER}}),
        _raises(httpx.ConnectError(NUMBER)),
        _raises(httpx.ReadTimeout(NUMBER)),
    ],
)
async def test_status_lookup_failures_are_fixed(handler: Handler) -> None:
    sms, _ = _adapter(handler)
    with pytest.raises(SmsStatusUnavailable) as caught:
        await sms.delivery_status("abc-123")
    assert _clean(str(caught.value)) and caught.value.__cause__ is None
    await sms.aclose()


@pytest.mark.parametrize("ref", ["", "afromessage:", "a/b", "id?x=1", f"afromessage:{'x' * 129}"])
async def test_status_lookup_refuses_what_is_not_an_id(ref: str) -> None:
    sms, mock = _adapter(_status(200, STATUS))
    with pytest.raises(ValueError, match="message id"):
        await sms.delivery_status(ref)
    assert mock.requests == []
    await sms.aclose()


# ---------------------------------------------------------------- the settings → the adapter
def _afromessage_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "sms_mode": "afromessage",
        "afromessage_base_url": BASE,
        "afromessage_token": TOKEN,
        "sms_hourly_budget_login": 5,
        "sms_hourly_budget_notices": 7,
    }
    return Settings(_env_file=None, **{**values, **overrides})


async def test_from_settings_sends_with_the_settings() -> None:
    mock = Recorder(_ok)
    settings = _afromessage_settings(afromessage_sender="DROP", afromessage_identifier="short-1")
    sms = afromessage_from_settings(settings, budget=None, transport=mock.transport)
    await _send(sms)
    (request,) = mock.requests
    assert str(request.url) == f"{BASE}/api/send"
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    assert json.loads(request.content)["sender"] == "DROP"
    assert json.loads(request.content)["from"] == "short-1"
    await sms.aclose()


async def test_build_sms_takes_the_budget_from_the_settings() -> None:
    mock = Recorder(_ok)
    settings = _afromessage_settings(sms_hourly_budget_login=1, redis_url="redis://127.0.0.1:1/0")
    sms = build_sms(settings, transport=mock.transport)
    assert isinstance(sms, AfroMessageSms)
    await sms.send_sms(NUMBER, TEXT, purpose=SMS_PURPOSE, locale="en")  # Redis unreachable: memory answers
    with pytest.raises(SmsUnavailable, match="budget"):
        await sms.send_sms(NUMBER, TEXT, purpose=SMS_PURPOSE, locale="en")
    assert len(mock.requests) == 1
    await sms.aclose()
