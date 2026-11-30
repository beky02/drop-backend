"""AfroMessage (B16b; ADR-018 Decision 2): `SmsPort` over AfroMessage's REST API, `SMS_MODE=afromessage`.

The API is the docs' word (https://afromessage.com/developers, read 30 Nov 2026), not verified behaviour: the
owner's test send (`make sms-test`) checks it. What this adapter does:

- **Send:** one `POST /api/send` with `Authorization: Bearer <token>` and a JSON body `{to, message}`, plus
  `sender` (the approved sender name; `AfroMessage`, its default, is left out) and `from` (the identifier)
  when set. **POST only:** the number and the text never sit in a URL, so no access log holds a code. No
  `callback` (B16f): nothing unsigned is trusted.
  No retry here (plan D2): a retry after an unclear answer could send a second code and bill twice.
- **The answer → `SmsUnavailable.maybe_sent`** (B16 security review MINOR 2): never reached (a connect error
  or timeout, no free connection) or refused (a 3xx or 4xx, or an `acknowledge` of error, fail(ed), failure) →
  False: surely not sent, so a login code is voided and uncounted. No answer (a read or write timeout, a
  dropped connection, the total deadline), a 5xx, or a 2xx we can't read (not JSON, no `acknowledge`,
  any other word, "success" without a usable message id) → True: it may arrive, so the code stays live and
  counted, and the worker never sends that notice again.
- **The budget** (`SmsBudget`, plan D4) is taken before the request: spent → surely not sent, no request, with
  the wait until it opens again; given back when the send surely never went out (never reached, refused).
- **The status lookup** (`delivery_status`): `GET /api/status?id=<message id>`, the truth about a delivery (a
  callback is only a hint, B16f). AfroMessage allows 30 a minute and blocks for 2 minutes past that, so this
  process makes at most `STATUS_PER_MINUTE` and none for `STATUS_BLOCK_S` after a 429. `cost` isn't read
  (plan D5: no money arithmetic here).
- **Nothing personal leaves** (CLAUDE.md rule 11): fixed messages raised `from None` (no httpx exception,
  which holds the request, is chained); one warning per failure with a reason code, the HTTP status and the
  purpose; never the number, the text, the token or AfroMessage's answer (it echoes the number and the text).
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

import httpx

from app.adapters.sms.budget import SmsBudget
from app.shared.config import AFROMESSAGE_DEFAULT_SENDER, Settings
from app.shared.logging import get_logger
from app.shared.ports import SmsUnavailable

log = get_logger(__name__)

PROVIDER_REF_PREFIX: Final = "afromessage:"
SEND_PATH: Final = "/api/send"
STATUS_PATH: Final = "/api/status"
STATUS_PER_MINUTE: Final = 25  # AfroMessage: 30 a minute; a margin for clocks and other callers
STATUS_WINDOW_S: Final = 60.0
STATUS_BLOCK_S: Final = 120.0  # AfroMessage blocks status lookups for 2 minutes past the limit
CONNECT_TIMEOUT_S: Final = 2.0
# The adapter's own deadline, as a share of NOTIFY_SEND_TIMEOUT_S: it ends first, so the worker's `wait_for`
# (the same timeout) sees the adapter's answer (`maybe_sent`), not a bare TimeoutError.
SEND_DEADLINE_SHARE: Final = 0.8
_MESSAGE_ID: Final = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_STATUS: Final = re.compile(r"[A-Za-z0-9 _-]{1,32}")
# `acknowledge` words that refuse (security-privacy m1); any other word but "success" is unclear: maybe sent.
_REFUSALS: Final = frozenset({"error", "fail", "failed", "failure"})
# Never reached: nothing went out, so nothing can arrive.
_NOT_SENT: Final = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
    httpx.UnsupportedProtocol,
    httpx.LocalProtocolError,
)


class SmsStatusUnavailable(Exception):  # noqa: N818 - reads like SmsUnavailable at call sites
    """A status lookup that couldn't be made or read. A fixed message, never the provider's answer."""


@dataclass(frozen=True, slots=True)
class SmsDelivery:
    """What AfroMessage says became of a message: its `status` (e.g. `DELIVRD`, `UNDELIV`) and `parts` (the
    SMS it was split into, each billed), when it says."""

    status: str
    parts: int | None


class AfroMessageSms:
    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        sender: str = "",
        identifier: str = "",
        timeout_s: float,
        budget: SmsBudget | None,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """`timeout_s`: the whole call's deadline (connect, a free connection, send and answer together)."""
        if not token:
            raise ValueError("AfroMessage needs a token")
        # AfroMessage's default sender is what no `sender` sends as: leave it out, as its docs say
        self._sender = "" if sender.casefold() == AFROMESSAGE_DEFAULT_SENDER.casefold() else sender
        self._identifier = identifier
        self._timeout_s = timeout_s
        self._budget = budget
        self._clock = clock
        self._status_times: deque[float] = deque()
        self._status_blocked_until = 0.0
        short = min(timeout_s / 2, CONNECT_TIMEOUT_S)  # a wait for a connection never uses the whole deadline
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {token}"},  # the only place the token lives here
            timeout=httpx.Timeout(timeout_s, connect=short, pool=short),
            follow_redirects=False,  # a redirect is a refusal: the token never follows one
            transport=transport,
        )

    def __repr__(self) -> str:
        return "AfroMessageSms()"

    async def send_sms(self, msisdn: str, text: str, *, purpose: str, locale: str) -> str:
        if self._budget is not None:
            wait_s = await self._budget.take(purpose)
            if wait_s is not None:
                raise SmsUnavailable("the hourly SMS budget is spent", retry_after_s=wait_s)
        body = {"to": msisdn, "message": text}
        if self._sender:
            body["sender"] = self._sender
        if self._identifier:
            body["from"] = self._identifier
        resp: httpx.Response | None = None
        reason: str | None = None
        try:
            async with asyncio.timeout(self._timeout_s):
                resp = await self._client.post(SEND_PATH, json=body)
        except _NOT_SENT:
            reason = "UNREACHABLE"
        except (httpx.HTTPError, TimeoutError):  # the request may have gone out; the answer didn't come back
            reason = "NO_ANSWER"
        # raised out here, so no httpx exception (it holds the request: the token, the number, the text) is
        # even kept as the context
        ref = None
        if resp is not None:
            reason, ref = _read_send(resp)
        if reason is None and ref is not None:
            return ref
        failure = _failed(reason or "UNCLEAR", purpose, None if resp is None else resp.status_code)
        if not failure.maybe_sent and self._budget is not None:
            await self._budget.give_back(purpose)  # surely never went out: it spends nothing (m2)
        raise failure

    async def delivery_status(self, provider_ref: str) -> SmsDelivery:
        """The status of a message `send_sms` returned (`afromessage:<id>`, or the bare id). ValueError for an
        id that isn't one; `SmsStatusUnavailable` when over the limit, blocked, or the answer isn't usable."""
        message_id = provider_ref.removeprefix(PROVIDER_REF_PREFIX)
        if not _MESSAGE_ID.fullmatch(message_id):
            raise ValueError("not an AfroMessage message id")
        self._status_slot()
        resp: httpx.Response | None = None
        try:
            async with asyncio.timeout(self._timeout_s):
                resp = await self._client.get(STATUS_PATH, params={"id": message_id})
        except (httpx.HTTPError, TimeoutError):
            pass
        if resp is None:
            raise SmsStatusUnavailable("AfroMessage did not answer the status lookup")
        if resp.status_code == 429:
            self._status_blocked_until = self._clock() + STATUS_BLOCK_S
            raise SmsStatusUnavailable("AfroMessage is limiting status lookups: wait 2 minutes")
        if resp.status_code != 200:
            raise SmsStatusUnavailable("AfroMessage refused the status lookup")
        return _delivery(resp)

    def _status_slot(self) -> None:
        now = self._clock()
        if now < self._status_blocked_until:
            raise SmsStatusUnavailable("status lookups are paused after AfroMessage's limit")
        while self._status_times and self._status_times[0] <= now - STATUS_WINDOW_S:
            self._status_times.popleft()
        if len(self._status_times) >= STATUS_PER_MINUTE:
            raise SmsStatusUnavailable("too many status lookups this minute")
        self._status_times.append(now)

    async def aclose(self) -> None:
        await self._client.aclose()
        if self._budget is not None:
            await self._budget.aclose()


# The fixed messages, by reason; `maybe_sent` as the module docstring says.
_FAILURES: Final[dict[str, tuple[str, bool]]] = {
    "UNREACHABLE": ("AfroMessage could not be reached", False),
    "REFUSED": ("AfroMessage refused the message", False),
    "NO_ANSWER": ("AfroMessage did not answer", True),
    "SERVER_ERROR": ("AfroMessage failed with a server error", True),
    "UNCLEAR": ("AfroMessage answered something else", True),
}


def _failed(reason: str, purpose: str, http_status: int | None = None) -> SmsUnavailable:
    message, maybe_sent = _FAILURES[reason]
    log.warning(
        "sms.afromessage_failed",
        reason=reason,
        http_status=http_status,
        purpose=purpose,
        maybe_sent=maybe_sent,
    )
    return SmsUnavailable(message, maybe_sent=maybe_sent)


def _json_object(resp: httpx.Response) -> dict[str, Any] | None:
    try:
        answer = resp.json()
    except ValueError:  # not JSON (json.JSONDecodeError and UnicodeDecodeError are ValueErrors)
        return None
    return answer if isinstance(answer, dict) else None


def _read_send(resp: httpx.Response) -> tuple[str | None, str | None]:
    """(None, the provider ref) when AfroMessage took the message, else (the failure's reason, None)."""
    status = resp.status_code
    if 300 <= status < 500:  # refused before sending (a redirect isn't followed)
        return "REFUSED", None
    if not 200 <= status < 300:
        return "SERVER_ERROR", None
    answer = _json_object(resp)
    acknowledge = None if answer is None else answer.get("acknowledge")
    if answer is None or not isinstance(acknowledge, str):
        return "UNCLEAR", None
    word = acknowledge.strip().lower()
    if word in _REFUSALS:
        return "REFUSED", None
    if word != "success":
        return "UNCLEAR", None
    inner = answer.get("response")
    message_id = inner.get("message_id") if isinstance(inner, dict) else None
    if isinstance(message_id, int) and not isinstance(message_id, bool):
        message_id = str(message_id)
    if not isinstance(message_id, str) or not _MESSAGE_ID.fullmatch(message_id):
        return "UNCLEAR", None
    return None, PROVIDER_REF_PREFIX + message_id


def _delivery(resp: httpx.Response) -> SmsDelivery:
    answer = _json_object(resp)
    if answer is not None and isinstance(answer.get("response"), dict):  # wrapped like the send's answer
        acknowledge = answer.get("acknowledge")
        if isinstance(acknowledge, str) and acknowledge.strip().lower() != "success":
            raise SmsStatusUnavailable("AfroMessage refused the status lookup")
        answer = answer["response"]
    status = None if answer is None else answer.get("status")
    if not isinstance(status, str) or not _STATUS.fullmatch(status):
        raise SmsStatusUnavailable("AfroMessage answered the status lookup with something else")
    parts = answer.get("parts") if answer is not None else None
    if isinstance(parts, str) and parts.isascii() and parts.isdigit():
        parts = int(parts)
    if not isinstance(parts, int) or isinstance(parts, bool) or parts < 0:
        parts = None
    return SmsDelivery(status=status, parts=parts)


def afromessage_from_settings(
    settings: Settings,
    *,
    budget: SmsBudget | None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> AfroMessageSms:
    """The adapter from the `AFROMESSAGE_*` settings. `budget` None only for the owner's one test send."""
    return AfroMessageSms(
        base_url=settings.afromessage_base_url,
        token=settings.afromessage_token.get_secret_value(),
        sender=settings.afromessage_sender,
        identifier=settings.afromessage_identifier,
        timeout_s=settings.notify_send_timeout_s * SEND_DEADLINE_SHARE,
        budget=budget,
        transport=transport,
    )
