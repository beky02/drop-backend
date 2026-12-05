"""`GET /me`, `POST /me/consent`, `PATCH /me/preferences`; B16c: `GET /handles/check`, `GET /handles/suggest`;
B16e: `PATCH /me/handle` (the rename, `rename.py`); B22a: `GET /me/notifications`,
`POST /me/notifications/read` (the inbox, `notifications.interface`) and `Me.unreadNotifications`; B22b:
`GET /me/drops` (My drops, `my_drops.py`).

`/me` and `/me/consent` need a session but not consent (the consent screen calls them). Preferences are a
write, so they are consent-gated (plan D3), except a patch that only turns notices or the mask off (B22d plan
D5: withdrawing is never gated): the route takes a session, its body is parsed first (422), then
`require_consent` unless `PreferencesPatch.only_turns_off()` (403), then the rate limit (429). `/me` (B22d)
adds the owner's own mask, how the account was proved, the oldest open prize claim (`claims.interface`, its
status only) and when the 30-day rename rule next allows a rename; B22e the caller's own counts and Home's
"Get started" (`me_stats.py`); B34b the caller's own vote in the current poll (`polls.interface`, one lookup
on its primary key), all in its one snapshot. Writes take the
Idempotency-Key's lock without waiting
(`lock_key_nowait`, B21e: held by a same-key request still running → 503 at once), lock the `users` row,
replay a stored response for a repeated key, store the new one, and write audit last. Writes are rate limited
per user (one `/me/*` bucket, B06) before any transaction.

The handle routes take a sign-up token or a session (`auth.interface.handle_caller`, which also rate limits
them) and only read: the O13 rule (`core.handles.handle_reason`) first, then whether another account holds the
handle ignoring case (the caller's own handle counts only spelled exactly so). Nothing is held.

The inbox (B22a plan D10): the list needs a session (a read, like `/me`), in one REPEATABLE READ snapshot;
the read marks need consent (a write), the `/me/*` write limit, then `lock_key_nowait` → replay → mark → store
the 204 (no row is locked before the key, and no audit: no money, no consent).

My drops (B22b plan D11) needs a session (a read, like `/me`): one REPEATABLE READ snapshot, no lock, no
write.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse

from app.core.clock import from_ms, to_ms
from app.core.handles import handle_reason, next_handle_change
from app.modules.audit.interface import write as audit_write
from app.modules.auth.interface import ConsentedUserDep, CurrentUserDep, HandleCallerDep, require_consent
from app.modules.claims.interface import pending_claim
from app.modules.limits.interface import LimitsOut, limits_view
from app.modules.notifications.interface import InboxOut, ReadIn, mark_read, page, unread_count
from app.modules.polls.interface import PollChoiceOut, open_poll_choice
from app.modules.users import me_stats, my_drops, rename, service
from app.modules.users.schemas import (
    ConsentIn,
    HandleCheckOut,
    HandleIn,
    HandleOut,
    HandleSuggestOut,
    MeOnboardingOut,
    MeOut,
    MeStatsOut,
    MyDropsOut,
    PendingClaimOut,
    PreferencesOut,
    PreferencesPatch,
)
from app.shared.config import settings_of
from app.shared.db import db_now_ms, engine_of, snapshot, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import IdempotencyKey, lock_key_nowait, replay, request_hash, store
from app.shared.json_body import JsonRoute
from app.shared.ratelimit import enforce, limits_of

router = APIRouter(tags=["me"], route_class=JsonRoute)


@router.get("/me", response_model=MeOut)
async def get_me(request: Request, user: CurrentUserDep) -> MeOut:
    current_version = settings_of(request).consent_version
    async with snapshot(engine_of(request)) as conn:
        now = await db_now_ms(conn)
        profile = await service.get_profile(conn, user.user_id)
        view = await limits_view(conn, user.user_id, now)
        unread = await unread_count(conn, user.user_id, now)
        claim = await pending_claim(conn, user.user_id)
        stats = await me_stats.read(conn, user.user_id, now)  # B22e: the month from this snapshot's clock
        choice = await open_poll_choice(conn, user.user_id)  # B34b: the current poll by the database clock
    changed = None if profile.handle_changed_at is None else to_ms(profile.handle_changed_at)
    changeable = next_handle_change(changed, to_ms(now))  # B16e's rule; None = allowed now
    return MeOut(
        user_id=profile.user_id,
        handle=profile.handle,
        display_name=profile.display_name,
        phone_masked=profile.phone_masked,
        kyc_level=profile.kyc_level,
        consent_version=profile.consent_version,
        consent_required=profile.consent_version != current_version,
        current_consent_version=current_version,
        preferences=PreferencesOut.of(profile.preferences),
        limits=LimitsOut.of(view),
        break_until=view.break_until,
        excluded_until=view.excluded_until,
        free_tokens=0,  # deprecated, always 0 (B18a: paid bids only)
        entry_fee_acknowledged=profile.entry_fee_acknowledged,
        unread_notifications=unread,
        phone_masked_own=profile.phone_masked_own,  # the owner's own /me only (O15, rule 11)
        verification=profile.verification,
        pending_claim=None
        if claim is None
        else PendingClaimOut(
            drop_id=claim.drop_id,
            code=claim.code,
            product_name=claim.product_name,
            status=claim.status,
            claim_deadline=claim.claim_deadline,
        ),
        handle_changeable_at=now if changeable is None else from_ms(changeable),
        stats=MeStatsOut(drops_joined=stats.drops_joined, wins=stats.wins, month_wins=stats.month_wins),
        onboarding=MeOnboardingOut(
            drop_joined=stats.drop_joined, checklist_hidden=profile.preferences.home_checklist_hidden
        ),
        open_poll_choice=None
        if choice is None
        else PollChoiceOut(poll_id=choice.poll_id, option_id=choice.option_id),
    )


@router.post("/me/consent", status_code=204, response_class=Response)
async def post_consent(
    request: Request, body: ConsentIn, key: IdempotencyKey, user: CurrentUserDep
) -> Response:
    await enforce(request, limits_of(request).me_writes, str(user.user_id))  # B06: before any tx
    req_hash = request_hash("POST", "/me/consent", body.model_dump(mode="json", by_alias=True))
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, user.user_id, key)  # B21e: the key first, before the user's row
        current = await service.lock_user(conn, user.user_id)
        stored = await replay(conn, user.user_id, key, req_hash)
        if stored is not None:
            return Response(status_code=stored.status_code)
        if body.version != settings_of(request).consent_version:
            raise ProblemError(ErrorCode.VALIDATION, 422, "these are not the current rules; reload them")
        event = await service.record_consent(conn, current, body.version)
        await store(conn, user.user_id, key, req_hash, 204, None)
        if event is not None:
            await audit_write(
                conn,
                actor_type="USER",
                actor_id=user.user_id,
                action=event.action,
                entity=event.entity,
                entity_id=event.entity_id,
                data=dict(event.data),
            )
    return Response(status_code=204)


@router.patch("/me/preferences", response_model=PreferencesOut)
async def patch_preferences(
    request: Request, body: PreferencesPatch, key: IdempotencyKey, user: CurrentUserDep
) -> PreferencesOut | JSONResponse:
    """B22d plan D5: a patch that only turns notices or the mask off needs no consent (withdrawing is never
    gated); every other one does, checked before the rate limit as `ConsentedUserDep` would. The meta test
    lists this route in `CONSENT_BY_BODY`."""
    if not body.only_turns_off():
        require_consent(request, user)
    await enforce(request, limits_of(request).me_writes, str(user.user_id))  # B06: before any tx
    req_hash = request_hash(
        "PATCH", "/me/preferences", body.model_dump(mode="json", by_alias=True, exclude_unset=True)
    )
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, user.user_id, key)  # B21e: the key first, before the user's row
        current = await service.lock_user(conn, user.user_id)
        stored = await replay(conn, user.user_id, key, req_hash)
        if stored is not None:
            return JSONResponse(stored.body, status_code=stored.status_code)
        prefs, event = await service.update_preferences(conn, current, body.sent())
        out = PreferencesOut.of(prefs)
        await store(conn, user.user_id, key, req_hash, 200, out.model_dump(mode="json", by_alias=True))
        if event is not None:
            await audit_write(
                conn,
                actor_type="USER",
                actor_id=user.user_id,
                action=event.action,
                entity=event.entity,
                entity_id=event.entity_id,
                data=dict(event.data),
            )
    return out


# ---------------------------------------------------------------- B16e: the rename
@router.patch("/me/handle", response_model=HandleOut)
async def patch_handle(
    request: Request, body: HandleIn, key: IdempotencyKey, user: ConsentedUserDep
) -> HandleOut | JSONResponse:
    """Under the key's lock: the replay first (a stored 200 is returned even if the rule changed since:
    rule 5, review N3), then O13's rule, then `rename.rename` (its module doc has the lock order). The 200 is
    stored under the key and the audit row written last; an error is never stored, so a retry decides
    again."""
    await enforce(request, limits_of(request).me_writes, str(user.user_id))  # B06: before any tx
    req_hash = request_hash("PATCH", "/me/handle", body.model_dump(mode="json", by_alias=True))
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, user.user_id, key)  # before any row lock (as the join)
        stored = await replay(conn, user.user_id, key, req_hash)
        if stored is not None:
            return JSONResponse(stored.body, status_code=stored.status_code)
        reason = handle_reason(body.handle)
        if reason is not None:
            raise ProblemError(
                ErrorCode.HANDLE_INVALID, 422, "this handle doesn't follow the rules", reason=reason
            )
        renamed = await rename.rename(conn, user.user_id, body.handle)
        out = HandleOut(handle=renamed.handle, handle_changeable_at=renamed.changeable_at)
        await store(conn, user.user_id, key, req_hash, 200, out.model_dump(mode="json", by_alias=True))
        event = renamed.event
        await audit_write(
            conn,
            actor_type="USER",
            actor_id=user.user_id,
            action=event.action,
            entity=event.entity,
            entity_id=event.entity_id,
            data=dict(event.data),
        )
    return out


# ---------------------------------------------------------------- B22a: the inbox
@router.get("/me/notifications", response_model=InboxOut, response_model_exclude_unset=True)
async def get_notifications(
    request: Request,
    user: CurrentUserDep,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    unread: bool = False,
) -> InboxOut:
    async with snapshot(engine_of(request)) as conn:
        now = await db_now_ms(conn)
        return await page(conn, user.user_id, now, unread=unread, cursor=cursor)


@router.post("/me/notifications/read", status_code=204, response_class=Response)
async def post_notifications_read(
    request: Request, body: ReadIn, key: IdempotencyKey, user: ConsentedUserDep
) -> Response:
    await enforce(request, limits_of(request).me_writes, str(user.user_id))  # B06: before any tx
    sent = body.model_dump(mode="json", by_alias=True, exclude_unset=True)
    if "ids" in sent:  # the same ids in another order are the same request (contract-keeper NIT 6)
        sent["ids"] = sorted(sent["ids"])
    req_hash = request_hash("POST", "/me/notifications/read", sent)
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, user.user_id, key)  # before any row lock (as the rename)
        stored = await replay(conn, user.user_id, key, req_hash)
        if stored is not None:
            return Response(status_code=stored.status_code)
        await mark_read(conn, user.user_id, ids=body.ids, up_to=body.up_to)
        await store(conn, user.user_id, key, req_hash, 204, None)
    return Response(status_code=204)


# ---------------------------------------------------------------- B22b: My drops
@router.get("/me/drops", response_model=MyDropsOut)
async def get_my_drops(
    request: Request,
    user: CurrentUserDep,
    tab: Annotated[Literal["active", "finished"], Query()],
    cursor: Annotated[str | None, Query(max_length=my_drops.CURSOR_MAX_LEN)] = None,
) -> MyDropsOut:
    after = None if cursor is None else my_drops.decode_cursor(tab, cursor)  # before a connection is taken
    async with snapshot(engine_of(request)) as conn:
        return await my_drops.page(conn, user.user_id, tab, after)


# ---------------------------------------------------------------- B16c: handles
@router.get("/handles/check", tags=["auth"], response_model=HandleCheckOut)
async def check_handle(
    request: Request,
    caller: HandleCallerDep,
    handle: Annotated[str, Query(min_length=1, max_length=64)],
) -> HandleCheckOut:
    reason = handle_reason(handle)
    if reason is None:
        async with engine_of(request).connect() as conn:
            if await service.handle_taken(conn, handle, caller=caller.user_id):
                return HandleCheckOut(available=False, reason="TAKEN")
        return HandleCheckOut(available=True, reason=None)
    return HandleCheckOut(available=False, reason=reason)


@router.get("/handles/suggest", tags=["auth"], response_model=HandleSuggestOut)
async def suggest_handles(request: Request, caller: HandleCallerDep) -> HandleSuggestOut:
    async with engine_of(request).connect() as conn:
        handles = await service.suggest_handles(conn)
    return HandleSuggestOut(handles=handles)
