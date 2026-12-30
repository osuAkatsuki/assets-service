from __future__ import annotations

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Response
from fastapi import UploadFile

import app.usecases.clans
from app import pictures
from app.api.authorization import authorize_admin
from app.api.v1.uploads import IPAddress
from app.api.v1.uploads import PathId
from app.api.v1.uploads import upload_response
from app.api.v1.uploads import UploaderId
from app.api.v1.uploads import UserAgent
from app.repositories.locks import AlreadyLocked
from app.usecases.uploads import Uploader

router = APIRouter(
    prefix="/api/v1/clans/{clan_id}",
    dependencies=[Depends(authorize_admin)],
)


@router.put("/icon")
async def change_icon(
    clan_id: PathId,
    uploaded_by_user_id: UploaderId,
    ip_address: IPAddress,
    file: UploadFile,
    user_agent: UserAgent = "",
) -> Response:
    """The caller has to check that the player may change the clan."""
    return await upload_response(
        app.usecases.clans.change_icon(
            clan_id,
            await file.read(pictures.MAX_BYTES + 1),
            Uploader(uploaded_by_user_id, str(ip_address), user_agent),
        ),
    )


@router.put("/background")
async def change_background(
    clan_id: PathId,
    uploaded_by_user_id: UploaderId,
    ip_address: IPAddress,
    file: UploadFile,
    user_agent: UserAgent = "",
) -> Response:
    """The caller has to check that the player may change the clan, and that it may have a background."""
    return await upload_response(
        app.usecases.clans.change_background(
            clan_id,
            await file.read(pictures.MAX_BYTES + 1),
            Uploader(uploaded_by_user_id, str(ip_address), user_agent),
        ),
    )


@router.delete("/icon")
async def delete_icon(clan_id: PathId) -> Response:
    try:
        is_removed = await app.usecases.clans.remove_icon(clan_id)
    except AlreadyLocked:
        is_removed = False
    return Response(status_code=204 if is_removed else 503)


@router.delete("/background")
async def delete_background(clan_id: PathId) -> Response:
    try:
        is_removed = await app.usecases.clans.remove_background(clan_id)
    except AlreadyLocked:
        is_removed = False
    return Response(status_code=204 if is_removed else 503)
