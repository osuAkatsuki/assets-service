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
from tests.conftest import PublicStorage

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
    public_storage: PublicStorage,
    database: mock.Mock,
) -> None:
    content = picture((1000, 500), "JPEG")
    response = upload(client, content)
    assert response.status_code == 201
    upload_id = response.json()["id"]

    for name, size in (("136", (136, 68)), ("256", (256, 128))):
        file = public_storage.files[f"uploads/{upload_id}/{name}.webp"]
        with Image.open(io.BytesIO(file["Body"])) as resized:
            assert (resized.format, resized.size) == ("WEBP", size)
        assert file["ContentType"] == "image/webp"
        assert "immutable" in file["CacheControl"]

    row = database.execute.await_args.kwargs["values"]
    assert public_storage.files[f"originals/{row['original_name']}"]["Body"] == content
    assert len(public_storage.files) == 3
    del row["original_name"]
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


def test_the_address_of_the_original_is_not_told(
    client: TestClient,
    public_storage: PublicStorage,
    database: mock.Mock,
) -> None:
    response = upload(client, picture((10, 10)))
    original_name = database.execute.await_args.kwargs["values"]["original_name"]
    assert original_name not in response.text


def test_the_same_picture_twice_is_two_uploads(
    client: TestClient,
    public_storage: PublicStorage,
    database: mock.Mock,
) -> None:
    content = picture((10, 10))
    ids = {upload(client, content).json()["id"] for _ in range(2)}
    assert len(ids) == 2
    assert database.execute.await_count == 2


def public_size(
    client: TestClient,
    public_storage: PublicStorage,
    content: bytes,
) -> Image.Image:
    response = upload(client, content)
    assert response.status_code == 201
    file = public_storage.files[f"uploads/{response.json()['id']}/256.webp"]
    return Image.open(io.BytesIO(file["Body"]))


def test_public_sizes_are_upright(
    client: TestClient,
    public_storage: PublicStorage,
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
    photo = picture((200, 100), "JPEG", exif=exif)
    assert public_size(client, public_storage, photo).size == (100, 200)


def test_public_sizes_have_nothing_else_from_the_file(
    client: TestClient,
    public_storage: PublicStorage,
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
        public = public_size(client, public_storage, photo)
        assert not {"exif", "icc_profile", "xmp"} & public.info.keys()
    for name, file in public_storage.files.items():
        if name.startswith("uploads/"):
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
    public_storage: PublicStorage,
    database: mock.Mock,
    image: Image.Image,
    colour: tuple[int, ...],
) -> None:
    content = io.BytesIO()
    image.save(content, "PNG")
    public = public_size(client, public_storage, content.getvalue())
    shown = public.getpixel((25, 25))
    assert len(shown) == len(colour)
    assert all(abs(is_ - was) <= 4 for is_, was in zip(shown, colour, strict=True))


def test_missing_user_agents_are_fine(
    client: TestClient,
    public_storage: PublicStorage,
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
    public_storage: PublicStorage,
    database: mock.Mock,
    change: dict[str, str],
) -> None:
    assert upload(client, picture((10, 10)), **change).status_code == 422
    assert not public_storage.files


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
    public_storage: PublicStorage,
    database: mock.Mock,
) -> None:
    assert upload(client, photo_with_a_second_picture()).status_code == 201
    row = database.execute.await_args.kwargs["values"]
    assert row["original_format"] == "jpeg"
    original = public_storage.files[f"originals/{row['original_name']}"]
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
    public_storage: PublicStorage,
    database: mock.Mock,
    content: bytes,
    code: str,
) -> None:
    response = upload(client, content)
    assert (response.status_code, response.json()) == (422, {"code": code})
    assert not public_storage.files
    database.execute.assert_not_awaited()


@pytest.mark.parametrize("prefix", ["uploads/", "originals/"])
def test_an_upload_is_only_recorded_with_all_its_files(
    client: TestClient,
    public_storage: PublicStorage,
    database: mock.Mock,
    prefix: str,
) -> None:
    public_storage.refused_prefix = prefix
    response = upload(client, picture((10, 10)))
    assert (response.status_code, response.json()) == (
        503,
        {"code": "service_unavailable"},
    )
    database.execute.assert_not_awaited()


def test_only_our_services_can_upload(
    client: TestClient,
    public_storage: PublicStorage,
    database: mock.Mock,
) -> None:
    response = upload(client, picture((10, 10)), api_key="wrong")
    assert response.status_code == 401
    assert not public_storage.files
