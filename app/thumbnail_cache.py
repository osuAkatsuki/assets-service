from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass

from app import thumbnails
from app.adapters import s3


@dataclass(frozen=True)
class Thumbnail:
    content: bytes
    # That of the picture it was made from
    original_etag: str


@dataclass(frozen=True)
class Key:
    directory: str
    file_name: str
    max_side: int


class ThumbnailCache:
    """
    Keeps thumbnails in memory, so that each is only made once. When there are too many, those that nobody has asked for
    the longest go first. Whoever asks has to check with S3 whether the original is still the same.
    """

    def __init__(self, max_bytes: int) -> None:
        self._max_bytes = max_bytes
        self._bytes = 0
        self._thumbnails: OrderedDict[Key, Thumbnail] = OrderedDict()
        # One at a time, so that resizing never takes more than one core, and nothing is resized twice.
        self._resizing = asyncio.Lock()

    def get(self, key: Key) -> Thumbnail | None:
        thumbnail = self._thumbnails.get(key)
        if thumbnail is not None:
            self._thumbnails.move_to_end(key)
        return thumbnail

    async def make(self, key: Key, original: s3.Download) -> Thumbnail:
        """Raises `NotShrinkable` if there can't be one."""
        async with self._resizing:
            # Somebody else may have asked for it in the meantime.
            made = self.get(key)
            if made is not None and made.original_etag == original.etag:
                return made
            content = await asyncio.to_thread(
                thumbnails.shrink,
                original.body,
                key.max_side,
            )
            thumbnail = Thumbnail(content, original.etag)
            self._keep(key, thumbnail)
            return thumbnail

    def _keep(self, key: Key, thumbnail: Thumbnail) -> None:
        replaced = self._thumbnails.pop(key, None)
        if replaced is not None:
            self._bytes -= len(replaced.content)
        self._thumbnails[key] = thumbnail
        self._bytes += len(thumbnail.content)
        while self._bytes > self._max_bytes:
            _, oldest = self._thumbnails.popitem(last=False)
            self._bytes -= len(oldest.content)
