from __future__ import annotations

import hashlib
import io
import struct
from unittest import mock

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import ExifTags
from PIL import Image
from PIL import ImageCms

from app import pictures
from tests.conftest import UploadStorage

TURNED_RIGHT = 6
SRGB_PROFILE = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def picture(size: tuple[int, int], format: str = "PNG", **options: object) -> bytes:
    content = io.BytesIO()
    Image.new("RGB", size, "red").save(content, format, **options)
    return content.getvalue()


def without_its_palette(png: bytes) -> bytes:
    # A part of a PNG is its length, its name, the content and a checksum.
    start = png.index(b"PLTE") - 4
    (length,) = struct.unpack_from(">I", png, start)
    return png[:start] + png[start + 12 + length :]


def picture_with_a_palette() -> bytes:
    content = io.BytesIO()
    Image.new("P", (10, 10)).save(content, "PNG")
    return content.getvalue()


def upload(
    client: TestClient,
    content: bytes,
    api_key: str = "test",
    **changes: str,
) -> httpx.Response:
    return client.post(
        "/api/v1/uploads",
        data={
            "type": "avatar",
            "uploaded_by_user_id": "1001",
            "ip_address": "2001:db8::1",
            "user_agent": "Firefox",
            **changes,
        },
        files={"file": content},
        headers={"X-Api-Key": api_key},
    )


def test_an_upload_is_stored_in_all_sizes_and_recorded(
    client: TestClient,
    upload_storage: UploadStorage,
    database: mock.Mock,
) -> None:
    content = picture((1000, 500), "JPEG")
    response = upload(client, content)
    assert response.status_code == 201
    upload_id = response.json()["id"]

    for size in (136, 256):
        file = upload_storage.files[f"public/uploads/{upload_id}/{size}.webp"]
        with Image.open(io.BytesIO(file["Body"])) as resized:
            assert (resized.format, resized.size) == ("WEBP", (size, size))
        assert file["ContentType"] == "image/webp"
        assert "immutable" in file["CacheControl"]

    row = database.execute.await_args.kwargs["values"]
    assert upload_storage.files[f"originals/{upload_id}"]["Body"] == content
    assert len(upload_storage.files) == 3
    assert row == {
        "id": upload_id,
        "type": "avatar",
        "uploaded_by_user_id": 1001,
        "ip_address": "2001:db8::1",
        "user_agent": "Firefox",
        "original_sha256": hashlib.sha256(content).hexdigest(),
        "original_format": "jpeg",
        "original_bytes": len(content),
        "original_width": 1000,
        "original_height": 500,
    }


def test_the_same_picture_twice_is_two_uploads(
    client: TestClient,
    upload_storage: UploadStorage,
    database: mock.Mock,
) -> None:
    content = picture((10, 10))
    ids = {upload(client, content).json()["id"] for _ in range(2)}
    assert len(ids) == 2
    assert database.execute.await_count == 2


def public_size(
    client: TestClient,
    upload_storage: UploadStorage,
    content: bytes,
) -> Image.Image:
    response = upload(client, content)
    assert response.status_code == 201
    file = upload_storage.files[f"public/uploads/{response.json()['id']}/256.webp"]
    return Image.open(io.BytesIO(file["Body"]))


def test_public_sizes_are_upright(
    client: TestClient,
    upload_storage: UploadStorage,
    database: mock.Mock,
) -> None:
    # The width is a text, which Pillow's own function for turning photos fails on.
    text, number = 2, 3
    exif = b"Exif\0\0II*\0" + struct.pack(
        "<IHHHI4sHHIII",
        8,
        2,
        *(ExifTags.Base.ImageWidth, text, 4, b"wide"),
        *(ExifTags.Base.Orientation, number, 1, TURNED_RIGHT),
        0,
    )
    left_is_blue = Image.new("RGB", (100, 100), "red")
    left_is_blue.paste("blue", (0, 0, 50, 100))
    photo = io.BytesIO()
    left_is_blue.save(photo, "JPEG", exif=exif)
    public = public_size(client, upload_storage, photo.getvalue()).convert("RGB")
    top, bottom = public.getpixel((50, 10)), public.getpixel((50, 90))
    assert top[2] > 200 > 50 > top[0]
    assert bottom[0] > 200 > 50 > bottom[2]


@pytest.mark.parametrize(
    ("size", "side"),
    [((71, 78), 71), ((300, 100), 100), ((1000, 500), 256), ((4096, 1), 1)],
)
def test_public_sizes_are_the_middle_of_the_picture(
    client: TestClient,
    upload_storage: UploadStorage,
    database: mock.Mock,
    size: tuple[int, int],
    side: int,
) -> None:
    middle = Image.new("RGB", size, "blue")
    shorter = min(size)
    left, top = (size[0] - shorter) // 2, (size[1] - shorter) // 2
    middle.paste("red", (left, top, left + shorter, top + shorter))
    content = io.BytesIO()
    middle.save(content, "PNG")
    public = public_size(client, upload_storage, content.getvalue()).convert("RGB")
    assert public.size == (side, side)
    # Nothing of the blue edges
    assert public.getchannel("R").getextrema()[0] > 240


def test_pixel_art_stays_exact(
    client: TestClient,
    upload_storage: UploadStorage,
    database: mock.Mock,
) -> None:
    art = Image.new("RGBA", (64, 64))
    for x in range(0, 64, 4):
        for y in range(0, 64, 4):
            colour = ("orange", "black", "white", (0, 0, 0, 0))[(x * y + x) // 4 % 4]
            art.paste(colour, (x, y, x + 4, y + 4))
    content = io.BytesIO()
    art.save(content, "PNG")
    public = public_size(client, upload_storage, content.getvalue()).convert("RGBA")
    empty = Image.new("RGBA", art.size)
    assert (
        Image.alpha_composite(empty, public).tobytes()
        == Image.alpha_composite(empty, art).tobytes()
    )


def test_public_sizes_have_nothing_else_from_the_file(
    client: TestClient,
    upload_storage: UploadStorage,
    database: mock.Mock,
) -> None:
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = "SECRET"
    for photo in (
        picture((200, 100), "JPEG", exif=exif, icc_profile=b"SECRET" * 99),
        picture((200, 100), "WEBP", exif=exif, icc_profile=b"SECRET" * 99),
        picture((200, 100), "JPEG", icc_profile=SRGB_PROFILE + b"SECRET"),
    ):
        assert b"SECRET" in photo
        public = public_size(client, upload_storage, photo)
        assert not {"exif", "icc_profile", "xmp"} & public.info.keys()
    for name, file in upload_storage.files.items():
        if name.startswith("public/"):
            assert b"SECRET" not in file["Body"]


@pytest.mark.parametrize(
    ("image", "colour"),
    [
        (Image.new("I;16", (50, 50), 64 * 256), (64, 64, 64)),
        (Image.new("L", (50, 50), 64), (64, 64, 64)),
        (Image.new("LA", (50, 50), (64, 128)), (64, 64, 64, 128)),
        (Image.new("RGBA", (50, 50), (200, 0, 0, 128)), (200, 0, 0, 128)),
        (Image.new("RGB", (50, 50), (200, 0, 0)).quantize(), (200, 0, 0)),
        (Image.new("1", (50, 50), 1), (255, 255, 255)),
    ],
    ids=["16 bits", "gray", "gray and clear", "clear", "palette", "1 bit"],
)
def test_colours_stay_the_same(
    client: TestClient,
    upload_storage: UploadStorage,
    database: mock.Mock,
    image: Image.Image,
    colour: tuple[int, ...],
) -> None:
    content = io.BytesIO()
    image.save(content, "PNG")
    public = public_size(client, upload_storage, content.getvalue())
    shown = public.getpixel((25, 25))
    assert len(shown) == len(colour)
    assert all(abs(is_ - was) <= 4 for is_, was in zip(shown, colour, strict=True))


def test_missing_user_agents_are_fine(
    client: TestClient,
    upload_storage: UploadStorage,
    database: mock.Mock,
) -> None:
    assert upload(client, picture((10, 10)), user_agent="").status_code == 201
    assert database.execute.await_args.kwargs["values"]["user_agent"] == ""


@pytest.mark.parametrize(
    "change",
    [
        {"ip_address": "fe80::1%" + "a" * 60},
        {"ip_address": "localhost"},
        {"uploaded_by_user_id": "3000000000"},
        {"uploaded_by_user_id": "0"},
    ],
)
def test_uploaders_that_the_table_cannot_have_are_refused_first(
    client: TestClient,
    upload_storage: UploadStorage,
    database: mock.Mock,
    change: dict[str, str],
) -> None:
    assert upload(client, picture((10, 10)), **change).status_code == 422
    assert not upload_storage.files


def photo_with_a_second_picture() -> bytes:
    content = io.BytesIO()
    Image.new("RGB", (20, 10), "red").save(
        content,
        "MPO",
        save_all=True,
        append_images=[Image.new("RGB", (20, 10), "blue")],
    )
    return content.getvalue()


def test_photos_with_several_pictures_are_jpegs(
    client: TestClient,
    upload_storage: UploadStorage,
    database: mock.Mock,
) -> None:
    assert upload(client, photo_with_a_second_picture()).status_code == 201
    row = database.execute.await_args.kwargs["values"]
    assert row["original_format"] == "jpeg"
    original = upload_storage.files[f"originals/{row['id']}"]
    assert original["ContentType"] == "image/jpeg"


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (b"<svg></svg>", "not_a_picture"),
        (b"", "not_a_picture"),
        (picture((300, 300))[:200], "not_a_picture"),
        (without_its_palette(picture_with_a_palette()), "not_a_picture"),
        (picture((pictures.MAX_SIDE + 1, 1)), "too_big"),
        (picture((4000, 3001)), "too_big"),
        (picture((10, 10)) + bytes(pictures.MAX_BYTES), "too_big"),
        (
            picture((10, 10), "JPEG")
            + pictures.JPEG_SCAN_MARKER * pictures.MAX_JPEG_SCANS,
            "too_big",
        ),
        (
            photo_with_a_second_picture()
            + pictures.JPEG_SCAN_MARKER * pictures.MAX_JPEG_SCANS,
            "too_big",
        ),
    ],
    ids=[
        "svg",
        "empty",
        "cut off",
        "no palette",
        "too wide",
        "too many pixels",
        "file",
        "scans",
        "scans of several pictures",
    ],
)
def test_files_that_cannot_be_used_are_refused(
    client: TestClient,
    upload_storage: UploadStorage,
    database: mock.Mock,
    content: bytes,
    code: str,
) -> None:
    response = upload(client, content)
    assert (response.status_code, response.json()) == (422, {"code": code})
    assert not upload_storage.files
    database.execute.assert_not_awaited()


@pytest.mark.parametrize("bucket", ["public", "originals"])
def test_an_upload_is_only_recorded_with_all_its_files(
    client: TestClient,
    upload_storage: UploadStorage,
    database: mock.Mock,
    bucket: str,
) -> None:
    upload_storage.refused_bucket = bucket
    response = upload(client, picture((10, 10)))
    assert (response.status_code, response.json()) == (
        503,
        {"code": "service_unavailable"},
    )
    database.execute.assert_not_awaited()


def test_only_our_services_can_upload(
    client: TestClient,
    upload_storage: UploadStorage,
    database: mock.Mock,
) -> None:
    response = upload(client, picture((10, 10)), api_key="wrong")
    assert response.status_code == 401
    assert not upload_storage.files
