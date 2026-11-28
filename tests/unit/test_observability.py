"""Sentry and the logs must never carry a full phone number, token, ticket or request body (rule 11).

Unit tests on the shared rules and the Sentry hooks with a realistic event, a check of the SDK options,
and one end-to-end run of the real SDK with an in-memory transport (no network).

The leak detector is deliberately independent of `app.shared.redaction.MSISDN_RE`: it strips separators
from the serialised output and looks for the national digits of every number planted in the fixtures.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import pytest
import sentry_sdk
import structlog
from hypothesis import given, settings
from hypothesis import strategies as st
from sentry_sdk.envelope import Envelope
from sentry_sdk.tracing_utils import has_tracing_enabled
from sentry_sdk.transport import Transport

from app.shared.config import Settings
from app.shared.logging import configure_logging, get_logger
from app.shared.observability import (
    init_sentry,
    scrub_sentry_breadcrumb,
    scrub_sentry_event,
    scrub_sentry_record,
)
from app.shared.redaction import REDACTED, is_sensitive_key, scrub, scrub_field

MSISDN = "+251912345142"
PLANTED = ["912345142", "712345107", "911234567", "912345678"]  # national digits of every fixture number
SECRET = "tkt-SECRET-123"


def _leaks(obj: Any) -> list[str]:
    text = obj if isinstance(obj, str) else json.dumps(obj, default=str)
    flat = re.sub(r"[\s.()\-]", "", text)
    return [n for n in PLANTED if n in flat] + ([SECRET] if SECRET in text else [])


def _event() -> dict[str, Any]:
    """Shaped like what sentry_sdk sends for an exception inside a request, with PII in every usual place."""
    frame = {
        "filename": "app/core/phone.py",
        "function": "mask_msisdn",
        "lineno": 20,
        "context_line": "    m = _MOBILE.fullmatch(msisdn)",
        "vars": {"msisdn": f"'{MSISDN}'", "m": "None"},
    }
    return {
        "event_id": "f0912345678c4c1e9a3b2d1e0f9a8b7c",  # random hex that contains a phone-like run
        "release": "drop-backend@0912345678",  # the regex alone would rewrite this one
        "level": "error",
        "message": f"lookup failed for {MSISDN}",
        "logentry": {"message": "lookup failed for %s", "params": ["00251911234567"]},
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "value": "contact phone 0911-23-45-67 is not E.164",
                    "stacktrace": {"frames": [frame, {**frame, "function": "public_phone_mask"}]},
                }
            ]
        },
        "threads": {"values": [{"id": 1, "stacktrace": {"frames": [dict(frame)]}}]},
        "breadcrumbs": {
            "values": [
                {
                    "category": "auth",
                    "message": "telebirr login +251 71 234 5107",
                    "data": {"msisdn": MSISDN},
                },
                {
                    "category": "httplib",
                    "data": {"url": f"/v1/live?ticket={SECRET}", "http.query": f"ticket={SECRET}"},
                },
            ]
        },
        "request": {
            "url": "https://api.drop.et/v1/drops",
            "method": "POST",
            "query_string": f"ticket={SECRET}&phone=0912345678",
            "data": {"authCode": "abc", "msisdn": MSISDN},
            "cookies": {"session": "s1"},
            "headers": {
                "Authorization": "Bearer abc.def",
                "Cookie": "session=s1",
                "Idempotency-Key": "k1",
                "X-Auth-Token": "xat-1",
                "X-Forwarded-For": "196.188.1.2",
                "User-Agent": "telebirr/1.0",
            },
        },
        "extra": {"contact_phone": "0712345107", "access_token": "t1", "msisdn_int": 251912345142, "seq": 7},
        "contexts": {
            "drop": {"drop_id": "0192f3a0-0000-7000-8000-000000000001", "trade_no": "12519123451420"},
            "trace": {"trace_id": "0912345678ab4c1e9a3b2d1e0f9a8b7c", "span_id": "a0912345678bcdef"},
        },
        "tags": {"component": "api"},
    }


# ---------------------------------------------------------------- Sentry event hook
def _without_kept_ids(event: dict[str, Any]) -> dict[str, Any]:
    """Leave out the values that look phone-like on purpose and must survive (pinned in a test below)."""
    out = {k: v for k, v in event.items() if k not in ("event_id", "release")}
    out["contexts"] = {"drop": {"drop_id": event["contexts"]["drop"]["drop_id"]}}
    return out


def test_scrubbed_event_carries_no_phone_number_or_ticket() -> None:
    event = _event()
    assert len(_leaks(_without_kept_ids(event))) == 5  # the fixture really is full of numbers and the ticket
    assert _leaks(_without_kept_ids(scrub_sentry_event(event, {}))) == []


def test_frame_locals_are_dropped() -> None:
    out = scrub_sentry_event(_event(), {})
    frames = [
        *out["exception"]["values"][0]["stacktrace"]["frames"],
        *out["threads"]["values"][0]["stacktrace"]["frames"],
    ]
    assert frames
    assert all("vars" not in f for f in frames)
    assert frames[0]["function"] == "mask_msisdn"  # still useful for debugging


def test_request_body_cookies_auth_and_ip_headers_removed() -> None:
    request = scrub_sentry_event(_event(), {})["request"]
    assert "data" not in request
    assert "cookies" not in request
    headers = request["headers"]
    for name in ("Authorization", "Cookie", "Idempotency-Key", "X-Auth-Token", "X-Forwarded-For"):
        assert headers[name] == REDACTED, name
    assert headers["User-Agent"] == "telebirr/1.0"
    assert request["query_string"] == f"ticket={REDACTED}&phone={REDACTED}"


def test_sensitive_keys_redacted_whatever_the_value() -> None:
    extra = scrub_sentry_event(_event(), {})["extra"]
    assert extra["contact_phone"] == REDACTED
    assert extra["access_token"] == REDACTED
    assert extra["msisdn_int"] == REDACTED  # an int that is a phone number
    assert extra["seq"] == 7


def test_sdk_ids_and_useful_fields_survive() -> None:
    event = _event()
    out = scrub_sentry_event(_event(), {})
    assert out["event_id"] == event["event_id"]  # a scrubbed event_id would break the envelope
    assert out["release"] == event["release"]
    assert out["contexts"]["trace"] == event["contexts"]["trace"]
    assert out["exception"]["values"][0]["type"] == "ValueError"
    # B04 security review M1: exception messages may hold names/DOBs the phone redaction can't spot
    assert out["exception"]["values"][0]["value"] == REDACTED
    assert out["contexts"]["drop"] == event["contexts"]["drop"]  # ids and longer digit runs untouched
    assert out["tags"] == {"component": "api"}


def test_non_dict_event_passes_through() -> None:
    assert scrub_sentry_event(None, {}) is None
    assert scrub_sentry_breadcrumb(None, {}) is None


@pytest.mark.parametrize("category", ["uvicorn.error", "uvicorn.access", "uvicorn", "arq.worker", "arq"])
def test_server_and_worker_log_breadcrumbs_dropped(category: str) -> None:
    crumb = {"category": category, "message": f'196.188.1.2:5555 - "WebSocket /v1/live?ticket={SECRET}"'}
    assert scrub_sentry_breadcrumb(crumb, {}) is None


def test_other_breadcrumbs_scrubbed() -> None:
    crumb = {
        "category": "httplib",
        "data": {"url": f"https://x/y?ticket={SECRET}&page=2", "status_code": 200},
    }
    out = scrub_sentry_breadcrumb(crumb, {})
    assert out["data"] == {"url": f"https://x/y?ticket={REDACTED}&page=2", "status_code": 200}


def test_log_and_metric_hooks_scrub() -> None:
    assert _leaks(scrub_sentry_record({"body": f"sms to {MSISDN}", "attributes": {"to": MSISDN}}, {})) == []


# ---------------------------------------------------------------- shared rules: phone numbers
@pytest.mark.parametrize(
    "text",
    [
        "+251912345678",
        "251912345678",
        "0912345678",
        "00251912345678",
        "+251 91 234 5678",
        "+251-91-234-5678",
        "+251(0)912345678",
        "0911-23-45-67",
        "0912-345-678",
        "0912.345.678",
        "+251712345107",
        "call 0912345678 now",
        "to=00251912345678&x=1",
    ],
)
def test_phone_formats_redacted(text: str) -> None:
    assert _leaks(scrub(text)) == []


@pytest.mark.parametrize(
    "text",
    [
        "12519123451420",  # trade number
        "f0912345678c",  # hex id
        "0192f3a0-0000-7000-8000-000000000001",
        "2026-12-01T17:00:12.345Z",
        "912345678",  # bare 9 digits: ambiguous with ids and amounts, left alone on purpose
        "?status_code=500&page=2",
    ],
)
def test_non_phone_text_untouched(text: str) -> None:
    assert scrub(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "/v1/winners?q=%2B251911234567",  # a browser's spelling the phone pattern misses
        "/v1/winners?q=0911%20234%20567&cursor=abc",
        "/v1/winners?cursor=abc&q=galaxy",
        "q=Galaxy+A17",
    ],
)
def test_search_text_redacted(text: str) -> None:
    """B23a security review MINOR 3: a `q=` value (free text, often a phone number) never leaves as typed;
    other parameters around it stay, and a name that only ends in q (`seq=`) isn't one."""
    out = scrub(text)
    assert f"q={REDACTED}" in out and "911" not in out and "alaxy" not in out
    assert ("cursor=abc" in out) == ("cursor=abc" in text)
    assert scrub("?seq=17&faq=2") == "?seq=17&faq=2"


@st.composite
def formatted_msisdns(draw: st.DrawFn) -> tuple[str, str]:
    national = draw(st.sampled_from("79")) + draw(st.text("0123456789", min_size=8, max_size=8))
    prefix = draw(st.sampled_from(["+251", "251", "00251", "0", "+251 ", "+251-", "+251(0)", "+251 (0) "]))
    split = draw(st.sampled_from([(2, 5), (3, 6)]))
    groups = [national[: split[0]], national[split[0] : split[1]], national[split[1] :]]
    sep = draw(st.sampled_from(["", " ", "-", "."]))
    before, after = draw(
        st.sampled_from([("", ""), ("tel: ", "."), ("to=", "&ok=1"), ('"', '"'), ("(", ")")])
    )
    return before + prefix + sep.join(groups) + after, national


@settings(max_examples=500, deadline=None)
@given(formatted_msisdns())
def test_any_usual_spelling_is_redacted(case: tuple[str, str]) -> None:
    text, national = case
    assert national not in re.sub(r"[\s.()\-]", "", scrub(text))


# ---------------------------------------------------------------- shared rules: keys and values
@pytest.mark.parametrize(
    "key",
    [
        "msisdn", "MSISDN", "phone", "contact_phone", "contactPhone", "phone_number", "phoneNumber",
        "customer_msisdn", "customerMsisdn", "payerMsisdn", "support_phone", "access_token", "authToken",
        "idToken", "id_token", "fabricToken", "x-auth-token", "app_secret", "appSecret", "clientSecret",
        "privateKey", "X-Api-Key", "authorization", "Proxy-Authorization", "set-cookie", "pin", "otp_code",
        "authCode", "jwt", "ws_ticket", "session",
    ],
)  # fmt: skip
def test_sensitive_keys(key: str) -> None:
    assert is_sensitive_key(key)


@pytest.mark.parametrize(
    "key",
    [
        "seq", "drop_id", "shipping", "spinner", "phase", "idempotency_key", "status_code",
        "show_masked_phone", "masked_phone", "phone_mask", "free_token", "use_free_token",
        "next_page_token", 7,
    ],
)  # fmt: skip
def test_ordinary_keys(key: object) -> None:
    assert not is_sensitive_key(key)


@pytest.mark.parametrize(
    "key", ["recipient_name", "recipientName", "recipientname", "RecipientName", "claim.recipient_name"]
)
def test_recipient_name_is_redacted(key: str) -> None:
    """B23d (BACKLOG §4, B17 security-privacy): a claim's recipient name, typed by a phone account at the
    claim, is never logged; this is the safety net, in every spelling the code and the contract use."""
    assert is_sensitive_key(key)
    assert scrub_field(key, "Abebe Kebede") == REDACTED
    assert scrub({"claim": {key: "ሰላም ገብሬ"}}) == {"claim": {key: REDACTED}}


def test_flags_and_counts_stay_visible_under_sensitive_keys() -> None:
    assert scrub_field("token_count", 3) == 3
    assert scrub_field("phone_verified", True) is True
    assert scrub_field("session", None) is None
    assert scrub_field("session", "s-1") == REDACTED
    assert scrub_field("tokens", ["a", "b"]) == REDACTED


@dataclass
class _Payer:
    msisdn: str


def test_scrub_handles_every_shape() -> None:
    assert scrub(("ok", 5, True, None, 1.5, 12519123451420)) == ("ok", 5, True, None, 1.5, 12519123451420)
    url = scrub(urlparse(f"https://x/live?ticket={SECRET}"))  # namedtuple: used to raise TypeError
    assert type(url).__name__ == "ParseResult"
    assert url.query == f"ticket={REDACTED}"
    assert _leaks(scrub({MSISDN, "x"})) == []
    assert _leaks(scrub(b'{"msisdn":"+251912345678"}')) == []
    assert _leaks(scrub(_Payer(MSISDN))) == []
    assert _leaks(scrub(ValueError("bad 0912345678"))) == []


def test_logs_use_the_same_rules(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)
    get_logger("t").info(
        "notify",
        payer=_Payer(MSISDN),
        body=b'{"msisdn":"+251912345678"}',
        numbers={"0912345678"},
        url=urlparse(f"https://x/live?ticket={SECRET}"),
        customerMsisdn="+251 71 234 5107",
        show_masked_phone=True,
        token_count=2,
        free_token="ft-1",
    )
    out = capsys.readouterr().out
    assert _leaks(out) == []
    line = json.loads(out.strip().splitlines()[-1])
    assert line["customerMsisdn"] == REDACTED
    assert line["show_masked_phone"] is True
    assert line["token_count"] == 2
    assert line["free_token"] == "ft-1"
    structlog.reset_defaults()


# ---------------------------------------------------------------- SDK options
def _settings(dsn: str) -> Settings:
    return Settings(sentry_dsn=dsn, _env_file=None)


def test_init_sentry_options(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: seen.update(kw))
    init_sentry(_settings("https://public@example.invalid/1"), "api")
    assert seen["include_local_variables"] is False
    assert seen["max_request_body_size"] == "never"
    assert "send_default_pii" not in seen  # unset = off; passing it is deprecated in sentry-sdk 2.75
    assert "data_collection" not in seen  # would switch the SDK's own EventScrubber off
    assert "traces_sample_rate" not in seen  # even 0.0 lets an inbound sampled trace through
    assert "traces_sampler" not in seen
    assert seen["before_send"] is scrub_sentry_event
    assert seen["before_send_transaction"] is scrub_sentry_event
    assert seen["before_breadcrumb"] is scrub_sentry_breadcrumb
    assert seen["before_send_log"] is scrub_sentry_record
    assert seen["before_send_metric"] is scrub_sentry_record


def test_init_sentry_is_a_noop_without_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    called = False

    def fake_init(**_: Any) -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(sentry_sdk, "init", fake_init)
    init_sentry(_settings(""), "api")
    assert not called


# ---------------------------------------------------------------- end to end with the real SDK
class _Capture(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.envelopes: list[Envelope] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.envelopes.append(envelope)


@pytest.fixture
def sentry_capture(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Capture]:
    monkeypatch.delenv("SENTRY_DSN", raising=False)  # so the teardown init can't reach a real project
    transport = _Capture()
    real_init = sentry_sdk.init
    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: real_init(transport=transport, **kw))
    try:
        yield transport
    finally:
        sentry_sdk.get_client().close()
        real_init()  # back to a client without a DSN


def _mask(msisdn: str) -> str:
    raise ValueError(f"cannot mask {msisdn}")


def test_real_sdk_sends_no_phone_number(sentry_capture: _Capture) -> None:
    init_sentry(_settings("https://public@example.invalid/1"), "api")
    client = sentry_sdk.get_client()
    assert client.should_send_default_pii() is False
    assert not has_tracing_enabled(client.options)

    logging.getLogger("drop.test").warning("telebirr login for %s", MSISDN)  # kept, scrubbed
    logging.getLogger("uvicorn.error").warning('196.188.1.2:5555 - "WebSocket /v1/live?ticket=%s"', SECRET)
    try:
        _mask(MSISDN)
    except ValueError:
        sentry_sdk.capture_exception()
    sentry_sdk.flush()

    events = [
        item.payload.json for env in sentry_capture.envelopes for item in env.items if item.type == "event"
    ]
    assert len(events) == 1
    event = events[0]
    assert event is not None
    assert _leaks(event) == []
    frames = event["exception"]["values"][0]["stacktrace"]["frames"]
    assert any(f["function"] == "_mask" for f in frames)
    assert all("vars" not in f for f in frames)
    crumbs = event["breadcrumbs"]["values"]
    assert [c["category"] for c in crumbs] == ["drop.test"]  # the uvicorn line was dropped
    assert crumbs[0]["message"] == f"telebirr login for {REDACTED}"
