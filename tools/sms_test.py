"""Send one real test SMS through AfroMessage (B16b): the owner's check of the account, the token, the sender
name and the number format. It spends AfroMessage balance, so only the owner runs it, by hand.

    make sms-test                              # the English code SMS
    make sms-test LOCALE=am STATUS_AFTER=20    # the Amharic one, then one status lookup 20 s later

It reads `AFROMESSAGE_TOKEN`, `AFROMESSAGE_SENDER`, `AFROMESSAGE_IDENTIFIER`, `AFROMESSAGE_BASE_URL` and
`WEB_HOST` from the environment (`make` loads `.env`), whatever `SMS_MODE` says: `make dev` can keep the sink.
It asks for the number without echoing it (never on the command line, which `ps` and the shell history keep),
shows it masked, and sends only after a typed `y`; it refuses to run without a terminal, so it can't send by
accident from a pipe or CI.
What it sends is the login SMS (`core.otp.sms_text`) with a random sample code that logs nobody in: the copy,
its length and the WebOTP line are checked on a real phone. No budget is taken (one SMS, by hand).

It prints the masked number, the sample code, AfroMessage's message id and, with `--status-after`, one status
lookup; never the full number or the token. A refusal is printed in AfroMessage's fixed words (never its
answer, which echoes the number and the text).
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import secrets
import sys
from collections.abc import Awaitable, Callable, Sequence
from typing import Final

import httpx

from app.adapters.sms.afromessage import SmsStatusUnavailable, afromessage_from_settings
from app.core.otp import SMS_LOCALES, format_code, sms_text
from app.core.phone import mask_msisdn, normalize_msisdn
from app.shared.config import AFROMESSAGE_DEFAULT_SENDER, Settings
from app.shared.ports import SmsUnavailable

PURPOSE: Final = "SMS_TEST"  # the outbound log's code: not a login code
MAX_STATUS_AFTER_S: Final = 600


async def run(
    settings: Settings,
    *,
    locale: str,
    status_after_s: int,
    ask_number: Callable[[], str],
    confirm: Callable[[str], str],
    out: Callable[[str], None],
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> int:
    """One test send → its exit code (0 sent, 1 not sent). Nothing goes out before `confirm` answers y."""
    if not settings.afromessage_token.get_secret_value():
        out("AFROMESSAGE_TOKEN is not set: put the dashboard's token in .env (never commit it)")
        return 1
    try:
        msisdn = normalize_msisdn(ask_number().strip())
    except ValueError:
        out("That is not an Ethiopian mobile number (09…, 07…, +2519… or +2517…). Nothing sent.")
        return 1
    name = settings.afromessage_sender
    default = name.casefold() in ("", AFROMESSAGE_DEFAULT_SENDER.casefold())
    sender = "AfroMessage's default sender" if default else f'sender "{name}"'
    question = (
        f"Send one test SMS ({locale}, {sender}) to {mask_msisdn(msisdn)}? "
        "It spends AfroMessage balance. Type y to send: "
    )
    if confirm(question).strip().lower() != "y":
        out("Nothing sent.")
        return 1
    code = format_code(secrets.randbelow(10**6))
    sms = afromessage_from_settings(settings, budget=None, transport=transport)
    try:
        try:
            text = sms_text(code, locale, settings.web_host)
            ref = await sms.send_sms(msisdn, text, purpose=PURPOSE, locale=locale)
        except SmsUnavailable as exc:
            maybe = "it may still arrive" if exc.maybe_sent else "it was not sent"
            out(f"Not sent: {exc} ({maybe}).")
            return 1
        out(f"Sent to {mask_msisdn(msisdn)}: sample code {code} (it logs nobody in), message id {ref}")
        if status_after_s > 0:
            await sleep(status_after_s)
            try:
                delivery = await sms.delivery_status(ref)
            except SmsStatusUnavailable as exc:
                out(f"Status: unknown ({exc})")
            else:
                parts = "?" if delivery.parts is None else str(delivery.parts)
                out(f"Status after {status_after_s} s: {delivery.status}, {parts} part(s)")
        return 0
    finally:
        await sms.aclose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--locale", default="en", choices=SMS_LOCALES)
    parser.add_argument(
        "--status-after", type=int, default=0, help="seconds before one status lookup (0: none)"
    )
    args = parser.parse_args(argv)
    if not 0 <= args.status_after <= MAX_STATUS_AFTER_S:
        print(f"sms-test: --status-after must be 0..{MAX_STATUS_AFTER_S}", file=sys.stderr)
        return 2
    if not sys.stdin.isatty():
        print("sms-test: run it in a terminal (it asks for the number and a y)", file=sys.stderr)
        return 2
    settings = Settings()
    return asyncio.run(
        run(
            settings,
            locale=args.locale,
            status_after_s=args.status_after,
            ask_number=lambda: getpass.getpass("Phone number (not shown): "),
            confirm=input,
            out=print,
        )
    )


if __name__ == "__main__":
    sys.exit(main())
