"""B10 adapters: the SMS sink and the gateway placeholder (plan D10), the push mock and `NoPush`. Errors carry
fixed messages: never the number, the open id or the text (rule 11)."""

from __future__ import annotations

import httpx
import pytest

import tools.sms_sink as sink
from app.adapters.push import build_push
from app.adapters.push.mock import MockPush, NoPush
from app.adapters.sms import build_sms
from app.adapters.sms.gateway import GatewaySms
from app.adapters.sms.sink import SinkSms
from app.shared.config import Settings
from app.shared.ports import PushPort, PushUnavailable, SmsPort, SmsUnavailable

NUMBER = "+251911223344"
TEXT = "Galaxy A17 drop starts in 15 min."


def _sink_adapter() -> SinkSms:
    sink.clear()
    return SinkSms("http://sink", timeout_s=1.0, transport=httpx.ASGITransport(app=sink.app))


def _failing(handler: object) -> httpx.MockTransport:
    return httpx.MockTransport(handler)  # type: ignore[arg-type]


async def test_sink_stores_the_message() -> None:
    sms = _sink_adapter()
    assert isinstance(sms, SmsPort)
    ref = await sms.send_sms(NUMBER, TEXT, purpose="REMINDER_15M", locale="en")
    assert ref == "sink-1"
    assert list(sink._messages) == [{"to": NUMBER, "text": TEXT, "locale": "en", "purpose": "REMINDER_15M"}]
    await sms.aclose()


def _refused(request: httpx.Request) -> httpx.Response:
    return httpx.Response(503, text=f"refused {NUMBER}")


def _not_json(request: httpx.Request) -> httpx.Response:
    return httpx.Response(202, text="queued")


def _down(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(f"cannot reach {NUMBER}")


def _read_timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout(f"no answer for {NUMBER}")


@pytest.mark.parametrize(
    ("handler", "maybe_sent"),
    [(_refused, False), (_not_json, True), (_down, False), (_read_timeout, True)],
)
async def test_sink_failures_are_sms_unavailable_without_pii(handler: object, maybe_sent: bool) -> None:
    """B16 (security review MINOR 2): `maybe_sent` says whether the sink may have taken it anyway."""
    sms = SinkSms("http://sink", timeout_s=1.0, transport=_failing(handler))
    with pytest.raises(SmsUnavailable) as caught:
        await sms.send_sms(NUMBER, TEXT, purpose="REMINDER_15M", locale="en")
    assert caught.value.maybe_sent is maybe_sent
    assert NUMBER not in str(caught.value) and TEXT not in str(caught.value)
    assert caught.value.__cause__ is None or NUMBER not in str(caught.value.__cause__)
    await sms.aclose()


async def test_gateway_placeholder_fails_closed() -> None:
    gateway = GatewaySms()
    assert isinstance(gateway, SmsPort)
    with pytest.raises(SmsUnavailable, match="no SMS gateway") as caught:
        await gateway.send_sms(NUMBER, TEXT, purpose="RESULT_WON", locale="am")
    assert caught.value.maybe_sent is False  # surely not sent: a login code is voided
    await gateway.aclose()


async def test_no_push_is_unavailable() -> None:
    push = NoPush()
    assert isinstance(push, PushPort) and push.available is False
    with pytest.raises(PushUnavailable):
        await push.push("open-1", "DROP", TEXT)
    await push.aclose()


async def test_mock_push_records_and_posts_to_the_sink() -> None:
    sink.clear()
    push = MockPush("http://sink", transport=httpx.ASGITransport(app=sink.app))
    assert push.available is True
    assert await push.push("open-1", "DROP", TEXT, deep_link=None) == "push-1"
    assert [p.open_id for p in push.sent] == ["open-1"]
    assert list(sink._pushes) == [{"to": "open-1", "title": "DROP", "body": TEXT, "deepLink": None}]
    await push.aclose()


async def test_mock_push_sink_down_is_push_unavailable() -> None:
    push = MockPush("http://sink", transport=_failing(_down))
    with pytest.raises(PushUnavailable):
        await push.push("open-1", "DROP", TEXT)
    assert list(push.sent) == []
    await push.aclose()


def test_builders_follow_the_settings() -> None:
    assert isinstance(build_sms(Settings(_env_file=None, sms_mode="sink")), SinkSms)
    assert isinstance(build_sms(Settings(_env_file=None, sms_mode="gateway")), GatewaySms)
    assert isinstance(build_push(Settings(_env_file=None)), NoPush)  # the default: no push channel
    assert isinstance(build_push(Settings(_env_file=None, push_mode="mock")), MockPush)
