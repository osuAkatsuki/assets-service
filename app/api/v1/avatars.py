import logging
import re
from typing import Annotated

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Form
from fastapi import Header
from fastapi import Path
from fastapi import Request
from fastapi import Response
from fastapi import UploadFile
from fastapi.responses import JSONResponse
from pydantic import AfterValidator
from pydantic import IPvAnyAddress

import app.usecases.avatars
import settings
from app import pictures
from app.api.authorization import AdminAuthorization
from app.api.authorization import authorize_admin
from app.api.v1.responses import KEEP_BUT_ASK
from app.api.v1.responses import picture_response
from app.api.v1.responses import thumbnail_response
from app.errors import Error
from app.errors import ErrorCode
from app.repositories.locks import AlreadyLocked
from app.usecases.images import ImageType
from app.usecases.uploads import Busy
from app.usecases.uploads import NotStored
from app.usecases.uploads import Uploader

router = APIRouter()

MAX_INT = 2**31 - 1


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


PATH = "/public/api/v1/avatars/"
USER_ID = re.compile(r"(?:.*/)?([1-9][0-9]{0,9})")


# Cloudflare keeps another copy for each value of these, and a change wouldn't clear those.
# https://developers.cloudflare.com/cache/how-to/cache-keys/
HEADERS_WITH_OWN_COPIES = {
    "forwarded",
    "origin",
    "x-forwarded-host",
    "x-forwarded-scheme",
    "x-host",
    "x-original-url",
    "x-rewrite-url",
}


def _tell_cloudflare(request: Request, response: Response) -> Response:
    """
    Lets Cloudflare keep an avatar until it changes, or for a year, and nothing else. Browsers don't get to see these
    headers.
    """
    path = request.url.path.removeprefix(PATH)
    user_id = USER_ID.fullmatch(path)
    if (
        response.status_code in (200, 304)
        and user_id is not None
        and path in app.usecases.avatars.paths(int(user_id[1]))
        and HEADERS_WITH_OWN_COPIES.isdisjoint(request.headers.keys())
    ):
        response.headers["Cloudflare-CDN-Cache-Control"] = "public, max-age=31536000"
        response.headers["Cache-Tag"] = app.usecases.avatars.cache_tag(int(user_id[1]))
    else:
        response.headers["Cloudflare-CDN-Cache-Control"] = "no-store"
    return response


@router.get(PATH + "{max_side:int}/{user_id:int}")
async def get_small_avatar(
    request: Request,
    max_side: int,
    user_id: int,
    if_none_match: str | None = Header(None),
):
    cache_control = AVATAR_SIZES.get(max_side)
    if cache_control is None:
        return _tell_cloudflare(request, Response(status_code=404))

    response = await thumbnail_response(
        directory=ImageType.USER_AVATAR.get_s3_folder(),
        file_name=f"{user_id}.png",
        default_file_name=settings.DEFAULT_AVATAR_FILENAME,
        known_etag=if_none_match,
        max_side=max_side,
        cache_control=cache_control,
    )
    return _tell_cloudflare(request, response)


@router.get(PATH + "{file_path:path}")
async def get_avatar(
    request: Request,
    file_path: str,
    if_none_match: str | None = Header(None),
):
    if ".." in file_path or "/" in file_path:
        return _tell_cloudflare(request, Response(status_code=404))

    if not file_path.endswith(".png"):
        file_path += ".png"

    response = await picture_response(
        directory=ImageType.USER_AVATAR.get_s3_folder(),
        file_name=file_path,
        # Most players never choose an avatar, so there's one for all of them.
        default_file_name=settings.DEFAULT_AVATAR_FILENAME,
        known_etag=if_none_match,
    )
    return _tell_cloudflare(request, response)


def _without_scope(ip_address: IPvAnyAddress) -> IPvAnyAddress:
    if getattr(ip_address, "scope_id", None) is not None:
        raise ValueError("addresses of a local network can't be used")
    return ip_address


@router.put("/api/v1/users/{user_id}/avatar", dependencies=[Depends(authorize_admin)])
async def change_avatar(
    user_id: Annotated[int, Path(gt=0, le=MAX_INT)],
    ip_address: Annotated[IPvAnyAddress, AfterValidator(_without_scope), Form()],
    file: UploadFile,
    # Not every program tells it.
    user_agent: Annotated[str, Form()] = "",
) -> Response:
    """The caller has to check that it's the player who sent it."""
    try:
        upload_id = await app.usecases.avatars.change(
            await file.read(pictures.MAX_BYTES + 1),
            Uploader(user_id, str(ip_address), user_agent),
        )
    except pictures.RefusedPicture as exc:
        return JSONResponse({"code": exc.refusal.value}, status_code=422)
    except (Busy, AlreadyLocked):
        return JSONResponse({"code": "busy"}, status_code=503)
    except NotStored:
        return JSONResponse({"code": "service_unavailable"}, status_code=503)
    except app.usecases.avatars.UserNotFound:
        return JSONResponse({"code": "user_not_found"}, status_code=404)
    return JSONResponse({"upload_id": upload_id})


@router.delete("/api/v1/users/{user_id}/avatar")
async def delete_avatar(
    user_id: int,
    authorization: AdminAuthorization = Depends(authorize_admin),
):
    try:
        data = await app.usecases.avatars.remove(user_id, authorization)
    except AlreadyLocked:
        return Response(status_code=503)
    if isinstance(data, Error):
        return Response(
            status_code=_get_status_code_for_error(data.code),
            content=data.user_feedback,
        )
    return Response(status_code=204)
