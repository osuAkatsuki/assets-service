from __future__ import annotations

import logging
from dataclasses import dataclass

from PIL import Image

import app.clients
from app import pictures
from app.adapters import cloudflare
from app.adapters import s3
from app.api.authorization import AbstractAuthorization
from app.errors import Error
from app.errors import ErrorCode
from app.repositories import uploads
from app.repositories import users
from app.repositories.locks import only_one
from app.repositories.uploads import UploadType
from app.usecases.images import delete_image
from app.usecases.images import ImageType
from app.usecases.uploads import clear_public_files_from_cache
from app.usecases.uploads import delete_public_files
from app.usecases.uploads import NotStored
from app.usecases.uploads import open_picture
from app.usecases.uploads import store_files
from app.usecases.uploads import Uploader

# How big the squares are, in pixels: for lists, and for pages about a single player. Smaller pictures don't get bigger.
SIZES = (136, 256)
GAME_SIZE = 256

# Where Cloudflare serves the avatars that are found by the player's id
HOST = "a.akatsuki.gg"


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
    used, `Busy`, `AlreadyLocked` and `NotStored` if it's worth trying again, and `UserNotFound`.
    """
    upload, resized = await open_picture(
        UploadType.AVATAR,
        content,
        uploader,
        _resize,
    )
    async with only_one(lock_name(uploader.user_id)):
        await store_files(
            upload.id,
            content,
            upload.original_format,
            resized.webp_by_size,
        )
        async with app.clients.database.transaction():
            await uploads.create(upload)
            if not await users.set_avatar_upload_id(uploader.user_id, upload.id):
                raise UserNotFound

        # The game only knows the player's id, so its copy is always in the same place. If this fails, the player is told
        # to try again, and the game shows the avatar from before until then.
        if not await s3.put(
            file_name=f"{uploader.user_id}.png",
            directory=ImageType.USER_AVATAR.get_s3_folder(),
            content=resized.game_png,
            content_type="image/png",
        ):
            raise NotStored
        # Not by tag: one player who changes avatars all the time would soon use up what our plan allows for everybody.
        if not await cloudflare.clear_cache(
            "files",
            [
                f"{scheme}://{HOST}/{path}"
                for scheme in ("https", "http")
                for path in paths(uploader.user_id)
            ],
        ):
            raise NotStored

    logging.info(
        "Changed an avatar",
        extra={"upload_id": upload.id, "user_id": uploader.user_id},
    )
    return upload.id


def paths(user_id: int) -> list[str]:
    """Where a player's avatar is on `HOST`. A change clears these from Cloudflare's cache, so it may keep no others."""
    return [str(user_id), *(f"{size}/{user_id}" for size in SIZES)]


def cache_tag(user_id: int) -> str:
    """Finds the avatar in Cloudflare's cache, however its address was written."""
    return f"avatar-{user_id}"


def lock_name(user_id: int) -> str:
    """
    An avatar is in the database and in two storages. With one change at a time for each player, those always agree.
    """
    return f"assets-service.avatar.{user_id}"


def _resize(image: Image.Image) -> ResizedAvatar:
    return ResizedAvatar(
        webp_by_size={size: pictures.square_webp(image, size) for size in SIZES},
        game_png=pictures.square_png(image, GAME_SIZE),
    )


async def remove(user_id: int, authorization: AbstractAuthorization) -> None | Error:
    """
    Also takes down the avatars that the player had before, whose addresses somebody may still have. Raises
    `AlreadyLocked` if it's worth trying again.
    """
    async with only_one(lock_name(user_id)):
        upload_ids = await uploads.fetch_ids_of_user(user_id, UploadType.AVATAR)
        if not await delete_public_files(upload_ids, SIZES):
            return Error("Service Unavailable", ErrorCode.SERVICE_UNAVAILABLE)
        error = await delete_image(
            image_type=ImageType.USER_AVATAR,
            no_ext_file_name=f"{user_id}",
            authorization=authorization,
        )
        if error is not None:
            return error
        if not (
            await cloudflare.clear_cache("tags", [cache_tag(user_id)])
            and await clear_public_files_from_cache(upload_ids)
        ):
            return Error("Service Unavailable", ErrorCode.SERVICE_UNAVAILABLE)
        await users.clear_avatar_upload_id(user_id)
        return None
