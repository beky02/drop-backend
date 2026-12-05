"""Process configuration, loaded from the environment (and `.env` in dev).

Feature flags are NOT here: they live in the `feature_flags` table (TDD §11.2, from B03/B04)
and default to OFF there. Keeping one source of truth avoids an env var silently enabling money.
"""

from __future__ import annotations

import ipaddress
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import ClassVar, Final, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from starlette.requests import HTTPConnection

from app.core.clock import DEFAULT_PHASES, Phase
from app.core.fees import DEFAULT_ENTRY_FEE_SANTIM, DEFAULT_LADDER_SANTIM, validate_ladder_santim
from app.core.money import BALANCE_CAP_SANTIM, Santim
from app.core.otp import max_web_host_length
from app.core.phone import normalize_msisdn
from app.core.schedule import (
    MIN_START_LEAD_MS,
    PHASE_KINDS,
    PhaseKind,
    validate_phase_kinds,
    validate_phases,
)

Env = Literal["dev", "test", "staging", "production"]
# The deployments known not to be production (0001's `TEST_CREDIT` guard lists the same three). Anything else
# is production: demo money and the paid-play guard fail closed (ADR-018 Decision 7, ADR-021 §4).
NOT_PRODUCTION: Final = ("dev", "test", "staging")
# B28b: the contract's body caps, the same as the ingress's. 16 KiB public (the largest body is a support case
# of 2,000 characters); 128 KiB admin (the owner, 5 Dec 2026: 64 KiB refused valid `AdminProductCreate` bodies
# in Amharic; 128 KiB holds every field at its maximum in raw UTF-8, B33's kit items included).
PUBLIC_MAX_BODY_BYTES: Final = 16 * 1024
ADMIN_MAX_BODY_BYTES: Final = 128 * 1024


def paid_play_allowed(drop_env: str, *, safer_play_enabled: bool) -> bool:
    """B20d (ADR-021 §4): whether a process may take paid play (an entry fee, a bid). Production takes none
    while safer play is off, whatever the flag rows say; "production" is any deployment not known to be dev,
    test or staging (fail closed). The paid flags still decide everywhere (ADR-009): this only takes play
    away."""
    return safer_play_enabled or drop_env in NOT_PRODUCTION


DEV_RATE_LIMIT_KEY: Final = "dev-only-rate-limit-key"
DEV_AUTH_HASH_SECRET: Final = "dev-only-auth-hash-secret"  # noqa: S105 - dev only; refused when deployed

# B16b: AfroMessage's default sender (what no `sender` sends as), "only if beta testing": never in production.
AFROMESSAGE_DEFAULT_SENDER: Final = "AfroMessage"
AFROMESSAGE_API_HOST: Final = "api.afromessage.com"  # the only host a deployment sends its token and codes to
_LOOPBACK: Final = ("localhost", "127.0.0.1", "::1")
# Dev-only keys live here (`make keys`); production refuses any key path inside it.
DEV_KEYS_DIR: Final = Path(__file__).resolve().parents[2] / "tools" / "keys"


# B27: what `make keys` writes for the mock telebirr (`.env.example` names the same files). An unset path in
# dev or test with TELEBIRR_MODE=mock means these, resolved from the repo, never from the working directory.
DEV_TELEBIRR_KEYS: Final = {
    "telebirr_private_key_path": DEV_KEYS_DIR / "merchant_dev_private.pem",
    "telebirr_public_key_path": DEV_KEYS_DIR / "telebirr_mock_public.pem",
}


def _is_dev_key(path: Path) -> bool:
    resolved = path.resolve()
    return resolved.is_relative_to(DEV_KEYS_DIR) or "/tools/keys/" in resolved.as_posix()


MAX_ALLOWED_NUMBERS: Final = 200  # B28: OTP_ALLOWED_NUMBERS is a team's list, not a user base
MAX_IMAGE_HOSTS: Final = 20  # B29: PRODUCT_IMAGE_HOSTS names a CDN or two, not a list of the web
_HOST_NAME: Final = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
NOTIFY_LEASE_MARGIN_S: Final = 10  # B10: a send pass ends this long before its leases run out

# B18 (G5): an exact browser origin as a browser sends it: lower-case http(s), a host, an optional port
_ORIGIN: Final = re.compile(r"(https?)://([a-z0-9-]+(?:\.[a-z0-9-]+)*|\[[0-9a-f:]+\])(?::[0-9]{1,5})?")
_HOST: Final = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*(?::[0-9]{1,5})?")  # B18 (G4): host[:port], no scheme
_DEFAULT_PORTS: Final = (("https", 443), ("http", 80))  # a browser never sends these in an Origin
_SUPPORT_NUMBER: Final = re.compile(r"\+?[0-9]{3,15}")  # B18: E.164 or a short code, digits only


class DefaultPhase(BaseModel):
    """One phase of the default drop terms (B18, G3): `GET /config` `defaultDrop.phases[]`."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    from_s: int
    reset_s: int
    kind: PhaseKind


# The five default phases (`core.clock.DEFAULT_PHASES`) with their kinds, "Last call" (LAST, 0:10 from 60 min)
# the last (ADR-020, O4/O18; B26a, with the 10 s minimum reset).
DEFAULT_DROP_PHASES: Final[tuple[DefaultPhase, ...]] = tuple(
    DefaultPhase(from_s=p.from_s, reset_s=p.reset_s, kind=kind)
    for p, kind in zip(DEFAULT_PHASES, PHASE_KINDS, strict=True)
)


def _reachable(host: str | None) -> bool:
    """B18 (security review M2): a host a phone on the internet can reach: not `localhost`, not a name under a
    local-only suffix, not a loopback, private, link-local, reserved or unspecified IP literal."""
    if not host:
        return False
    name = host.lower().strip("[]")
    if name == "localhost" or name.endswith((".localhost", ".local", ".internal", ".home.arpa")):
        return False
    try:
        return ipaddress.ip_address(name).is_global
    except ValueError:
        return True  # a name, not an IP literal


def share_url_template_for(share_host: str) -> str:
    """B23e: the share link's one template outside dev and test, the share page on SHARE_HOST."""
    return f"https://{share_host}/d/{{code}}"


def _url_ok(url: str, *, https_only: bool) -> bool:
    parts = urlsplit(url)
    schemes = ("https",) if https_only else ("http", "https")
    return (
        parts.scheme in schemes
        and bool(parts.hostname)
        and parts.username is None
        and not any(c.isspace() for c in url)
    )


class Settings(BaseSettings):
    # B16b: a start-up error never prints its input (it holds the token, the secrets and the database URLs)
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True
    )

    drop_env: Env = "dev"

    database_url: str = "postgresql+asyncpg://drop_app:drop@localhost:5432/drop"
    database_migrator_url: str = "postgresql+asyncpg://drop_migrator:drop@localhost:5432/drop"
    database_readonly_url: str = "postgresql+asyncpg://drop_readonly:drop@localhost:5432/drop"
    redis_url: str = "redis://localhost:6379/0"
    # B12 D5: how long an API request waits for a free pool connection before it answers 503 (SQLAlchemy's own
    # default is 30 s, then a 500)
    db_pool_timeout_s: float = Field(default=2.0, gt=0, le=30)
    # B12 review: how long an API process may take to open a database connection (asyncpg's own default is
    # 60 s: a database that drops packets would hang requests past the ingress's 30 s)
    db_connect_timeout_s: float = Field(default=2.0, gt=0, le=30)
    # B12 D6 (ADR-017): the routes this API process serves. `public`: all but /v1/admin/*; `admin`:
    # /v1/admin/* and /healthz only. `all` (both) is for dev and tests: the API refuses it at startup in
    # staging and production.
    api_surface: Literal["public", "admin", "all"] = "all"
    # B28b (contract 0.13.42): the API's own cap on a request body, the ingress's numbers (nginx's
    # `client_max_body_size`, `infra/deploy/nginx/templates/`): 413 `VALIDATION` over it, before routing. The
    # admin paths take the admin number, the webhook its own (`WEBHOOK_MAX_BODY_BYTES`), every other path the
    # public one. Exactly these numbers in staging and production (`_body_cap_guard`).
    public_max_body_bytes: int = Field(default=PUBLIC_MAX_BODY_BYTES, ge=1024, le=1024 * 1024)
    admin_max_body_bytes: int = Field(default=ADMIN_MAX_BODY_BYTES, ge=1024, le=1024 * 1024)

    jwt_private_key_path: Path | None = None
    jwt_public_key_path: Path | None = None
    jwt_issuer: str = "drop-api"
    jwt_audience: str = "drop-miniapp"
    access_token_ttl_s: int = Field(default=900, ge=60, le=3600)  # TDD §2.1: 15 min
    # B16 (O34): each refresh token lives 30 days (sliding); a session ends 90 days after its login at most
    refresh_token_ttl_s: int = Field(default=30 * 24 * 3600, ge=3600, le=30 * 24 * 3600)  # 30 d, sliding
    session_max_age_s: int = Field(default=90 * 24 * 3600, ge=3600, le=90 * 24 * 3600)  # absolute, per login
    # B16g (contract 0.13.37): a token sent again this long after its rotation, while the token that rotation
    # issued is unused, is a lost-answer retry (once per rotation) instead of reuse. 0 = the strict rule (an
    # off switch); the contract promises 30 s, so any other value is a contract patch first.
    refresh_retry_window_s: int = Field(default=30, ge=0, le=60)  # = app.core.refresh.MAX_RETRY_WINDOW_S

    # Admin tokens (B05, ADR-010): issued by the admin identity proxy (VPN/IP allowlist + TOTP 2FA), only
    # verified here, with a key that is never the user-token key. None → every /admin route answers 401.
    admin_jwt_public_key_path: Path | None = None
    admin_jwt_issuer: str = "drop-admin-idp"
    admin_jwt_audience: str = "drop-admin"
    admin_token_max_ttl_s: int = Field(default=3600, ge=60, le=12 * 3600)  # longest iat→exp (1 h outside dev)
    admin_jwt_typ: str = "at+jwt"  # RFC 9068 access tokens only: an IdP's ID token (typ JWT) never passes

    # The share link (GET /drops/{id}/share's url): `{code}` is replaced by the drop's code (B19a; the old
    # `{drop_id}` is refused). B23e: it is the share page, `https://<SHARE_HOST>/d/{code}` (exactly that in
    # staging and production), which sends people on to `https://<WEB_HOST>/drop?code=` (contract 0.13.14).
    share_url_template: str = "https://localhost:3000/d/{code}"

    # The rules/terms version users must accept (A1). Bumping it makes everyone accept again.
    consent_version: str = "2026-11-19"

    telebirr_mode: Literal["mock", "real"] = "mock"
    telebirr_base_url: str = "http://localhost:9090"
    telebirr_app_id: str = "drop-dev-app"
    telebirr_short_code: str = "000000"
    telebirr_private_key_path: Path | None = None  # our merchant key (signs requests)
    telebirr_public_key_path: Path | None = None  # telebirr's key (verifies notifies)
    # In total per call. The worker's claim on an order (30 s) must outlast it.
    telebirr_timeout_s: float = Field(default=5.0, gt=0, le=20)
    telebirr_notify_url: str = "http://localhost:8000/v1/webhooks/telebirr/payment"

    # B10 notifications (plan D10), B16b (ADR-018 D2): `sink` is tools/sms_sink.py (dev/test); `afromessage`
    # sends through AfroMessage (production requires it). Push: telebirr Q6 is open, so `none` (nothing is
    # queued for push) unless a test or dev asks for the in-memory mock.
    sms_mode: Literal["sink", "afromessage"] = "sink"
    sms_sink_url: str = "http://localhost:9091"
    # B16b: AfroMessage. The token comes from the secret store (never logged: `SecretStr`); with
    # SMS_MODE=afromessage it is required everywhere, and https in staging and production. The sender name
    # (the approved sender ID shown as From) may stay empty or `AfroMessage` (its default sender, "only if
    # beta testing": the owner's test setting, 30 Nov 2026) only outside production. The identifier
    # (`from`, for several short codes) may stay empty: the account's default.
    afromessage_base_url: str = "https://api.afromessage.com"
    afromessage_token: SecretStr = SecretStr("")
    afromessage_sender: str = ""
    afromessage_identifier: str = ""
    # B16b (plan D4): the global hourly SMS budget a paid provider sends within, apart for login codes and for
    # notices. The owner's numbers: no default, required with SMS_MODE=afromessage.
    sms_hourly_budget_login: int | None = Field(default=None, ge=1, le=1_000_000)
    sms_hourly_budget_notices: int | None = Field(default=None, ge=1, le=1_000_000)
    push_mode: Literal["none", "mock"] = "none"
    notify_send_timeout_s: float = Field(default=5.0, gt=0, le=30)  # per SMS or push
    notify_send_concurrency: int = Field(default=16, ge=1, le=256)
    notify_send_batch: int = Field(default=128, ge=1, le=5000)  # rows leased per sender pass (see the check)
    notify_lease_s: int = Field(default=60, ge=10, le=3600)  # a pass must end well inside it
    notify_cursor_lag_s: int = Field(default=300, ge=1, le=86_400)  # see modules/notifications README

    sentry_dsn: str = ""
    otel_exporter_otlp_endpoint: str = ""
    otel_service_name: str = "drop"

    support_phone: str = ""
    public_miniapp_base_url: str = "http://localhost:3000"

    # B18 `GET /config` (contract 0.13.1). Dev placeholders below; staging and production refuse them
    # (the real values are set per deployment before the pilot, G4). Nothing personal: one body for everyone.
    # G2: safer play (limits, breaks, self-exclusion, the reality check), off in phase 1 (O20, ADR-021). Its
    # polarity: OFF turns protections off (ADR-021 §2). GET /config reports it (`flags.saferPlay`). B20c:
    # while off, join and bid check no limit or break (spend still counted, EXCLUDED kept) and PUT /me/limits
    # and POST /me/break answer 409 FLAG_OFF. B20d: production (fail closed) takes no paid join or bid while
    # it is off (`paid_play_allowed`; the routers pass it on each request, so it holds whichever changed
    # first).
    safer_play_enabled: bool = False
    # G5: the exact origins a browser may call this process from (CORS), comma-separated, e.g.
    # "https://app.drop.et". Empty (the default): no CORS headers at all. No wildcard and no credentials
    # (the API takes a Bearer header). One allowlist per process (ADR-017): the public process gets the
    # mini-app's origin (and the console's, if it calls the public address); the admin process the console's.
    cors_origins: str = ""
    # G6: how often the API process re-reads the database clock for `X-Server-Time` (display only, like the
    # gateway's `serverTime`; GATEWAY_CLOCK_SYNC_S there)
    api_clock_sync_s: float = Field(default=10.0, ge=0.1, le=600)
    terms_url_am: str = "http://localhost:3000/legal/terms?lang=am"
    terms_url_en: str = "http://localhost:3000/legal/terms?lang=en"
    privacy_url_am: str = "http://localhost:3000/legal/privacy?lang=am"
    privacy_url_en: str = "http://localhost:3000/legal/privacy?lang=en"
    support_calls_from: str = ""  # the number the claims desk calls winners from (`support.callsFrom`)
    support_chat_url: str | None = None
    web_host: str = "localhost:3000"  # the app's host: links are https://<web host>/drop?code=
    share_host: str = "localhost:3000"  # the share page's host (B23e: https://<share host>/d/<code>)
    # B23c: DROP's media host, host[:port]: the only host an admin's `publicPhotoUrl` (the publishable
    # delivery photo) may name, exactly (lower case, the port included)
    media_host: str = "localhost:3000"
    min_app_build: int = Field(default=0, ge=0)  # a cached app build below it reloads
    # B33 (V3-1): launch mode, `GET /config` `display`. While DROP is new the app hides a player count below
    # `min_players_to_show`; the server still sends every count (counts aren't private). Per deployment, read
    # at start-up; no admin switch yet (the admin UI waits on the owner)
    launch_mode: bool = False
    min_players_to_show: int = Field(default=50, ge=0, le=1_000_000)
    # The phone login's numbers, served by GET /config; B16 enforces them (O10: 3 wrong tries, a 10 min lock)
    otp_code_ttl_s: int = Field(default=300, ge=60, le=900)
    otp_resend_after_s: int = Field(default=60, ge=10, le=600)
    otp_max_tries: int = Field(default=3, ge=1, le=10)
    otp_lockout_s: int = Field(default=600, ge=60, le=86_400)
    # B16 (plan §3): the phone login. ON by default (it moves no money); OFF → /auth/otp/* answer 404.
    otp_login_enabled: bool = True
    # B28 (security-privacy MAJOR 2): the team's numbers on a hosted staging, comma-separated (any form
    # `normalize_msisdn` takes). Set: a code request for any other number gets the same answer (contract: "a
    # code is on its way, or one already is") with nothing sent and nothing stored, so staging, outside
    # Ethiopia, holds team numbers only. Required in staging while the phone login is served; refused in
    # production (it would keep players out). Empty elsewhere: every number.
    otp_allowed_numbers: str = Field(default="", repr=False)
    # B29 (plan D2; B19a security NIT 2): the hosts an admin's product image URLs may name, comma-separated
    # (exact host names, case-folded; a URL with a port matches none). Empty: any host the URL pattern allows
    # (dev, test, staging until a CDN is chosen). Required in production, so every process refuses to start
    # there without it. DROP-owned hosts only: a host shared between a provider's customers (a shared bucket
    # or image host) lets anyone's upload pass (security MINOR 2).
    product_image_hosts: str = ""
    # B16a (ADR-018 D7): the demo money sign-up credits a new account where demo money is allowed (see
    # `signup_credit_santim`); 0 turns it off. At most the cap: above it, every sign-up would be BALANCE_CAP.
    signup_test_credit_santim: int = Field(default=BALANCE_CAP_SANTIM, ge=0, le=BALANCE_CAP_SANTIM)
    # HMAC key for the numbers, codes, sign-up tokens, networks and replay keys the phone login stores
    # (ADR-018 Decisions 3–5): a database dump alone gives none of them. From the secret store outside dev
    # and test; rotating it voids every live code and sign-up token.
    auth_hash_secret: str = Field(default=DEV_AUTH_HASH_SECRET, repr=False)
    # Code SMS caps (plan §3.3), rolling: per number and client network an hour and 24 h, per number 24 h
    otp_cap_per_network_hour: int = Field(default=5, ge=1, le=100)
    otp_cap_per_network_day: int = Field(default=10, ge=1, le=500)
    otp_cap_per_number_day: int = Field(default=20, ge=1, le=1000)
    # a network under this many sends to the number in the last hour passes the per-number ceiling (security
    # review MAJOR 1: a stranger filling the ceiling from elsewhere keeps the owner out an hour at most)
    otp_cap_network_floor_hour: int = Field(default=1, ge=1, le=100)
    # Served by GET /config; B21 enforces them (a bid decided within the ceiling or 503; client pings)
    bid_decision_ceiling_ms: int = Field(default=3000, ge=500, le=30_000)
    live_min_ping_interval_ms: int = Field(default=2000, ge=500, le=60_000)
    # G3: the default drop terms (what the admin console's create form starts from), checked at start-up with
    # the admin guardrails minus the safety stop. Env: JSON, e.g. DEFAULT_DROP_LADDER_SANTIM='[200,300]',
    # DEFAULT_DROP_PHASES='[{"from_s":0,"reset_s":300,"kind":"FINAL"}]'.
    default_drop_entry_fee_santim: int = Field(default=DEFAULT_ENTRY_FEE_SANTIM, ge=0)  # ETB 10 (O42)
    default_drop_ladder_santim: tuple[int, ...] = DEFAULT_LADDER_SANTIM
    default_drop_phases: tuple[DefaultPhase, ...] = DEFAULT_DROP_PHASES

    log_level: str = "INFO"
    log_json: bool = True

    engine_heartbeat_s: float = 5.0
    # B07 drop engine (ADR-012). The tick is the sweeper: it runs what is due and arms one-shot timers for
    # what is due before the next tick (closes at deadline + ENGINE_CLOSE_DELAY_MS, TDD §5.3).
    engine_tick_s: float = Field(default=1.0, ge=0.05, le=10.0)
    engine_close_delay_ms: int = Field(default=50, ge=0, le=1000)
    engine_standby_poll_s: float = Field(default=1.0, ge=0.05, le=60.0)
    # Postgres ends the leader-lock session after this long without a statement (a hung leader frees lock 42)
    engine_lock_idle_timeout_s: float = Field(default=30.0, ge=1.0, le=600.0)
    engine_max_concurrency: int = Field(default=8, ge=1, le=64)  # actions at once (one pool conn each)
    relay_batch: int = Field(default=500, ge=1, le=5000)  # outbox rows per relay transaction (TDD §5.4)
    # relay poll interval when the outbox is empty. B31a: at most 500, so contract 0.13.38's "within about a
    # second" (a drop change ends the API's shared drop copies) holds whatever an operator sets
    relay_idle_ms: int = Field(default=50, ge=1, le=500)
    relay_redis_timeout_ms: int = Field(default=1000, ge=10, le=30_000)
    # B07 two-admin approvals (ADR-013): a pause / resume / cancel request waits this long for a second admin
    admin_approval_ttl_s: int = Field(default=900, ge=60, le=24 * 3600)
    # B25e: the start lead, in whole seconds: how far ahead a drop's start must be at admin create, publish
    # and a postpone's new start (its request and its approval). 900 (15 min, players' notice: B25a plan D2)
    # by default and never less in production (`_start_lead_guard`); dev, test and staging may go down to 60
    # for test drops (the owner, 4 Dec 2026). At most a day: a value meant as milliseconds (900000) would
    # refuse every drop.
    min_start_lead_s: int = Field(default=MIN_START_LEAD_MS // 1000, ge=60, le=86_400)

    # B06 rate limits (ADR-011; B04 decision 2). Counts per window; the bid interval is per user per drop.
    rate_limit_bid_interval_ms: int = Field(default=700, ge=1, le=60_000)
    rate_limit_bid_user_count: int = Field(default=10, ge=1)  # any drop: stops spraying unknown drop ids
    rate_limit_bid_user_window_s: int = Field(default=1, ge=1, le=3600)
    rate_limit_login_ip_count: int = Field(default=600, ge=1)  # generous: carrier NAT shares one IP
    rate_limit_login_ip_window_s: int = Field(default=60, ge=1, le=3600)
    rate_limit_refresh_ip_count: int = Field(default=600, ge=1)
    rate_limit_refresh_ip_window_s: int = Field(default=60, ge=1, le=3600)
    rate_limit_refresh_session_count: int = Field(default=10, ge=1)
    # B16: the phone login per client IP (generous: carrier NAT shares one address; the per-number caps and
    # the lock do the real work), and logout
    rate_limit_otp_request_ip_count: int = Field(default=120, ge=1)
    rate_limit_otp_request_ip_window_s: int = Field(default=600, ge=1, le=86_400)
    rate_limit_otp_verify_ip_count: int = Field(default=300, ge=1)
    rate_limit_otp_verify_ip_window_s: int = Field(default=600, ge=1, le=86_400)
    # Security review MAJOR 1(b), MINOR 1: checks of one number from one network (its /64, and its IPv6 /48),
    # every answer counted, so polling for the owner's next code to lock it costs a stranger many networks;
    # and an IPv6 site's (/48) budget across numbers, so rotating /64s doesn't multiply the per-IP ones
    rate_limit_otp_verify_number_net_count: int = Field(default=6, ge=1)
    rate_limit_otp_verify_number_net_window_s: int = Field(default=600, ge=1, le=86_400)
    rate_limit_otp_request_site_count: int = Field(default=600, ge=1)
    rate_limit_otp_request_site_window_s: int = Field(default=600, ge=1, le=86_400)
    rate_limit_otp_verify_site_count: int = Field(default=1500, ge=1)
    rate_limit_otp_verify_site_window_s: int = Field(default=600, ge=1, le=86_400)
    rate_limit_logout_ip_count: int = Field(default=120, ge=1)
    rate_limit_logout_ip_window_s: int = Field(default=60, ge=1, le=3600)
    # B16c: sign-up per client IP (each one needs a fresh verified number: generous for carrier NAT); the
    # handle routes per client IP first (an unknown sign-up token costs a lookup), then per token or user
    rate_limit_signup_ip_count: int = Field(default=120, ge=1)
    rate_limit_signup_ip_window_s: int = Field(default=600, ge=1, le=86_400)
    rate_limit_handles_ip_count: int = Field(default=600, ge=1)
    rate_limit_handles_ip_window_s: int = Field(default=60, ge=1, le=3600)
    rate_limit_handles_count: int = Field(default=60, ge=1)
    rate_limit_handles_window_s: int = Field(default=60, ge=1, le=3600)
    # B16a: the admin user search, per admin (every search is audited; a number is never the key)
    rate_limit_admin_search_count: int = Field(default=30, ge=1)
    rate_limit_admin_search_window_s: int = Field(default=600, ge=1, le=86_400)
    rate_limit_refresh_session_window_s: int = Field(default=60, ge=1, le=3600)
    rate_limit_me_writes_count: int = Field(default=30, ge=1)  # /me/* writes, one bucket per user
    rate_limit_me_writes_window_s: int = Field(default=60, ge=1, le=3600)
    rate_limit_registrations_count: int = Field(default=20, ge=1)  # join + leave, one bucket per user
    rate_limit_registrations_window_s: int = Field(default=60, ge=1, le=3600)
    rate_limit_claims_count: int = Field(default=20, ge=1)  # B10: POST /awards/* writes, per user
    rate_limit_claims_window_s: int = Field(default=60, ge=1, le=3600)
    rate_limit_support_count: int = Field(default=5, ge=1)  # B11: POST /support/cases, per user
    rate_limit_support_window_s: int = Field(default=3600, ge=1, le=86400)
    telebirr_max_in_flight: int = Field(default=64, ge=1, le=10_000)  # per process; over it → 503
    # B09 (ADR-015). Top-ups have their own cap on telebirr calls, so they can't starve logins.
    topup_max_in_flight: int = Field(default=64, ge=1, le=10_000)
    # B11 (security review S1): public log reads at once per process (log.csv, the paged log); over it → 503,
    # so they never hold the connections bids need
    public_log_max_in_flight: int = Field(default=4, ge=1, le=1000)
    # B31 (plan D8): this process's cache of the shared public reads' anonymous bodies
    # (`app/shared/shared_reads.py`), in bytes of keys, headers and bodies; 0 turns it off
    public_read_cache_bytes: int = Field(default=4 * 1024 * 1024, ge=0, le=256 * 1024 * 1024)
    rate_limit_topups_count: int = Field(default=10, ge=1)
    rate_limit_topups_window_s: int = Field(default=60, ge=1, le=3600)
    # Review R4: new orders per user, counted in the DB (a retry of an order isn't a new one).
    topup_new_orders_window_max: int = Field(default=5, ge=1)  # in 15 minutes
    topup_new_orders_day_max: int = Field(default=20, ge=1)  # in an Addis day
    reconcile_concurrency: int = Field(default=24, ge=1, le=64)  # queries at once (B09b: the pools follow it)
    # Only bodies that don't verify: telebirr's own notifies are never limited (plan D18; review R6: per
    # address, per IPv6 /48 and for everyone together).
    rate_limit_webhook_invalid_ip_count: int = Field(default=30, ge=1)
    rate_limit_webhook_invalid_ip_window_s: int = Field(default=60, ge=1, le=3600)
    rate_limit_webhook_invalid_net_count: int = Field(default=60, ge=1)
    rate_limit_webhook_invalid_net_window_s: int = Field(default=60, ge=1, le=3600)
    rate_limit_webhook_invalid_all_count: int = Field(default=120, ge=1)
    rate_limit_webhook_invalid_all_window_s: int = Field(default=60, ge=1, le=3600)
    webhook_max_body_bytes: int = Field(default=8192, ge=1024, le=65_536)
    webhook_read_timeout_s: float = Field(default=5.0, gt=0, le=30)
    # B09d (S2-1): webhook requests doing database work at once per API process; beyond it 503 at once. The
    # API's pool is 10 + 10, so bids keep at least 16 connections.
    webhook_max_in_flight: int = Field(default=4, ge=1, le=16)
    webhook_slot_wait_s: float = Field(default=1.0, gt=0, le=10)  # then 503: telebirr sends it again
    # B09d (S2-15): the worker's hourly alert on unverified webhook bodies stored in the last hour
    webhook_unverified_alert_per_hour: int = Field(default=1000, ge=1)
    redis_op_timeout_ms: int = Field(default=100, ge=5, le=5000)  # slower than this → in-memory fallback
    # Peers whose X-Forwarded-For is trusted (the load balancer): comma-separated IPs/CIDRs, as uvicorn's
    # ProxyHeadersMiddleware takes them. Must be set explicitly in staging/production: with the default, a
    # load balancer at another address would put every user in one per-IP bucket.
    trusted_proxy_ips: str = "127.0.0.1"
    # Keys the rate-limit subject hashes (no IP or id can be read back from Redis). Shared by every API
    # process; must be set (not this dev value) in staging/production. Rotating it only resets the windows.
    rate_limit_key_secret: str = DEV_RATE_LIMIT_KEY

    # B08 live gateway (ADR-014). `POST /live/ticket` runs in the API, everything else in the gateway process.
    live_ws_url: str = "ws://localhost:8001/v1/live"  # handed out by POST /live/ticket, `?ticket=…` appended
    live_ticket_ttl_s: int = Field(default=60, ge=10, le=300)  # TDD §6: usable once, within 60 s
    # Storing (API) and redeeming (gateway) a ticket wait at most this long for Redis. Not the limiter's
    # 100 ms: a reconnect storm queues thousands of these at once (5,000 sockets missed 1.4 % at 100 ms).
    live_redis_timeout_ms: int = Field(default=1000, ge=10, le=30_000)
    rate_limit_ticket_user_count: int = Field(default=30, ge=1)
    rate_limit_ticket_user_window_s: int = Field(default=60, ge=1, le=3600)
    rate_limit_ticket_ip_count: int = Field(default=600, ge=1)  # spectators: carrier NAT shares one IP
    rate_limit_ticket_ip_window_s: int = Field(default=60, ge=1, le=3600)
    # The gateway only reads, with the read-only role, on the PRIMARY: a lagging replica would show a snapshot
    # older than the events after it (plan D14). Production must set it explicitly.
    gateway_database_url: str = "postgresql+asyncpg://drop_readonly:drop@localhost:5432/drop"
    gateway_bid_interval_ms: int = Field(default=200, ge=1, le=5000)  # at most 5 bid messages/s per drop
    gateway_registered_interval_ms: int = Field(default=1000, ge=1, le=60_000)
    gateway_feed_grace_ms: int = Field(default=2000, ge=0, le=60_000)  # back within it → resync; else 1013
    gateway_session_recheck_s: float = Field(default=60.0, ge=0.1, le=3600)
    gateway_clock_sync_s: float = Field(default=10.0, ge=0.1, le=600)
    gateway_max_sockets: int = Field(default=20_000, ge=1)  # per process
    gateway_max_sockets_per_user: int = Field(default=5, ge=1, le=100)  # per process; the oldest is closed
    gateway_max_subscriptions: int = Field(default=10, ge=1, le=100)  # per socket
    gateway_client_msg_limit: int = Field(default=30, ge=1)  # client messages per window, per socket
    gateway_client_msg_window_s: float = Field(default=10.0, ge=0.1, le=600)
    gateway_send_queue_max: int = Field(default=256, ge=8, le=100_000)  # per socket; full → 1013
    gateway_read_concurrency: int = Field(default=8, ge=1, le=64)  # snapshot, `you` and recount reads at once
    # B30: every database read on a socket's path (snapshot, `you`, recount, session checks, clock sample, the
    # probe), its permit wait included, is given up after this long; the socket gets 1013 (reconnect).
    gateway_read_timeout_s: float = Field(default=10.0, gt=0, le=60)
    # B30: the self-probe of a socket's steps (feed, ticket store, a snapshot-path read) runs this often;
    # /livez (Render's check) says "stuck" only after no probe has passed for GATEWAY_STUCK_AFTER_S.
    gateway_probe_s: float = Field(default=5.0, ge=0.1, le=60)
    gateway_stuck_after_s: float = Field(default=30.0, ge=1, le=600)
    # A cached snapshot serves new sockets only this long after its read began: an opt-out of the phone mask
    # sends no event, so this bounds how long a hidden number can still show in new snapshots (plan D10).
    gateway_snapshot_cache_ms: int = Field(default=1000, ge=0, le=10_000)
    # Validate every outgoing message against ws-events.schema.json (plan D15). None → on in dev and test.
    # jsonschema is a dev dependency, so staging and production refuse it.
    gateway_validate_outgoing: bool | None = None

    _KEY_PATHS: ClassVar[tuple[str, ...]] = (
        "jwt_private_key_path",
        "jwt_public_key_path",
        "telebirr_private_key_path",
        "telebirr_public_key_path",
        "admin_jwt_public_key_path",
    )

    @field_validator(*_KEY_PATHS, mode="before")
    @classmethod
    def _no_empty_key_path(cls, value: object, info: ValidationInfo) -> object:
        # B27: `Path("")` is `.`, which the key loaders then open as a directory
        if isinstance(value, str) and not value.strip():
            name = (info.field_name or "key path").upper()
            raise ValueError(f"{name} is set but empty: unset it or name a key file (dev: `make keys`)")
        return value

    @field_validator("sms_hourly_budget_login", "sms_hourly_budget_notices", mode="before")
    @classmethod
    def _empty_budget_is_unset(cls, value: object) -> object:
        # B16b: `.env.example`'s `SMS_HOURLY_BUDGET_*=` lines (no value) mean "not set", not a bad number
        if isinstance(value, str) and not value.strip():
            return None
        return value

    def client_ping_budget(self) -> int:
        """The most client messages a socket that follows the contract sends in one budget window (B21b): a
        ping every `LIVE_MIN_PING_INTERVAL_MS` (what `GET /config` serves) and a `sub` for every subscription
        slot. The budget's window is fixed and starts at a message: `ceil(window / interval)` pings fit, and
        one more when a ping arrives late and the next on time (network jitter: concurrency-clock NIT 1)."""
        pings = math.ceil(self.gateway_client_msg_window_s * 1000 / self.live_min_ping_interval_ms) + 1
        return pings + self.gateway_max_subscriptions

    def gateway_probe_timeout_s(self) -> float:
        """The bound on one self-probe (B30): its Redis round trip, its read, and a second of slack."""
        return self.live_redis_timeout_ms / 1000 + self.gateway_read_timeout_s + 1.0

    def _default_dev_keys(self) -> None:
        """B27: dev and test with the mock telebirr only; an explicit value (even None) is kept."""
        if self.drop_env not in ("dev", "test") or self.telebirr_mode != "mock":
            return
        for name, path in DEV_TELEBIRR_KEYS.items():
            if name not in self.model_fields_set:
                setattr(self, name, path)

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        self._default_dev_keys()
        if self.engine_lock_idle_timeout_s < 3 * self.engine_tick_s:
            raise ValueError("ENGINE_LOCK_IDLE_TIMEOUT_S must be at least 3 ticks (ENGINE_TICK_S)")
        if self.refresh_token_ttl_s > self.session_max_age_s:
            raise ValueError("REFRESH_TOKEN_TTL_S must not exceed SESSION_MAX_AGE_S")
        if self.client_ping_budget() > self.gateway_client_msg_limit:
            # B21b (request 005): a client pinging at the served minimum, a sub in every slot, is never 1008
            raise ValueError(
                "GATEWAY_CLIENT_MSG_LIMIT must leave room for a ping every LIVE_MIN_PING_INTERVAL_MS through "
                "GATEWAY_CLIENT_MSG_WINDOW_S plus GATEWAY_MAX_SUBSCRIPTIONS subs"
            )
        if self.gateway_stuck_after_s <= self.gateway_probe_s + self.gateway_probe_timeout_s():
            # B30: else one slow probe would read as stuck, and Render would restart a gateway that is fine
            raise ValueError(
                "GATEWAY_STUCK_AFTER_S must exceed GATEWAY_PROBE_S plus one probe's bound "
                "(LIVE_REDIS_TIMEOUT_MS + GATEWAY_READ_TIMEOUT_S + 1 s)"
            )
        if (
            self.share_url_template.count("{code}") != 1
            or "{drop_id}" in self.share_url_template
            or not self.share_url_template.startswith(("http://", "https://"))
        ):
            raise ValueError(
                "SHARE_URL_TEMPLATE must be an http(s) URL with exactly one {code} (B19a: links name the "
                "drop's code; {drop_id} is no longer replaced)"
            )
        # B10 (concurrency review H1): a send pass ends before its leases run out, so no row is sent twice
        waves = (self.notify_lease_s - NOTIFY_LEASE_MARGIN_S) // math.ceil(self.notify_send_timeout_s)
        if waves < 1 or self.notify_send_batch > self.notify_send_concurrency * waves:
            raise ValueError(
                "NOTIFY_SEND_BATCH must be at most NOTIFY_SEND_CONCURRENCY × "
                f"(NOTIFY_LEASE_S − {NOTIFY_LEASE_MARGIN_S}) / NOTIFY_SEND_TIMEOUT_S"
            )
        if self.admin_jwt_audience == self.jwt_audience:
            raise ValueError("ADMIN_JWT_AUDIENCE must differ from JWT_AUDIENCE")
        if self.drop_env == "staging":
            # staging talks to the telebirr testbed: mock mode (any `test-<msisdn>` logs in) must be explicit
            if self.telebirr_mode == "mock" and "telebirr_mode" not in self.model_fields_set:
                raise ValueError("TELEBIRR_MODE must be set explicitly in staging (mock lets anyone log in)")
            for name in self._KEY_PATHS:
                path = getattr(self, name)
                if path is not None and _is_dev_key(path):
                    raise ValueError(f"{name.upper()} must not point at tools/keys/ in staging")
        if self.drop_env == "production":
            if self.telebirr_mode != "real":
                raise ValueError("TELEBIRR_MODE must be 'real' in production")
            if self.sms_mode != "afromessage":
                raise ValueError("SMS_MODE must be 'afromessage' in production")
            if self.push_mode != "none":  # B10: the mock would mark pushes sent that nobody got
                raise ValueError("PUSH_MODE must be 'none' in production until telebirr offers push")
            for name in ("database_url", "database_migrator_url", "database_readonly_url"):
                url = getattr(self, name)
                if name not in self.model_fields_set or ":drop@" in url or "@localhost" in url:
                    raise ValueError(f"{name.upper()} must be set explicitly in production (no dev default)")
            # B07: the relay publishes private `user:<id>` events (balance, spend): no open Redis
            redis = urlsplit(self.redis_url)
            if "redis_url" not in self.model_fields_set or redis.hostname in (None, "localhost", "127.0.0.1"):
                raise ValueError("REDIS_URL must be set explicitly in production (no dev default)")
            if not redis.password:
                raise ValueError(
                    "REDIS_URL must carry credentials in production (the relay sends private events)"
                )
            for name in self._KEY_PATHS:
                path = getattr(self, name)
                if path is None or _is_dev_key(path):
                    raise ValueError(f"{name.upper()} must point at a production key (not tools/keys/)")
            for name in (
                "telebirr_app_id",
                "telebirr_short_code",
                "telebirr_notify_url",
                "telebirr_base_url",
            ):
                if name not in self.model_fields_set or not getattr(self, name):
                    raise ValueError(f"{name.upper()} must be set explicitly in production")
            for name in ("telebirr_notify_url", "telebirr_base_url"):
                # the auth-code exchange answer (open id, MSISDN, name) is unsigned: TLS is its only integrity
                if not getattr(self, name).startswith("https://"):
                    raise ValueError(f"{name.upper()} must be https in production")
        # B05: admin tokens and share links (after the older guards, so their errors come first)
        if self.drop_env in ("staging", "production"):
            if self.admin_jwt_public_key_path is None:
                raise ValueError(f"ADMIN_JWT_PUBLIC_KEY_PATH must be set in {self.drop_env}")
            if self.admin_jwt_public_key_path == self.jwt_public_key_path:
                raise ValueError("ADMIN_JWT_PUBLIC_KEY_PATH must not be the user-token key")
            if self.admin_token_max_ttl_s > 3600:  # ADR-010: admin tokens live at most 1 h
                raise ValueError(f"ADMIN_TOKEN_MAX_TTL_S must be at most 3600 in {self.drop_env}")
            if "share_url_template" not in self.model_fields_set or not self.share_url_template.startswith(
                "https://"
            ):
                raise ValueError(f"SHARE_URL_TEMPLATE must be set explicitly to https in {self.drop_env}")
        if not self.consent_version:
            raise ValueError("CONSENT_VERSION must not be empty")
        # B06: the trusted proxy decides the per-IP rate-limit key (ADR-011)
        if self.drop_env in ("staging", "production"):
            if "trusted_proxy_ips" not in self.model_fields_set or not self.trusted_proxy_ips.strip():
                raise ValueError(
                    f"TRUSTED_PROXY_IPS must be set explicitly in {self.drop_env} (the LB's address)"
                )
            if "*" in self.trusted_proxy_ips:
                raise ValueError(f"TRUSTED_PROXY_IPS must not be '*' in {self.drop_env}")
            for entry in (e.strip() for e in self.trusted_proxy_ips.split(",")):
                try:
                    net = ipaddress.ip_network(entry, strict=False)
                except ValueError:
                    raise ValueError(
                        f"TRUSTED_PROXY_IPS entries must be IPs or CIDRs in {self.drop_env}"
                    ) from None
                if net.prefixlen < (8 if net.version == 4 else 32):  # e.g. 0.0.0.0/0 would trust every hop
                    raise ValueError(f"TRUSTED_PROXY_IPS has a network that is too wide in {self.drop_env}")
            if (
                "rate_limit_key_secret" not in self.model_fields_set
                or self.rate_limit_key_secret == DEV_RATE_LIMIT_KEY
                or len(self.rate_limit_key_secret) < 32
            ):
                raise ValueError(f"RATE_LIMIT_KEY_SECRET must be set (32+ characters) in {self.drop_env}")
        # B08: the live gateway (ADR-014)
        if self.drop_env in ("staging", "production"):
            if "live_ws_url" not in self.model_fields_set or not self.live_ws_url.startswith("wss://"):
                raise ValueError(f"LIVE_WS_URL must be set explicitly to wss:// in {self.drop_env}")
            if self.gateway_validate_outgoing:
                raise ValueError(
                    f"GATEWAY_VALIDATE_OUTGOING must be off in {self.drop_env} (jsonschema isn't installed)"
                )
        if self.drop_env == "production":
            url = self.gateway_database_url
            if "gateway_database_url" not in self.model_fields_set or ":drop@" in url or "@localhost" in url:
                raise ValueError("GATEWAY_DATABASE_URL must be set explicitly in production (no dev default)")
        # B10, after the older guards (so their errors come first)
        if self.drop_env in ("staging", "production") and self.sms_mode == "sink":
            # the sink gets real numbers in staging: never in the clear, never by default (security review L5)
            if "sms_mode" not in self.model_fields_set:
                raise ValueError(f"SMS_MODE must be set explicitly in {self.drop_env}")
            sink = urlsplit(self.sms_sink_url)
            if sink.scheme != "https" and sink.hostname not in ("localhost", "127.0.0.1", "::1"):
                raise ValueError("SMS_SINK_URL must be https or on this host outside dev and test")
        self._sms_provider_guards()  # B16b, after B10's
        self._client_config_guards()  # B18, after the older guards (so their errors come first)
        self._start_lead_guard()  # B25e
        self._body_cap_guard()  # B28b, last
        return self

    def _body_cap_guard(self) -> None:
        """B28b: outside dev and test (fail closed) the caps are the contract's numbers. A lower one refuses
        bodies the contract accepts (and nginx passes); a higher one misses staging's 413 and leaves
        production's second line looser than nginx, its first."""
        if self.drop_env in ("dev", "test"):
            return
        for name, contract in (
            ("public_max_body_bytes", PUBLIC_MAX_BODY_BYTES),
            ("admin_max_body_bytes", ADMIN_MAX_BODY_BYTES),
        ):
            if getattr(self, name) != contract:
                raise ValueError(f"{name.upper()} must be {contract} in {self.drop_env} (the contract's cap)")

    def _start_lead_guard(self) -> None:
        """B25e: production (fail closed: any deployment not known to be dev, test or staging) never takes a
        start lead under 15 minutes (`core.schedule.MIN_START_LEAD_MS`, players' notice)."""
        if self.drop_env not in NOT_PRODUCTION and self.min_start_lead_ms < MIN_START_LEAD_MS:
            raise ValueError(
                f"MIN_START_LEAD_S must be at least {MIN_START_LEAD_MS // 1000} in production "
                "(players get 15 minutes' notice of a drop's start)"
            )

    @property
    def min_start_lead_ms(self) -> int:
        """`MIN_START_LEAD_S` in milliseconds, as `core.schedule` takes it (B25e)."""
        return self.min_start_lead_s * 1000

    def _sms_provider_guards(self) -> None:
        """B16b (ADR-018 D2): AfroMessage's settings. Nothing is required with the sink; with
        SMS_MODE=afromessage the token and both budgets everywhere (no send works without a token; the budgets
        are the owner's), an https base URL in staging and production, and a sender name in production."""
        for name in ("afromessage_sender", "afromessage_identifier"):
            value = getattr(self, name)
            if len(value) > 64 or not value.isprintable() or value != value.strip():
                raise ValueError(f"{name.upper()} must be printable, unpadded and at most 64 characters")
        token = self.afromessage_token.get_secret_value()
        if len(token) > 4096 or not (token.isascii() and token.isprintable()) or " " in token:
            raise ValueError("AFROMESSAGE_TOKEN must be one printable ASCII word")  # never echoed (a header)
        base = urlsplit(self.afromessage_base_url)
        if (
            base.scheme not in ("http", "https")
            or not base.hostname
            or base.username is not None
            or base.path not in ("", "/")
            or base.query
            or base.fragment
            or any(c.isspace() for c in self.afromessage_base_url)
        ):
            raise ValueError("AFROMESSAGE_BASE_URL must be an http(s) origin (no path, no credentials)")
        if base.scheme != "https" and base.hostname not in _LOOPBACK:  # the token never in the clear (m4)
            raise ValueError("AFROMESSAGE_BASE_URL must be https (http only to a local mock on this host)")
        if self.drop_env in ("staging", "production") and (
            base.hostname != AFROMESSAGE_API_HOST or base.port not in (None, 443)
        ):  # security-privacy m3: a hosted mock would collect the codes while the phone login is served
            raise ValueError(
                f"AFROMESSAGE_BASE_URL must be https://{AFROMESSAGE_API_HOST} in {self.drop_env}"
            )
        if self.sms_mode != "afromessage":
            return
        if not token:
            raise ValueError("AFROMESSAGE_TOKEN must be set with SMS_MODE=afromessage (the secret store)")
        for name in ("sms_hourly_budget_login", "sms_hourly_budget_notices"):
            if getattr(self, name) is None:
                raise ValueError(f"{name.upper()} must be set with SMS_MODE=afromessage (the owner's number)")
        if self.drop_env == "production" and self.afromessage_sender.casefold() in (
            "",
            AFROMESSAGE_DEFAULT_SENDER.casefold(),
        ):
            raise ValueError(
                "AFROMESSAGE_SENDER must be the approved sender name in production (AfroMessage's default "
                "sender is for beta tests)"
            )

    def _client_config_guards(self) -> None:
        """B18: what `GET /config` serves and the CORS allowlist, checked at start-up (G3, G4, G5)."""
        deployed = self.drop_env in ("staging", "production")
        for origin in self.cors_origin_list:
            if not _ORIGIN.fullmatch(origin):
                raise ValueError(
                    "CORS_ORIGINS entries must be exact origins (lower-case http(s)://host[:port], no "
                    f"path, no wildcard): {origin!r}"
                )
            parts = urlsplit(origin)
            if (parts.scheme, parts.port) in _DEFAULT_PORTS:
                raise ValueError(f"CORS_ORIGINS entries must leave out the default port: {origin!r}")
            if deployed and not origin.startswith("https://"):
                raise ValueError(f"CORS_ORIGINS must be https in {self.drop_env}: {origin!r}")
            if deployed and not _reachable(parts.hostname):
                raise ValueError(f"CORS_ORIGINS must not be a local or private host in {self.drop_env}")
        urls = {
            "terms_url_am": self.terms_url_am,
            "terms_url_en": self.terms_url_en,
            "privacy_url_am": self.privacy_url_am,
            "privacy_url_en": self.privacy_url_en,
        }
        if self.support_chat_url is not None:
            urls["support_chat_url"] = self.support_chat_url
        for name, url in urls.items():
            if not _url_ok(url, https_only=deployed):
                raise ValueError(f"{name.upper()} must be an {'https' if deployed else 'http(s)'} URL")
        for name in ("web_host", "share_host", "media_host"):
            if not _HOST.fullmatch(getattr(self, name)):
                raise ValueError(f"{name.upper()} must be a lower-case host[:port] (no scheme, no path)")
        if self.otp_resend_after_s >= self.otp_code_ttl_s:
            raise ValueError("OTP_RESEND_AFTER_S must be shorter than OTP_CODE_TTL_S")
        self._default_drop_guards()
        if deployed:
            # G4: the dev placeholders never reach a deployment
            for name in (
                "consent_version",
                *urls,
                "support_phone",
                "support_calls_from",
                "web_host",
                "share_host",
                "media_host",
            ):
                if name not in self.model_fields_set or not getattr(self, name):
                    raise ValueError(f"{name.upper()} must be set explicitly in {self.drop_env}")
            for name in ("web_host", "share_host", "media_host"):
                if not _reachable(getattr(self, name).split(":")[0]):
                    raise ValueError(f"{name.upper()} must not be a local host in {self.drop_env}")
            for name, url in urls.items():
                if not _reachable(urlsplit(url).hostname):
                    raise ValueError(f"{name.upper()} must not be a local or private host in {self.drop_env}")
            for name in ("support_phone", "support_calls_from"):
                if not _SUPPORT_NUMBER.fullmatch(getattr(self, name)):
                    raise ValueError(f"{name.upper()} must be + and digits in {self.drop_env}")
            if self.share_url_template != share_url_template_for(self.share_host):  # B23e: the share page
                raise ValueError("SHARE_URL_TEMPLATE must be https://<SHARE_HOST>/d/{code}")
        self._phone_login_guards(deployed)  # B16, after B18's (so their errors come first)
        hosts = self.image_host_allowlist  # B29: raises on a malformed entry
        if self.drop_env == "production" and hosts is None:
            raise ValueError("PRODUCT_IMAGE_HOSTS must list the image CDN's hosts in production")

    def _phone_login_guards(self, deployed: bool) -> None:
        """B16: the code SMS fits 70 characters with WEB_HOST; the caps widen; a real hash key deployed. B28:
        staging's team numbers (`otp_allowed_msisdns`)."""
        allowed = self.otp_allowed_msisdns  # raises on an entry that isn't a number (never echoed: PII)
        if self.drop_env == "staging" and self.otp_login_served and allowed is None:
            raise ValueError(
                "OTP_ALLOWED_NUMBERS must list the team's numbers in staging (it is outside Ethiopia: team "
                "numbers only)"
            )
        if self.drop_env == "production" and allowed is not None:
            raise ValueError("OTP_ALLOWED_NUMBERS must be empty in production (it would keep players out)")
        if len(self.web_host) > max_web_host_length():
            raise ValueError(f"WEB_HOST must be at most {max_web_host_length()} characters (the code SMS)")
        if not self.otp_cap_per_network_hour <= self.otp_cap_per_network_day <= self.otp_cap_per_number_day:
            raise ValueError("OTP caps must widen: OTP_CAP_PER_NETWORK_HOUR ≤ _DAY ≤ OTP_CAP_PER_NUMBER_DAY")
        if deployed and (
            "auth_hash_secret" not in self.model_fields_set
            or self.auth_hash_secret == DEV_AUTH_HASH_SECRET
            or len(self.auth_hash_secret) < 32
        ):
            raise ValueError(f"AUTH_HASH_SECRET must be set (32+ characters) in {self.drop_env}")

    @property
    def image_host_allowlist(self) -> frozenset[str] | None:
        """B29: `PRODUCT_IMAGE_HOSTS` folded to lower case, or None (any host). At most `MAX_IMAGE_HOSTS`."""
        entries = [e.lower() for e in (part.strip() for part in self.product_image_hosts.split(",")) if e]
        if not entries:
            return None
        if len(entries) > MAX_IMAGE_HOSTS:
            raise ValueError(f"PRODUCT_IMAGE_HOSTS lists more than {MAX_IMAGE_HOSTS} hosts")
        for entry in entries:
            if len(entry) > 253 or not _HOST_NAME.fullmatch(entry):
                raise ValueError(f"PRODUCT_IMAGE_HOSTS has an entry that isn't a host name: {entry[:60]!r}")
        return frozenset(entries)

    @property
    def otp_allowed_msisdns(self) -> frozenset[str] | None:
        """B28: `OTP_ALLOWED_NUMBERS` in E.164, or None (every number). At most `MAX_ALLOWED_NUMBERS`."""
        entries = [e for e in (part.strip() for part in self.otp_allowed_numbers.split(",")) if e]
        if not entries:
            return None
        if len(entries) > MAX_ALLOWED_NUMBERS:
            raise ValueError(f"OTP_ALLOWED_NUMBERS lists more than {MAX_ALLOWED_NUMBERS} numbers")
        try:
            return frozenset(normalize_msisdn(entry) for entry in entries)
        except ValueError:
            raise ValueError(
                "OTP_ALLOWED_NUMBERS has an entry that isn't an Ethiopian mobile number"
            ) from None

    @property
    def otp_login_served(self) -> bool:
        """`OTP_LOGIN_ENABLED`, and the codes go to a real SMS provider outside dev and test (security review
        MAJOR 2: the dev sink lists every message it got, so a staging sink would hand out login codes). B16b:
        the real provider is AfroMessage, whose settings refuse to start without a token."""
        return self.otp_login_enabled and (self.drop_env in ("dev", "test") or self.sms_mode == "afromessage")

    @property
    def demo_money(self) -> bool:
        """ADR-018 Decision 7: demo money (`TEST_CREDIT`) is allowed in dev, test and staging, as 0001's guard
        allows it (`GET /config` `money.demo`). Production never: sign-up credits nothing there and an admin
        credit is 409 FLAG_OFF, decided here before any insert reaches the guard."""
        return self.drop_env in NOT_PRODUCTION

    @property
    def paid_play_allowed(self) -> bool:
        """B20d (ADR-021 §4): `paid_play_allowed` for this process. False (production with safer play off): a
        paid join and every bid answer 409 FLAG_OFF. Start-up refuses a `deployment` row that disagrees with
        DROP_ENV (`assert_deployment_env`), so a running process's `drop_env` is its database's."""
        return paid_play_allowed(self.drop_env, safer_play_enabled=self.safer_play_enabled)

    @property
    def signup_credit_santim(self) -> int:
        """B16a: what sign-up credits a new account: `SIGNUP_TEST_CREDIT_SANTIM` where demo money is allowed,
        else 0 (no credit and no error)."""
        return self.signup_test_credit_santim if self.demo_money else 0

    @property
    def mock_login_served(self) -> bool:
        """ADR-018 Decision 1 (the owner, 26 Nov 2026): the telebirr mock's sign-in (any `test-<msisdn>`
        gets in) is served only by dev and test builds, whatever OTP_LOGIN_ENABLED says.

        The real telebirr's sign-in is served wherever it is wired."""
        return self.telebirr_mode == "real" or self.drop_env in ("dev", "test")

    def _default_drop_guards(self) -> None:
        """G3: the admin guardrails (`core.fees`, `core.schedule`: the phases and their kinds, as admin create
        checks them since B26c)."""
        try:
            ladder = validate_ladder_santim(
                [Santim(fee) for fee in self.default_drop_ladder_santim],
                Santim(self.default_drop_entry_fee_santim),
            )
        except ValueError as exc:
            raise ValueError(f"DEFAULT_DROP_LADDER_SANTIM / _ENTRY_FEE_SANTIM: {exc}") from None
        if ladder != "OK":
            raise ValueError(f"the default drop terms break a fee guardrail: {ladder}")
        phases = tuple(Phase(p.from_s, p.reset_s) for p in self.default_drop_phases)
        check, index = validate_phases(phases)
        if check != "OK":
            raise ValueError(f"DEFAULT_DROP_PHASES break a phase guardrail: {check} (phase {index})")
        kinds, at = validate_phase_kinds([p.kind for p in self.default_drop_phases])
        if kinds != "OK":
            raise ValueError(f"DEFAULT_DROP_PHASES break the phase-kind rule: {kinds} (phase {at})")

    @property
    def cors_origin_list(self) -> tuple[str, ...]:
        """`CORS_ORIGINS` split on commas, blanks dropped."""
        return tuple(o.strip() for o in self.cors_origins.split(",") if o.strip())

    @property
    def validate_outgoing(self) -> bool:
        """Whether the gateway validates every outgoing message (plan D15): on in dev and test by default."""
        if self.gateway_validate_outgoing is not None:
            return self.gateway_validate_outgoing
        return self.drop_env in ("dev", "test")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def settings_of(conn: HTTPConnection) -> Settings:
    """The settings the running app was built with (`app.state.settings`), for FastAPI dependencies."""
    settings = getattr(conn.app.state, "settings", None)
    if not isinstance(settings, Settings):
        raise RuntimeError("app.state.settings is not set (use app.entrypoints.api.create_app)")
    return settings
