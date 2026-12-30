from __future__ import annotations

import hashlib
import io
from unittest import mock

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import pictures
from tests.conftest import PublicStorage

ORIENTATION = 0x0112
TURNED_RIGHT = 6


def picture(size: tuple[int, int], format: str = "PNG", **options: object) -> bytes:
    content = io.BytesIO()
    Image.new("RGB", size, "red").save(content, format, **options)
    return content.getvalue()


def upload(
    client: TestClient,
    content: bytes,
    api_key: str = "test",
) -> httpx.Response:
    return client.post(
        "/api/v1/uploads",
        data={
            "type": "avatar",
            "uploaded_by_user_id": "1001",
            "ip_address": "2001:db8::1",
            "user_agent": "Firefox",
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


def test_public_sizes_are_upright_and_do_not_tell_where_a_photo_was_taken(
    client: TestClient,
    public_storage: PublicStorage,
    database: mock.Mock,
) -> None:
    exif = Image.Exif()
    exif[ORIENTATION] = TURNED_RIGHT
    exif[0x010F] = "the camera's maker"
    upload_id = upload(client, picture((200, 100), "JPEG", exif=exif)).json()["id"]
    file = public_storage.files[f"uploads/{upload_id}/256.webp"]
    with Image.open(io.BytesIO(file["Body"])) as resized:
        assert resized.size == (100, 200)
        assert not resized.getexif()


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
