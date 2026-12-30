from __future__ import annotations

import logging

from fastapi import Response

from app import pictures
from app import thumbnails
from app.adapters import s3
from app.thumbnail_cache import Key
from app.thumbnail_cache import ThumbnailCache

# Despite its name, browsers keep the picture. They only ask each time whether it's still the same, so a new one shows up
# right away.
KEEP_BUT_ASK = "no-cache"

# Has room for about 18,000 avatars of 136 pixels.
thumbnail_cache = ThumbnailCache(max_bytes=64 * 1024 * 1024)


async def picture_response(
    *,
    directory: str,
    file_name: str,
    default_file_name: str | None = None,
    known_etag: str | None,
) -> Response:
    """Answers with a picture, or without a body if the client's version (its `If-None-Match`) is still the same."""
    for name in (file_name, default_file_name):
        if name is None:
            continue
        download = await s3.download(name, directory, known_etag)
        if isinstance(download, s3.Download):
            return _picture(
                download.body,
                download.content_type,
                download.etag,
                KEEP_BUT_ASK,
            )
        if download is s3.NoDownload.NOT_MODIFIED and known_etag is not None:
            return _not_modified(known_etag, KEEP_BUT_ASK)
        if download is s3.NoDownload.FAILED:
            return _failed()
    return Response(status_code=404)


async def thumbnail_response(
    *,
    directory: str,
    file_name: str,
    default_file_name: str,
    known_etag: str | None,
    max_side: int,
    cache_control: str,
) -> Response:
    """Like `picture_response`, but with a WebP that fits into a square of `max_side` pixels."""
    known_original = _etag_of_original(known_etag, max_side)
    for name in (file_name, default_file_name):
        key = Key(directory, name, max_side)
        kept = thumbnail_cache.get(key)
        # S3 only sends the picture if we have to make a new thumbnail.
        download = await s3.download(
            name,
            directory,
            kept.original_etag if kept else known_original,
        )
        if download is s3.NoDownload.NOT_FOUND:
            continue
        if download is s3.NoDownload.FAILED:
            return _failed()

        if isinstance(download, s3.Download) and download.etag != known_original:
            try:
                thumbnail = await thumbnail_cache.make(key, download)
            except thumbnails.NotShrinkable as exc:
                logging.warning("Sent a picture in its original size", exc_info=exc)
                return _picture(
                    download.body,
                    download.content_type,
                    _thumbnail_etag(download.etag, max_side),
                    cache_control,
                )
        elif (
            download is s3.NoDownload.NOT_MODIFIED
            and kept is not None
            and kept.original_etag != known_original
        ):
            thumbnail = kept
        elif known_original is not None:
            return _not_modified(
                _thumbnail_etag(known_original, max_side),
                cache_control,
            )
        else:
            return _failed()
        return _picture(
            thumbnail.content,
            pictures.WEBP_CONTENT_TYPE,
            _thumbnail_etag(thumbnail.original_etag, max_side),
            cache_control,
        )
    return Response(status_code=404)


def _picture(
    content: bytes,
    content_type: str,
    etag: str,
    cache_control: str,
) -> Response:
    return Response(
        content=content,
        media_type=content_type,
        headers={"Cache-Control": cache_control, "ETag": etag},
    )


def _not_modified(etag: str, cache_control: str) -> Response:
    return Response(
        status_code=304,
        headers={"Cache-Control": cache_control, "ETag": etag},
    )


def _failed() -> Response:
    # Not the default picture, which would stay after the failure is over.
    return Response(status_code=503, headers={"Cache-Control": "no-store"})


def _thumbnail_etag(original: str, max_side: int) -> str:
    """Every size of a picture has an ETag of its own, from which the one of the original can be read."""
    return f'{original[:-1]}-{max_side}"'


def _etag_of_original(etag: str | None, max_side: int) -> str | None:
    """Returns the ETag that S3 knows, or None if `etag` isn't one of this size."""
    if etag is None:
        return None
    # Proxies that compress an answer mark its ETag as weak.
    strong = etag.removeprefix("W/")
    suffix = f'-{max_side}"'
    return strong.removesuffix(suffix) + '"' if strong.endswith(suffix) else None
