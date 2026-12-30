from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
from dataclasses import dataclass

from app import pictures
from app.adapters import r2
from app.repositories import uploads
from app.repositories.uploads import Upload
from app.repositories.uploads import UploadType

# How big the pictures are that players get, by the longest side in pixels.
SIZES = {
    # For lists, and for pages about a single player
    UploadType.AVATAR: (136, 256),
}

# An upload never changes. A new picture is a new upload, with another address.
KEEP_FOREVER = "public, max-age=31536000, immutable"
KEEP_NOWHERE = "private, no-store"

MAX_USER_AGENT_LENGTH = 512

# One at a time, so that opening pictures never takes more than one core, or the memory of several.
_opening = asyncio.Lock()


@dataclass(frozen=True)
class Uploader:
    user_id: int
    ip_address: str
    user_agent: str


class NotStored(Exception):
    pass


async def store(upload_type: UploadType, content: bytes, uploader: Uploader) -> str:
    """
    Stores a picture in all its sizes, and returns the upload's id. Raises `pictures.RefusedPicture` if it can't be used,
    and `NotStored` if something is broken.
    """
    async with _opening:
        picture, resized = await asyncio.to_thread(
            _read_and_resize,
            content,
            SIZES[upload_type],
        )

    upload = Upload(
        # 16 characters, and 32 for the name
        id=secrets.token_urlsafe(12),
        type=upload_type,
        uploaded_by_user_id=uploader.user_id,
        ip_address=uploader.ip_address,
        user_agent=uploader.user_agent[:MAX_USER_AGENT_LENGTH],
        original_name=secrets.token_urlsafe(24),
        original_sha256=hashlib.sha256(content).hexdigest(),
        original_format=picture.format,
        original_bytes=len(content),
        original_width=picture.width,
        original_height=picture.height,
    )
    stored = await asyncio.gather(
        r2.put(
            f"originals/{upload.original_name}",
            content,
            f"image/{picture.format}",
            KEEP_NOWHERE,
        ),
        *(
            r2.put(
                f"uploads/{upload.id}/{size}.webp",
                webp,
                pictures.WEBP_CONTENT_TYPE,
                KEEP_FOREVER,
            )
            for size, webp in resized.items()
        ),
    )
    if not all(stored):
        raise NotStored

    # Last, so that every upload in the table has its files. If this fails, nobody learns the address of the files.
    await uploads.create(upload)
    logging.info(
        "Stored an upload",
        extra={
            "upload_id": upload.id,
            "upload_type": upload.type.value,
            "user_id": uploader.user_id,
        },
    )
    return upload.id


def _read_and_resize(
    content: bytes,
    sizes: tuple[int, ...],
) -> tuple[pictures.Picture, dict[int, bytes]]:
    picture = pictures.read(content)
    return picture, {
        size: pictures.webp_within(picture.image, size, picture.icc_profile)
        for size in sizes
    }
