from __future__ import annotations

import io

from PIL import Image
from PIL import ImageOps

CONTENT_TYPE = "image/webp"

MAX_PIXELS = 4096 * 4096

# Players upload the pictures, so Pillow's decoders for rarer formats stay out of reach.
FORMATS = ("PNG", "JPEG", "GIF", "WEBP")


class NotShrinkable(Exception):
    """The picture is animated, too big to open, or can't be read."""


def shrink(picture: bytes, max_side: int) -> bytes:
    """Returns the picture as a WebP that fits into a square, with the same proportions. It never gets bigger."""
    try:
        with Image.open(io.BytesIO(picture), formats=FORMATS) as original:
            if original.width * original.height > MAX_PIXELS:
                raise NotShrinkable("too big")
            if getattr(original, "is_animated", False):
                raise NotShrinkable("animated")
            # Cameras store how they were held, which a WebP without that information would lose.
            upright = ImageOps.exif_transpose(original)
            small = upright.convert("RGBA" if upright.has_transparency_data else "RGB")
        small.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        content = io.BytesIO()
        small.save(
            content,
            "WEBP",
            quality=80,
            icc_profile=original.info.get("icc_profile"),
        )
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise NotShrinkable("unreadable") from exc
    return content.getvalue()
