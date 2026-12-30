from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from PIL import Image

import settings
from app import pictures
from app.adapters import cloudflare
from app.adapters import r2
from app.repositories.uploads import Upload
from app.repositories.uploads import UploadType

# Where Cloudflare serves the public bucket
PUBLIC_HOST = "media.akatsuki.gg"

# An upload never changes. A new picture is a new upload, with another address.
KEEP_FOREVER = "public, max-age=31536000, immutable"
KEEP_NOWHERE = "private, no-store"

MAX_USER_AGENT_LENGTH = 512

# One at a time, so that opening pictures never takes more than one core, or the memory of several.
_opening = asyncio.Lock()
# How long an upload waits for the ones before it, in seconds
MAX_WAIT = 10

Resized = TypeVar("Resized")


@dataclass(frozen=True)
class Uploader:
    user_id: int
    ip_address: str
    user_agent: str


class Busy(Exception):
    pass


class NotStored(Exception):
    pass


class UserNotFound(Exception):
    pass


async def open_picture(
    upload_type: UploadType,
    content: bytes,
    uploader: Uploader,
    resize: Callable[[Image.Image], Resized],
    clan_id: int | None = None,
) -> tuple[Upload, Resized]:
    """Raises `pictures.RefusedPicture` if it can't be used, and `Busy` if there are too many at the moment."""
    try:
        await asyncio.wait_for(_opening.acquire(), MAX_WAIT)
    except TimeoutError as exc:
        raise Busy from exc
    try:
        return await asyncio.to_thread(
            _open_picture,
            upload_type,
            content,
            uploader,
            resize,
            clan_id,
        )
    finally:
        _opening.release()


def _open_picture(
    upload_type: UploadType,
    content: bytes,
    uploader: Uploader,
    resize: Callable[[Image.Image], Resized],
    clan_id: int | None = None,
) -> tuple[Upload, Resized]:
    picture = pictures.read(content)
    upload = Upload(
        id=str(uuid.uuid4()),
        type=upload_type,
        uploaded_by_user_id=uploader.user_id,
        clan_id=clan_id,
        ip_address=uploader.ip_address,
        user_agent=uploader.user_agent[:MAX_USER_AGENT_LENGTH],
        original_sha256=hashlib.sha256(content).hexdigest(),
        original_format=picture.format,
        original_bytes=len(content),
        original_width=picture.width,
        original_height=picture.height,
    )
    return upload, resize(picture.image)


async def store_files(
    upload_id: str,
    original: bytes,
    original_format: str,
    webp_by_size: dict[int, bytes],
) -> None:
    """
    Raises `NotStored` if something is broken. Record the upload afterwards, so that every upload in the table has its
    files.
    """
    stored = await asyncio.gather(
        r2.put(
            settings.R2_ORIGINALS_BUCKET_NAME,
            upload_id,
            original,
            f"image/{original_format}",
            KEEP_NOWHERE,
        ),
        *(
            r2.put(
                settings.R2_BUCKET_NAME,
                _public_key(upload_id, size),
                webp,
                pictures.WEBP_CONTENT_TYPE,
                KEEP_FOREVER,
            )
            for size, webp in webp_by_size.items()
        ),
    )
    if not all(stored):
        raise NotStored


async def delete_public_files(upload_ids: list[str], sizes: tuple[int, ...]) -> bool:
    """Returns whether they're gone. The originals stay, for reports of abuse."""
    return await r2.delete(
        settings.R2_BUCKET_NAME,
        [_public_key(upload_id, size) for upload_id in upload_ids for size in sizes],
    )


async def clear_public_files_from_cache(upload_ids: list[str]) -> bool:
    """Returns whether Cloudflare doesn't keep them anymore. Delete them first."""
    folders = [f"{PUBLIC_HOST}/uploads/{upload_id}/" for upload_id in upload_ids]
    if len(folders) > cloudflare.MAX_ITEMS_AT_ONCE:
        # Always a single request, as our plan allows few of them. Cloudflare gets everybody else's again from R2.
        folders = [f"{PUBLIC_HOST}/uploads/"]
    return await cloudflare.clear_cache("prefixes", folders)


def _public_key(upload_id: str, size: int) -> str:
    return f"uploads/{upload_id}/{size}.webp"
