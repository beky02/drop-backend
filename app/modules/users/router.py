"""`GET /me`, `POST /me/consent`, `PATCH /me/preferences`.

`/me` and `/me/consent` need a session but not consent (the consent screen calls them). Preferences are a
write, so they are consent-gated (plan D3). Writes lock the `users` row, replay a stored response for a
repeated Idempotency-Key, store the new one, and write audit last. Writes are rate limited per user (one
`/me/*` bucket, B06) before any transaction.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from app.modules.audit.interface import write as audit_write
from app.modules.auth.interface import ConsentedUserDep, CurrentUserDep
from app.modules.free_tokens.interface import count_usable
from app.modules.limits.interface import LimitsOut, limits_view
from app.modules.users import service
from app.modules.users.schemas import ConsentIn, MeOut, PreferencesOut, PreferencesPatch
from app.shared.config import settings_of
from app.shared.db import db_now_ms, engine_of, snapshot, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import IdempotencyKey, replay, request_hash, store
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
        tokens = await count_usable(conn, user.user_id, now)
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
        free_tokens=tokens,
    )


@router.post("/me/consent", status_code=204, response_class=Response)
async def post_consent(
    request: Request, body: ConsentIn, key: IdempotencyKey, user: CurrentUserDep
) -> Response:
    await enforce(request, limits_of(request).me_writes, str(user.user_id))  # B06: before any tx
    req_hash = request_hash("POST", "/me/consent", body.model_dump(mode="json", by_alias=True))
    async with tx(engine_of(request)) as conn:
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
    request: Request, body: PreferencesPatch, key: IdempotencyKey, user: ConsentedUserDep
) -> PreferencesOut | JSONResponse:
    await enforce(request, limits_of(request).me_writes, str(user.user_id))  # B06: before any tx
    req_hash = request_hash(
        "PATCH", "/me/preferences", body.model_dump(mode="json", by_alias=True, exclude_unset=True)
    )
    async with tx(engine_of(request)) as conn:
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
