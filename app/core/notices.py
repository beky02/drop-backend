"""Notifications (PRD §5.4, TDD §2.4; B10 plan §2.2–2.3). Pure: `modules/notifications` reads the DB clock and
the users' switches, then asks these functions when a reminder is due, which channels a notice uses, when a
marketing message may go out, and what it says. Times are integer epoch milliseconds.

- **Reminder windows** (plan D11): the 15-minute reminder in `[start − 15 min, start − 10 min)`. A window
  that was missed (the worker was down) is skipped, never sent late. **One reminder** (B22c D1, O21: one SMS
  15 minutes before): the 1-minute push has no window, so it is never queued; its kind and copy stay, for
  phase 2's push (and a row queued before B22c still renders).
- **Nudges** (B22c): reminders and new-drop alerts, never for a player on a break or excluded (`is_nudge`).
- **Channels** (plan D7): money and win notices always go out (push and SMS); the rest follow the user's
  switches (`reminders_enabled` for push, `sms_reminders` for SMS, `new_drop_alerts` for alerts). A new-drop
  alert is one message: push when there is a push channel, else SMS.
- **Marketing** (new-drop alerts only): not between 23:00 and 07:00 Addis (deferred to 07:00) and at most 3 in
  a rolling 7 days (plan D15).
- **Copy:** Amharic and English drafts for the M6 copy review (TDD §11.3); `om` falls back to English until
  there is Oromo copy (§9), as the share text does.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Final, Literal

from app.core.clock import from_ms, to_ms
from app.core.limits import ADDIS_ABABA
from app.core.money import Santim, format_etb, require_int

NoticeKind = Literal[
    "REMINDER_15M",
    "REMINDER_1M",
    "RESULT_WON",
    "RESULT_LOST",
    "NO_WINNER",
    "POSTPONED",
    "CANCELLED",
    "NEW_DROP",
    "CLAIM_UNREACHABLE",
]
Channel = Literal["PUSH", "SMS"]

KINDS: Final[tuple[str, ...]] = (
    "REMINDER_15M",
    "REMINDER_1M",
    "RESULT_WON",
    "RESULT_LOST",
    "NO_WINNER",
    "POSTPONED",
    "CANCELLED",
    "NEW_DROP",
    "CLAIM_UNREACHABLE",
)
REMINDER_KINDS: Final[tuple[str, ...]] = ("REMINDER_15M", "REMINDER_1M")
LOCALES: Final[tuple[str, ...]] = ("am", "en", "om")  # users.locale CHECK
PUSH_TITLE: Final = "DROP"

_MIN: Final = 60_000
# (opens before start, closes before start): the window in which a reminder may be sent
_REMINDER_WINDOWS: Final[Mapping[str, tuple[int, int]]] = {
    "REMINDER_15M": (15 * _MIN, 10 * _MIN),
    # REMINDER_1M (`(_MIN, 0)`, push only) waits for phase 2's push and its reminder chips (B22c D1, O21)
}
MARKETING_WEEKLY_CAP: Final = 3  # PRD §5.4: never more than 3 marketing messages a week
MARKETING_WINDOW_MS: Final = 7 * 24 * 60 * _MIN  # plan D15: a rolling 7 days
QUIET_FROM_HOUR: Final = 23  # PRD §5.4: no marketing between 11 PM and 7 AM (Addis)
QUIET_UNTIL_HOUR: Final = 7

_ALWAYS: Final = frozenset({"RESULT_WON", "CLAIM_UNREACHABLE"})
_NUDGES: Final = frozenset({*REMINDER_KINDS, "NEW_DROP"})
_MONEY: Final = frozenset({"POSTPONED", "CANCELLED"})


@dataclass(frozen=True, slots=True)
class Prefs:
    """The user's notification switches (`users` columns, TDD §4.1)."""

    reminders_enabled: bool
    sms_reminders: bool
    new_drop_alerts: bool


def _kind(kind: str) -> str:
    if kind not in KINDS:
        raise ValueError(f"unknown notice kind {kind!r}")
    return kind


def due_reminders(start_ms: int, now_ms: int) -> tuple[str, ...]:
    """The reminders whose window is open at `now_ms` for a drop starting at `start_ms` (at most one)."""
    require_int(start_ms, "start_ms")
    require_int(now_ms, "now_ms")
    return tuple(
        kind
        for kind, (opens, closes) in _REMINDER_WINDOWS.items()
        if start_ms - opens <= now_ms < start_ms - closes
    )


def reminder_expires_ms(kind: str, start_ms: int) -> int:
    """When a reminder row stops being worth sending: its window closes."""
    if kind not in _REMINDER_WINDOWS:
        raise ValueError(f"{kind!r} is not a reminder")
    return require_int(start_ms, "start_ms") - _REMINDER_WINDOWS[kind][1]


def is_marketing(kind: str) -> bool:
    """Subject to quiet hours and the weekly cap."""
    return _kind(kind) == "NEW_DROP"


def is_nudge(kind: str) -> bool:
    """A nudge to play (the reminders, a new-drop alert): never queued, sent or written to the inbox for a
    player on a break or excluded (B22c). Results, refunds and the claim's notice still go."""
    return _kind(kind) in _NUDGES


def channels(kind: str, prefs: Prefs, *, push_available: bool, refund_santim: int = 0) -> tuple[Channel, ...]:
    """Where a notice goes (plan §2.3). `refund_santim`: what POSTPONED / CANCELLED gave back to this user."""
    kind = _kind(kind)
    if require_int(refund_santim, "refund_santim") < 0:
        raise ValueError("refund_santim must not be negative")
    push, sms = push_available, True
    if kind == "NEW_DROP":
        if not prefs.new_drop_alerts:
            return ()
        return ("PUSH",) if push_available else ("SMS",)
    if kind in _ALWAYS or (kind in _MONEY and refund_santim > 0):
        pass
    else:
        push = push and prefs.reminders_enabled
        sms = prefs.sms_reminders and kind != "REMINDER_1M"  # PRD §5.4: the 1-min reminder is push only
    found: list[Channel] = []
    if push:
        found.append("PUSH")
    if sms:
        found.append("SMS")
    return tuple(found)


def quiet_release_ms(now_ms: int) -> int:
    """`now_ms`, or the next 07:00 Addis if `now_ms` is in the quiet hours (23:00–07:00 Addis)."""
    local = from_ms(require_int(now_ms, "now_ms")).astimezone(ADDIS_ABABA)
    if QUIET_UNTIL_HOUR <= local.hour < QUIET_FROM_HOUR:
        return now_ms
    day = local.date() if local.hour < QUIET_UNTIL_HOUR else local.date() + timedelta(days=1)
    release = local.replace(
        year=day.year, month=day.month, day=day.day, hour=QUIET_UNTIL_HOUR, minute=0, second=0, microsecond=0
    )
    return to_ms(release)


# ---------------------------------------------------------------- copy (drafts for the M6 review)
_COPY: Final[Mapping[str, Mapping[str, str]]] = {
    "en": {
        "REMINDER_15M": "{product} drop starts in 15 min. Open DROP to be ready.",
        "REMINDER_1M": "{product}: starting in 1 minute — tap to enter.",
        "RESULT_WON": "You won the {product}! Open DROP to claim your prize within 14 days.",
        "RESULT_LOST": "{product} was won by {winner}.",
        "NO_WINNER": "{product} drop ended with no bids. The product moves to a later drop.",
        # the old funding gate's two lines (B25a: no gate; kept to render a row queued before the deploy)
        "POSTPONED_REFUND": "{product} drop is postponed. {amount} is back in your DROP balance.",
        "POSTPONED": "{product} drop is postponed. Join again for the new time.",
        # B25: an admin moved the start; the entry carries over (O6, O28: approved by the owner, 1 Dec 2026)
        "POSTPONED_MOVED": (
            "{product} drop moved to {when} (Addis time). "
            "Your entry carries over to the new time; it isn't refunded."
        ),
        "CANCELLED_REFUND": "{product} drop was cancelled. {amount} is back in your DROP balance.",
        "CANCELLED": "{product} drop was cancelled.",
        "NEW_DROP": "New on DROP: {product}, {when} (Addis time). Entry {fee}.",
        "CLAIM_UNREACHABLE": (
            "We couldn't reach you about your {product} prize. Open DROP and tap 'Call me again'."
        ),
        "CLAIM_UNREACHABLE_LINE": (
            "We couldn't reach you about your {product} prize. "
            "Open DROP and tap 'Call me again', or call {support}."
        ),
        "FREE": "free",
    },
    "am": {
        "REMINDER_15M": "{product} DROP በ15 ደቂቃ ውስጥ ይጀምራል። ዝግጁ ለመሆን DROPን ይክፈቱ።",
        "REMINDER_1M": "{product}፦ በ1 ደቂቃ ውስጥ ይጀምራል — ለመግባት ይንኩ።",
        "RESULT_WON": "{product} አሸንፈዋል! ሽልማትዎን በ14 ቀናት ውስጥ ለመጠየቅ DROPን ይክፈቱ።",
        "RESULT_LOST": "{product}ን {winner} አሸንፏል።",
        "NO_WINNER": "{product} DROP ምንም ጨረታ ሳይቀርብ ተጠናቋል። ምርቱ ወደሚቀጥለው DROP ይዛወራል።",
        "POSTPONED_REFUND": "{product} DROP ተራዝሟል። {amount} ወደ DROP ሂሳብዎ ተመልሷል።",
        "POSTPONED": "{product} DROP ተራዝሟል። ለአዲሱ ሰዓት እንደገና ይቀላቀሉ።",
        "POSTPONED_MOVED": (  # a draft for the M6 copy review, as every line here
            "{product} DROP ወደ {when} (በአዲስ አበባ ሰዓት) ተዛውሯል። የመግቢያ ክፍያዎ ለአዲሱ ሰዓት ይቆያል፤ ተመላሽ አይደረግም።"
        ),
        "CANCELLED_REFUND": "{product} DROP ተሰርዟል። {amount} ወደ DROP ሂሳብዎ ተመልሷል።",
        "CANCELLED": "{product} DROP ተሰርዟል።",
        "NEW_DROP": "አዲስ DROP፦ {product}፣ {when} (በአዲስ አበባ ሰዓት)። መግቢያ {fee}።",
        "CLAIM_UNREACHABLE": "ስለ {product} ሽልማትዎ ልናገኝዎ አልቻልንም። DROPን ከፍተው 'እንደገና ይደውሉልኝ' ይንኩ።",
        "CLAIM_UNREACHABLE_LINE": (
            "ስለ {product} ሽልማትዎ ልናገኝዎ አልቻልንም። DROPን ከፍተው 'እንደገና ይደውሉልኝ' ይንኩ፣ ወይም {support} ይደውሉ።"
        ),
        "FREE": "ነጻ",
    },
}


def copy_locale(locale: str) -> str:
    """The copy language for a user's locale: am or en (anything else, `om` included, gets English)."""
    return locale if locale in _COPY else "en"


def _text(params: Mapping[str, object], key: str) -> str:
    if key not in params:
        raise ValueError(f"notice params need {key!r}")
    value = params[key]
    if type(value) is not str:
        raise TypeError(f"{key} must be a str")
    return value


def _int(params: Mapping[str, object], key: str) -> int:
    if key not in params:
        raise ValueError(f"notice params need {key!r}")
    return require_int(params[key], key)


def _addis(at_ms: int) -> str:
    """dd/mm HH:MM in Addis time (the SMS's `{when}`)."""
    return from_ms(at_ms).astimezone(ADDIS_ABABA).strftime("%d/%m %H:%M")


def render(kind: str, locale: str, params: Mapping[str, object], *, support_phone: str = "") -> str:
    """The text of a notice (the SMS, and the push body under `PUSH_TITLE`). `params` are what the
    notification row stores (no personal data): `product` always; `winnerHandle` (RESULT_LOST); `refundSantim`
    (POSTPONED, CANCELLED); `startAt` (epoch ms) and `entryFeeSantim` (NEW_DROP); `startAt` (epoch ms, the new
    start) on an admin's postpone (B25: POSTPONED with no refund, the entry carried over), which the old
    funding gate's POSTPONED never has (no gate since B25a: its lines render rows queued before the
    deploy)."""
    kind = _kind(kind)
    copy = _COPY[copy_locale(locale)]
    fields: dict[str, str] = {"product": _text(params, "product")}
    key = kind
    if kind == "RESULT_LOST":
        fields["winner"] = _text(params, "winnerHandle")
    elif kind in _MONEY:
        refund = _int(params, "refundSantim")
        if refund > 0:
            key, fields["amount"] = f"{kind}_REFUND", format_etb(Santim(refund))
        elif kind == "POSTPONED" and "startAt" in params:  # B25: an admin moved the start, nothing refunded
            key, fields["when"] = "POSTPONED_MOVED", _addis(_int(params, "startAt"))
    elif kind == "NEW_DROP":
        fields["when"] = _addis(_int(params, "startAt"))
        fee = _int(params, "entryFeeSantim")
        fields["fee"] = copy["FREE"] if fee == 0 else format_etb(Santim(fee))
    elif kind == "CLAIM_UNREACHABLE" and support_phone:
        key, fields["support"] = "CLAIM_UNREACHABLE_LINE", support_phone
    return copy[key].format(**fields)
