from __future__ import annotations

import logging
from dataclasses import dataclass

from PIL import Image

import app.clients
from app import pictures
from app.adapters import s3
from app.api.authorization import AbstractAuthorization
from app.errors import Error
from app.errors import ErrorCode
from app.repositories import uploads
from app.repositories import users
from app.repositories.uploads import UploadType
from app.usecases.images import delete_image
from app.usecases.images import ImageType
from app.usecases.uploads import delete_public_files
from app.usecases.uploads import NotStored
from app.usecases.uploads import open_picture
from app.usecases.uploads import store_files
from app.usecases.uploads import Uploader

# How big the squares are, in pixels: for lists, and for pages about a single player. Smaller pictures don't get bigger.
SIZES = (136, 256)
GAME_SIZE = 256


class UserNotFound(Exception):
    pass


@dataclass(frozen=True)
class ResizedAvatar:
    webp_by_size: dict[int, bytes]
    # The game can't show WebPs.
    game_png: bytes


async def change(content: bytes, uploader: Uploader) -> str:
    """
    Makes a picture the player's avatar, and returns the upload's id. Raises `pictures.RefusedPicture` if it can't be
    used, `Busy` and `NotStored` if it's worth trying again, and `UserNotFound`.
    """
    upload, resized = await open_picture(
        UploadType.AVATAR,
        content,
        uploader,
        _resize,
    )
    await store_files(upload, content, resized.webp_by_size)
    async with app.clients.database.transaction():
        await uploads.create(upload)
        if not await users.set_avatar_upload_id(uploader.user_id, upload.id):
            raise UserNotFound

    # The game only knows the player's id, so its copy is always in the same place. If this fails, the player is told to
    # try again, and the game shows the avatar from before until then.
    if not await s3.put(
        file_name=f"{uploader.user_id}.png",
        directory=ImageType.USER_AVATAR.get_s3_folder(),
        content=resized.game_png,
        content_type="image/png",
    ):
        raise NotStored

    logging.info(
        "Changed an avatar",
        extra={"upload_id": upload.id, "user_id": uploader.user_id},
    )
    return upload.id


def _resize(image: Image.Image) -> ResizedAvatar:
    return ResizedAvatar(
        webp_by_size={size: pictures.square_webp(image, size) for size in SIZES},
        game_png=pictures.square_png(image, GAME_SIZE),
    )


async def remove(user_id: int, authorization: AbstractAuthorization) -> None | Error:
    upload_id = await users.fetch_avatar_upload_id(user_id)
    # The player keeps the upload until its files are gone. Otherwise nobody could find them to try again.
    if upload_id is not None and not await delete_public_files(upload_id, SIZES):
        return Error("Service Unavailable", ErrorCode.SERVICE_UNAVAILABLE)
    error = await delete_image(
        image_type=ImageType.USER_AVATAR,
        no_ext_file_name=f"{user_id}",
        authorization=authorization,
    )
    if error is not None:
        return error
    if upload_id is not None:
        await users.clear_avatar_upload_id(user_id, upload_id)
    return None
