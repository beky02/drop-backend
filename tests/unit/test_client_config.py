"""B18: what `GET /config` serves and the settings behind it, checked at start-up (plan AC1, AC3, AC9).

No database: `config_body` takes the two flags as arguments, and `Settings` is built from keyword arguments.
"""

from __future__ import annotations

import json
import re
from typing import Any, cast, get_args

import pytest
from pydantic import ValidationError

from app.core.text_rules import CLAIM_NAME_RULE, HANDLE_RULE
from app.modules.client_config.service import config_body, encode, etag_of, not_modified
from app.shared.config import DEFAULT_DROP_PHASES, Settings
from tests.conftest import ROOT


def _settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


@pytest.mark.parametrize(
    ("env", "sms", "enabled", "served"),
    [
        ("dev", "sink", True, True),
        ("test", "sink", True, True),
        ("test", "sink", False, False),
        ("staging", "sink", True, False),  # the sink would hand out codes: no phone login there
        ("staging", "afromessage", True, True),  # B16b
        ("production", "afromessage", True, True),
        ("production", "afromessage", False, False),
    ],
)
def test_otp_login_follows_otp_login_served(env: str, sms: str, enabled: bool, served: bool) -> None:
    """B16c criterion 7: `flags.otpLogin` is exactly `Settings.otp_login_served` (sign-up is served)."""
    settings = Settings.model_construct(
        drop_env=cast(Any, env), sms_mode=cast(Any, sms), otp_login_enabled=enabled
    )
    assert settings.otp_login_served is served
    assert config_body(settings, topup=False, paid_bidding=False)["flags"]["otpLogin"] is served


def test_defaults_are_todays_terms() -> None:
    """G3: entry ETB 10 (O42), today's ladder (ETB 2–40), the five default phases with their kinds: Last call
    (LAST 0:10 from 60 min) since B26a (ADR-020, O18)."""
    body = config_body(_settings(), topup=False, paid_bidding=False)
    assert body["defaultDrop"] == {
        "entryFeeSantim": 1000,
        "ladderSantim": [200, 300, 500, 800, 1000, 1500, 2000, 2500, 3000, 4000],
        "phases": [
            {"fromS": 0, "resetS": 300, "kind": "WARMUP"},
            {"fromS": 1200, "resetS": 180, "kind": "HEATING"},
            {"fromS": 2100, "resetS": 60, "kind": "HOT"},
            {"fromS": 2700, "resetS": 30, "kind": "FINAL"},
            {"fromS": 3600, "resetS": 10, "kind": "LAST"},
        ],
        "maxSpendSantim": 16_800,  # ETB 10 + ETB 158
    }


def test_body_from_settings() -> None:
    settings = _settings(
        consent_version="2026-12-01",
        terms_url_en="https://drop.et/terms",
        support_phone="+251911000000",
        support_calls_from="+251911000001",
        support_chat_url="https://t.me/drop_support",
        web_host="app.drop.et",
        share_host="s.drop.et",
        min_app_build=42,
        otp_code_ttl_s=240,
        safer_play_enabled=True,
    )
    body = config_body(settings, topup=True, paid_bidding=False)
    assert body["flags"] == {
        "otpLogin": True,  # B16c: served in dev and test (the sink), with sign-up
        "telebirrLogin": False,  # mock telebirr: phase 1
        "topup": True,
        "paidBidding": False,
        "saferPlay": True,
    }
    assert body["money"] == {"demo": True}
    assert body["consent"]["currentVersion"] == "2026-12-01"
    assert body["consent"]["termsUrl"]["en"] == "https://drop.et/terms"
    assert body["support"] == {
        "phone": "+251911000000",
        "callsFrom": "+251911000001",
        "chatUrl": "https://t.me/drop_support",
    }
    assert body["links"] == {"webHost": "app.drop.et", "shareHost": "s.drop.et"}
    assert body["minAppBuild"] == 42
    assert body["otp"] == {
        "codeLength": 6,
        "ttlS": 240,
        "resendAfterS": 60,
        "maxTries": 3,
        "lockoutS": 600,
        "voice": False,
    }
    assert body["handle"] == {"minLength": 3, "maxLength": 16, "pattern": HANDLE_RULE.pattern}
    assert body["claimName"] == {"minLength": 3, "maxLength": 60, "pattern": CLAIM_NAME_RULE.pattern}
    assert body["bid"] == {"decisionCeilingMs": 3000} and body["live"] == {"minPingIntervalMs": 2000}
    assert body["phone"] == {"countryCode": "+251", "nationalLength": 9, "leadingDigits": ["9", "7"]}


def test_display_defaults() -> None:
    """B33 criterion 3: launch mode off, the threshold 50 (V3-1), with nothing set."""
    assert config_body(_settings(), topup=False, paid_bidding=False)["display"] == {
        "launchMode": False,
        "minPlayersToShow": 50,
    }


def test_display_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """B33 criterion 3: `LAUNCH_MODE` and `MIN_PLAYERS_TO_SHOW` from the environment, as a deployment sets
    them (0 shows every count)."""
    monkeypatch.setenv("LAUNCH_MODE", "true")
    monkeypatch.setenv("MIN_PLAYERS_TO_SHOW", "0")
    body = config_body(_settings(), topup=False, paid_bidding=False)
    assert body["display"] == {"launchMode": True, "minPlayersToShow": 0}
    assert config_body(_settings(min_players_to_show=200), topup=False, paid_bidding=False)["display"] == {
        "launchMode": True,
        "minPlayersToShow": 200,
    }


def test_telebirr_login_and_demo_money_follow_the_deployment() -> None:
    real = Settings.model_construct(telebirr_mode="real", drop_env="production")
    body = config_body(real, topup=False, paid_bidding=True)
    assert body["flags"]["telebirrLogin"] is True and body["money"] == {"demo": False}


def test_safer_play_is_off_by_default() -> None:
    assert _settings().safer_play_enabled is False
    assert config_body(_settings(), topup=False, paid_bidding=False)["flags"]["saferPlay"] is False


def test_who_reads_safer_play() -> None:
    """G2, B20c (plan D5): `/config` and the routers read the setting; the routers pass it to the services
    as `safer_play` (the limits routes' 409, the join's and the bid's checks). Nothing else reads it: B20d's
    production guard reads it through `Settings.paid_play_allowed`, in `app/shared/config.py`."""
    found = sorted(
        str(path.relative_to(ROOT))
        for path in (ROOT / "app").rglob("*.py")
        if "safer_play_enabled" in path.read_text(encoding="utf-8")
    )
    assert found == [
        "app/modules/bids/router.py",
        "app/modules/client_config/service.py",
        "app/modules/limits/router.py",
        "app/modules/registrations/router.py",
        "app/shared/config.py",
    ]


def test_nothing_turns_safer_play_off_by_hand() -> None:
    """B20c plan D4/D5 (security-privacy m2): below the routers `safer_play` is only passed on, never set to
    False in code, and only the join, bid, wallet and limits modules take it; the top-up keeps the default."""
    passing = sorted(
        str(path.relative_to(ROOT))
        for path in (ROOT / "app").rglob("*.py")
        if "safer_play=" in path.read_text(encoding="utf-8")
    )
    assert passing == [
        "app/modules/bids/router.py",
        "app/modules/bids/service.py",
        "app/modules/limits/service.py",
        "app/modules/registrations/router.py",
        "app/modules/registrations/service.py",
        "app/modules/wallet/service.py",
    ]
    for path in (ROOT / "app").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert "safer_play=False" not in source and "safer_play = False" not in source, path


def test_the_body_is_canonical_json_with_a_strong_etag() -> None:
    body = config_body(_settings(), topup=False, paid_bidding=False)
    content = encode(body)
    assert json.loads(content) == body and content.isascii()
    assert content == json.dumps(body, sort_keys=True, separators=(",", ":")).encode()  # no padding
    assert "\\u1200" in json.loads(content)["handle"]["pattern"]  # escapes reach the app as escapes
    tag = etag_of(content)
    assert re.fullmatch(r'"[0-9a-f]{32}"', tag)
    assert etag_of(encode(config_body(_settings(), topup=True, paid_bidding=False))) != tag


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, False),
        ('"abc"', True),
        ('W/"abc"', True),
        ('"x", "abc"', True),
        ('"x","abc"', True),
        ("*", True),
        ('"abd"', False),
        ("", False),
    ],
)
def test_if_none_match(header: str | None, expected: bool) -> None:
    assert not_modified(header, '"abc"') is expected


# ---------------------------------------------------------------- start-up checks (AC3, AC4)
@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"default_drop_entry_fee_santim": 5100}, "ENTRY_OUT_OF_RANGE"),
        ({"default_drop_entry_fee_santim": 1050}, "whole ETB"),
        ({"default_drop_ladder_santim": (200, 100)}, "NOT_NON_DECREASING"),
        ({"default_drop_ladder_santim": ()}, "LADDER_LENGTH"),
        ({"default_drop_ladder_santim": (200, 400)}, "STEP_ABOVE_1_7X"),
        ({"default_drop_phases": ()}, "PHASES_LENGTH"),
        (
            {"default_drop_phases": [{"from_s": 0, "reset_s": 9, "kind": "LAST"}]},
            "RESET_TOO_SHORT",  # below B26a's 10 s minimum (RESET_BELOW_30S before B26c)
        ),
        (
            {"default_drop_phases": [{"from_s": 0, "reset_s": 3601, "kind": "FINAL"}]},
            "RESET_TOO_LONG",  # B26c: an hour at most
        ),
        (
            {"default_drop_phases": [{"from_s": 60, "reset_s": 300, "kind": "FINAL"}]},
            "FIRST_PHASE_NOT_AT_0",
        ),
        (
            {
                "default_drop_phases": [
                    {"from_s": 0, "reset_s": 300, "kind": "HOT"},
                    {"from_s": 60, "reset_s": 60, "kind": "HEATING"},
                ]
            },
            "KINDS_NOT_IN_ORDER",
        ),
        (
            {"default_drop_phases": [{"from_s": 0, "reset_s": 300, "kind": "HOT"}]},
            "LAST_KIND_NOT_FINAL",
        ),
        ({"default_drop_phases": [{"from_s": 0, "reset_s": 300, "kind": "BOOST"}]}, "kind"),
        ({"terms_url_am": "drop.et/terms"}, "TERMS_URL_AM must be an http"),
        ({"privacy_url_en": "ftp://drop.et/privacy"}, "PRIVACY_URL_EN must be an http"),
        ({"support_chat_url": "https://user@chat.drop.et"}, "SUPPORT_CHAT_URL must be an http"),
        ({"web_host": "https://app.drop.et"}, "WEB_HOST must be a lower-case host"),
        ({"share_host": "S.drop.et"}, "SHARE_HOST must be a lower-case host"),
        ({"media_host": "https://media.drop.et"}, "MEDIA_HOST must be a lower-case host"),  # B23c
        ({"otp_resend_after_s": 300}, "OTP_RESEND_AFTER_S must be shorter"),
        ({"min_app_build": -1}, "min_app_build"),
        ({"min_players_to_show": -1}, "min_players_to_show"),  # B33
        ({"min_players_to_show": 1_000_001}, "min_players_to_show"),
        ({"launch_mode": "sometimes"}, "launch_mode"),
    ],
)
def test_settings_refuse_bad_values(overrides: dict[str, Any], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        _settings(**overrides)


def test_the_default_terms_take_admin_creates_caps() -> None:
    """G3 with B26c: no hard stop, so no safety-stop rule, and admin create's caps instead: Last call from 3 h
    passes, from 4 h is refused (`PHASE_TOO_LATE`, a phase starts within three hours)."""
    first_four = [p.model_dump() for p in DEFAULT_DROP_PHASES[:4]]
    at_3h = [*first_four, {"from_s": 10_800, "reset_s": 10, "kind": "LAST"}]
    assert _settings(default_drop_phases=at_3h).default_drop_phases[-1].from_s == 10_800
    with pytest.raises(ValidationError, match="PHASE_TOO_LATE"):
        _settings(default_drop_phases=[*first_four, {"from_s": 14_400, "reset_s": 10, "kind": "LAST"}])


def test_one_phase_kind() -> None:
    """B26c (B26b concurrency-clock NIT 3): the settings' phase kinds are `core.schedule`'s, one source."""
    from app.core import schedule
    from app.shared import config

    kind: object = config.DefaultPhase.model_fields["kind"].annotation
    assert kind == schedule.PhaseKind and get_args(kind) == schedule.PHASE_KINDS
    assert not hasattr(config, "_DEFAULT_KINDS")
    assert tuple(p.kind for p in DEFAULT_DROP_PHASES) == schedule.PHASE_KINDS


def test_default_drop_terms_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEFAULT_DROP_LADDER_SANTIM", "[500, 800]")
    monkeypatch.setenv("DEFAULT_DROP_PHASES", '[{"from_s": 0, "reset_s": 120, "kind": "FINAL"}]')
    monkeypatch.setenv("DEFAULT_DROP_ENTRY_FEE_SANTIM", "0")
    body = config_body(Settings(_env_file=None), topup=False, paid_bidding=False)["defaultDrop"]
    assert body == {
        "entryFeeSantim": 0,
        "ladderSantim": [500, 800],
        "phases": [{"fromS": 0, "resetS": 120, "kind": "FINAL"}],
        "maxSpendSantim": 1300,
    }


@pytest.mark.parametrize(
    "origin",
    [
        "*",
        "null",
        "https://app.drop.et/",
        "https://app.drop.et/path",
        "https://App.drop.et",
        "HTTPS://app.drop.et",
        "https://user@app.drop.et",
        "app.drop.et",
        "ws://app.drop.et",
        "https://*.drop.et",
        "https://app.drop.et?x=1",
    ],
)
def test_cors_origins_refused(origin: str) -> None:
    with pytest.raises(ValidationError, match="CORS_ORIGINS entries must be exact origins"):
        _settings(cors_origins=f"http://localhost:3000,{origin}")


@pytest.mark.parametrize("origin", ["https://app.drop.et:443", "http://localhost:80"])
def test_cors_origins_without_a_default_port(origin: str) -> None:
    """A browser never sends a default port, so such an entry could never match (security review M2)."""
    with pytest.raises(ValidationError, match="must leave out the default port"):
        _settings(cors_origins=origin)


def test_cors_origins_parsed() -> None:
    settings = _settings(cors_origins=" http://localhost:3000, https://app.drop.et:8443 ,,http://[::1]:3000")
    assert settings.cors_origin_list == (
        "http://localhost:3000",
        "https://app.drop.et:8443",
        "http://[::1]:3000",
    )
    assert _settings().cors_origin_list == ()  # G5: empty by default


def _deployed(monkeypatch: pytest.MonkeyPatch, env: str) -> None:
    from tests.unit.test_shared_basics import _deploy_as, _production_env

    _production_env(monkeypatch)
    _deploy_as(monkeypatch, env)


@pytest.mark.parametrize("env", ["staging", "production"])
def test_production_refuses_placeholders(monkeypatch: pytest.MonkeyPatch, env: str) -> None:
    """G4: a deployment sets every value (https, not localhost); the dev placeholders never reach one."""
    _deployed(monkeypatch, env)
    assert Settings(_env_file=None).web_host == "miniapp.drop.et"
    for name, value, match in [
        ("CORS_ORIGINS", "http://app.drop.et", f"CORS_ORIGINS must be https in {env}"),
        ("TERMS_URL_EN", "http://drop.et/terms", "TERMS_URL_EN must be an https URL"),
        ("SUPPORT_CHAT_URL", "http://chat.drop.et", "SUPPORT_CHAT_URL must be an https URL"),
        ("SHARE_HOST", "localhost:3000", f"SHARE_HOST must not be a local host in {env}"),
        (
            "SHARE_HOST",
            "share.drop.et",
            "SHARE_URL_TEMPLATE must be https://<SHARE_HOST>/d/\\{code\\}",
        ),  # B23e
        ("SUPPORT_CALLS_FROM", "", f"SUPPORT_CALLS_FROM must be set explicitly in {env}"),
        # security review M2: nothing a phone on the internet can't reach
        ("CORS_ORIGINS", "https://localhost:3000", "CORS_ORIGINS must not be a local or private host"),
        ("CORS_ORIGINS", "https://10.0.0.5", "CORS_ORIGINS must not be a local or private host"),
        ("CORS_ORIGINS", "https://[::1]:3000", "CORS_ORIGINS must not be a local or private host"),
        ("TERMS_URL_EN", "https://localhost/terms", "TERMS_URL_EN must not be a local or private host"),
        ("PRIVACY_URL_AM", "https://10.0.0.5/p", "PRIVACY_URL_AM must not be a local or private host"),
        ("SUPPORT_CHAT_URL", "https://drop.local/x", "SUPPORT_CHAT_URL must not be a local or private host"),
        ("TERMS_URL_AM", "https://legal.internal/t", "TERMS_URL_AM must not be a local or private host"),
        ("SHARE_HOST", "s.home.arpa", f"SHARE_HOST must not be a local host in {env}"),
        ("WEB_HOST", "0.0.0.0", f"WEB_HOST must not be a local host in {env}"),  # noqa: S104 - refused
        ("SHARE_HOST", "192.168.1.20", f"SHARE_HOST must not be a local host in {env}"),
        ("SUPPORT_PHONE", "call me maybe", f"SUPPORT_PHONE must be \\+ and digits in {env}"),
        ("SUPPORT_CALLS_FROM", "+251 911 000 001", f"SUPPORT_CALLS_FROM must be \\+ and digits in {env}"),
    ]:
        with monkeypatch.context() as m:
            m.setenv(name, value)
            with pytest.raises(ValidationError, match=match):
                Settings(_env_file=None)
    for name, match in [
        ("PRIVACY_URL_AM", "PRIVACY_URL_AM must be an https URL"),  # the http placeholder
        ("SHARE_HOST", f"SHARE_HOST must be set explicitly in {env}"),
        ("CONSENT_VERSION", f"CONSENT_VERSION must be set explicitly in {env}"),
        ("SUPPORT_PHONE", f"SUPPORT_PHONE must be set explicitly in {env}"),
    ]:
        with monkeypatch.context() as m:
            m.delenv(name)
            with pytest.raises(ValidationError, match=match):
                Settings(_env_file=None)
    monkeypatch.setenv("CORS_ORIGINS", "https://miniapp.drop.et")
    assert Settings(_env_file=None).cors_origin_list == ("https://miniapp.drop.et",)
