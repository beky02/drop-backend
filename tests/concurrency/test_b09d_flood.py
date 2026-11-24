"""B09d criterion 1 (S2-1): under a flood of replays an honest bid before the deadline is accepted, as it is
under the same flood of forged bodies. Webhooks never hold more than their slots of the pool bids use.

**The two bid tests (B13, `make perf`)** run as production does: the API is its own uvicorn process (the
app role's pool of 10 + 10, the default webhook slots), the flood comes from another process
(`_flood_client.py`, 120 requests in flight over real sockets), and the bid is sent from here over a real
socket, 1.5 s before the deadline. Before B13 they shared this process's event loop with the bid, so under
coverage the loop decided, also for the forged baseline. Numbers: `build/b09d_flood.json`.

**B13a (M5):** each also asserts the flood is the flood it claims to be (`_flood_client.flood_problems`):
replays answered 200, forged bodies 4xx, no transport errors, and answers still coming after the bid was
answered (the test writes `mark` to the client's stdin at that moment).

**The slot test** stays in `make verify` (in-process: it counts the pool's checked-out connections).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import subprocess
import sys
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.adapters.telebirr.signing import sign_fields
from app.core.money import Santim
from app.modules.lifecycle import service as lifecycle
from app.modules.wallet.interface import LedgerType, RefType, credit
from app.shared.db import create_engine, db_now_ms, tx
from tests._bidders import live_drop, register
from tests._db import DbUrls, set_test_flags
from tests._keys import APP_ID, KeySet
from tests._payments import PAYMENT_HOOK, PayRig
from tests._perf import report
from tests._processes import consented, processes, until_up
from tests.concurrency._flood_client import flood_problems

pytestmark = pytest.mark.slow

IN_FLIGHT = 120  # webhook requests in flight at once, all the time
FLOOD_S = 6.0
SLOTS = 4  # WEBHOOK_MAX_IN_FLIGHT's default
DECIDED_WITHIN_S = 1.2  # the bid is sent 1.5 s before the deadline
CLIENT = Path(__file__).with_name("_flood_client.py")
FORGED = b'{"notifyType":"PAYMENT","sign":"forged"}'


async def _superuser(urls: DbUrls, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(urls.admin)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


async def _signed_paid(engine: AsyncEngine, keys: KeySet, order: str) -> bytes:
    async with engine.connect() as conn:
        now = await db_now_ms(conn)
    fields = {
        "notifyType": "PAYMENT",
        "appId": APP_ID,
        "merchOrderId": order,
        "status": "PAID",
        "amount": "50.00",
        "notifyTime": now.isoformat(),
        "tradeNo": f"T{uuid.uuid4().hex[:12]}",
    }
    return json.dumps(sign_fields(keys.telebirr_private(), fields)).encode()


class _Flood(dict[str, Any]):
    """The client's counts, once it has finished; `mark()` tells it the bid was answered."""

    def __init__(self, proc: subprocess.Popen[str]) -> None:
        super().__init__()
        self._proc = proc

    def mark(self) -> None:
        assert self._proc.stdin is not None
        self._proc.stdin.write("mark\n")
        self._proc.stdin.flush()


@contextlib.asynccontextmanager
async def _flood(url: str, body: bytes, tmp: Path) -> AsyncIterator[_Flood]:
    """The flood client as a process; yields once its requests are out, then its counts."""
    body_file = tmp / "body.bin"
    body_file.write_bytes(body)
    proc = subprocess.Popen(  # noqa: ASYNC220 - spawning doesn't block; our interpreter, our script
        [sys.executable, str(CLIENT), url, str(body_file), str(IN_FLIGHT), str(FLOOD_S)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:  # B13 review L7: a client that never got going is killed, not left running
        assert proc.stdout is not None
        ready = await asyncio.to_thread(proc.stdout.readline)
        assert ready.strip() == "ready", ready
    except BaseException:
        proc.kill()
        await asyncio.to_thread(proc.communicate)
        raise
    answers = _Flood(proc)
    try:
        await asyncio.sleep(0.8)  # the flood has formed
        yield answers
    finally:
        out, _ = await asyncio.to_thread(proc.communicate, timeout=FLOOD_S + 30)
        answers.update(json.loads(out.strip().splitlines()[-1]))


async def _honest_bid_under(kind: str, urls: DbUrls, keys: KeySet, redis_url: str, tmp: Path) -> None:
    await set_test_flags(urls, TOPUP_ENABLED=True, PAID_BIDDING_ENABLED=True)
    engine = create_engine(urls.app, pool_size=2, max_overflow=0)
    try:
        with processes(urls, keys, redis_url, tmp / "logs", worker=False) as (api, mock):
            await until_up(api, mock)
            async with httpx.AsyncClient(base_url=api, timeout=10) as client:
                auth = await consented(client)
                user = uuid.UUID((await client.get("/v1/me", headers=auth)).json()["userId"])
                async with tx(engine) as conn:
                    ref = uuid.uuid4()
                    await credit(
                        conn, user, Santim(50_000), LedgerType.TEST_CREDIT, RefType.TEST, ref, f"f:{ref}"
                    )
                drop = uuid.UUID(str(await live_drop(engine)))
                async with tx(engine) as conn:
                    await register(conn, drop, user, 0, await db_now_ms(conn))
                body = FORGED
                if kind == "replay":  # a processed message, its 3 copies stored: finished
                    created = await client.post(
                        "/v1/wallet/topups",
                        json={"amountSantim": 5000},
                        headers={**auth, "Idempotency-Key": str(uuid.uuid4())},
                    )
                    assert created.status_code == 201, created.text
                    body = await _signed_paid(engine, keys, created.json()["id"])
                    for _ in range(3):
                        hooked = await client.post(
                            PAYMENT_HOOK, content=body, headers={"content-type": "application/json"}
                        )
                        assert hooked.status_code == 200, hooked.text
                async with _flood(f"{api}{PAYMENT_HOOK}", body, tmp) as answers:
                    await _superuser(
                        urls,
                        "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) "
                        "+ interval '1500 milliseconds' WHERE id = :d",
                        d=drop,
                    )
                    sent = time.monotonic()
                    try:
                        async with asyncio.timeout(DECIDED_WITHIN_S):
                            bid = await client.post(
                                f"/v1/drops/{drop}/bids",
                                json={"expectedBidNumber": 1, "useFreeToken": False},
                                headers={**auth, "Idempotency-Key": str(uuid.uuid4())},
                            )
                    except TimeoutError:
                        pytest.fail("the bid wasn't decided 300 ms before the deadline")
                    bid_ms = (time.monotonic() - sent) * 1000
                    answers.mark()
        report("b09d_flood", {"bid_ms": bid_ms, "flood": dict(answers)}, key=kind)
        assert bid.status_code == 201, bid.text
        assert flood_problems(kind, answers) == [], answers
        await _superuser(
            urls,
            "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) WHERE id = :d",
            d=drop,
        )
        await asyncio.sleep(0.05)
        await lifecycle.close_due(engine, drop)
        (closed,) = await _superuser(urls, "SELECT leader_user_id FROM drops WHERE id = :d", d=drop)
        assert closed.leader_user_id == user
    finally:
        await engine.dispose()


@pytest.mark.perf
async def test_honest_bid_accepted_under_a_replay_flood(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, tmp_path: Path
) -> None:
    await _honest_bid_under("replay", clean_db, telebirr_keys, redis_url, tmp_path)


@pytest.mark.perf
async def test_honest_bid_accepted_under_a_forged_flood(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, tmp_path: Path
) -> None:
    """The baseline the replay flood is held to."""
    await _honest_bid_under("forged", clean_db, telebirr_keys, redis_url, tmp_path)


async def test_webhooks_hold_at_most_their_slots(pay: PayRig) -> None:
    """Copies of messages that aren't finished yet go to the database: never more than the slots at once."""
    # unknown orders: 40 open top-ups would pass the balance cap
    bodies = [pay.signed(await pay.payment_fields(uuid.uuid4(), status="SOMETHING")) for _ in range(40)]
    peak = 0
    stop = asyncio.Event()

    async def watch() -> None:
        nonlocal peak
        while not stop.is_set():
            peak = max(peak, pay.engine.pool.checkedout())  # type: ignore[attr-defined]
            await asyncio.sleep(0.002)

    watcher = asyncio.create_task(watch())
    answers = await asyncio.gather(
        *(
            pay.api.client.post(PAYMENT_HOOK, content=b, headers={"content-type": "application/json"})
            for b in bodies * 3
        )
    )
    stop.set()
    await watcher
    assert {a.status_code for a in answers} <= {400, 503}
    assert peak <= SLOTS, peak
