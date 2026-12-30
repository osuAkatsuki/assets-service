from __future__ import annotations

import io

from PIL import Image

from app import pictures

MAX_PIXELS = 4096 * 4096


class NotShrinkable(Exception):
    """The picture is animated, too big to open, or can't be read."""


def shrink(picture: bytes, max_side: int) -> bytes:
    """Returns the picture as a WebP that fits into a square, with the same proportions. It never gets bigger."""
    try:
        with Image.open(io.BytesIO(picture), formats=pictures.FORMATS) as original:
            if original.width * original.height > MAX_PIXELS:
                raise NotShrinkable("too big")
            if getattr(original, "is_animated", False):
                raise NotShrinkable("animated")
            return pictures.webp_within(
                pictures.upright(original),
                max_side,
                original.info.get("icc_profile"),
            )
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise NotShrinkable("unreadable") from exc
