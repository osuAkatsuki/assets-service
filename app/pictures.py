from __future__ import annotations

import io
import struct
from dataclasses import dataclass
from enum import Enum

from PIL import ExifTags
from PIL import Image
from PIL import ImageCms
from PIL import ImageSequence

# Players upload the pictures, so Pillow's decoders for rarer formats stay out of reach.
FORMATS = ("PNG", "JPEG", "GIF", "WEBP")

WEBP_CONTENT_TYPE = "image/webp"

# The same limits as in akatsuki-api. Pictures take much more memory than their files.
MAX_BYTES = 10 * 1024 * 1024
MAX_SIDE = 4096
MAX_PIXELS = 12_000_000
# Of all frames together. Every frame is as big as the picture.
MAX_ANIMATION_PIXELS = 120_000_000
MAX_ANIMATION_FRAMES = 2000
# Everybody who opens the page downloads it. Noise can get twenty times bigger than the GIF was.
MAX_ANIMATION_BYTES = 10 * 1024 * 1024
# Far above what programs write, which is about 10. Each scan goes over the whole picture.
MAX_JPEG_SCANS = 64
JPEG_SCAN_MARKER = b"\xff\xda"

# Pillow refuses twice this, also for later frames of a GIF, which can be bigger than the file says at first.
Image.MAX_IMAGE_PIXELS = MAX_PIXELS

# What Pillow raises for broken files
UNREADABLE = (
    OSError,
    ValueError,
    SyntaxError,
    TypeError,
    AttributeError,
    AssertionError,
    struct.error,
)

SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))

# How to turn a photo upright, by how the camera was held
TURNS = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


class Refusal(str, Enum):
    TOO_BIG = "too_big"
    NOT_A_PICTURE = "not_a_picture"


class RefusedPicture(Exception):
    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.value)
        self.refusal = refusal


@dataclass(frozen=True)
class Picture:
    # The right way up, in sRGB, and without anything else that was in the file. Of an animation, the first frame.
    image: Image.Image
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
                image=_only_pixels(original),
                format=format.lower(),
                width=original.width,
                height=original.height,
            )
    except Image.DecompressionBombError as exc:
        raise RefusedPicture(Refusal.TOO_BIG) from exc
    except UNREADABLE as exc:
        raise RefusedPicture(Refusal.NOT_A_PICTURE) from exc


def _only_pixels(original: Image.Image) -> Image.Image:
    pixels = _in_srgb(original)
    turn = TURNS.get(_orientation(original))
    if turn is not None:
        pixels = pixels.transpose(turn)
    # Pillow writes what's left in here into new files.
    pixels.info = {}
    return pixels


def _orientation(original: Image.Image) -> object:
    try:
        return original.getexif().get(ExifTags.Base.Orientation)
    except UNREADABLE:
        # The pixels can still be fine.
        return None


def _in_srgb(original: Image.Image) -> Image.Image:
    alpha = (
        original.convert("RGBA").getchannel("A")
        if original.has_transparency_data
        else None
    )
    if original.mode.startswith("I"):
        # 16 bits of gray, which Pillow would cut off at 255
        colours = original.point(lambda value: value / 256).convert("L")
    elif original.mode == "LA":
        colours = original.convert("L")
    elif original.mode in ("L", "CMYK"):
        colours = original
    else:
        colours = original.convert("RGB")

    pixels = _with_profile_applied(colours, original.info.get("icc_profile"))
    if alpha is not None:
        pixels.putalpha(alpha)
    return pixels


def _with_profile_applied(colours: Image.Image, profile: bytes | None) -> Image.Image:
    if profile:
        try:
            converted = ImageCms.profileToProfile(
                colours,
                ImageCms.ImageCmsProfile(io.BytesIO(profile)),
                SRGB,
                outputMode="RGB",
            )
        except (ImageCms.PyCMSError, *UNREADABLE):
            # Players can put anything in there. Without it, the colours are only a bit off.
            pass
        else:
            assert converted is not None
            return converted
    return colours.convert("RGB")


def square_webp(image: Image.Image, max_side: int) -> bytes:
    """Returns the middle of the picture as a WebP. It never gets bigger."""
    square = _middle(image, max_side)
    # Photos are smaller when lossy, and drawings and pixel art when they're exact.
    return min(_webp(square, lossless=True), _webp(square, lossless=False), key=len)


def square_png(image: Image.Image, max_side: int) -> bytes:
    """Returns the middle of the picture as a PNG. It never gets bigger."""
    content = io.BytesIO()
    _middle(image, max_side).save(content, "PNG")
    return content.getvalue()


def webp_of_width(image: Image.Image, max_width: int) -> bytes:
    """Returns the whole picture as a WebP. It never gets bigger."""
    if image.width > max_width:
        height = max(1, round(image.height * max_width / image.width))
        image = image.resize(
            (max_width, height),
            Image.Resampling.LANCZOS,
            reducing_gap=2,
        )
    return _webp(image, lossless=False)


def animated_webp(content: bytes) -> bytes | None:
    """
    Returns a GIF as a WebP of the same size, or None if it isn't an animated GIF. Raises `RefusedPicture` if it can't be
    used. The file has to be one that `read` accepts.
    """
    try:
        with Image.open(io.BytesIO(content)) as animation:
            if animation.format != "GIF" or not animation.is_animated:
                return None
            if (
                animation.n_frames > MAX_ANIMATION_FRAMES
                or animation.n_frames * animation.width * animation.height
                > MAX_ANIMATION_PIXELS
            ):
                raise RefusedPicture(Refusal.TOO_BIG)
            size = animation.size
            # Without them, Pillow would show every frame for as long as the first.
            durations = []
            for frame in ImageSequence.Iterator(animation):
                # A file can say that it's tiny, and still have huge frames later.
                if frame.size != size:
                    raise RefusedPicture(Refusal.TOO_BIG)
                durations.append(_shown_for(frame.info.get("duration", 0)))
            webp = io.BytesIO()
            # Pillow opens one frame at a time, so the memory doesn't grow with their number.
            animation.save(
                webp,
                "WEBP",
                save_all=True,
                duration=durations,
                quality=75,
                method=2,
            )
    except Image.DecompressionBombError as exc:
        raise RefusedPicture(Refusal.TOO_BIG) from exc
    # Pillow raises the other two for some broken frames after the first.
    except (*UNREADABLE, IndexError, RuntimeError) as exc:
        raise RefusedPicture(Refusal.NOT_A_PICTURE) from exc
    if webp.tell() > MAX_ANIMATION_BYTES:
        raise RefusedPicture(Refusal.TOO_BIG)
    return webp.getvalue()


def _shown_for(duration: int) -> int:
    """How long browsers show a frame of a GIF, in milliseconds. Many files say 0, which would be too fast to see."""
    return duration if duration > 10 else 100


def _middle(image: Image.Image, max_side: int) -> Image.Image:
    side = min(image.size)
    left, top = (image.width - side) // 2, (image.height - side) // 2
    square = image.crop((left, top, left + side, top + side))
    if side <= max_side:
        return square
    return square.resize(
        (max_side, max_side),
        Image.Resampling.LANCZOS,
        reducing_gap=2,
    )


def _webp(image: Image.Image, *, lossless: bool) -> bytes:
    content = io.BytesIO()
    image.save(content, "WEBP", quality=80, lossless=lossless)
    return content.getvalue()
