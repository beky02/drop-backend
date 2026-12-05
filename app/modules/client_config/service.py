"""`GET /config`'s body (B18; contract 0.13.1 `Config`, joint plan A1). No I/O: the caller passes the flags.

Every value comes from the process's settings, except `flags.topup` and `flags.paidBidding`, which are the
`TOPUP_ENABLED` and `PAID_BIDDING_ENABLED` rows (read through the flags' 5 s cache by the router). The body is
the same for every caller (nothing personal, no time), so its ETag changes only when a setting or a flag does.

Where the other flags come from (plan §6, conflict 5):
- `otpLogin`: `Settings.otp_login_served` (B16c: sign-up is served, so a new number can finish): on, and
  outside dev and test only with a real SMS provider.
- `telebirrLogin`: `TELEBIRR_MODE=real` (phase 2): false in phase 1; the mock's sign-in: dev and test only.
- `saferPlay`: `SAFER_PLAY_ENABLED` (G2, off in phase 1).
- `money.demo`: `Settings.demo_money`, not production: the deployments where the database allows TEST_CREDIT
  (migration 0001), where sign-up credits demo money (B16a).
- `display` (B33): `LAUNCH_MODE` and `MIN_PLAYERS_TO_SHOW` (false and 50 by default, V3-1), per deployment.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Final

from app.core.fees import max_spend
from app.core.money import Santim
from app.core.text_rules import CLAIM_NAME_RULE, HANDLE_RULE, TextRule
from app.shared.config import Settings

OTP_CODE_LENGTH: Final = 6  # the contract's `otp.codeLength` const
PHONE: Final = {"countryCode": "+251", "nationalLength": 9, "leadingDigits": ["9", "7"]}  # `core.phone`


def _rule(rule: TextRule) -> dict[str, Any]:
    return {"minLength": rule.min_length, "maxLength": rule.max_length, "pattern": rule.pattern}


def config_body(settings: Settings, *, topup: bool, paid_bidding: bool) -> dict[str, Any]:
    """The `Config` object. `topup` / `paid_bidding`: the two flags, read by the caller."""
    ladder = [int(fee) for fee in settings.default_drop_ladder_santim]
    entry = settings.default_drop_entry_fee_santim
    return {
        "flags": {
            "otpLogin": settings.otp_login_served,
            "telebirrLogin": settings.telebirr_mode == "real",
            "topup": topup,
            "paidBidding": paid_bidding,
            "saferPlay": settings.safer_play_enabled,
        },
        "money": {"demo": settings.demo_money},
        "consent": {
            "currentVersion": settings.consent_version,
            "termsUrl": {"am": settings.terms_url_am, "en": settings.terms_url_en},
            "privacyUrl": {"am": settings.privacy_url_am, "en": settings.privacy_url_en},
        },
        "phone": PHONE,
        "otp": {
            "codeLength": OTP_CODE_LENGTH,
            "ttlS": settings.otp_code_ttl_s,
            "resendAfterS": settings.otp_resend_after_s,
            "maxTries": settings.otp_max_tries,
            "lockoutS": settings.otp_lockout_s,
            "voice": False,  # O35: no voice codes in phase 1
        },
        "handle": _rule(HANDLE_RULE),
        "claimName": _rule(CLAIM_NAME_RULE),
        "bid": {"decisionCeilingMs": settings.bid_decision_ceiling_ms},
        "live": {"minPingIntervalMs": settings.live_min_ping_interval_ms},
        "support": {
            "phone": settings.support_phone,
            "callsFrom": settings.support_calls_from,
            "chatUrl": settings.support_chat_url,
        },
        "links": {"webHost": settings.web_host, "shareHost": settings.share_host},
        "defaultDrop": {
            "entryFeeSantim": entry,
            "ladderSantim": ladder,
            "phases": [
                {"fromS": p.from_s, "resetS": p.reset_s, "kind": p.kind} for p in settings.default_drop_phases
            ],
            "maxSpendSantim": int(max_spend(Santim(entry), [Santim(fee) for fee in ladder])),
        },
        # B33 (V3-1): settings, not flags; the app hides counts below the threshold while launch mode is on
        "display": {"launchMode": settings.launch_mode, "minPlayersToShow": settings.min_players_to_show},
        "minAppBuild": settings.min_app_build,
    }


def encode(body: dict[str, Any]) -> bytes:
    """Canonical JSON (sorted keys, no spaces, ASCII), so equal bodies are equal bytes and share an ETag."""
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def etag_of(content: bytes) -> str:
    """A strong ETag: the body's SHA-256, 128 bits of it."""
    return f'"{hashlib.sha256(content).hexdigest()[:32]}"'


def not_modified(if_none_match: str | None, etag: str) -> bool:
    """RFC 9110 §13.1.2: `*`, or any listed tag equal to ours by the weak comparison (`W/` ignored)."""
    if if_none_match is None:
        return False
    if if_none_match.strip() == "*":
        return True
    ours = etag.removeprefix("W/")
    return any(tag.strip().removeprefix("W/") == ours for tag in if_none_match.split(","))
