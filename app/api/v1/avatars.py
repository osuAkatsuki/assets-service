import logging

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Header
from fastapi import Response

import app.usecases.images
import settings
from app.api.authorization import AdminAuthorization
from app.api.authorization import authorize_admin
from app.api.v1.responses import KEEP_BUT_ASK
from app.api.v1.responses import picture_response
from app.api.v1.responses import thumbnail_response
from app.errors import Error
from app.errors import ErrorCode
from app.usecases.images import ImageType

router = APIRouter()


def _get_status_code_for_error(error_code: ErrorCode) -> int:
    try:
        return {
            ErrorCode.SERVICE_UNAVAILABLE: 503,
        }[error_code]
    except KeyError:
        logging.warning(
            "Unmapped error code while resolving http status code",
            extra={"error_code": error_code},
        )
        return 500


# The sizes of avatars, by the longest side in pixels, and how browsers may keep each.
AVATAR_SIZES = {
    # For lists, which show dozens of them. A new avatar takes up to five minutes to show up there.
    136: "public, max-age=300",
    # For pages about a single player, where a new avatar shows up right away.
    256: KEEP_BUT_ASK,
}


@router.get("/public/api/v1/avatars/{max_side:int}/{user_id:int}")
async def get_small_avatar(
    max_side: int,
    user_id: int,
    if_none_match: str | None = Header(None),
):
    cache_control = AVATAR_SIZES.get(max_side)
    if cache_control is None:
        return Response(status_code=404)

    return await thumbnail_response(
        directory=ImageType.USER_AVATAR.get_s3_folder(),
        file_name=f"{user_id}.png",
        default_file_name=settings.DEFAULT_AVATAR_FILENAME,
        known_etag=if_none_match,
        max_side=max_side,
        cache_control=cache_control,
    )


@router.get("/public/api/v1/avatars/{file_path:path}")
async def get_avatar(
    file_path: str,
    if_none_match: str | None = Header(None),
):
    if ".." in file_path or "/" in file_path:
        return Response(status_code=404)

    if not file_path.endswith(".png"):
        file_path += ".png"

    return await picture_response(
        directory=ImageType.USER_AVATAR.get_s3_folder(),
        file_name=file_path,
        # Most players never choose an avatar, so there's one for all of them.
        default_file_name=settings.DEFAULT_AVATAR_FILENAME,
        known_etag=if_none_match,
    )


@router.delete("/api/v1/users/{user_id}/avatar")
async def delete_avatar(
    user_id: int,
    authorization: AdminAuthorization = Depends(authorize_admin),
):
    data = await app.usecases.images.delete_image(
        image_type=ImageType.USER_AVATAR,
        no_ext_file_name=f"{user_id}",
        authorization=authorization,
    )
    if isinstance(data, Error):
        return Response(
            status_code=_get_status_code_for_error(data.code),
            content=data.user_feedback,
        )
    return Response(status_code=204)
