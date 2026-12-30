from __future__ import annotations

from PIL import Image

from app import pictures

# How wide they are, in pixels. The website shows them up to 1180 wide, and sharp screens need twice that.
WIDTHS = (1200, 2400)


def resize(image: Image.Image) -> dict[int, bytes]:
    return {width: pictures.webp_of_width(image, width) for width in WIDTHS}
