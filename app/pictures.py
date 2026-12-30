from __future__ import annotations

import io
from dataclasses import dataclass
from enum import Enum

from PIL import Image
from PIL import ImageOps

# Players upload the pictures, so Pillow's decoders for rarer formats stay out of reach.
FORMATS = ("PNG", "JPEG", "GIF", "WEBP")

WEBP_CONTENT_TYPE = "image/webp"

# The same limits as in akatsuki-api. Pictures take much more memory than their files.
MAX_BYTES = 10 * 1024 * 1024
MAX_SIDE = 4096
MAX_PIXELS = 12_000_000
# Far above what programs write, which is about 10. Each scan goes over the whole picture.
MAX_JPEG_SCANS = 64
JPEG_SCAN_MARKER = b"\xff\xda"


class Refusal(str, Enum):
    TOO_BIG = "too_big"
    NOT_A_PICTURE = "not_a_picture"


class RefusedPicture(Exception):
    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.value)
        self.refusal = refusal


@dataclass(frozen=True)
class Picture:
    # The right way up. Of an animation, the first frame.
    image: Image.Image
    icc_profile: bytes | None
    # As they are in the file
    format: str
    width: int
    height: int


def read(content: bytes) -> Picture:
    """Raises `RefusedPicture` if it can't be used."""
    if len(content) > MAX_BYTES:
        raise RefusedPicture(Refusal.TOO_BIG)
    try:
        with Image.open(io.BytesIO(content), formats=FORMATS) as original:
            # Some cameras put several pictures into a JPEG, which Pillow calls MPO. Any program can open it as a JPEG.
            format = "JPEG" if original.format == "MPO" else original.format
            if format not in FORMATS:
                raise RefusedPicture(Refusal.NOT_A_PICTURE)
            # Only the size was read until here.
            if (
                max(original.size) > MAX_SIDE
                or original.width * original.height > MAX_PIXELS
                or (
                    format == "JPEG"
                    and content.count(JPEG_SCAN_MARKER) > MAX_JPEG_SCANS
                )
            ):
                raise RefusedPicture(Refusal.TOO_BIG)
            return Picture(
                image=upright(original),
                icc_profile=original.info.get("icc_profile"),
                format=format.lower(),
                width=original.width,
                height=original.height,
            )
    except Image.DecompressionBombError as exc:
        raise RefusedPicture(Refusal.TOO_BIG) from exc
    except (OSError, ValueError, SyntaxError) as exc:
        raise RefusedPicture(Refusal.NOT_A_PICTURE) from exc


def upright(original: Image.Image) -> Image.Image:
    # Cameras store how they were held, which a WebP without that information would lose.
    turned = ImageOps.exif_transpose(original)
    return turned.convert("RGBA" if turned.has_transparency_data else "RGB")


def webp_within(
    image: Image.Image,
    max_side: int,
    icc_profile: bytes | None,
) -> bytes:
    """Returns a WebP that fits into a square, with the same proportions. It never gets bigger."""
    scale = max_side / max(image.size)
    small = (
        image
        if scale >= 1
        else image.resize(
            (max(1, round(image.width * scale)), max(1, round(image.height * scale))),
            Image.Resampling.LANCZOS,
            reducing_gap=2,
        )
    )
    content = io.BytesIO()
    small.save(content, "WEBP", quality=80, icc_profile=icc_profile)
    return content.getvalue()
