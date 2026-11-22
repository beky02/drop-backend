"""B09e C2-7, C2-9, C2-12: the behaviour behind sentences of contract 0.9.0 that were false before.

These passed before the wording changed: they pin what the server does, so a change of it has to change the
text as well.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.modules.topups import payments, repo, webhooks
from app.shared.db import db_now_ms, tx
from tests._bidders import live_drop, make_bidders, post_bid, register
from tests._db import ADMIN_A, ADMIN_B, DbUrls
from tests._keys import KeySet
from tests._payments import PayRig, pay_rig

pytestmark = pytest.mark.slow


async def test_signed_copies_do_work_three_times(pay: PayRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The first 3 copies are each processed, later ones aren't. Credited once."""
    session, user = await pay.user()
    body = await pay.pay_notify(await pay.order(session))
    real = payments.settle  # what the webhook imports
    calls: list[int] = []

    async def counted(*args: object) -> object:
        calls.append(1)
        return await real(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(webhooks, "settle", counted)
    assert [(await pay.hook(body)).status_code for _ in range(5)] == [200] * 5
    assert len(calls) == 3
    assert await pay.balance(user) == 5000


async def test_verified_other_merchant_is_limited(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> None:
    """A good signature alone doesn't make a message "never limited": it has to be a notify for us."""
    async with pay_rig(clean_db, telebirr_keys, redis_url, rate_limit_webhook_invalid_ip_count=2) as rig:
        theirs = rig.signed(await rig.payment_fields(uuid.uuid4(), appId="another-merchant"))
        assert [(await rig.hook(theirs)).status_code for _ in range(3)] == [400, 400, 429]
        ours = rig.signed(await rig.payment_fields(uuid.uuid4()))
        assert [(await rig.hook(ours)).status_code for _ in range(3)] == [200, 200, 200]


async def test_stale_other_amount_is_queried_not_flagged(pay: PayRig) -> None:
    session, _ = await pay.user()
    order = await pay.order(session, 5000)
    old = (await pay.api.db_now() - timedelta(days=2)).isoformat()
    body = pay.signed(await pay.payment_fields(order, "70.00", notifyTime=old))
    assert (await pay.hook(body)).status_code == 200
    assert await pay.cases() == set()
    assert (await pay.stored_order(order)).next_check_at <= await pay.api.db_now()


async def test_webhook_503_may_have_applied(pay: PayRig, monkeypatch: pytest.MonkeyPatch) -> None:
    session, user = await pay.user()
    order = await pay.order(session)
    real = repo.mark_processed

    async def busy(conn: object, route: str, digest: bytes) -> None:
        async with pay.engine.connect() as holder:
            await holder.begin()
            await holder.execute(
                text("SELECT 1 FROM webhook_messages WHERE route = :r AND digest = :d FOR UPDATE"),
                {"r": route, "d": digest},
            )
            try:
                await real(conn, route, digest)  # type: ignore[arg-type]
            finally:
                await holder.rollback()

    monkeypatch.setattr(repo, "mark_processed", busy)
    assert (await pay.pay(order)).status_code == 503
    assert await pay.balance(user) == 5000


async def test_topup_key_is_free_for_bids(pay: PayRig) -> None:
    session, user = await pay.user()
    key = uuid.uuid4()
    assert (await pay.topup(session, 5000, key)).status_code == 201
    await pay.fund(user, 5000)
    drop = await live_drop(pay.engine)
    async with tx(pay.engine) as conn:
        await register(conn, drop, user, 0, await db_now_ms(conn))
    bid = await pay.api.client.post(
        f"/v1/drops/{drop}/bids",
        json={"expectedBidNumber": 1, "useFreeToken": False},
        headers=pay.api.write_headers(session, key),
    )
    assert bid.status_code == 201, bid.text


async def test_refused_cancel_keeps_its_approval(pay: PayRig) -> None:
    pay.expect_violations = True  # the balance at the ceiling is set by hand
    api = pay.api
    drop = await live_drop(pay.engine)
    (bidder,) = await make_bidders(pay.engine, api.jwt_keys, api.settings, drop, 1)
    assert (await post_bid(api.client, bidder, drop, 1)).status_code == 201
    set_balance = "UPDATE wallets SET balance_santim = :v WHERE user_id = :u"
    await pay.as_superuser(set_balance, v=200_000, u=bidder.user_id)

    asked = await api.command(drop, "cancel", reason="the product failed its check", sub=ADMIN_A)
    approval = asked.json()["approvalId"]
    refused = await api.command(drop, "cancel", approval_id=approval, sub=ADMIN_B)
    assert (refused.status_code, refused.json()["code"]) == (409, "BALANCE_CAP")
    stored = await pay.one("SELECT status FROM admin_approvals WHERE id = :id", id=approval)
    assert stored.status == "PENDING"

    pause = await api.command(drop, "pause", sub=ADMIN_A)
    paused = await api.command(drop, "pause", approval_id=pause.json()["approvalId"], sub=ADMIN_B)
    assert paused.status_code == 200  # meanwhile

    await pay.as_superuser(set_balance, v=100_000, u=bidder.user_id)  # room
    done = await api.command(drop, "cancel", approval_id=approval, sub=ADMIN_B)
    assert (done.status_code, done.json()["status"]) == (200, "CANCELLED")
