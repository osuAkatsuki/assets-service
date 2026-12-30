from __future__ import annotations

import logging

from PIL import Image

import app.clients
from app import pictures
from app.repositories import clans
from app.repositories import uploads
from app.repositories.uploads import UploadType
from app.usecases import backgrounds
from app.usecases.uploads import clear_public_files_from_cache
from app.usecases.uploads import delete_public_files
from app.usecases.uploads import open_picture
from app.usecases.uploads import store_files
from app.usecases.uploads import Uploader

# In pixels. The website only shows it on the clan's page, at 138.
ICON_SIZES = (256,)


class ClanNotFound(Exception):
    pass


async def change_icon(clan_id: int, content: bytes, uploader: Uploader) -> str:
    """
    Makes a picture the clan's icon, and returns the upload's id. Raises `pictures.RefusedPicture` if it can't be used,
    `Busy` and `NotStored` if it's worth trying again, and `ClanNotFound`.
    """
    upload, webp_by_size = await open_picture(
        UploadType.CLAN_ICON,
        content,
        uploader,
        _resize_icon,
    )
    await store_files(upload.id, content, upload.original_format, webp_by_size)
    async with app.clients.database.transaction():
        await uploads.create(upload)
        if not await clans.set_icon_upload_id(clan_id, upload.id):
            raise ClanNotFound

    logging.info(
        "Changed a clan's icon",
        extra={"upload_id": upload.id, "clan_id": clan_id, "user_id": uploader.user_id},
    )
    return upload.id


async def change_background(clan_id: int, content: bytes, uploader: Uploader) -> str:
    """Raises the same as `change_icon`."""
    upload, webp_by_width = await open_picture(
        UploadType.CLAN_BACKGROUND,
        content,
        uploader,
        backgrounds.resize,
    )
    await store_files(upload.id, content, upload.original_format, webp_by_width)
    async with app.clients.database.transaction():
        await uploads.create(upload)
        if not await clans.set_background_upload_id(clan_id, upload.id):
            raise ClanNotFound

    logging.info(
        "Changed a clan's background",
        extra={"upload_id": upload.id, "clan_id": clan_id, "user_id": uploader.user_id},
    )
    return upload.id


def _resize_icon(image: Image.Image) -> dict[int, bytes]:
    return {size: pictures.square_webp(image, size) for size in ICON_SIZES}


async def remove_icon(clan_id: int) -> bool:
    """
    Takes the clan's icon down. Returns False if it's worth trying again. The clan refers to the upload until its files are
    gone, so that trying again finds them.
    """
    upload_id = await clans.fetch_icon_upload_id(clan_id)
    if upload_id is None:
        return True
    if not (
        await delete_public_files([upload_id], ICON_SIZES)
        and await clear_public_files_from_cache([upload_id])
    ):
        return False
    await clans.set_icon_upload_id(clan_id, None)
    return True


async def remove_background(clan_id: int) -> bool:
    """Like `remove_icon`."""
    upload_id = await clans.fetch_background_upload_id(clan_id)
    if upload_id is None:
        return True
    if not (
        await delete_public_files([upload_id], backgrounds.WIDTHS)
        and await clear_public_files_from_cache([upload_id])
    ):
        return False
    await clans.set_background_upload_id(clan_id, None)
    return True
