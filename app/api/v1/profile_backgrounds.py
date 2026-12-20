import logging

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Header
from fastapi import Response

import app.usecases.images
from app.api.authorization import AdminAuthorization
from app.api.authorization import authorize_admin
from app.api.v1.responses import picture_response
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


@router.get("/api/v1/profile-backgrounds/{file_path:path}")
@router.get("/public/api/v1/profile-backgrounds/{file_path:path}")
async def get_profile_background(
    file_path: str,
    if_none_match: str | None = Header(None),
):
    if ".." in file_path or "/" in file_path:
        return Response(status_code=404)

    return await picture_response(
        directory=ImageType.USER_PROFILE_BACKGROUND.get_s3_folder(),
        file_name=file_path,
        known_etag=if_none_match,
    )


@router.delete("/api/v1/users/{user_id}/profile-background")
async def delete_profile_background(
    user_id: int,
    authorization: AdminAuthorization = Depends(authorize_admin),
):
    data = await app.usecases.images.delete_image(
        image_type=ImageType.USER_PROFILE_BACKGROUND,
        no_ext_file_name=f"{user_id}",
        authorization=authorization,
    )
    if isinstance(data, Error):
        return Response(
            status_code=_get_status_code_for_error(data.code),
            content=data.user_feedback,
        )
    return Response(status_code=204)
