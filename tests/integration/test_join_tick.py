"""B20b: the entry-fee tick through the real API (plan §3 criteria 3–10; ADR-019 §2, joint plan A4).

Until the account has acknowledged once that entry fees aren't refunded, every join (a free entry's too, D2)
answers 409 ENTRY_FEE_ACK_REQUIRED unless it carries `{acknowledgeNonRefundable: true}`. Only a join that
registers records the tick, at its `registered_at` (D3); the body isn't part of the request hash (D1); the
order is FLAG_OFF → JOIN_CLOSED → EXCLUDED → ON_BREAK → the tick → INSUFFICIENT_FUNDS → LIMIT_REACHED_*.

Users come from `make_bidders(acknowledged=False)` (consented, a session) unless a test says otherwise; drops
are SCHEDULED through the admin API or LIVE straight in the DB (`tests/_bidders.live_drop`). Nothing here
races the clock: the busy-row test holds the user's row in another connection until the join has answered.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.limits import addis_month_key
from app.core.money import Santim
from app.modules.invariants.interface import check_all
from app.modules.registrations import service as reg_service
from app.modules.users.interface import AckRowBusyError, acknowledge_entry_fee
from app.modules.wallet.interface import LedgerType, RefType, credit
from app.shared.db import snapshot, tx
from app.shared.errors import ProblemError
from app.shared.idempotency import request_hash
from tests._api import ApiRig, start_api, stop_api
from tests._bidders import Bidder, live_drop, make_bidders, snapshot_counts
from tests._db import DbUrls, set_test_flags
from tests._drops import move_status
from tests._keys import KeySet

pytestmark = pytest.mark.slow

FEE = 1000
TICK: dict[str, Any] = {"acknowledgeNonRefundable": True}


@pytest.fixture
async def rig(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    api, lifespan = await start_api(app_engine, telebirr_keys, clean_db, redis_url)
    try:
        yield api
    finally:
        await stop_api(api, lifespan)


async def _users(rig: ApiRig, n: int = 1, *, acknowledged: bool = False, **kwargs: Any) -> list[Bidder]:
    return await make_bidders(
        rig.engine, rig.jwt_keys, rig.settings, None, n, acknowledged=acknowledged, **kwargs
    )


async def _join(
    rig: ApiRig,
    user: Bidder,
    drop: uuid.UUID,
    key: uuid.UUID | None = None,
    body: dict[str, Any] | None = None,
) -> httpx.Response:
    return await rig.client.post(f"/v1/drops/{drop}/registrations", headers=user.headers(key), json=body)


async def _tick(rig: ApiRig, user: uuid.UUID) -> datetime | None:
    async with snapshot(rig.engine) as conn:
        sql = "SELECT entry_fee_ack_at FROM users WHERE id = :u"
        value: datetime | None = (await conn.execute(text(sql), {"u": user})).scalar_one()
        return value


async def _registered_at(rig: ApiRig, drop: uuid.UUID, user: uuid.UUID) -> datetime:
    async with snapshot(rig.engine) as conn:
        sql = "SELECT registered_at FROM registrations WHERE drop_id = :d AND user_id = :u"
        value: datetime = (await conn.execute(text(sql), {"d": drop, "u": user})).scalar_one()
        return value


async def _drop(rig: ApiRig, kind: str, fee: int = FEE) -> uuid.UUID:
    if kind == "live":
        return await live_drop(rig.engine, entry_fee_santim=fee)
    return await rig.scheduled_drop(entry_fee_santim=fee)


async def _me(rig: ApiRig, user: Bidder) -> dict[str, Any]:
    resp = await rig.client.get("/v1/me", headers={"Authorization": f"Bearer {user.token}"})
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _code(resp: httpx.Response) -> tuple[int, str]:
    return resp.status_code, resp.json().get("code", "")


async def _fund(rig: ApiRig, user: uuid.UUID, amount: int) -> None:
    async with tx(rig.engine) as conn:
        ref = uuid.uuid4()
        await credit(conn, user, Santim(amount), LedgerType.TEST_CREDIT, RefType.TEST, ref, f"fund:{ref}")


# ------------------------------------------------------------------ criteria 3, 4, 10: refused, then recorded
@pytest.mark.parametrize("fee", [FEE, 0], ids=["paid", "free"])
@pytest.mark.parametrize("kind", ["scheduled", "live"])
async def test_an_unticked_join_is_refused(rig: ApiRig, fee: int, kind: str) -> None:
    """D2: a free entry is asked too. Nothing written: no registration, ledger row, counters, outbox event or
    stored key, and the tick still NULL."""
    drop = await _drop(rig, kind, fee)
    (user,) = await _users(rig, balance_santim=5000)
    before = await snapshot_counts(rig.engine)
    resp = await _join(rig, user, drop)
    assert _code(resp) == (409, "ENTRY_FEE_ACK_REQUIRED")
    assert resp.headers["content-type"].startswith("application/problem+json")
    assert await snapshot_counts(rig.engine) == before
    assert await _tick(rig, user.user_id) is None


@pytest.mark.parametrize("kind", ["scheduled", "live"])
async def test_the_tick_is_recorded_with_the_join(
    rig: ApiRig, readonly_engine: AsyncEngine, kind: str
) -> None:
    """With the body: 201, charged once, the tick at the registration's time, `Me.entryFeeAcknowledged` true.
    The account's next join needs no body."""
    drop, second = await _drop(rig, kind), await _drop(rig, kind)
    (user,) = await _users(rig, balance_santim=5000)
    assert (await _me(rig, user))["entryFeeAcknowledged"] is False
    resp = await _join(rig, user, drop, body=TICK)
    assert resp.status_code == 201, resp.text
    assert (resp.json()["entryFeeSantim"], resp.json()["balanceAfterSantim"]) == (FEE, 4000)
    registered_at = await _registered_at(rig, drop, user.user_id)
    assert await _tick(rig, user.user_id) == registered_at  # D3: the join's own time
    assert (await _me(rig, user))["entryFeeAcknowledged"] is True
    again = await _join(rig, user, second)  # ticked: no body needed
    assert again.status_code == 201, again.text
    assert await _tick(rig, user.user_id) == registered_at  # the first time stays
    async with snapshot(readonly_engine) as conn:
        assert await check_all(conn) == []


async def test_a_second_tick_changes_nothing(rig: ApiRig) -> None:
    """A ticked account may send the body: 201, its tick unchanged (set at creation, before this join)."""
    drop = await _drop(rig, "scheduled")
    (user,) = await _users(rig, acknowledged=True, balance_santim=5000)
    ticked = await _tick(rig, user.user_id)
    assert ticked is not None
    resp = await _join(rig, user, drop, body=TICK)
    assert resp.status_code == 201, resp.text
    assert await _tick(rig, user.user_id) == ticked != await _registered_at(rig, drop, user.user_id)


async def test_me_shows_the_tick_for_a_telebirr_account(rig: ApiRig) -> None:
    """`Me.entryFeeAcknowledged` on an account made by the login (not the bidder helper): false, then true."""
    session = await rig.consented_session(acknowledged=False)
    assert (await rig.me(session))["entryFeeAcknowledged"] is False
    await rig.fund(session, 5000)
    drop = await _drop(rig, "scheduled")
    headers = rig.write_headers(session)
    resp = await rig.client.post(f"/v1/drops/{drop}/registrations", headers=headers, json=TICK)
    assert resp.status_code == 201, resp.text
    assert (await rig.me(session))["entryFeeAcknowledged"] is True


# ------------------------------------------------------------------ criterion 5: the order
async def _set_restrictions(engine: AsyncEngine, user: uuid.UUID, *, excluded: bool, on_break: bool) -> None:
    async with tx(engine) as conn:
        await conn.execute(
            text(
                "INSERT INTO user_limits (user_id, excluded_until, break_until) VALUES (:u, "
                "CASE WHEN :ex THEN clock_timestamp() + interval '30 days' END, "
                "CASE WHEN :br THEN date_trunc('milliseconds', clock_timestamp()) + interval '1 day' END) "
                "ON CONFLICT (user_id) DO UPDATE SET excluded_until = EXCLUDED.excluded_until, "
                "break_until = EXCLUDED.break_until"
            ),
            {"u": user, "ex": excluded, "br": on_break},
        )


@pytest.mark.parametrize("earlier", ["FLAG_OFF", "JOIN_CLOSED", "EXCLUDED", "ON_BREAK"])
async def test_earlier_codes_beat_the_tick(rig: ApiRig, clean_db: DbUrls, earlier: str) -> None:
    """Each code before the tick in the order wins over it, with and without the body, and writes nothing."""
    drop = await _drop(rig, "scheduled")
    (user,) = await _users(rig, balance_santim=5000)
    if earlier == "FLAG_OFF":
        await set_test_flags(clean_db, PAID_BIDDING_ENABLED=False)
    elif earlier == "JOIN_CLOSED":
        async with tx(rig.engine) as conn:
            await move_status(conn, drop, "PAUSED")
    else:
        await _set_restrictions(
            rig.engine, user.user_id, excluded=earlier == "EXCLUDED", on_break=earlier == "ON_BREAK"
        )
    before = await snapshot_counts(rig.engine)
    for body in (None, TICK):
        assert _code(await _join(rig, user, drop, body=body)) == (409, earlier)
    assert await snapshot_counts(rig.engine) == before
    assert await _tick(rig, user.user_id) is None


async def test_the_tick_beats_insufficient_funds(rig: ApiRig) -> None:
    """Criteria 5 and 6: no money and no tick → the tick first; with the body → INSUFFICIENT_FUNDS, the tick
    not stored (D3); after a top-up the retry with the original key and the body → 201, ticked."""
    drop = await _drop(rig, "scheduled")
    (user,) = await _users(rig, balance_santim=300)
    key = uuid.uuid4()
    assert _code(await _join(rig, user, drop, key)) == (409, "ENTRY_FEE_ACK_REQUIRED")
    before = await snapshot_counts(rig.engine)
    short = await _join(rig, user, drop, key, body=TICK)
    assert _code(short) == (409, "INSUFFICIENT_FUNDS")
    assert short.json()["shortfallSantim"] == FEE - 300
    assert await snapshot_counts(rig.engine) == before
    assert await _tick(rig, user.user_id) is None  # a refused join records nothing
    await _fund(rig, user.user_id, 5000)
    joined = await _join(rig, user, drop, key, body=TICK)
    assert joined.status_code == 201, joined.text
    assert await _tick(rig, user.user_id) == await _registered_at(rig, drop, user.user_id)


async def test_the_tick_beats_a_limit(rig: ApiRig) -> None:
    """The month's spend at 199,500 of 200,000: the tick first; with the body → LIMIT_REACHED_MONTHLY, no
    tick."""
    drop = await _drop(rig, "scheduled")
    (user,) = await _users(rig, balance_santim=5000)
    now = await rig.db_now()
    # this month and, should the run cross an Addis month boundary, the next (concurrency-clock NIT 7)
    months = {addis_month_key(now), addis_month_key(now + timedelta(hours=1))}
    async with tx(rig.engine) as conn:
        for month in months:
            await conn.execute(
                text("INSERT INTO spend_counters (user_id, period, spent_santim) VALUES (:u, :p, 199500)"),
                {"u": user.user_id, "p": month},
            )
    assert _code(await _join(rig, user, drop)) == (409, "ENTRY_FEE_ACK_REQUIRED")
    assert _code(await _join(rig, user, drop, body=TICK)) == (409, "LIMIT_REACHED_MONTHLY")
    assert await _tick(rig, user.user_id) is None


async def test_already_joined_answers_before_the_tick(rig: ApiRig) -> None:
    """D6: an un-ticked account's registration from before B20b → 200 with another key, no body; nothing
    recorded, with the body neither."""
    drop = await _drop(rig, "scheduled")
    (user,) = await make_bidders(
        rig.engine, rig.jwt_keys, rig.settings, drop, 1, entry_fee_santim=FEE, acknowledged=False
    )
    for body in (None, TICK):
        resp = await _join(rig, user, drop, body=body)
        assert resp.status_code == 200, resp.text
    assert await _tick(rig, user.user_id) is None


# ------------------------------------------------------------------ criterion 7: the hash ignores the body
async def test_a_replay_ignores_the_body(rig: ApiRig) -> None:
    drop = await _drop(rig, "scheduled")
    (user,) = await _users(rig, balance_santim=5000)
    key = uuid.uuid4()
    first = await _join(rig, user, drop, key, body=TICK)
    assert first.status_code == 201, first.text
    before = await snapshot_counts(rig.engine)
    for body in (None, TICK):
        again = await _join(rig, user, drop, key, body=body)
        assert (again.status_code, again.json()) == (201, first.json())
    assert await snapshot_counts(rig.engine) == before


# ------------------------------------------------------------------ criterion 8: the body is exact (D10)
@pytest.mark.parametrize(
    ("content", "content_type"),
    [
        (b"{}", "application/json"),
        (b'{"acknowledgeNonRefundable": false}', "application/json"),
        (b'{"acknowledgeNonRefundable": "true"}', "application/json"),
        (b'{"acknowledgeNonRefundable": 1}', "application/json"),
        (b'{"acknowledgeNonRefundable": 1.0}', "application/json"),
        (b'{"acknowledgeNonRefundable": true, "x": 1}', "application/json"),
        (b'{"acknowledge_non_refundable": true}', "application/json"),
        (b"null", "application/json"),
        (b"true", "application/json"),
        (b"[]", "application/json"),
        (b'{"acknowledgeNonRefundable": true}', "text/plain"),
    ],
    ids=[
        "empty-object",
        "false",
        "string",
        "one",
        "one-float",
        "extra",
        "snake",
        "null",
        "true",
        "array",
        "text-plain",
    ],
)
async def test_the_body_is_exact(rig: ApiRig, content: bytes, content_type: str) -> None:
    drop = await _drop(rig, "scheduled")
    (user,) = await _users(rig, balance_santim=5000)
    before = await snapshot_counts(rig.engine)
    resp = await rig.client.post(
        f"/v1/drops/{drop}/registrations",
        headers={**user.headers(), "Content-Type": content_type},
        content=content,
    )
    assert _code(resp) == (422, "VALIDATION"), resp.text
    assert await snapshot_counts(rig.engine) == before
    assert await _tick(rig, user.user_id) is None


async def test_an_empty_body_is_no_body(rig: ApiRig) -> None:
    """An empty body, also with a JSON content type, is no tick: the 409, not a 422."""
    drop = await _drop(rig, "scheduled")
    (user,) = await _users(rig, balance_santim=5000)
    resp = await rig.client.post(
        f"/v1/drops/{drop}/registrations",
        headers={**user.headers(), "Content-Type": "application/json"},
        content=b"",
    )
    assert _code(resp) == (409, "ENTRY_FEE_ACK_REQUIRED")


async def test_malformed_json_is_refused_before_the_session(rig: ApiRig) -> None:
    drop = await _drop(rig, "scheduled")
    resp = await rig.client.post(
        f"/v1/drops/{drop}/registrations",
        headers={"Idempotency-Key": str(uuid.uuid4()), "Content-Type": "application/json"},
        content=b'{"acknowledgeNonRefundable": tru',
    )
    assert _code(resp) == (422, "VALIDATION")
    assert resp.json()["errors"][0]["type"] == "json_invalid"


# ------------------------------------------------------------------ criterion 9: never waiting on the row
@pytest.mark.parametrize("kind", ["scheduled", "live"])
async def test_a_busy_user_row_is_retried_then_503(rig: ApiRig, kind: str) -> None:
    """D8: the user's row held `FOR NO KEY UPDATE` (a consent or preferences write in flight): the tick's
    write never waits for it, so the join is tried three times and answers 503 + Retry-After, nothing
    written; freed, the retry with the same key → 201. A ticked account's join doesn't touch the row: it
    joins meanwhile."""
    drop = await _drop(rig, kind)
    (user,) = await _users(rig, balance_santim=5000)
    (ticked,) = await _users(rig, acknowledged=True, balance_santim=5000, prefix="Ticked")
    key = uuid.uuid4()
    before = await snapshot_counts(rig.engine)
    async with rig.engine.connect() as holder:
        await holder.begin()
        lock = "SELECT 1 FROM users WHERE id = ANY(:u) FOR NO KEY UPDATE"
        await holder.execute(text(lock), {"u": [user.user_id, ticked.user_id]})
        busy = await _join(rig, user, drop, key, body=TICK)
        assert busy.status_code == 503, busy.text
        assert busy.headers["retry-after"] == "1"
        assert await snapshot_counts(rig.engine) == before
        other = await _join(rig, ticked, drop)  # ticked: no write to the row, so no wait for it
        assert other.status_code == 201, other.text
        await holder.rollback()
    assert await _tick(rig, user.user_id) is None
    joined = await _join(rig, user, drop, key, body=TICK)
    assert joined.status_code == 201, joined.text
    assert await _tick(rig, user.user_id) == await _registered_at(rig, drop, user.user_id)


async def test_an_unticked_join_never_queues_on_a_held_drop(rig: ApiRig) -> None:
    """Ledger-money review MINOR: sure to fail, an un-ticked join without the body is answered before the drop
    lock, so it gets its 409 while a bid holds the live drop `FOR UPDATE`, and nothing ever waits for the
    holder. No time bound: the probe looks for a lock wait until the join has answered."""
    drop = await _drop(rig, "live")
    (user,) = await _users(rig, balance_santim=5000)
    async with rig.engine.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        join = asyncio.create_task(_join(rig, user, drop))
        while not join.done():
            async with rig.engine.connect() as probe:
                waits = "SELECT count(*) FROM pg_locks WHERE NOT granted"
                assert (await probe.execute(text(waits))).scalar_one() == 0, "the join queued on the drop row"
            await asyncio.sleep(0.005)
        assert _code(join.result()) == (409, "ENTRY_FEE_ACK_REQUIRED")
        await holder.rollback()


async def _drop_free(rig: ApiRig, drop: uuid.UUID) -> bool:
    """Nobody holds the drop row (a probe takes it `FOR UPDATE NOWAIT` and lets it go)."""
    async with rig.engine.connect() as probe:
        try:
            await probe.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE NOWAIT"), {"d": drop})
        except DBAPIError:
            return False
        finally:
            await probe.rollback()
    return True


@pytest.mark.parametrize("kind", ["scheduled", "live"])
async def test_a_busy_tick_lets_the_drop_go_before_each_retry(rig: ApiRig, kind: str) -> None:
    """Concurrency-clock MINOR 1 (as B20a's busy wallet): the service itself, the user's row held `FOR NO KEY
    UPDATE`: each try rolls back, so the drop is free before both retries, then 503, nothing written."""
    drop = await _drop(rig, kind)
    (user,) = await _users(rig, balance_santim=5000)
    free_at_retry: list[bool] = []

    async def may_retry() -> bool:
        free_at_retry.append(await _drop_free(rig, drop))
        return True

    req_hash = request_hash("POST", f"/drops/{drop}/registrations", None)
    before = await snapshot_counts(rig.engine)
    async with rig.engine.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM users WHERE id = :u FOR NO KEY UPDATE"), {"u": user.user_id})
        with pytest.raises(ProblemError) as busy:
            await reg_service.join(
                rig.engine,
                user.user_id,
                drop,
                str(uuid.uuid4()),
                req_hash,
                acknowledge=True,
                may_retry=may_retry,
            )
        await holder.rollback()
    assert (busy.value.status, busy.value.retry_after) == (503, 1)
    assert free_at_retry == [True, True]
    assert await snapshot_counts(rig.engine) == before


# ------------------------------------------------------------------ the write itself (users.interface)
async def test_the_tick_write_never_waits_for_a_held_row(rig: ApiRig) -> None:
    """NOWAIT, pinned without a time bound: the transaction allows a minute's lock wait, so only NOWAIT's own
    error ("could not obtain lock"), not a lock timeout, can answer at once."""
    (user,) = await _users(rig)
    async with rig.engine.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM users WHERE id = :u FOR NO KEY UPDATE"), {"u": user.user_id})
        with pytest.raises(AckRowBusyError) as busy:
            async with tx(rig.engine, lock_timeout_ms=60_000) as conn:
                await acknowledge_entry_fee(conn, user.user_id, await rig.db_now())
        await holder.rollback()
    assert "could not obtain lock" in str(busy.value.__cause__)
    assert await _tick(rig, user.user_id) is None


async def test_the_tick_write_passes_a_key_share(rig: ApiRig) -> None:
    """Another transaction's foreign-key KEY SHARE on the row (the user's bid or session insert) leaves the
    tick free: NO KEY UPDATE doesn't conflict with it."""
    (user,) = await _users(rig)
    at = await rig.db_now()
    async with rig.engine.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM users WHERE id = :u FOR KEY SHARE"), {"u": user.user_id})
        async with tx(rig.engine) as conn:
            assert await acknowledge_entry_fee(conn, user.user_id, at) is True
        await holder.rollback()
    assert await _tick(rig, user.user_id) == at


async def test_the_tick_write_keeps_a_tick_already_there(rig: ApiRig) -> None:
    """A row ticked meanwhile (here: before) is skipped: False, the first time kept, the guard never
    tripped."""
    (user,) = await _users(rig, acknowledged=True)
    ticked = await _tick(rig, user.user_id)
    async with tx(rig.engine) as conn:
        assert (
            await acknowledge_entry_fee(conn, user.user_id, await rig.db_now() + timedelta(days=1)) is False
        )
    assert await _tick(rig, user.user_id) == ticked


async def test_a_join_that_read_a_stale_no_keeps_the_tick(
    rig: ApiRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The join's unlocked read said "not ticked" (a concurrent join of the same user ticked it since): the
    write finds the tick and keeps it, the join registers."""
    drop = await _drop(rig, "scheduled")
    (user,) = await _users(rig, acknowledged=True, balance_santim=5000)
    ticked = await _tick(rig, user.user_id)

    async def stale(*_: object) -> bool:
        return False

    monkeypatch.setattr(reg_service, "entry_fee_acknowledged", stale)
    resp = await _join(rig, user, drop, body=TICK)
    assert resp.status_code == 201, resp.text
    assert await _tick(rig, user.user_id) == ticked


# ------------------------------------------------------------------ D7: two first joins at once
async def test_two_first_joins_at_once_tick_once(rig: ApiRig) -> None:
    """The same un-ticked user joins two free drops at once with the body (free: no wallet between them): both
    register, and the tick is the time of the join that wrote it, kept by the other. A 503 (the row busy past
    both retries) is retried with its key, as a client does."""
    drops = [await _drop(rig, "scheduled", 0), await _drop(rig, "scheduled", 0)]
    (user,) = await _users(rig)
    keys = [uuid.uuid4(), uuid.uuid4()]
    answers = await asyncio.gather(
        *(_join(rig, user, d, k, body=TICK) for d, k in zip(drops, keys, strict=True))
    )
    for drop, key, answer in zip(drops, keys, answers, strict=True):
        if answer.status_code == 503:
            answer = await _join(rig, user, drop, key, body=TICK)
        assert answer.status_code == 201, answer.text
    times = {await _registered_at(rig, d, user.user_id) for d in drops}
    assert await _tick(rig, user.user_id) in times
