from __future__ import annotations

import asyncio
import logging

from fastapi import Response

from app import thumbnails
from app.adapters import s3

# Despite its name, browsers keep the picture. They only ask each time whether it's still the same, so a new one shows up
# right away.
KEEP_BUT_ASK = "no-cache"

# Resizing takes a few milliseconds of a core. The others wait, so that it can't take all of them.
_resizing = asyncio.Semaphore(2)


async def picture_response(
    *,
    directory: str,
    file_name: str,
    default_file_name: str | None = None,
    known_etag: str | None,
    cache_control: str = KEEP_BUT_ASK,
    max_side: int | None = None,
) -> Response:
    """
    Answers with a picture, or without a body if the client's version (its `If-None-Match`) is still the same. With a
    `max_side`, the picture is a WebP that fits into a square of that many pixels.
    """
    known_original = _etag_of_original(known_etag, max_side)
    for name in (file_name, default_file_name):
        if name is None:
            continue
        download = await s3.download(name, directory, known_original)
        if isinstance(download, s3.Download):
            content, content_type = await _resized(download, max_side)
            return Response(
                content=content,
                media_type=content_type,
                headers={
                    "Cache-Control": cache_control,
                    "ETag": _etag(download.etag, max_side),
                },
            )
        if download is s3.NoDownload.NOT_MODIFIED and known_original is not None:
            return Response(
                status_code=304,
                headers={
                    "Cache-Control": cache_control,
                    "ETag": _etag(known_original, max_side),
                },
            )
        if download is s3.NoDownload.FAILED:
            # Not the default picture, which would stay after the failure is over.
            return Response(status_code=503, headers={"Cache-Control": "no-store"})
    return Response(status_code=404)


async def _resized(download: s3.Download, max_side: int | None) -> tuple[bytes, str]:
    if max_side is None:
        return download.body, download.content_type
    try:
        async with _resizing:
            content = await asyncio.to_thread(
                thumbnails.shrink, download.body, max_side,
            )
    except thumbnails.NotShrinkable as exc:
        logging.warning("Sent a picture in its original size", exc_info=exc)
        return download.body, download.content_type
    return content, thumbnails.CONTENT_TYPE


def _etag(original: str, max_side: int | None) -> str:
    """Every size of a picture has an ETag of its own, from which the one of the original can be read."""
    return original if max_side is None else f'{original[:-1]}-{max_side}"'


def _etag_of_original(etag: str | None, max_side: int | None) -> str | None:
    """Returns the ETag that S3 knows, or None if `etag` isn't one of this size."""
    if etag is None or max_side is None:
        return etag
    # Proxies that compress an answer mark its ETag as weak.
    strong = etag.removeprefix("W/")
    suffix = f'-{max_side}"'
    return strong.removesuffix(suffix) + '"' if strong.endswith(suffix) else None
