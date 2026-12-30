from __future__ import annotations

import logging
from dataclasses import dataclass

from PIL import Image

import app.clients
from app import pictures
from app.api.authorization import AbstractAuthorization
from app.errors import Error
from app.errors import ErrorCode
from app.repositories import profile_backgrounds
from app.repositories import uploads
from app.repositories.profile_backgrounds import BackgroundType
from app.repositories.uploads import UploadType
from app.usecases import backgrounds
from app.usecases.images import delete_image
from app.usecases.images import ImageType
from app.usecases.uploads import clear_public_files_from_cache
from app.usecases.uploads import delete_public_files
from app.usecases.uploads import open_picture
from app.usecases.uploads import store_files
from app.usecases.uploads import Uploader


@dataclass(frozen=True)
class ResizedBackground:
    type: BackgroundType
    webp_by_width: dict[int, bytes]


async def change(content: bytes, uploader: Uploader, *, keep_animation: bool) -> str:
    """
    Makes a picture the background of the player's profile, and returns the upload's id. Without `keep_animation`, only
    the first frame of a GIF is used. Raises `pictures.RefusedPicture` if it can't be used, and `Busy` and `NotStored` if
    it's worth trying again.
    """

    def resize(image: Image.Image) -> ResizedBackground:
        animation = pictures.animated_webp(content) if keep_animation else None
        if animation is None:
            return ResizedBackground(BackgroundType.IMAGE, backgrounds.resize(image))
        # Animations keep their size. Nearly all are smaller than both widths.
        return ResizedBackground(
            BackgroundType.ANIMATION,
            dict.fromkeys(backgrounds.WIDTHS, animation),
        )

    upload, resized = await open_picture(
        UploadType.PROFILE_BACKGROUND,
        content,
        uploader,
        resize,
    )
    await store_files(
        upload.id,
        content,
        upload.original_format,
        resized.webp_by_width,
    )
    async with app.clients.database.transaction():
        await uploads.create(upload)
        await profile_backgrounds.set_upload(uploader.user_id, upload.id, resized.type)

    logging.info(
        "Changed a profile background",
        extra={"upload_id": upload.id, "user_id": uploader.user_id},
    )
    return upload.id


async def remove(user_id: int, authorization: AbstractAuthorization) -> None | Error:
    """Also takes down the backgrounds that the player had before, whose addresses somebody may still have."""
    upload_ids = await uploads.fetch_ids_of_user(user_id, UploadType.PROFILE_BACKGROUND)
    # First, so that the player never shows a background whose files are gone.
    await profile_backgrounds.delete(user_id)
    if not (
        await delete_public_files(upload_ids, backgrounds.WIDTHS)
        and await clear_public_files_from_cache(upload_ids)
    ):
        return Error("Service Unavailable", ErrorCode.SERVICE_UNAVAILABLE)
    # From before uploads
    return await delete_image(
        image_type=ImageType.USER_PROFILE_BACKGROUND,
        no_ext_file_name=f"{user_id}",
        authorization=authorization,
    )
