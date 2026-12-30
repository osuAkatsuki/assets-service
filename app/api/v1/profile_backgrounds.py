import logging
from typing import Annotated

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Form
from fastapi import Header
from fastapi import Response
from fastapi import UploadFile

import app.usecases.profile_backgrounds
from app import pictures
from app.api.authorization import AdminAuthorization
from app.api.authorization import authorize_admin
from app.api.v1.responses import picture_response
from app.api.v1.uploads import IPAddress
from app.api.v1.uploads import PathId
from app.api.v1.uploads import upload_response
from app.api.v1.uploads import UserAgent
from app.errors import Error
from app.errors import ErrorCode
from app.usecases.images import ImageType
from app.usecases.uploads import Uploader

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


@router.put(
    "/api/v1/users/{user_id}/profile-background",
    dependencies=[Depends(authorize_admin)],
)
async def change_profile_background(
    user_id: PathId,
    ip_address: IPAddress,
    file: UploadFile,
    keep_animation: Annotated[bool, Form()] = False,
    user_agent: UserAgent = "",
) -> Response:
    """The caller has to check that it's the player who sent it, and that they may have a background."""
    return await upload_response(
        app.usecases.profile_backgrounds.change(
            await file.read(pictures.MAX_BYTES + 1),
            Uploader(user_id, str(ip_address), user_agent),
            keep_animation=keep_animation,
        ),
    )


@router.delete("/api/v1/users/{user_id}/profile-background")
async def delete_profile_background(
    user_id: int,
    authorization: AdminAuthorization = Depends(authorize_admin),
):
    data = await app.usecases.profile_backgrounds.remove(user_id, authorization)
    if isinstance(data, Error):
        return Response(
            status_code=_get_status_code_for_error(data.code),
            content=data.user_feedback,
        )
    return Response(status_code=204)
