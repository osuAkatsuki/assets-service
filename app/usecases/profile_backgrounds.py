from __future__ import annotations

import logging

from PIL import Image

import app.clients
from app import pictures
from app.api.authorization import AbstractAuthorization
from app.errors import Error
from app.errors import ErrorCode
from app.repositories import uploads
from app.repositories import users
from app.repositories.locks import only_one
from app.repositories.uploads import UploadType
from app.usecases import backgrounds
from app.usecases.images import delete_image
from app.usecases.images import ImageType
from app.usecases.uploads import clear_public_files_from_cache
from app.usecases.uploads import delete_public_files
from app.usecases.uploads import open_picture
from app.usecases.uploads import store_files
from app.usecases.uploads import Uploader
from app.usecases.uploads import UserNotFound


async def change(content: bytes, uploader: Uploader) -> str:
    """
    Makes a picture the background of the player's profile, and returns the upload's id. GIFs stay animated. Raises
    `pictures.RefusedPicture` if it can't be used, `Busy`, `AlreadyLocked` and `NotStored` if it's worth
    trying again, and `UserNotFound`.
    """
    upload, webp_by_width = await open_picture(
        UploadType.PROFILE_BACKGROUND,
        content,
        uploader,
        lambda image: resize(content, image),
    )
    async with only_one(lock_name(uploader.user_id)):
        await store_files(upload.id, content, upload.original_format, webp_by_width)
        async with app.clients.database.transaction():
            await uploads.create(upload)
            if not await users.set_profile_background_upload_id(
                uploader.user_id,
                upload.id,
            ):
                raise UserNotFound

    logging.info(
        "Changed a profile background",
        extra={"upload_id": upload.id, "user_id": uploader.user_id},
    )
    return upload.id


def resize(content: bytes, image: Image.Image) -> dict[int, bytes]:
    animation = pictures.animated_webp(content)
    if animation is None:
        return backgrounds.resize(image)
    # Animations keep their size. Nearly all are smaller than both widths.
    return dict.fromkeys(backgrounds.WIDTHS, animation)


def lock_name(user_id: int) -> str:
    """Without it, removing a background could cross an upload, whose files would then stay public."""
    return f"assets-service.profile-background.{user_id}"


async def remove(user_id: int, authorization: AbstractAuthorization) -> None | Error:
    """
    Also takes down the backgrounds that the player had before, whose addresses somebody may still have. Raises
    `AlreadyLocked` if it's worth trying again.
    """
    async with only_one(lock_name(user_id)):
        upload_ids = await uploads.fetch_ids_of_user(
            user_id,
            UploadType.PROFILE_BACKGROUND,
        )
        # First, so that the player never shows a background whose files are gone.
        await users.clear_profile_background(user_id)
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
