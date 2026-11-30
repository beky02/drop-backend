"""B16b: `make sms-test` (`tools/sms_test.py`), the owner's one real test send, against `httpx.MockTransport`
only: nothing here reaches AfroMessage. It never prints the full number or the token, and nothing goes out
without a typed `y`."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.shared.config import Settings
from tools import sms_test

NUMBER = "+251911223344"
TOKEN = "tok-Secret-9f8e7d"
SENT = {"acknowledge": "success", "response": {"status": "Send", "message_id": "m-77"}}
STATUS = {"messageId": "m-77", "parts": 1, "status": "DELIVRD"}


class Mock:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/api/status":
            return httpx.Response(200, json=STATUS)
        return httpx.Response(200, json=SENT)


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {"afromessage_token": TOKEN, "afromessage_sender": "DROP", "web_host": "drop.et"}
    return Settings(_env_file=None, **{**values, **overrides})  # SMS_MODE stays the sink: the tool ignores it


async def _run(
    settings: Settings, *, number: str = "0911223344", answer: str = "y", status_after_s: int = 0
) -> tuple[int, list[str], list[str], Mock, list[float]]:
    mock = Mock()
    lines: list[str] = []
    questions: list[str] = []
    slept: list[float] = []

    def confirm(question: str) -> str:
        questions.append(question)
        return answer

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    code = await sms_test.run(
        settings,
        locale="am",
        status_after_s=status_after_s,
        ask_number=lambda: number,
        confirm=confirm,
        out=lines.append,
        transport=httpx.MockTransport(mock),
        sleep=sleep,
    )
    return code, lines, questions, mock, slept


def _clean(lines: list[str]) -> bool:
    text = "\n".join(lines)
    return all(secret not in text for secret in (NUMBER, NUMBER.removeprefix("+"), "0911223344", TOKEN))


async def test_sends_one_sms_after_a_y_and_shows_the_number_masked() -> None:
    code, lines, questions, mock, _ = await _run(_settings())
    assert code == 0
    (request,) = mock.requests
    body = json.loads(request.content)
    assert request.url.path == "/api/send" and body["to"] == NUMBER and body["sender"] == "DROP"
    assert body["message"].endswith(f"\n\n@drop.et #{body['message'][-6:]}")  # the code SMS, in Amharic
    assert "+251 9•• ••• •44" in questions[0] and "spends AfroMessage balance" in questions[0]
    assert "message id afromessage:m-77" in lines[-1] and "+251 9•• ••• •44" in lines[-1]
    assert _clean(lines) and _clean(questions)


async def test_the_owners_test_sender_goes_as_the_default() -> None:
    """The owner's `.env` (30 Nov 2026): `AFROMESSAGE_SENDER=AfroMessage`, the default, goes as none."""
    code, _, questions, mock, _ = await _run(_settings(afromessage_sender="AfroMessage"))
    assert code == 0 and "AfroMessage's default sender" in questions[0]
    assert "sender" not in json.loads(mock.requests[0].content)


@pytest.mark.parametrize("answer", ["", "n", "yes please", "Y "])
async def test_nothing_goes_out_without_a_y(answer: str) -> None:
    code, lines, _, mock, _ = await _run(_settings(), answer=answer)
    if answer.strip().lower() == "y":
        assert code == 0 and len(mock.requests) == 1
        return
    assert code == 1 and mock.requests == [] and lines == ["Nothing sent."]


async def test_refuses_without_a_token_or_a_number() -> None:
    code, lines, questions, mock, _ = await _run(_settings(afromessage_token=""))
    assert code == 1 and mock.requests == [] and questions == []
    assert "AFROMESSAGE_TOKEN is not set" in lines[0]
    code, lines, questions, mock, _ = await _run(_settings(), number="12345")
    assert code == 1 and mock.requests == [] and questions == [] and "Nothing sent" in lines[0]


async def test_a_refusal_is_shown_in_fixed_words() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"acknowledge": "error", "response": {"to": NUMBER, "token": TOKEN}})

    lines: list[str] = []
    code = await sms_test.run(
        _settings(),
        locale="en",
        status_after_s=0,
        ask_number=lambda: NUMBER,
        confirm=lambda question: "y",
        out=lines.append,
        transport=httpx.MockTransport(refuse),
    )
    assert code == 1
    assert lines == ["Not sent: AfroMessage refused the message (it was not sent)."]


async def test_status_after_looks_the_message_up_once() -> None:
    code, lines, _, mock, slept = await _run(_settings(), status_after_s=20)
    assert code == 0 and slept == [20]
    assert [r.url.path for r in mock.requests] == ["/api/send", "/api/status"]
    assert dict(mock.requests[1].url.params) == {"id": "m-77"}
    assert lines[-1] == "Status after 20 s: DELIVRD, 1 part(s)"
    assert _clean(lines)


def test_main_refuses_without_a_terminal(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert sms_test.main([]) == 2
    assert "run it in a terminal" in capsys.readouterr().err
    assert sms_test.main(["--status-after", "601"]) == 2
